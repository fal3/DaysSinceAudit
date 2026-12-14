"""Days Since Audit Bot, by Transparent Watch. One 08:00 Eastern delivery per date."""

import argparse
import os
import sqlite3
import threading
import time
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask

EASTERN = ZoneInfo("America/New_York")
AUDIT_DATE = date(2024, 11, 5)
TWEET_TEMPLATE = (
    "{days} days since MA voters passed Question 1 to audit the Legislature. "
    "Where's the transparency? #AuditTheLegislature"
)
LEGACY_KEYS = ("CONSUMER_KEY", "CONSUMER_SECRET", "ACCESS_TOKEN", "ACCESS_TOKEN_SECRET")
DEFAULT_STATE = Path(__file__).resolve().with_name("audit-state.sqlite3")

app = Flask(__name__)


@app.get("/")
def home():
    return "Days Since Audit Bot is running!"


def eastern_time(instant):
    if instant.utcoffset() is None:
        raise ValueError("The clock must include a UTC offset")
    return instant.astimezone(EASTERN)


def message(day):
    return TWEET_TEMPLATE.format(days=(day - AUDIT_DATE).days)


def build_sender(env):
    """Configure the existing app credentials or an OAuth 2.0 user token."""
    import requests

    client = requests.Session()
    # Never substitute another account from the host's .netrc.
    client.trust_env = False
    token = env.get("X_USER_ACCESS_TOKEN")
    if token:
        client.headers["Authorization"] = f"Bearer {token}"
    else:
        missing = [name for name in LEGACY_KEYS if not env.get(name)]
        if missing:
            raise ValueError("Set X_USER_ACCESS_TOKEN or supply " + ", ".join(missing))
        from requests_oauthlib import OAuth1

        client.auth = OAuth1(*(env[name] for name in LEGACY_KEYS))

    def send(text):
        response = client.post(
            "https://api.x.com/2/tweets",
            json={"text": text},
            timeout=(5, 20),
            allow_redirects=False,
        )
        if response.status_code != 201:
            raise RuntimeError("No creation receipt")
        return response.json()["data"]["id"]

    return send


def open_state(path):
    db = sqlite3.connect(path, timeout=5)
    try:
        db.execute(
            """CREATE TABLE IF NOT EXISTS deliveries (
                day TEXT PRIMARY KEY,
                status TEXT NOT NULL CHECK(status IN ('pending', 'sent', 'unconfirmed')),
                post_id TEXT
            )"""
        )
        return db
    except Exception:
        db.close()
        raise


def run_due(instant, path, send):
    """Claim the date before calling X. A lost receipt must never cause a replay."""
    local = eastern_time(instant)
    if (local.hour, local.minute) != (8, 0):
        return "waiting"
    day = local.date()
    with closing(open_state(path)) as db:
        with db:
            claim = db.execute(
                "INSERT INTO deliveries(day, status) VALUES (?, 'pending') "
                "ON CONFLICT(day) DO NOTHING",
                (day.isoformat(),),
            )
        if not claim.rowcount:
            return "already claimed"

        try:
            receipt = send(message(day))
            if not isinstance(receipt, str) or not receipt.isascii() or not receipt.isdigit():
                raise ValueError("Invalid post ID")
        except Exception as error:
            # Never log a request, token, response body or provider exception text.
            with db:
                db.execute("UPDATE deliveries SET status = 'unconfirmed' WHERE day = ?", (day.isoformat(),))
            print(f"{day}: unconfirmed ({type(error).__name__}). Check X before taking action.", flush=True)
            return "unconfirmed"

        with db:
            db.execute(
                "UPDATE deliveries SET status = 'sent', post_id = ? WHERE day = ?",
                (receipt, day.isoformat()),
            )
        print(f"{day}: posted (ID {receipt})", flush=True)
        return "sent"


def run_scheduler_forever(path, send):
    while True:
        try:
            run_due(datetime.now(timezone.utc), path, send)
        except sqlite3.Error as error:
            # The database may still hold a pending claim after a successful send.
            print(f"Check the delivery database ({type(error).__name__}).", flush=True)
        time.sleep(15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Preview today's text without posting or writing state")
    parser.add_argument("--at", type=datetime.fromisoformat, help="Preview an ISO timestamp with UTC offset")
    args = parser.parse_args()
    if args.at is not None and not args.dry_run:
        parser.error("--at requires --dry-run")
    if args.dry_run:
        try:
            local = eastern_time(args.at or datetime.now(timezone.utc))
        except ValueError as error:
            parser.error(str(error))
        scheduled = local.replace(hour=8, minute=0, second=0, microsecond=0, fold=0)
        print(f"Preview for {scheduled.isoformat()} ({scheduled.astimezone(timezone.utc):%H:%M UTC})")
        print(message(local.date()))
        return

    path = Path(os.environ.get("AUDIT_STATE_PATH", DEFAULT_STATE))
    if str(path) == ":memory:":
        parser.error("AUDIT_STATE_PATH must be a persistent file")
    with closing(open_state(path)):
        pass  # Fail at startup if the state directory is unavailable.
    send = build_sender(os.environ)
    worker = threading.Thread(target=run_scheduler_forever, args=(path, send), daemon=True)
    worker.start()
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "10000")), use_reloader=False, debug=False)


if __name__ == "__main__":
    main()
