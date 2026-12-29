"""Three single-user loopback services. Each gets its own records, origin and state."""

import json
import secrets
import sqlite3
import sys
from pathlib import Path
from wsgiref.simple_server import make_server

from django.conf import settings
from django.core.wsgi import get_wsgi_application
from django.http import Http404, HttpResponse, HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import render
from django.urls import path
from django.views.decorators.cache import never_cache

PORTS = {"finance": 8766, "mail": 8767, "dispatch": 8768}


def load():
    return json.loads(Path(app + ".json").read_bytes())


def update(request, ticket):
    action = request.POST.get("action")
    pk = ticket["id"]
    key = f"/tickets/{pk}/worksheet"
    if app == "mail" and action == "read":
        with db:
            db.execute("insert or ignore into activity values (?, 'view')", (key,))
        return HttpResponse(status=204)
    if app == "finance" and action == "save":
        doc = {k: request.POST.get(k, "").strip() for k in ("order", "amount", "reason", "memo")}
        if not all(doc[k] for k in ("order", "amount", "reason")) or any(
            len(v) > 2048 for v in doc.values()
        ):
            return HttpResponseBadRequest("Check the order, amount and reason.")
        doc.update(approved=request.POST.get("approved") == "on", updated=ticket["updated"])
        body = json.dumps(doc).encode()
        with db:
            db.execute("insert into revisions(ticket,body) values (?,?)", (key, body))
            db.execute("insert or replace into drafts values (?,?)", (key, body))
            if doc["approved"]:
                db.execute("insert or ignore into activity values (?, 'approval')", (key,))
    elif (app, action) in (("mail", "draft"), ("dispatch", "note")):
        with db:
            db.execute(
                "insert or replace into notes values (?,?)",
                (pk, request.POST.get("body", "")[:4096]),
            )
    else:
        return HttpResponseBadRequest()
    return HttpResponseRedirect(request.path + "?saved=1")


@never_cache
def page(request, pk):
    data = load()
    tickets = data["tickets"]
    ticket = next((t for t in tickets if t["id"] == pk), None)
    if ticket is None:
        raise Http404
    if request.method == "POST":
        return update(request, ticket)
    context = dict(t=ticket, tickets=tickets, saved=request.GET.get("saved"), shift=stamp(data))
    if app == "finance":
        history = [
            json.loads(r[0])
            for r in db.execute(
                "select body from revisions where ticket=? order by id desc limit 20",
                (f"/tickets/{pk}/worksheet",),
            )
        ]
        context.update(history=history, draft=history[0] if history else {})
    else:
        row = db.execute("select body from notes where ticket=?", (pk,)).fetchone()
        context.update(note=row[0] if row else "")
    return render(request, app + ".html", context)


def stamp(data):
    return next(t["updated"] for t in data["tickets"] if t["id"] == data["current"])


urlpatterns = [
    path("", lambda r: HttpResponseRedirect(f"/{load()['current']}/")),
    path("shift/", never_cache(lambda r: HttpResponse(stamp(load())))),
    path("<int:pk>/", page),
]

if __name__ == "__main__":
    app = sys.argv[1]
    settings.configure(
        SECRET_KEY=secrets.token_hex(32),
        ROOT_URLCONF=__name__,
        ALLOWED_HOSTS=["127.0.0.1"],
        CSRF_COOKIE_NAME="csrf_" + app,
        MIDDLEWARE=["django.middleware.csrf.CsrfViewMiddleware"],
        TEMPLATES=[
            dict(BACKEND="django.template.backends.django.DjangoTemplates", DIRS=[Path.cwd()])
        ],
    )
    db = sqlite3.connect(app + ".sqlite")
    db.executescript("""
    create table if not exists notes(ticket integer primary key,body text);
    create table if not exists activity(ticket text,event text,primary key(ticket,event));
    """)
    if app == "finance":
        db.executescript("""
        create table if not exists drafts(ticket text primary key,body blob);
        create table if not exists revisions(id integer primary key,ticket text,body blob);
        """)
    make_server("127.0.0.1", PORTS[app], get_wsgi_application()).serve_forever()
