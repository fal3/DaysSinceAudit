import io
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from datetime import date, datetime, timezone
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, patch

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import days_since_audit_bot as bot


def utc(day, hour, minute=0, second=0):
    return datetime(2026, *day, hour, minute, second, tzinfo=timezone.utc)


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "days.sqlite3"
        self.send = Mock(return_value="12345")
        self.morning = utc((3, 8), 12)

    def rows(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT day, status, post_id FROM deliveries ORDER BY day").fetchall()

    def test_spring_and_autumn_change_at_eight_local(self):
        for day, hour in [((3, 7), 13), ((3, 8), 12), ((10, 31), 12), ((11, 1), 13)]:
            with self.subTest(day=day):
                self.assertEqual(bot.run_due(utc(day, hour - 1, 59, 59), self.path, self.send), "waiting")
                self.assertEqual(bot.run_due(utc(day, hour), self.path, self.send), "sent")
                self.assertEqual(bot.run_due(utc(day, hour + 1), self.path, self.send), "waiting")
        self.assertEqual(self.send.call_count, 4)
        self.assertEqual(self.rows()[-1], ("2026-11-01", "sent", "12345"))

    def test_repeated_hour_and_late_restarts_stay_quiet(self):
        for hour in [5, 6]:
            self.assertEqual(bot.run_due(utc((11, 1), hour, 30), self.path, self.send), "waiting")
        self.assertEqual(bot.run_due(utc((11, 1), 13, 1), self.path, self.send), "waiting")
        self.assertFalse(self.path.exists())
        self.send.assert_not_called()

    def test_calendar_count_uses_new_york_date(self):
        self.assertIn("0 days since", bot.message(date(2024, 11, 5)))
        self.assertEqual(bot.eastern_time(utc((3, 8), 3)).date(), date(2026, 3, 7))
        self.assertRaises(ValueError, bot.eastern_time, datetime(2026, 3, 8, 8))

    def test_restart_reuses_receipt_and_next_day_can_post(self):
        bot.run_due(self.morning, self.path, self.send)
        second = Mock(return_value="12346")
        self.assertEqual(bot.run_due(utc((3, 8), 12, 0, 59), self.path, second), "already claimed")
        second.assert_not_called()
        self.assertEqual(bot.run_due(utc((3, 9), 12), self.path, second), "sent")
        self.assertEqual(self.rows(), [("2026-03-08", "sent", "12345"), ("2026-03-09", "sent", "12346")])

    def test_concurrent_workers_share_a_claim(self):
        start = Barrier(5)
        def job(_):
            start.wait(timeout=5)
            return bot.run_due(self.morning, self.path, self.send)
        with ThreadPoolExecutor(max_workers=5) as workers:
            results = list(workers.map(job, range(5)))
        self.assertEqual(results.count("already claimed"), 4)
        self.send.assert_called_once_with(bot.message(date(2026, 3, 8)))

    def test_lost_response_is_not_replayed_or_logged(self):
        self.send.side_effect = TimeoutError("synthetic-private-detail")
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(bot.run_due(self.morning, self.path, self.send), "unconfirmed")
            self.assertEqual(bot.run_due(self.morning, self.path, self.send), "already claimed")
        self.assertNotIn("synthetic-private-detail", output.getvalue())
        self.send.assert_called_once()
        self.assertEqual(self.rows(), [("2026-03-08", "unconfirmed", None)])

    def test_process_interrupt_after_claim_survives_restart(self):
        self.send.side_effect = KeyboardInterrupt
        self.assertRaises(KeyboardInterrupt, bot.run_due, self.morning, self.path, self.send)
        self.assertEqual(self.rows(), [("2026-03-08", "pending", None)])
        self.assertEqual(bot.run_due(self.morning, self.path, self.send), "already claimed")
        self.send.assert_called_once()

    def test_missing_id_never_becomes_success(self):
        self.send.return_value = None
        self.assertEqual(bot.run_due(self.morning, self.path, self.send), "unconfirmed")
        self.assertEqual(self.rows(), [("2026-03-08", "unconfirmed", None)])

    def test_unwritable_state_prevents_delivery(self):
        missing = self.path.parent / "absent" / "days.sqlite3"
        self.assertRaises(sqlite3.OperationalError, bot.run_due, self.morning, missing, self.send)
        self.send.assert_not_called()

    def test_dry_run_needs_no_credentials_and_never_creates_state(self):
        cmd = [sys.executable, str(ROOT / "src/days_since_audit_bot.py")]
        env = {"PATH": os.environ["PATH"], "AUDIT_STATE_PATH": str(self.path)}
        for args, code, expected in [
            (["--dry-run", "--at", "2026-03-08T12:00:00+00:00"], 0, "12:00 UTC"),
            (["--dry-run", "--at", "2026-11-01T13:00:00+00:00"], 0, "13:00 UTC"),
            (["--dry-run", "--at", "2026-03-08T08:00:00"], 2, "UTC offset"),
            (["--at", "2026-03-08T12:00:00+00:00"], 2, "requires --dry-run"),
        ]:
            result = subprocess.run(cmd + args, capture_output=True, text=True, env=env, timeout=8)
            self.assertEqual(result.returncode, code)
            self.assertIn(expected, result.stdout + result.stderr)
            self.assertFalse(self.path.exists())


class ServiceTests(unittest.TestCase):
    def test_health_check_does_not_start_service(self):
        self.assertEqual(bot.app.test_client().get("/").status_code, 200)

    def test_missing_credentials_fail_without_contacting_provider(self):
        self.assertRaises(ValueError, bot.build_sender, {})

    @patch.object(requests.Session, "send")
    def test_v2_post_shape_and_credentials(self, transport):
        transport.return_value.status_code = 201
        transport.return_value.json.return_value = {"data": {"id": "843"}}
        for env, scheme in [({"X_USER_ACCESS_TOKEN": "sample"}, "Bearer "),
                            ({key: "sample" for key in bot.LEGACY_KEYS}, "OAuth ")]:
            with self.subTest(scheme=scheme):
                send = bot.build_sender(env)
                self.assertEqual(send("fixture"), "843")
                req = transport.call_args.args[0]
                self.assertEqual(req.url, "https://api.x.com/2/tweets")
                self.assertEqual(req.method, "POST")
                self.assertEqual(req.body, b'{"text": "fixture"}')
                header = req.headers["Authorization"]
                self.assertTrue((header.decode() if isinstance(header, bytes) else header).startswith(scheme))
                self.assertFalse(transport.call_args.kwargs["allow_redirects"])
                self.assertEqual(transport.call_args.kwargs["timeout"], (5, 20))

    @patch.object(requests.Session, "send")
    def test_redirects_and_rejections_are_not_receipts(self, transport):
        for status in [301, 403, 429, 503]:
            transport.return_value.status_code = status
            self.assertRaises(RuntimeError, bot.build_sender({"X_USER_ACCESS_TOKEN": "sample"}), "fixture")
        self.assertEqual(transport.call_count, 4)
