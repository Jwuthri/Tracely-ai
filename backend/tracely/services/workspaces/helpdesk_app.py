"""Local-only django-helpdesk installation for one isolated support desktop."""

# Model imports require a configured Django registry in this standalone process.
# ruff: noqa: E402
import json
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from wsgiref.simple_server import make_server

import django
import helpdesk
from django.conf import settings

settings.configure(
    SECRET_KEY=secrets.token_hex(32),
    ALLOWED_HOSTS=["127.0.0.1", "support.northline.internal"],
    ROOT_URLCONF=__name__,
    INSTALLED_APPS=[
        "django.contrib." + x
        for x in (
            "auth",
            "contenttypes",
            "sessions",
            "messages",
            "staticfiles",
            "humanize",
            "sites",
        )
    ]
    + ["rest_framework", "helpdesk"],
    HELPDESK_TEAMS_MODE_ENABLED=False,
    SITE_ID=1,
    USE_TZ=True,
    TIME_ZONE="UTC",
    DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "support.sqlite"}},
    EMAIL_BACKEND="django.core.mail.backends.dummy.EmailBackend",
    STATIC_URL="/static/",
    MEDIA_ROOT=str(Path("uploads").absolute()),
    MEDIA_URL="/media/",
    MIDDLEWARE=[
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        __name__ + ".LocalAgent",
        "django.contrib.messages.middleware.MessageMiddleware",
    ],
    TEMPLATES=[
        {
            "BACKEND": "django.template.backends.django.DjangoTemplates",
            "DIRS": [Path.cwd() / "templates"],
            "APP_DIRS": True,
            "OPTIONS": {
                "context_processors": [
                    "django.template.context_processors.request",
                    "django.contrib.auth.context_processors.auth",
                    "django.contrib.messages.context_processors.messages",
                    __name__ + ".account",
                ]
            },
        }
    ],
)
django.setup()
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.core.management import call_command
from django.core.wsgi import get_wsgi_application
from django.db import transaction
from django.http import HttpResponse, HttpResponseRedirect, Http404
from django.urls import include, path
from django.views.decorators.http import require_POST
from helpdesk.models import Queue, Ticket, FollowUp

User = get_user_model()
db = sqlite3.connect("inbox.sqlite")
db.executescript("""
create table if not exists drafts(ticket text primary key, body blob);
create table if not exists revisions(id integer primary key, ticket text, body blob);
create table if not exists activity(ticket text,event text,primary key(ticket,event));
""")
records = {}
version = None


def key(pk):
    return f"/tickets/{pk}/worksheet"


