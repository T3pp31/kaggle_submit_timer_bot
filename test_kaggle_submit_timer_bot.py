import argparse
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import kaggle_submit_timer_bot as monitor


def make_args(**overrides):
    values = {
        "ref": None,
        "description": None,
        "description_contains": None,
        "notify_existing": False,
        "no_error_notifications": False,
        "notify_started": True,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def make_submission(**overrides):
    submitted = datetime(2026, 12, 14, 13, 2, 57, tzinfo=timezone.utc)
    values = {
        "ref": "59868045",
        "submitted_at": submitted,
        "description": "test submission",
        "status": "PENDING",
        "public_score": "",
        "private_score": "",
        "file_name": "submission.csv",
        "url": "https://www.kaggle.com/code/example",
        "error_description": "",
    }
    values.update(overrides)
    return monitor.Submission(**values)


def tracked_entries(state, competition="comp"):
    return state["competitions"][competition]["submissions"]


def first_scope_state(state):
    return next(iter(state["scopes"].values()))


class MonitorTests(unittest.TestCase):
    def test_pending_to_complete_sends_formatted_notification(self):
        now = datetime(2026, 12, 14, 21, 56, 7, tzinfo=timezone.utc)
        state = {"submissions": {}}
        messages = []
        args = make_args()

        pending = make_submission()
        started = now - timedelta(hours=8, minutes=53, seconds=10)
        pending.submitted_at = started
        monitor.process_submissions("comp", [pending], state, args, started + timedelta(minutes=1), messages.append)
        self.assertEqual(messages, [])

        complete = make_submission(status="COMPLETE", public_score="0.569")
        complete.submitted_at = started
        monitor.process_submissions("comp", [complete], state, args, now, messages.append)

        self.assertEqual(len(messages), 1)
        message = messages[0]
        self.assertIn("**Submission complete**", message)
        self.assertIn("competition: `comp`", message)
        self.assertIn("ref: `59868045`", message)
        self.assertIn("public score: 0.569", message)
        self.assertIn("time from submission to completion detected: 8h 53m 10s", message)
        self.assertIn("- JST: 2026-12-14 22:02:57 (JST)", message)
        self.assertIn("- New York: 2026-12-14 08:02:57 (EST)", message)
        self.assertIn("- London: 2026-12-14 13:02:57 (GMT)", message)

    def test_existing_complete_submission_is_suppressed_by_default(self):
        now = datetime(2026, 12, 14, 22, 0, tzinfo=timezone.utc)
        state = {"submissions": {}}
        messages = []
        complete = make_submission(status="COMPLETE", public_score="0.569")

        sent, errors = monitor.process_submissions("comp", [complete], state, make_args(), now, messages.append)

        self.assertEqual(sent, 0)
        self.assertEqual(errors, [])
        self.assertEqual(messages, [])

    def test_notify_existing_notifies_completed_submission(self):
        now = datetime(2026, 12, 14, 22, 0, tzinfo=timezone.utc)
        state = {"submissions": {}}
        messages = []
        complete = make_submission(status="COMPLETE", public_score="0.569")

        sent, errors = monitor.process_submissions("comp", [complete], state, make_args(notify_existing=True), now, messages.append)

        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)

    def test_complete_without_score_waits_until_score_appears(self):
        first = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        later = first + timedelta(minutes=5)
        state = {"submissions": {}}
        messages = []
        args = make_args(notify_existing=True)

        complete_no_score = make_submission(status="COMPLETE", public_score="")
        monitor.process_submissions("comp", [complete_no_score], state, args, first, messages.append)
        self.assertEqual(messages, [])

        complete_scored = make_submission(status="COMPLETE", public_score="0.569")
        monitor.process_submissions("comp", [complete_scored], state, args, later, messages.append)
        self.assertEqual(len(messages), 1)
        self.assertIn("public score: 0.569", messages[0])

    def test_error_notification(self):
        now = datetime(2026, 12, 14, 22, 0, tzinfo=timezone.utc)
        state = {"submissions": {}}
        messages = []
        failed = make_submission(status="ERROR", error_description="failed")

        sent, errors = monitor.process_submissions("comp", [failed], state, make_args(notify_existing=True), now, messages.append)

        self.assertEqual(sent, 1)
        self.assertIn("**Submission error**", messages[0])
        self.assertIn("error: failed", messages[0])


    def test_new_pending_submission_sends_started_notification(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        args = make_args()

        monitor.process_submissions("comp", [], state, args, first_poll, messages.append)
        pending = make_submission(status="PENDING")
        sent, errors = monitor.process_submissions("comp", [pending], state, args, first_poll + timedelta(minutes=5), messages.append)

        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)
        message = messages[0]
        self.assertIn("**Submission started**", message)
        self.assertIn("competition: `comp`", message)
        self.assertIn("description: test submission", message)
        self.assertIn("ref: `59868045`", message)
        self.assertIn("status: `PENDING`", message)
        self.assertIn("- JST: 2026-12-14 22:02:57 (JST)", message)
        self.assertIn("- New York: 2026-12-14 08:02:57 (EST)", message)
        self.assertIn("- London: 2026-12-14 13:02:57 (GMT)", message)
        self.assertIn("https://www.kaggle.com/code/example", message)
        self.assertNotIn("public score:", message)
        self.assertNotIn("time from submission to completion detected:", message)

    def test_started_notification_does_not_repeat_on_next_poll(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        args = make_args()

        monitor.process_submissions("comp", [], state, args, first_poll, messages.append)
        pending = make_submission(status="PENDING")
        monitor.process_submissions("comp", [pending], state, args, first_poll + timedelta(minutes=5), messages.append)
        sent, errors = monitor.process_submissions("comp", [pending], state, args, first_poll + timedelta(minutes=10), messages.append)

        self.assertEqual(sent, 0)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)

    def test_initial_backlog_pending_submission_does_not_send_started_notification(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        pending = make_submission(status="PENDING")

        sent, errors = monitor.process_submissions("comp", [pending], state, make_args(), first_poll, messages.append)

        self.assertEqual(sent, 0)
        self.assertEqual(errors, [])
        self.assertEqual(messages, [])

    def test_first_detected_complete_submission_sends_only_completion_notification(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        args = make_args()

        monitor.process_submissions("comp", [], state, args, first_poll, messages.append)
        complete = make_submission(status="COMPLETE", public_score="0.569")
        sent, errors = monitor.process_submissions("comp", [complete], state, args, first_poll + timedelta(minutes=5), messages.append)

        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)
        self.assertIn("**Submission complete**", messages[0])
        self.assertNotIn("**Submission started**", messages[0])

    def test_first_detected_error_submission_sends_only_error_notification(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        args = make_args()

        monitor.process_submissions("comp", [], state, args, first_poll, messages.append)
        failed = make_submission(status="ERROR", error_description="failed")
        sent, errors = monitor.process_submissions("comp", [failed], state, args, first_poll + timedelta(minutes=5), messages.append)

        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)
        self.assertIn("**Submission error**", messages[0])
        self.assertNotIn("**Submission started**", messages[0])

    def test_failed_started_notification_retries_on_next_poll(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        args = make_args()
        pending = make_submission(status="PENDING")

        monitor.process_submissions("comp", [], state, args, first_poll, messages.append)

        def failing_notifier(content):
            raise RuntimeError("rate limited")

        sent, errors = monitor.process_submissions(
            "comp", [pending], state, args, first_poll + timedelta(minutes=5), failing_notifier
        )
        self.assertEqual(sent, 0)
        self.assertEqual(len(errors), 1)

        sent, errors = monitor.process_submissions(
            "comp", [pending], state, args, first_poll + timedelta(minutes=10), messages.append
        )

        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)
        self.assertIn("**Submission started**", messages[0])

    def test_initial_backlog_started_notification_stays_disabled_with_notify_existing(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        args = make_args(notify_existing=True)
        backlog = [
            make_submission(ref="1", status="PENDING"),
            make_submission(ref="2", status="PENDING"),
        ]

        sent, errors = monitor.process_submissions("comp", backlog, state, args, first_poll, messages.append)

        self.assertEqual(sent, 0)
        self.assertEqual(errors, [])
        self.assertEqual(messages, [])

    def test_pending_submission_sends_started_then_completion_once(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        args = make_args()

        monitor.process_submissions("comp", [], state, args, first_poll, messages.append)
        pending = make_submission(status="PENDING")
        monitor.process_submissions("comp", [pending], state, args, first_poll + timedelta(minutes=5), messages.append)
        complete = make_submission(status="COMPLETE", public_score="0.569")
        sent, errors = monitor.process_submissions("comp", [complete], state, args, first_poll + timedelta(minutes=10), messages.append)

        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 2)
        self.assertIn("**Submission started**", messages[0])
        self.assertIn("**Submission complete**", messages[1])
        self.assertNotIn("**Submission started**", messages[1])

    def test_started_notification_does_not_repeat_after_state_reload(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        args = make_args()

        monitor.process_submissions("comp", [], state, args, first_poll, messages.append)
        pending = make_submission(status="PENDING")
        monitor.process_submissions("comp", [pending], state, args, first_poll + timedelta(minutes=5), messages.append)

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "state.json"
            monitor.save_state(path, state)
            loaded_state = monitor.load_state(path)
            sent, errors = monitor.process_submissions(
                "comp", [pending], loaded_state, args, first_poll + timedelta(minutes=10), messages.append
            )

        self.assertEqual(sent, 0)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)

    def test_failed_started_retry_before_completion_uses_first_seen_status(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        args = make_args()
        pending = make_submission(status="PENDING")

        monitor.process_submissions("comp", [], state, args, first_poll, messages.append)

        def failing_notifier(content):
            raise RuntimeError("rate limited")

        monitor.process_submissions("comp", [pending], state, args, first_poll + timedelta(minutes=5), failing_notifier)
        complete = make_submission(status="COMPLETE", public_score="0.569")
        sent, errors = monitor.process_submissions(
            "comp", [complete], state, args, first_poll + timedelta(minutes=10), messages.append
        )

        self.assertEqual(sent, 2)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 2)
        self.assertIn("**Submission started**", messages[0])
        self.assertIn("status: `PENDING`", messages[0])
        self.assertIn("**Submission complete**", messages[1])

    def test_started_retry_stops_after_completion_notification(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        args = make_args()
        pending = make_submission(status="PENDING")

        monitor.process_submissions("comp", [], state, args, first_poll, messages.append)

        def failing_notifier(content):
            raise RuntimeError("rate limited")

        monitor.process_submissions("comp", [pending], state, args, first_poll + timedelta(minutes=5), failing_notifier)
        complete = make_submission(status="COMPLETE", public_score="0.569")

        def fail_only_started(content):
            if "**Submission started**" in content:
                raise RuntimeError("rate limited")
            messages.append(content)

        sent, errors = monitor.process_submissions(
            "comp", [complete], state, args, first_poll + timedelta(minutes=10), fail_only_started
        )
        self.assertEqual(sent, 1)
        self.assertEqual(len(errors), 1)
        self.assertEqual(len(messages), 1)
        self.assertIn("**Submission complete**", messages[0])

        sent, errors = monitor.process_submissions(
            "comp", [complete], state, args, first_poll + timedelta(minutes=15), messages.append
        )

        self.assertEqual(sent, 0)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)

    def test_notify_started_disabled_does_not_send_started_notification(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        args = make_args(notify_started=False)
        pending = make_submission(status="PENDING")

        monitor.process_submissions("comp", [], state, args, first_poll, messages.append)
        sent, errors = monitor.process_submissions("comp", [pending], state, args, first_poll + timedelta(minutes=5), messages.append)

        self.assertEqual(sent, 0)
        self.assertEqual(errors, [])
        self.assertEqual(messages, [])

    def test_started_disabled_at_first_detection_does_not_send_after_reenabling(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        disabled_args = make_args(notify_started=False)
        enabled_args = make_args(notify_started=True)
        pending = make_submission(status="PENDING")

        monitor.process_submissions("comp", [], state, disabled_args, first_poll, messages.append)
        monitor.process_submissions("comp", [pending], state, disabled_args, first_poll + timedelta(minutes=5), messages.append)
        complete = make_submission(status="COMPLETE", public_score="0.569")
        sent, errors = monitor.process_submissions("comp", [complete], state, enabled_args, first_poll + timedelta(minutes=10), messages.append)

        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)
        self.assertIn("**Submission complete**", messages[0])
        self.assertNotIn("**Submission started**", messages[0])

    def test_legacy_state_entry_does_not_send_started_notification(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        args = make_args()
        monitor.process_submissions("comp", [], state, args, first_poll, messages.append)
        tracked_entries(state)["59868045"] = {
            "first_seen": monitor.isoformat(first_poll),
            "last_seen": monitor.isoformat(first_poll),
            "status": "PENDING",
            "ref": "59868045",
        }
        pending = make_submission(status="PENDING")

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "state.json"
            monitor.save_state(path, state)
            loaded_state = monitor.load_state(path)
            sent, errors = monitor.process_submissions("comp", [pending], loaded_state, args, first_poll + timedelta(minutes=5), messages.append)

        self.assertEqual(sent, 0)
        self.assertEqual(errors, [])
        self.assertEqual(messages, [])

    def test_submission_completed_between_polls_is_notified(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        second_poll = first_poll + timedelta(minutes=5)
        state = {"submissions": {}}
        messages = []
        args = make_args()

        monitor.process_submissions("comp", [], state, args, first_poll, messages.append)
        complete = make_submission(status="COMPLETE", public_score="0.569")
        sent, errors = monitor.process_submissions("comp", [complete], state, args, second_poll, messages.append)

        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)

    def test_skipped_existing_can_be_notified_with_notify_existing_later(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"submissions": {}}
        messages = []
        complete = make_submission(status="COMPLETE", public_score="0.569")

        monitor.process_submissions("comp", [complete], state, make_args(), first_poll, messages.append)
        self.assertEqual(messages, [])
        self.assertIn("59868045", first_scope_state(state)["skipped_existing"])

        monitor.process_submissions("comp", [complete], state, make_args(), first_poll + timedelta(minutes=5), messages.append)
        self.assertEqual(messages, [])

        sent, errors = monitor.process_submissions(
            "comp", [complete], state, make_args(notify_existing=True), first_poll + timedelta(minutes=10), messages.append
        )
        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)
        self.assertIn("time from submission to completion detected: 6h 57m 3s", messages[0])

    def test_changed_filter_scope_suppresses_existing_backlog(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}}
        messages = []

        monitor.process_submissions("comp", [], state, make_args(ref="other"), first_poll, messages.append)
        complete = make_submission(status="COMPLETE", public_score="0.569")
        sent, errors = monitor.process_submissions("comp", [complete], state, make_args(), first_poll + timedelta(minutes=5), messages.append)

        self.assertEqual(sent, 0)
        self.assertEqual(errors, [])
        self.assertEqual(messages, [])

    def test_filter_change_carries_pending_submission_history(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}}
        messages = []
        pending = make_submission(status="PENDING")

        monitor.process_submissions(
            "comp", [pending], state, make_args(description_contains="test"), first_poll, messages.append
        )
        complete = make_submission(status="COMPLETE", public_score="0.569")
        sent, errors = monitor.process_submissions(
            "comp", [complete], state, make_args(), first_poll + timedelta(minutes=5), messages.append
        )

        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)


    def test_existing_backlog_is_suppressed_for_each_new_filter_scope(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        complete = make_submission(status="COMPLETE", public_score="0.569")

        monitor.process_submissions("comp", [complete], state, make_args(), first_poll, messages.append)
        sent, errors = monitor.process_submissions(
            "comp", [complete], state, make_args(ref="59868045"), first_poll + timedelta(minutes=5), messages.append
        )

        self.assertEqual(sent, 0)
        self.assertEqual(errors, [])
        self.assertEqual(messages, [])

    def test_pending_submission_still_notifies_after_filter_change(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []

        monitor.process_submissions("comp", [make_submission(status="PENDING")], state, make_args(), first_poll, messages.append)
        complete = make_submission(status="COMPLETE", public_score="0.569")
        sent, errors = monitor.process_submissions(
            "comp", [complete], state, make_args(ref="59868045"), first_poll + timedelta(minutes=5), messages.append
        )

        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)


    def test_failed_completion_notification_retries_after_filter_change(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        broad_args = make_args()
        narrow_args = make_args(ref="59868045")

        monitor.process_submissions("comp", [], state, broad_args, first_poll, messages.append)
        complete = make_submission(status="COMPLETE", public_score="0.569")

        def failing_notifier(content):
            raise RuntimeError("rate limited")

        sent, errors = monitor.process_submissions(
            "comp", [complete], state, broad_args, first_poll + timedelta(minutes=5), failing_notifier
        )
        self.assertEqual(sent, 0)
        self.assertEqual(len(errors), 1)

        sent, errors = monitor.process_submissions(
            "comp", [complete], state, narrow_args, first_poll + timedelta(minutes=10), messages.append
        )

        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)

    def test_filter_roundtrip_does_not_duplicate_notification(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        state = {"scopes": {}, "competitions": {}}
        messages = []
        narrow_args = make_args(description_contains="test")
        broad_args = make_args()

        monitor.process_submissions("comp", [make_submission(status="PENDING")], state, narrow_args, first_poll, messages.append)
        complete = make_submission(status="COMPLETE", public_score="0.569")
        sent, errors = monitor.process_submissions(
            "comp", [complete], state, broad_args, first_poll + timedelta(minutes=5), messages.append
        )
        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)

        sent, errors = monitor.process_submissions(
            "comp", [complete], state, narrow_args, first_poll + timedelta(minutes=10), messages.append
        )

        self.assertEqual(sent, 0)
        self.assertEqual(errors, [])
        self.assertEqual(len(messages), 1)

    def test_failed_notification_does_not_block_or_duplicate_successes(self):
        now = datetime(2026, 12, 14, 22, 0, tzinfo=timezone.utc)
        state = {"scopes": {}}
        monitor.process_submissions("comp", [], state, make_args(), now - timedelta(minutes=5), lambda content: None)
        first = make_submission(ref="1", status="COMPLETE", public_score="0.1", description="first")
        second = make_submission(ref="2", status="COMPLETE", public_score="0.2", description="second")
        delivered = []

        def flaky_notifier(content):
            if "description: first" in content:
                delivered.append(content)
                return
            raise RuntimeError("rate limited")

        sent, errors = monitor.process_submissions("comp", [first, second], state, make_args(), now, flaky_notifier)

        self.assertEqual(sent, 1)
        self.assertEqual(len(errors), 1)
        self.assertEqual(len(delivered), 1)
        self.assertTrue(tracked_entries(state)["1"]["notified"])
        self.assertNotIn("notified", tracked_entries(state)["2"])

        sent, errors = monitor.process_submissions("comp", [first, second], state, make_args(), now, flaky_notifier)

        self.assertEqual(sent, 0)
        self.assertEqual(len(errors), 1)
        self.assertEqual(len(delivered), 1)

    def test_retry_uses_first_score_detection_time(self):
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        retry_poll = first_poll + timedelta(minutes=10)
        state = {"scopes": {}}
        monitor.process_submissions("comp", [], state, make_args(), first_poll - timedelta(minutes=5), lambda content: None)
        submission = make_submission(status="COMPLETE", public_score="0.569")
        messages = []

        def failing_notifier(content):
            raise RuntimeError("rate limited")

        sent, errors = monitor.process_submissions("comp", [submission], state, make_args(), first_poll, failing_notifier)
        self.assertEqual(sent, 0)
        self.assertEqual(len(errors), 1)

        sent, errors = monitor.process_submissions("comp", [submission], state, make_args(), retry_poll, messages.append)

        self.assertEqual(sent, 1)
        self.assertEqual(errors, [])
        self.assertIn("time from submission to completion detected: 6h 57m 3s", messages[0])

    def test_parse_args_reads_env_configuration(self):
        env = {
            "KAGGLE_COMPETITION": "env-comp",
            "DISCORD_WEBHOOK_URL": "https://discord.example/webhook",
            "KAGGLE_MONITOR_INTERVAL": "12.5",
            "KAGGLE_PAGE_SIZE": "33",
            "KAGGLE_STATE_PATH": "env-state.json",
            "KAGGLE_SUBMISSION_REF": "123",
            "KAGGLE_DESCRIPTION": "exact description",
            "KAGGLE_DESCRIPTION_CONTAINS": "partial",
            "KAGGLE_NOTIFY_EXISTING": "true",
            "KAGGLE_NOTIFY_STARTED": "false",
            "KAGGLE_NO_ERROR_NOTIFICATIONS": "false",
            "KAGGLE_ONCE": "yes",
            "KAGGLE_DRY_RUN": "1",
        }
        with patch.dict(os.environ, env, clear=True):
            args = monitor.parse_args([])

        self.assertEqual(args.competition, "env-comp")
        self.assertEqual(args.webhook_url, "https://discord.example/webhook")
        self.assertEqual(args.interval, 12.5)
        self.assertEqual(args.page_size, 33)
        self.assertEqual(args.state_path, Path("env-state.json"))
        self.assertEqual(args.ref, "123")
        self.assertEqual(args.description, "exact description")
        self.assertEqual(args.description_contains, "partial")
        self.assertTrue(args.notify_existing)
        self.assertFalse(args.notify_started)
        self.assertFalse(args.no_error_notifications)
        self.assertTrue(args.once)
        self.assertTrue(args.dry_run)

    def test_cli_arguments_override_env_configuration(self):
        env = {"KAGGLE_COMPETITION": "env-comp", "KAGGLE_MONITOR_INTERVAL": "12.5"}
        with patch.dict(os.environ, env, clear=True):
            args = monitor.parse_args(["cli-comp", "--interval", "60"])

        self.assertEqual(args.competition, "cli-comp")
        self.assertEqual(args.interval, 60.0)


    def test_cli_can_disable_boolean_env_configuration(self):
        env = {
            "KAGGLE_DRY_RUN": "true",
            "KAGGLE_ONCE": "true",
            "KAGGLE_NOTIFY_EXISTING": "true",
            "KAGGLE_NOTIFY_STARTED": "true",
            "KAGGLE_NO_ERROR_NOTIFICATIONS": "true",
        }
        with patch.dict(os.environ, env, clear=True):
            args = monitor.parse_args([
                "--no-dry-run",
                "--no-once",
                "--no-notify-existing",
                "--no-notify-started",
                "--error-notifications",
            ])

        self.assertFalse(args.dry_run)
        self.assertFalse(args.once)
        self.assertFalse(args.notify_existing)
        self.assertFalse(args.notify_started)
        self.assertFalse(args.no_error_notifications)


    def test_notify_started_defaults_true_and_cli_can_enable_it(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(monitor.parse_args([]).notify_started)
        with patch.dict(os.environ, {"KAGGLE_NOTIFY_STARTED": "false"}, clear=True):
            self.assertTrue(monitor.parse_args(["--notify-started"]).notify_started)

    def test_invalid_boolean_env_value_is_rejected(self):
        with patch.dict(os.environ, {"KAGGLE_ONCE": "sometimes"}, clear=True):
            with self.assertRaises(ValueError):
                monitor.parse_args([])

    def test_http_webhook_url_is_rejected(self):
        with self.assertRaises(ValueError):
            monitor.post_discord_webhook("http://discord.com/api/webhooks/test", "content")



    def test_filters_notify_only_matching_submissions(self):
        cases = [
            ({"ref": "1"}, make_submission(ref="1", description="other")),
            ({"description": "exact"}, make_submission(ref="1", description="exact")),
            ({"description_contains": "part"}, make_submission(ref="1", description="some partial text")),
        ]
        first_poll = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
        for filter_kwargs, matching in cases:
            with self.subTest(filter_kwargs=filter_kwargs):
                state = {"scopes": {}, "competitions": {}}
                messages = []
                args = make_args(**filter_kwargs)
                monitor.process_submissions("comp", [], state, args, first_poll, messages.append)
                matching.status = "COMPLETE"
                matching.public_score = "0.5"
                nonmatching = make_submission(ref="2", description="different", status="COMPLETE", public_score="0.6")

                sent, errors = monitor.process_submissions(
                    "comp", [matching, nonmatching], state, args, first_poll + timedelta(minutes=5), messages.append
                )

                self.assertEqual(sent, 1)
                self.assertEqual(errors, [])
                self.assertEqual(len(messages), 1)
                self.assertIn("ref: `1`", messages[0])

    def test_long_notification_is_truncated_to_discord_limit(self):
        submission = make_submission(
            status="COMPLETE",
            public_score="0.5",
            description="long description " * 500,
            error_description="long error " * 300,
        )

        message = monitor.build_message("competition-with-a-long-name", submission, 60)

        self.assertLessEqual(len(message), monitor.MAX_DISCORD_CONTENT_LENGTH)
        self.assertIn("**Submission complete**", message)
        self.assertIn("public score: 0.5", message)

    def test_state_save_load_roundtrip_and_quarantine(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "state.json"
            state = {"scopes": {"scope": {"initialized": True}}, "competitions": {"comp": {"submissions": {"1": {"notified": True}}}}}
            monitor.save_state(path, state)
            self.assertEqual(monitor.load_state(path), state)

            path.write_text("not json", encoding="utf-8")
            self.assertEqual(monitor.load_state(path), {"scopes": {}, "competitions": {}})
            self.assertTrue(path.with_suffix(".json.broken").exists())

            path.write_text("[]", encoding="utf-8")
            self.assertEqual(monitor.load_state(path), {"scopes": {}, "competitions": {}})


    def test_save_merged_state_preserves_other_competitions(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "state.json"
            disk_state = {
                "scopes": {"scope-a": {"initialized": True}},
                "competitions": {"comp-a": {"submissions": {"1": {"notified": True}}}},
            }
            monitor.save_state(path, disk_state)
            memory_state = {
                "scopes": {"scope-b": {"initialized": True}},
                "competitions": {"comp-b": {"submissions": {"2": {"notified": True}}}},
            }

            monitor.save_merged_state(path, memory_state)
            merged = monitor.load_state(path)

            self.assertTrue(merged["competitions"]["comp-a"]["submissions"]["1"]["notified"])
            self.assertTrue(merged["competitions"]["comp-b"]["submissions"]["2"]["notified"])
            self.assertIn("scope-a", merged["scopes"])
            self.assertIn("scope-b", merged["scopes"])

    def test_load_environment_reads_dotenv_from_working_directory(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, ".env").write_text("KAGGLE_COMPETITION=dotenv-comp\nKAGGLE_DRY_RUN=true\n", encoding="utf-8")
            old_cwd = os.getcwd()
            try:
                os.chdir(tmpdir)
                with patch.dict(os.environ, {}, clear=True):
                    monitor.load_environment()
                    self.assertEqual(os.environ.get("KAGGLE_COMPETITION"), "dotenv-comp")
                    self.assertEqual(os.environ.get("KAGGLE_DRY_RUN"), "true")
            finally:
                os.chdir(old_cwd)

    def test_positive_float_rejects_nan_and_infinity(self):
        for value in ("nan", "inf", "-inf"):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                monitor.positive_float(value)

    def test_webhook_disallows_mentions_and_posts_json(self):
        response = Mock()
        response.status = 204
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)
        with patch("urllib.request.urlopen", return_value=response) as urlopen:
            monitor.post_discord_webhook("https://discord.example/webhook", "hello @everyone")

        request = urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(payload["content"], "hello @everyone")
        self.assertEqual(payload["allowed_mentions"], {"parse": []})

    def test_zero_score_from_api_is_preserved(self):
        row = SimpleNamespace(
            ref=1,
            date="2026-12-14T13:02:57Z",
            description="desc",
            status="COMPLETE",
            public_score=0.0,
            private_score=None,
            file_name="submission.csv",
            url="",
            error_description=None,
        )

        converted = monitor.submission_from_api(row)

        self.assertEqual(converted.public_score, "0.0")
        self.assertEqual(converted.private_score, "")
        self.assertEqual(converted.submitted_at.tzinfo, timezone.utc)

    def test_submission_from_api_converts_kaggle_object(self):
        row = SimpleNamespace(
            ref=59868045,
            date=datetime(2026, 12, 14, 13, 2, 57),
            description="desc",
            status=SimpleNamespace(name="COMPLETE"),
            public_score="0.569",
            private_score="",
            file_name="submission.csv",
            url="/code/user/notebook",
            error_description=None,
        )

        converted = monitor.submission_from_api(row)

        self.assertEqual(converted.ref, "59868045")
        self.assertEqual(converted.status, "COMPLETE")
        self.assertEqual(converted.url, "https://www.kaggle.com/code/user/notebook")
        self.assertEqual(converted.submitted_at.tzinfo, timezone.utc)


if __name__ == "__main__":
    unittest.main()
