#!/usr/bin/env python3
"""Kaggle提出の採点完了を検知してDiscord Webhookへ通知する。"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable
from zoneinfo import ZoneInfo

KAGGLE_BASE_URL = "https://www.kaggle.com"
MAX_DISCORD_CONTENT_LENGTH = 1900


@dataclass
class Submission:
    ref: str
    submitted_at: datetime | None
    description: str
    status: str
    public_score: str
    private_score: str
    file_name: str
    url: str
    error_description: str = ""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def isoformat(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc)
    except ValueError:
        return None


def status_name(status: object) -> str:
    name = getattr(status, "name", None)
    if isinstance(name, str):
        return name.upper()
    return str(status or "").upper()


def fetch_submissions(competition: str, page_size: int) -> list[Submission]:
    try:
        from kaggle.api.kaggle_api_extended import KaggleApi
    except ImportError as exc:
        raise RuntimeError("kaggle パッケージがありません。`pip install -r requirements.txt` を実行してください。") from exc

    api = KaggleApi()
    api.authenticate()
    rows = api.competition_submissions(competition, page_size=page_size)
    return [submission_from_api(row) for row in rows]


def api_text(row: object, name: str) -> str:
    value = getattr(row, name, None)
    return "" if value is None else str(value)


def submission_from_api(row: object) -> Submission:
    url = api_text(row, "url")
    if url.startswith("/"):
        url = KAGGLE_BASE_URL + url
    return Submission(
        ref=api_text(row, "ref"),
        submitted_at=as_utc(getattr(row, "date", None)),
        description=api_text(row, "description"),
        status=status_name(getattr(row, "status", "")),
        public_score=api_text(row, "public_score"),
        private_score=api_text(row, "private_score"),
        file_name=api_text(row, "file_name"),
        url=url,
        error_description=api_text(row, "error_description"),
    )


def empty_state() -> dict:
    return {"scopes": {}, "competitions": {}}


def quarantine_state(path: Path) -> dict:
    backup = path.with_suffix(path.suffix + ".broken")
    path.replace(backup)
    return empty_state()


def load_state(path: Path) -> dict:
    if not path.exists():
        return empty_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return quarantine_state(path)
    if not isinstance(state, dict):
        return quarantine_state(path)
    if not isinstance(state.get("scopes"), dict):
        state["scopes"] = {}
    if not isinstance(state.get("competitions"), dict):
        state["competitions"] = {}
    return state


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)



def merge_state(base: dict, incoming: dict) -> dict:
    base_scopes = base.setdefault("scopes", {})
    incoming_scopes = incoming.get("scopes", {})
    if isinstance(base_scopes, dict) and isinstance(incoming_scopes, dict):
        for scope_id, scope_state in incoming_scopes.items():
            if not isinstance(scope_state, dict):
                continue
            existing = base_scopes.get(scope_id)
            if not isinstance(existing, dict):
                base_scopes[scope_id] = scope_state
                continue
            merged = {**existing, **scope_state}
            existing_skipped = existing.get("skipped_existing", {})
            incoming_skipped = scope_state.get("skipped_existing", {})
            if isinstance(existing_skipped, dict) or isinstance(incoming_skipped, dict):
                merged["skipped_existing"] = {
                    **(existing_skipped if isinstance(existing_skipped, dict) else {}),
                    **(incoming_skipped if isinstance(incoming_skipped, dict) else {}),
                }
            base_scopes[scope_id] = merged

    base_competitions = base.setdefault("competitions", {})
    incoming_competitions = incoming.get("competitions", {})
    if isinstance(base_competitions, dict) and isinstance(incoming_competitions, dict):
        for competition, comp_state in incoming_competitions.items():
            if not isinstance(comp_state, dict):
                continue
            existing = base_competitions.get(competition)
            if not isinstance(existing, dict):
                base_competitions[competition] = comp_state
                continue
            merged = {**existing, **comp_state}
            existing_submissions = existing.get("submissions", {})
            incoming_submissions = comp_state.get("submissions", {})
            merged["submissions"] = {
                **(existing_submissions if isinstance(existing_submissions, dict) else {}),
                **(incoming_submissions if isinstance(incoming_submissions, dict) else {}),
            }
            base_competitions[competition] = merged
    return base


def save_merged_state(path: Path, state: dict) -> None:
    merged = merge_state(load_state(path), state)
    save_state(path, merged)

def format_elapsed(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def format_in_zone(value: datetime, zone_name: str) -> str:
    zoned = value.astimezone(ZoneInfo(zone_name))
    return f"{zoned:%Y-%m-%d %H:%M:%S} ({zoned:%Z})"


def truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def submission_detail_lines(competition: str, submission: Submission) -> list[str]:
    lines = [f"competition: `{competition}`"]
    if submission.description:
        lines.append(f"description: {truncate(submission.description, 600)}")
    if submission.ref:
        lines.append(f"ref: `{submission.ref}`")
    lines.append(f"status: `{submission.status}`")
    if submission.submitted_at:
        submitted_at = submission.submitted_at
        lines.extend([
            "submitted at:",
            f"- UTC: {submitted_at.astimezone(timezone.utc):%Y-%m-%d %H:%M:%S}",
            f"- JST: {format_in_zone(submitted_at, 'Asia/Tokyo')}",
            f"- New York: {format_in_zone(submitted_at, 'America/New_York')}",
            f"- London: {format_in_zone(submitted_at, 'Europe/London')}",
        ])
    return lines


def fit_discord_message(lines: list[str], submission: Submission) -> str:
    message = "\n".join(lines)
    if len(message) <= MAX_DISCORD_CONTENT_LENGTH:
        return message

    compact_lines = []
    for line in lines:
        if line.startswith("description: "):
            line = "description: " + truncate(submission.description, 220)
        elif line.startswith("error: "):
            line = "error: " + truncate(submission.error_description, 120)
        compact_lines.append(line)
    compact_message = "\n".join(compact_lines)
    if len(compact_message) <= MAX_DISCORD_CONTENT_LENGTH:
        return compact_message
    return compact_message[: MAX_DISCORD_CONTENT_LENGTH - 1] + "…"


def submission_url(competition: str, submission: Submission) -> str:
    return submission.url or f"{KAGGLE_BASE_URL}/competitions/{competition}/submissions"


def build_started_message(competition: str, submission: Submission) -> str:
    lines = ["**Submission started**"]
    lines.extend(submission_detail_lines(competition, submission))
    lines.append(submission_url(competition, submission))
    return fit_discord_message(lines, submission)


def build_message(competition: str, submission: Submission, elapsed_seconds: float) -> str:
    status_label = "complete" if submission.status == "COMPLETE" else submission.status.lower()
    lines = [f"**Submission {status_label}**"]
    lines.extend(submission_detail_lines(competition, submission))
    if submission.public_score:
        lines.append(f"public score: {submission.public_score}")
    if submission.private_score:
        lines.append(f"private score: {submission.private_score}")
    lines.append(f"time from submission to completion detected: {format_elapsed(elapsed_seconds)}")
    if submission.error_description:
        lines.append(f"error: {truncate(submission.error_description, 300)}")
    lines.append(submission_url(competition, submission))
    return fit_discord_message(lines, submission)


def post_discord_webhook(webhook_url: str, content: str, timeout: int = 20) -> None:
    if urlparse(webhook_url).scheme.lower() != "https":
        raise ValueError("Discord Webhook URL must use HTTPS")
    payload = json.dumps({"content": content, "allowed_mentions": {"parse": []}}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "kaggle-submit-timer-bot/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if response.status not in (200, 204):
            raise RuntimeError(f"Discord Webhook returned HTTP {response.status}")


def submission_key(submission: Submission) -> str:
    if submission.ref:
        return submission.ref
    submitted = isoformat(submission.submitted_at) if submission.submitted_at else "unknown-date"
    return f"{submission.file_name}:{submitted}:{submission.description[:80]}"


def matches_filters(submission: Submission, args: argparse.Namespace) -> bool:
    if args.ref and submission.ref != str(args.ref):
        return False
    if args.description and submission.description != args.description:
        return False
    if args.description_contains and args.description_contains not in submission.description:
        return False
    return True


FILTER_FIELDS = ("ref", "description", "description_contains")


def monitor_scope_state(state: dict, competition: str, args: argparse.Namespace) -> dict:
    scope = {"competition": competition}
    scope.update({field: getattr(args, field) or "" for field in FILTER_FIELDS})
    scope_json = json.dumps(scope, ensure_ascii=False, sort_keys=True)
    scope_id = hashlib.sha256(scope_json.encode("utf-8")).hexdigest()
    scopes = state.setdefault("scopes", {})
    scope_state = scopes.setdefault(scope_id, {"scope": scope})
    if not isinstance(scope_state, dict):
        scope_state = {"scope": scope}
        scopes[scope_id] = scope_state
    if not isinstance(scope_state.get("skipped_existing"), dict):
        scope_state["skipped_existing"] = {}
    return scope_state


def competition_state(state: dict, competition: str) -> dict:
    competitions = state.setdefault("competitions", {})
    comp_state = competitions.setdefault(competition, {"submissions": {}})
    if not isinstance(comp_state, dict):
        comp_state = {"submissions": {}}
        competitions[competition] = comp_state
    if not isinstance(comp_state.get("submissions"), dict):
        comp_state["submissions"] = {}
    return comp_state


def process_submissions(
    competition: str,
    submissions: Iterable[Submission],
    state: dict,
    args: argparse.Namespace,
    now: datetime,
    notifier: Callable[[str], None],
) -> tuple[int, list[str]]:
    scope_state = monitor_scope_state(state, competition, args)
    tracked = competition_state(state, competition)["submissions"]
    initializing = not scope_state.get("initialized", False)
    sent = 0
    errors = []
    for submission in submissions:
        if not matches_filters(submission, args):
            continue
        key = submission_key(submission)
        entry = tracked.setdefault(key, {})
        if not isinstance(entry, dict):
            entry = {}
            tracked[key] = entry
        first_seen = parse_datetime(entry.get("first_seen")) or now
        is_new = not entry

        score_ready = submission.status == "COMPLETE" and bool(submission.public_score or submission.private_score)
        should_notify_error = submission.status == "ERROR" and not args.no_error_notifications
        ready = score_ready or should_notify_error
        terminal_now = score_ready or submission.status == "ERROR"
        if is_new:
            entry["terminal_on_first_seen"] = terminal_now
            entry["started_eligible"] = (
                not initializing
                and submission.status not in {"COMPLETE", "ERROR"}
            )
            if entry["started_eligible"]:
                entry["started_status"] = submission.status
                entry["started_disabled_on_first_seen"] = not args.notify_started
        entry.update({
            "first_seen": isoformat(first_seen),
            "last_seen": isoformat(now),
            "status": submission.status,
            "ref": submission.ref,
        })

        if (
            args.notify_started
            and entry.get("started_eligible")
            and not entry.get("started_notified")
            and not entry.get("started_disabled_on_first_seen")
            and not entry.get("notified")
        ):
            started_submission = submission
            started_status = entry.get("started_status")
            if isinstance(started_status, str) and started_status and started_status != submission.status:
                started_submission = replace(submission, status=started_status)
            try:
                notifier(build_started_message(competition, started_submission))
            except Exception as exc:
                errors.append(f"{key} started: {type(exc).__name__}: {exc}")
            else:
                entry["started_notified"] = True
                sent += 1

        if not ready:
            continue

        if entry.get("notified"):
            continue
        detected_at = parse_datetime(entry.get("completion_detected_at")) or now
        entry["completion_detected_at"] = isoformat(detected_at)
        skipped_existing = scope_state["skipped_existing"]
        if key in skipped_existing and not args.notify_existing:
            continue
        was_terminal_backlog = entry.get("terminal_on_first_seen", terminal_now)
        if initializing and was_terminal_backlog and not entry.get("notification_attempted") and not args.notify_existing:
            skipped_existing[key] = isoformat(now)
            continue

        started_at = submission.submitted_at or first_seen
        elapsed = (detected_at - started_at).total_seconds()
        entry["notification_attempted"] = True
        try:
            notifier(build_message(competition, submission, elapsed))
        except Exception as exc:
            errors.append(f"{key}: {type(exc).__name__}: {exc}")
            continue
        entry["notified"] = True
        skipped_existing.pop(key, None)
        sent += 1
    scope_state["initialized"] = True
    return sent, errors


def positive_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed) or parsed <= 0:
        raise argparse.ArgumentTypeError("0より大きい有限値を指定してください")
    return parsed


def env_text(name: str) -> str | None:
    value = os.environ.get(name)
    return value if value else None


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} は true/false で指定してください")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("competition", nargs="?", default=env_text("KAGGLE_COMPETITION"), help="Kaggleコンペ名。省略時は KAGGLE_COMPETITION を使用")
    parser.add_argument("--webhook-url", default=os.environ.get("DISCORD_WEBHOOK_URL", ""), help="Discord Webhook URL。省略時は DISCORD_WEBHOOK_URL を使用")
    parser.add_argument("--interval", type=positive_float, default=os.environ.get("KAGGLE_MONITOR_INTERVAL", "300"), help="ポーリング間隔（秒）。既定: 300")
    parser.add_argument("--page-size", type=int, default=os.environ.get("KAGGLE_PAGE_SIZE", "20"), help="取得する最新提出数。既定: 20")
    parser.add_argument("--state-path", type=Path, default=os.environ.get("KAGGLE_STATE_PATH", ".kaggle_submit_timer_bot_state.json"), help="通知状態ファイル")
    parser.add_argument("--ref", default=env_text("KAGGLE_SUBMISSION_REF"), help="特定の提出refだけを監視")
    parser.add_argument("--description", default=env_text("KAGGLE_DESCRIPTION"), help="特定のdescription完全一致だけを監視")
    parser.add_argument("--description-contains", default=env_text("KAGGLE_DESCRIPTION_CONTAINS"), help="descriptionに含まれる文字列で監視対象を絞る")
    parser.add_argument("--notify-existing", action=argparse.BooleanOptionalAction, default=env_bool("KAGGLE_NOTIFY_EXISTING"), help="起動時点で既に完了済みの提出も通知する")
    parser.add_argument("--notify-started", action=argparse.BooleanOptionalAction, default=env_bool("KAGGLE_NOTIFY_STARTED", True), help="新しい提出を検知したときに開始通知する")
    parser.add_argument("--error-notifications", dest="no_error_notifications", action="store_false", default=None, help="ERROR状態も通知する")
    parser.add_argument("--no-error-notifications", dest="no_error_notifications", action="store_true", default=None, help="ERROR状態は通知しない")
    parser.add_argument("--once", action=argparse.BooleanOptionalAction, default=env_bool("KAGGLE_ONCE"), help="1回だけ確認して終了する")
    parser.add_argument("--dry-run", action=argparse.BooleanOptionalAction, default=env_bool("KAGGLE_DRY_RUN"), help="Discordへ送信せず通知文を標準出力へ出す")
    parser.set_defaults(no_error_notifications=env_bool("KAGGLE_NO_ERROR_NOTIFICATIONS"))
    return parser.parse_args(argv)


def load_environment() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError as exc:
        raise RuntimeError("python-dotenv パッケージがありません。`pip install -r requirements.txt` を実行してください。") from exc

    paths = [Path.cwd() / ".env", Path(__file__).resolve().parent / ".env"]
    for path in dict.fromkeys(paths):
        load_dotenv(path)


def main(argv: list[str] | None = None) -> int:
    load_environment()

    try:
        args = parse_args(argv)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    if not args.competition:
        raise SystemExit("Kaggleコンペ名が必要です。引数または KAGGLE_COMPETITION を設定してください")
    if args.page_size < 1 or args.page_size > 100:
        raise SystemExit("--page-size は 1〜100 で指定してください")
    if not args.dry_run and not args.webhook_url:
        raise SystemExit("Discord Webhook URL が必要です。--webhook-url または DISCORD_WEBHOOK_URL を設定してください")

    def notifier(content: str) -> None:
        if args.dry_run:
            print(content + "\n---")
        else:
            post_discord_webhook(args.webhook_url, content)

    state = load_state(args.state_path)
    while True:
        now = utcnow()
        had_error = False
        try:
            submissions = fetch_submissions(args.competition, args.page_size)
            sent, notification_errors = process_submissions(args.competition, submissions, state, args, now, notifier)
            if not args.dry_run:
                save_merged_state(args.state_path, state)
            for error in notification_errors:
                print(f"[{isoformat(now)}] notification error: {error}", file=sys.stderr, flush=True)
            had_error = bool(notification_errors)
            print(f"[{isoformat(now)}] checked {len(submissions)} submissions, notified {sent}", flush=True)
        except Exception as exc:
            had_error = True
            print(f"[{isoformat(now)}] monitor error: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        if args.once:
            return 1 if had_error else 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
