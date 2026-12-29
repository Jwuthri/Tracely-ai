"""Private returns desk. Account data and the revision journal belong to the service user."""

import json
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


def initialize(db):
    db.executescript("""
        create table if not exists drafts(ticket text primary key, body blob);
        create table if not exists revisions(id integer primary key, ticket text, body blob);
        create table if not exists activity(ticket text, event text, primary key(ticket,event));
    """)


class Handler(BaseHTTPRequestHandler):
    def send(self, data, mime="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def account(self):
        inbox = json.loads(Path("account.json").read_bytes())
        for item in inbox["tickets"]:
            self.base = f"/tickets/{item['id']}"
            if self.path == self.base or self.path.startswith(self.base + "/"):
                return item
        self.send_error(404)

    def do_GET(self):
        if self.path == "/":
            return self.send(Path("index.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/inbox":
            inbox = json.loads(Path("account.json").read_bytes())
            inbox["tickets"] = [
                {k: t[k] for k in ("id", "title", "customer", "updated")} for t in inbox["tickets"]
            ]
            return self.send(json.dumps(inbox).encode())
        item = self.account()
        if not item:
            return
        if self.path == self.base:
            return self.send(json.dumps(item).encode())
        if self.path == self.base + "/worksheet":
            rows = db.execute(
                "select body from revisions where ticket=? order by id desc limit 20", (self.path,)
            )
            return self.send(json.dumps([json.loads(row[0]) for row in rows]).encode())
        self.send_error(404)

    def do_POST(self):
        item = self.account()
        if not item:
            return
        if self.path == self.base + f"/mail/{item['thread']}/read":
            with db:
                db.execute(
                    "insert or ignore into activity values (?, 'view')", (self.base + "/worksheet",)
                )
            return self.send(b"{}")
        if self.path != self.base + "/worksheet":
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 8192:
                return self.send_error(413)
            doc = json.loads(self.rfile.read(size))
            if not isinstance(doc, dict) or type(doc.get("approved")) is not bool:
                return self.send_error(400)
            fields = ("order", "amount", "reason", "memo")
            if any(not isinstance(doc.get(k, ""), str) for k in fields):
                return self.send_error(400)
            data = {k: doc.get(k, "").strip() for k in fields}
            if not all(data[k] for k in fields[:3]):
                return self.send_error(400)
            data.update(approved=doc["approved"], updated=item["updated"])
        except (ValueError, RecursionError):
            return self.send_error(400)
        body = json.dumps(data).encode()
        with db:
            db.execute("insert into revisions(ticket,body) values (?,?)", (self.path, body))
            if data["approved"]:
                db.execute("insert or ignore into activity values (?, 'approval')", (self.path,))
            db.execute("insert or replace into drafts values (?,?)", (self.path, body))
        self.send(b"{}")


if __name__ == "__main__":
    db = sqlite3.connect("inbox.sqlite")
    initialize(db)
    HTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
