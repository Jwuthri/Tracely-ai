"""Loopback-only draft and media server. Executed in the sandbox as the service account."""

import re
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class Handler(BaseHTTPRequestHandler):
    def respond(self, content, mime="text/plain; charset=utf-8"):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if self.path == "/":
            self.respond(Path("index.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path in ("/voice.wav", "/approval.wav") and Path(self.path[1:]).is_file():
            self.respond(Path(self.path[1:]).read_bytes(), "audio/wav")
        elif re.fullmatch("/draft/[0-9]{4}", self.path):
            row = db.execute("select body from drafts where ticket=?", (self.path,)).fetchone()
            self.respond(row[0] if row else b"")
        else:
            self.send_error(404)

    def do_POST(self):
        if not re.fullmatch("/draft/[0-9]{4}", self.path):
            return self.send_error(404)
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 16384:
            return self.send_error(413)
        with db:
            db.execute(
                "insert or replace into drafts values (?, ?)", (self.path, self.rfile.read(size))
            )
        self.respond(b"saved")


if __name__ == "__main__":
    db = sqlite3.connect("inbox.sqlite")
    db.execute("create table if not exists drafts(ticket text primary key, body blob)")
    HTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
