"""Northline shipping application, isolated from the support project's Django settings."""

# ruff: noqa: E402
import json
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from wsgiref.simple_server import make_server

import django
import oscar
from django.conf import settings
from oscar import defaults

config = {k: getattr(defaults, k) for k in dir(defaults) if k.startswith("OSCAR_")}
config.update(
    OSCAR_DEFAULT_CURRENCY="USD", OSCAR_SHOP_NAME="Northline", OSCAR_SHOP_TAGLINE="Order management"
)
settings.configure(
    **config,
    SECRET_KEY=secrets.token_hex(32),
    ALLOWED_HOSTS=["127.0.0.1", "orders.northline.internal"],
    INSTALLED_APPS=oscar.INSTALLED_APPS,
    ROOT_URLCONF=__name__,
    SITE_ID=1,
    USE_TZ=True,
    TIME_ZONE="UTC",
    STATIC_URL="/static/",
    MEDIA_URL="/media/",
    MEDIA_ROOT=str(Path("uploads").absolute()),
    DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "orders.sqlite"}},
    EMAIL_BACKEND="django.core.mail.backends.dummy.EmailBackend",
    CSRF_COOKIE_NAME="storecsrf",
    SESSION_COOKIE_NAME="storesession",
    HAYSTACK_CONNECTIONS={"default": {"ENGINE": "haystack.backends.simple_backend.SimpleEngine"}},
    MIDDLEWARE=[
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        __name__ + ".Staff",
        "django.contrib.messages.middleware.MessageMiddleware",
        "oscar.apps.basket.middleware.BasketMiddleware",
    ],
    TEMPLATES=[
        dict(
            BACKEND="django.template.backends.django.DjangoTemplates",
            APP_DIRS=True,
            DIRS=[Path.cwd() / "store"],
            OPTIONS={
                "context_processors": [
                    "django.template.context_processors.request",
                    "django.contrib.auth.context_processors.auth",
                    "django.contrib.messages.context_processors.messages",
                    "oscar.apps.search.context_processors.search_form",
                    "oscar.apps.checkout.context_processors.checkout",
                    "oscar.apps.communication.notifications.context_processors.notifications",
                    "oscar.core.context_processors.metadata",
                ]
            },
        )
    ],
)
django.setup()
from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.core.management import call_command
from django.core.wsgi import get_wsgi_application
from django.db import transaction
from oscar.apps.order.models import (
    Line,
    Order,
    ShippingEvent,
    ShippingEventType,
    ShippingEventQuantity,
)

urlpatterns = apps.get_app_config("oscar").get_urls()
User = get_user_model()
version = None


def Staff(handler):
    def serve(request):
        refresh()
        request.user = User.objects.get(username="jamie")
        return handler(request)

    return serve


@transaction.atomic
def refresh():
    global version
    data = json.loads(Path("orders.json").read_bytes())
    if version == data["shift"]:
        return
    if version is None:
        User.objects.get_or_create(
            username="jamie",
            defaults=dict(first_name="Jamie", last_name="Reed", is_staff=True, is_superuser=True),
        )
    for entry in data["orders"]:
        if version is not None and entry["number"] != data["current"]:
            continue
        number = entry["number"]
        total = entry["total"]
        count = entry["units"]
        first, last = entry["name"].split(" ", 1)
        user, _ = User.objects.get_or_create(
            username=entry["name"].lower().replace(" ", "."),
            defaults=dict(first_name=first, last_name=last),
        )
        order, created = Order.objects.get_or_create(
            number=number,
            defaults=dict(
                user=user,
                site_id=1,
                currency="USD",
                status=entry["status"],
                shipping_method="Finch Parcel",
                shipping_code="finch",
                total_incl_tax=total,
                total_excl_tax=total,
                shipping_incl_tax=8,
                shipping_excl_tax=8,
            ),
        )
        if created:
            Order.objects.filter(pk=order.pk).update(date_placed=entry["date"] + "T11:03:00Z")
            price = total - 8
            gross = price + entry.get("coupon", 0)
            line = Line.objects.create(
                order=order,
                title=entry["item"],
                quantity=count,
                partner_sku=entry["sku"],
                partner_name="Northline DC",
                num_allocated=0,
                status=entry["status"],
                line_price_incl_tax=price,
                line_price_excl_tax=price,
                line_price_before_discounts_incl_tax=gross,
                line_price_before_discounts_excl_tax=gross,
                unit_price_incl_tax=gross / count,
                unit_price_excl_tax=gross / count,
            )
        else:
            line = order.lines.first()
        for when, event, reference, units in entry["events"]:
            kind, _ = ShippingEventType.objects.get_or_create(name=event)
            scan, added = ShippingEvent.objects.get_or_create(
                order=order, event_type=kind, notes=reference
            )
            if added:
                ShippingEvent.objects.filter(pk=scan.pk).update(
                    date_created=datetime.fromisoformat(when).replace(tzinfo=timezone.utc)
                )
                ShippingEventQuantity.objects.create(event=scan, line=line, quantity=units)
    version = data["shift"]


if __name__ == "__main__":
    if "migrate" in sys.argv:
        call_command("migrate", interactive=False, verbosity=0)
    else:
        folder = Path("store/oscar/dashboard/orders")
        folder.mkdir(parents=True, exist_ok=True)
        (
            folder / "order_detail.html"
        ).write_text("""{% extends 'oscar/dashboard/orders/order_detail.html' %}
{% block customer_information %}
<div class="mb-3"><b>{{ order.user.get_full_name }}</b> · {{ order.shipping_method }} · {{ order.status }}</div>
{% endblock %}
{% block dashboard_content %}
<section class="mb-3">
<h3>Shipment history</h3>
<table class="table table-sm table-striped">
{% for e in order.shipping_events.all %}<tr><td>{{ e.date_created|date:"D j M H:i" }}</td><td>{{ e.event_type.name }}</td><td>{{ e.notes }}</td></tr>{% endfor %}
</table>
{% for line in order.lines.all %}<p>{{ line.quantity }} × {{ line.title }} at USD {{ line.unit_price_incl_tax }} · Merchandise after discount USD {{ line.line_price_incl_tax }} · Delivery USD {{ order.shipping_incl_tax }}</p>{% endfor %}
<h3>Other orders · {{ order.user.get_full_name }}</h3>
<table class="table table-sm table-striped">
{% for prior in order.user.orders.all %}{% if prior.pk != order.pk %}
<tr><td>{{ prior.date_placed|date:"j M" }}</td><td><a href="/dashboard/orders/{{ prior.number }}/">{{ prior.number }}</a></td><td>{{ prior.lines.first.title }}</td><td>USD {{ prior.total_incl_tax }}</td><td>{{ prior.status }}</td></tr>
{% endif %}{% endfor %}
</table>
</section>{{ block.super }}
{% endblock %}""")
        refresh()
        make_server("127.0.0.1", 8768, StaticFilesHandler(get_wsgi_application())).serve_forever()
