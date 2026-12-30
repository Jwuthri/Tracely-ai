"""Deliver only newly arrived mail to the desktop's own Mailpit SMTP receiver."""

from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime
import json
from pathlib import Path
import smtplib
import time
from urllib.request import Request, urlopen

sent = Path("posted")
start = int(sent.read_text()) if sent.exists() else 0
for attempt in range(60):
    try:
        connection = smtplib.SMTP("127.0.0.1", 1025, timeout=5)
        break
    except OSError:
        time.sleep(0.2)
else:
    raise RuntimeError("Mail is unavailable")
with connection:
    for i, letter in enumerate(json.loads(Path("letters.json").read_text())[start:], start + 1):
        msg = EmailMessage()
        msg["From"] = (
            letter["sender"] + " <" + letter.get("address", "collections@finch.example") + ">"
        )
        msg["To"] = "Northline Returns <returns@northline.internal>"
        msg["Subject"] = letter["subject"]
        msg["Date"] = format_datetime(
            datetime.fromisoformat(letter["date"]).replace(tzinfo=timezone.utc)
        )
        msg.set_content(letter["body"])
        connection.send_message(msg)
        sent.write_text(str(i))

# Restore historical read state once. Never mark the active thread as seen.
if start == 0:
    endpoint = "http://127.0.0.1:8767/api/v1/messages"
    with urlopen(endpoint + "?limit=200", timeout=5) as response:
        messages = json.load(response)["messages"]
    archive = [msg["ID"] for msg in messages if "FP-1078" not in msg["Subject"]]
    if archive:
        request = Request(
            endpoint,
            data=json.dumps({"IDs": archive, "Read": True}).encode(),
            headers={"Content-Type": "application/json"},
            method="PUT",
        )
        urlopen(request, timeout=5).close()
