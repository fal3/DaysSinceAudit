"""
Days Since Audit Bot
Author: Transparent Watch
Description:
  Tweets daily the number of days since Massachusetts voters passed Question 1 (Nov 5, 2024)
  authorizing the State Auditor to audit the Legislature.
  Also runs a small Flask server so the process stays alive on platforms like Render.
"""

import os
import threading
import time
from datetime import datetime

import schedule
import tweepy
from flask import Flask

# ---------------------------------------------------------------------------
# Environment variables for X (Twitter) API credentials
# ---------------------------------------------------------------------------
CONSUMER_KEY = os.getenv("CONSUMER_KEY")
CONSUMER_SECRET = os.getenv("CONSUMER_SECRET")
ACCESS_TOKEN = os.getenv("ACCESS_TOKEN")
ACCESS_TOKEN_SECRET = os.getenv("ACCESS_TOKEN_SECRET")

# Basic validation to help with early failure detection
_MISSING_VARS = [
    var_name
    for var_name, var_val in [
        ("CONSUMER_KEY", CONSUMER_KEY),
        ("CONSUMER_SECRET", CONSUMER_SECRET),
        ("ACCESS_TOKEN", ACCESS_TOKEN),
        ("ACCESS_TOKEN_SECRET", ACCESS_TOKEN_SECRET),
    ]
    if not var_val
]
if _MISSING_VARS:
    missing = ", ".join(_MISSING_VARS)
    raise EnvironmentError(f"Missing required environment variables: {missing}")

# ---------------------------------------------------------------------------
# Tweepy authentication
# ---------------------------------------------------------------------------
auth = tweepy.OAuthHandler(CONSUMER_KEY, CONSUMER_SECRET)
auth.set_access_token(ACCESS_TOKEN, ACCESS_TOKEN_SECRET)
api = tweepy.API(auth)

# ---------------------------------------------------------------------------
# Business logic
# ---------------------------------------------------------------------------
# Question 1 official passage date (Nov 5 2024)
AUDIT_DATE = datetime(2024, 11, 5)

TWEET_TEMPLATE = (
    "{days} days since MA voters passed Question 1 to audit the Legislature. "
    "Where's the transparency? #AuditTheLegislature"
)

def tweet_days_since_audit() -> None:  # pragma: no cover
    """Compose and send the daily tweet."""
    today = datetime.now()
    days_since = (today - AUDIT_DATE).days
    message = TWEET_TEMPLATE.format(days=days_since)
    try:
        api.update_status(message)
        print(f"[Tweet posted] {message}")
    except Exception as exc:  # pylint: disable=broad-except
        print(f"[Tweet error] {exc}")

# ---------------------------------------------------------------------------
# Scheduler setup
# ---------------------------------------------------------------------------
# Schedule the tweet daily at 08:00 AM Eastern Time.
# NOTE: Render servers usually run in UTC. 08:00 ET is 12:00 UTC during DST and
# 13:00 UTC during EST. Adjust as needed if you require exact timing.
SCHEDULE_TIME_UTC = "12:00"

schedule.every().day.at(SCHEDULE_TIME_UTC).do(tweet_days_since_audit)

# ---------------------------------------------------------------------------
# Flask app to keep the service alive
# ---------------------------------------------------------------------------
app = Flask(__name__)

@app.route("/")
def home():
    """Health-check endpoint."""
    return "Days Since Audit Bot is running!"

# ---------------------------------------------------------------------------
# Background scheduler runner
# ---------------------------------------------------------------------------

def run_scheduler_forever():  # pragma: no cover
    """Continuously run the schedule module's pending jobs."""
    while True:
        schedule.run_pending()
        time.sleep(60)  # Check every minute

if __name__ == "__main__":
    # Start scheduler in a daemon thread
    scheduler_thread = threading.Thread(target=run_scheduler_forever, daemon=True)
    scheduler_thread.start()

    # Start Flask server
    port = int(os.getenv("PORT", 10000))
    app.run(host="0.0.0.0", port=port) 