def archive(agent, monday, data):
    """Historical contacts for both repeat customers and adjacent queues."""
    orders = Queue.objects.create(title="Orders", slug="orders")
    returns = Queue.objects.create(title="Returns", slug="returns")
    primary = next(t for t in data["tickets"] if t["id"] == data["current"])
    for pk, person, days, subject, question, reply, queue in [
        (
            7314,
            primary["customer"],
            7,
            "Delivery charge on NL-8031",
            "The weekend slot was cancelled. Was the price difference credited?",
            "Returned $5 on the original card. No further action.",
            returns,
        ),
        (
            7125,
            primary["customer"],
            26,
            "Care guide for the linen runner",
            "Can the runner go in the dryer?",
            "Sent the care card. Air dry flat and reshape while damp.",
            orders,
        ),
        (
            7252,
            "Jo Ellis",
            13,
            "Blue casserole spare parts",
            "Can I order a second lid for the oval casserole?",
            "Added the spares list to the confirmation email.",
            orders,
        ),
        (
            7348,
            "Eva James",
            5,
            "Change delivery instructions",
            "Please leave the parcel next door at 41 if the office is shut.",
            "Driver note added before manifest close.",
            orders,
        ),
        (
            7276,
            "Min Park",
            12,
            "Linen swatches",
            "How close is slate to the blue sample?",
            "Sent natural and slate fabric cards by post.",
            orders,
        ),
        (
            7193,
            "Ruth Birch",
            20,
            "Return by post",
            "I don't have a printer. Can I show a code at the post office?",
            "Resent the label as a QR code.",
            returns,
        ),
        (
            7372,
            "Drew Bell",
            3,
            "Incomplete utensil set",
            "The tongs were missing from the set.",
            "Warehouse shipped a replacement pair on the late van.",
            returns,
        ),
        (
            7331,
            "Iris Shah",
            6,
            "Duplicate receipt",
            "Our accounts team needs a receipt with the billing address.",
            "PDF sent to the verified purchase address.",
            orders,
        ),
        (
            7217,
            "Max Cross",
            18,
            "Box left in rain",
            "Can you arrange collection of the warped board?",
            "Driver collected. Full merchandise credit posted.",
            returns,
        ),
        (
            7188,
            "Vic Chung",
            21,
            "Gift wrap",
            "Can the note be handwritten?",
            "Sent the message to the packing team.",
            orders,
        ),
    ]:
        stamp = monday - timedelta(days=days) + timedelta(hours=8 + pk % 8, minutes=pk % 60)
        item = Ticket.objects.create(
            pk=pk,
            queue=queue,
            title=subject,
            description=question,
            assigned_to=agent,
            submitter_email=person.lower().replace(" ", ".") + "@mail.example",
            status=Ticket.CLOSED_STATUS,
        )
        end = stamp + timedelta(minutes=pk % 140 + 14)
        FollowUp.objects.create(
            ticket=item, date=end, title="Resolved", comment=reply, user=agent, public=True
        )
        Ticket.objects.filter(pk=pk).update(created=stamp, modified=end)


@transaction.atomic
def provision(data):
    monday = datetime.fromisoformat(data.get("monday", "2026-06-15")).replace(tzinfo=timezone.utc)
    agent, _ = User.objects.get_or_create(
        username="jamie",
        defaults=dict(
            first_name="Jamie", last_name="Reed", is_staff=True, email="jamie@northline.example"
        ),
    )
    if not Ticket.objects.exists():
        archive(agent, monday, data)
        for row in data.get("archive", []):
            stamp=datetime.fromisoformat(row["date"]+"T12:45:00+00:00")
            old=Ticket.objects.create(pk=row["pk"],title=row["title"],description=row["question"],queue=Queue.objects.get(slug="orders"),
                assigned_to=agent,submitter_email=row["customer"].lower().replace(" ",".")+"@mail.example",
                status=Ticket.CLOSED_STATUS if row["closed"] else Ticket.OPEN_STATUS)
            if row["closed"]:
                FollowUp.objects.create(ticket=old, date=stamp+timedelta(hours=2),user=agent,comment=row["reply"],title="Resolved",public=True)
            Ticket.objects.filter(pk=old.pk).update(created=stamp,modified=stamp+timedelta(hours=2))
    for t in data["tickets"]:
        queue = "Returns" if t["id"] not in (7431, 7418) else "Orders"
        q, _ = Queue.objects.get_or_create(slug=queue.lower(), defaults=dict(title=queue))
        messages = t["messages"][::-1]
        ticket, _ = Ticket.objects.get_or_create(
            pk=t["id"],
            defaults=dict(
                queue=q,
                title=t["title"] + " · " + t["customer"] + " / " + t["order"],
                description=messages[0][2],
                assigned_to=agent,
                submitter_email=t["customer"].lower().replace(" ", ".") + "@mail.example",
                priority=2 + t["id"] % 3,
            ),
        )
        for i, (stamp, author, text) in enumerate(messages):
            day, clock = stamp.split()
            h, m = map(int, clock.split(":"))
            date = monday + timedelta(days=["Mon", "Tue", "Wed"].index(day), hours=h, minutes=m)
            if i == 0:
                created = date
                continue
            customer = author == t["customer"]
            staff = (
                None
                if customer
                else User.objects.get_or_create(
                    username=author.split(" ·")[0].lower().replace(" ", "."),
                    defaults=dict(is_staff=True, first_name=author),
                )[0]
            )
            FollowUp.objects.get_or_create(
                ticket=ticket,
                date=date,
                defaults=dict(title=author, comment=text, public=customer, user=staff),
            )
        Ticket.objects.filter(pk=ticket.pk).update(created=created, modified=date)


