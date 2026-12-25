import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import kaggle_submit_timer_bot as monitor


def make_args(**overrides):
    values = {
        "ref": None,
        "description": None,
        "description_contains": None,
        "notify_existing": False,
        "no_error_notifications": False,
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
        self.assertTrue(tracked_entries(state)["59868045"]["skipped_existing"])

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

    def test_http_webhook_url_is_rejected(self):
        with self.assertRaises(ValueError):
            monitor.post_discord_webhook("http://discord.com/api/webhooks/test", "content")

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
