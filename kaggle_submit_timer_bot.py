#!/usr/bin/env python3
"""Kaggle提出の採点完了を検知してDiscord Webhookへ通知する。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse
from dataclasses import dataclass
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


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def isoformat(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value).astimezone(timezone.utc)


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


def submission_from_api(row: object) -> Submission:
    url = str(getattr(row, "url", "") or "")
    if url.startswith("/"):
        url = KAGGLE_BASE_URL + url
    return Submission(
        ref=str(getattr(row, "ref", "") or ""),
        submitted_at=as_utc(getattr(row, "date", None)),
        description=str(getattr(row, "description", "") or ""),
        status=status_name(getattr(row, "status", "")),
        public_score=str(getattr(row, "public_score", "") or ""),
        private_score=str(getattr(row, "private_score", "") or ""),
        file_name=str(getattr(row, "file_name", "") or ""),
        url=url,
        error_description=str(getattr(row, "error_description", "") or ""),
    )


def load_state(path: Path) -> dict:
    if not path.exists():
        return {"scopes": {}}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        backup = path.with_suffix(path.suffix + ".broken")
        path.replace(backup)
        return {"scopes": {}}
    if not isinstance(state.get("scopes"), dict):
        state["scopes"] = {}
    return state


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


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


def build_message(competition: str, submission: Submission, elapsed_seconds: float) -> str:
    status_label = "complete" if submission.status == "COMPLETE" else submission.status.lower()
    lines = [
        f"**Submission {status_label}**",
        f"competition: `{competition}`",
    ]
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
    if submission.public_score:
        lines.append(f"public score: {submission.public_score}")
    if submission.private_score:
        lines.append(f"private score: {submission.private_score}")
    lines.append(f"time from submission to completion detected: {format_elapsed(elapsed_seconds)}")
    if submission.error_description:
        lines.append(f"error: {truncate(submission.error_description, 300)}")
    lines.append(submission.url or f"{KAGGLE_BASE_URL}/competitions/{competition}/submissions")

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


def post_discord_webhook(webhook_url: str, content: str, timeout: int = 20) -> None:
    if urlparse(webhook_url).scheme.lower() != "https":
        raise ValueError("Discord Webhook URL must use HTTPS")
    payload = json.dumps({"content": content}, ensure_ascii=False).encode("utf-8")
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


def monitor_scope_state(state: dict, competition: str, args: argparse.Namespace) -> dict:
    scope = {
        "competition": competition,
        "ref": args.ref or "",
        "description": args.description or "",
        "description_contains": args.description_contains or "",
    }
    scope_json = json.dumps(scope, ensure_ascii=False, sort_keys=True)
    scope_id = hashlib.sha256(scope_json.encode("utf-8")).hexdigest()
    scopes = state.setdefault("scopes", {})
    scope_state = scopes.setdefault(scope_id, {"scope": scope, "submissions": {}})
    if not isinstance(scope_state.get("submissions"), dict):
        scope_state["submissions"] = {}
    return scope_state


def find_tracked_entry_in_other_scope(state: dict, current_scope_state: dict, competition: str, key: str) -> dict | None:
    for other_scope_state in state.get("scopes", {}).values():
        if other_scope_state is current_scope_state:
            continue
        if other_scope_state.get("scope", {}).get("competition") != competition:
            continue
        entry = other_scope_state.get("submissions", {}).get(key)
        if isinstance(entry, dict):
            return entry
    return None


def process_submissions(
    competition: str,
    submissions: Iterable[Submission],
    state: dict,
    args: argparse.Namespace,
    now: datetime,
    notifier: Callable[[str], None],
) -> tuple[int, list[str]]:
    scope_state = monitor_scope_state(state, competition, args)
    tracked = scope_state["submissions"]
    initializing = not scope_state.get("initialized", bool(tracked))
    sent = 0
    errors = []
    for submission in submissions:
        if not matches_filters(submission, args):
            continue
        key = submission_key(submission)
        entry = tracked.get(key)
        is_new = entry is None
        if entry is None:
            previous_entry = find_tracked_entry_in_other_scope(state, scope_state, competition, key)
            entry = dict(previous_entry) if previous_entry is not None else {}
            tracked[key] = entry
            is_new = previous_entry is None
        first_seen = parse_datetime(entry.get("first_seen")) or now
        entry.update({
            "first_seen": isoformat(first_seen),
            "last_seen": isoformat(now),
            "status": submission.status,
            "ref": submission.ref,
        })

        score_ready = submission.status == "COMPLETE" and bool(submission.public_score or submission.private_score)
        should_notify_error = submission.status == "ERROR" and not args.no_error_notifications
        ready = score_ready or should_notify_error
        if not ready:
            continue

        if entry.get("notified"):
            continue
        detected_at = parse_datetime(entry.get("completion_detected_at")) or now
        entry["completion_detected_at"] = isoformat(detected_at)
        if entry.get("skipped_existing") and not args.notify_existing:
            continue
        if initializing and is_new and not args.notify_existing:
            entry["skipped_existing"] = True
            entry["completion_detected_at"] = isoformat(now)
            continue

        started_at = submission.submitted_at or first_seen
        elapsed = (detected_at - started_at).total_seconds()
        try:
            notifier(build_message(competition, submission, elapsed))
        except Exception as exc:
            errors.append(f"{key}: {type(exc).__name__}: {exc}")
            continue
        entry["notified"] = True
        entry.pop("skipped_existing", None)
        sent += 1
    scope_state["initialized"] = True
    return sent, errors


def positive_float(value: str) -> float:
    parsed = float(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("0より大きい値を指定してください")
    return parsed


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("competition", help="Kaggleコンペ名（例: enveda-CASMI26-molecule-id-mass-spectra）")
    parser.add_argument("--webhook-url", default=os.environ.get("DISCORD_WEBHOOK_URL", ""), help="Discord Webhook URL。省略時は DISCORD_WEBHOOK_URL を使用")
    parser.add_argument("--interval", type=positive_float, default=300, help="ポーリング間隔（秒）。既定: 300")
    parser.add_argument("--page-size", type=int, default=20, help="取得する最新提出数。既定: 20")
    parser.add_argument("--state-path", type=Path, default=Path(".kaggle_submit_timer_bot_state.json"), help="通知状態ファイル")
    parser.add_argument("--ref", help="特定の提出refだけを監視")
    parser.add_argument("--description", help="特定のdescription完全一致だけを監視")
    parser.add_argument("--description-contains", help="descriptionに含まれる文字列で監視対象を絞る")
    parser.add_argument("--notify-existing", action="store_true", help="起動時点で既に完了済みの提出も通知する")
    parser.add_argument("--no-error-notifications", action="store_true", help="ERROR状態は通知しない")
    parser.add_argument("--once", action="store_true", help="1回だけ確認して終了する")
    parser.add_argument("--dry-run", action="store_true", help="Discordへ送信せず通知文を標準出力へ出す")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.page_size < 1 or args.page_size > 100:
        raise SystemExit("--page-size は 1〜100 で指定してください")
    if not args.dry_run and not args.webhook_url:
        raise SystemExit("Discord Webhook URL が必要です。--webhook-url または DISCORD_WEBHOOK_URL を設定してください")

    def notifier(content: str) -> None:
        if args.dry_run:
            print(content + "\n---")
        else:
            post_discord_webhook(args.webhook_url, content)

    while True:
        now = utcnow()
        had_error = False
        try:
            submissions = fetch_submissions(args.competition, args.page_size)
            state = load_state(args.state_path)
            sent, notification_errors = process_submissions(args.competition, submissions, state, args, now, notifier)
            if not args.dry_run:
                save_state(args.state_path, state)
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