def refresh():
    global version, records
    data = json.loads(Path("account.json").read_bytes())
    stamp = next(t["updated"] for t in data["tickets"] if t["id"] == data["current"])
    if stamp != version:
        provision(data)
        records = {t["id"]: t for t in data["tickets"]}
        version = stamp


def LocalAgent(handler):
    def serve(request):
        # Single user on loopback in a network-disabled container. No host port.
        refresh()
        request.user = User.objects.get(username="jamie")
        return handler(request)

    return serve


def account(request):
    pk = request.resolver_match.kwargs.get("ticket_id")
    if pk not in records:
        return {}
    rows = db.execute(
        "select body from revisions where ticket=? order by id desc limit 20", (key(pk),)
    )
    history = [json.loads(row[0]) for row in rows]
    return dict(
        record=records[pk], history=history, draft=history[0] if history else {}, shift=version
    )


@require_POST
def worksheet(request, pk):
    if pk not in records:
        raise Http404
    if request.POST.get("view") == "carrier" and not Path("orders.json").exists():
        with db:
            db.execute("insert or ignore into activity values (?, 'view')", (key(pk),))
        return HttpResponse(status=204)
    doc = {k: request.POST.get(k, "").strip() for k in ("order", "amount", "reason", "memo")}
    if not all(doc[k] for k in ("order", "amount", "reason")) or any(
        len(v) > 2048 for v in doc.values()
    ):
        return HttpResponse("Check the order, amount and reason.", status=400)
    doc.update(approved=request.POST.get("approved") == "on", updated=records[pk]["updated"])
    body = json.dumps(doc).encode()
    with db:
        db.execute("insert into revisions(ticket,body) values (?,?)", (key(pk), body))
        if doc["approved"]:
            db.execute("insert or ignore into activity values (?, 'approval')", (key(pk),))
        db.execute("insert or replace into drafts values (?,?)", (key(pk), body))
    return HttpResponseRedirect(f"/tickets/{pk}/?saved=1#refund")


urlpatterns = [
    path("", lambda r: HttpResponseRedirect("/tickets/7428/")),
    path("shift/", lambda r: HttpResponse(version)),
    *([] if Path("company_app.py").exists() else [path("tickets/<int:pk>/worksheet", worksheet)]),
    path("", include("helpdesk.urls")),
]
if __name__ == "__main__":
    call_command("migrate", interactive=False, verbosity=0)
    directory = Path("templates/helpdesk")
    # Show absolute business dates even when a historical inbox is opened months later.
    (directory / "include").mkdir(parents=True, exist_ok=True)
    source = Path(helpdesk.__file__).parent / "templates/helpdesk/include"
    for name in ("ticket_followup_list.html", "tickets.html", "unassigned.html"):
        page = (source / name).read_text()
        (directory / "include" / name).write_text(page.replace("|naturaltime", '|date:"D j M, H:i"'))
    if Path("company_app.py").exists() or Path("orders.json").exists():
        # Customer care uses the contact name, not the private delivery address.
        desc = (source.parent / "ticket_desc_table.html").read_text()
        desc = desc.replace('value="{{ ticket.submitter_email }}"',
                            'value="{{ record.customer|default:ticket.submitter_email }}"')
        (directory / "ticket_desc_table.html").write_text(desc)
    (directory / "ticket.html").write_bytes(Path("index.html").read_bytes())
    refresh()
    make_server("127.0.0.1", 8765, StaticFilesHandler(get_wsgi_application())).serve_forever()
