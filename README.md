# kaggle_submit_timer_bot

[日本語版 README](README.ja.md)

A lightweight bot that polls Kaggle submissions and posts a Discord Webhook notification when a new submission is first detected and when it reaches `COMPLETE` with a public/private score available.

Each completion notification includes:

- competition / description / ref / status
- submission time in UTC, JST, New York, and London
- public score / private score
- elapsed time from submission until the score was detected
- Kaggle URL

A `Submission started` notification includes the same competition, description, ref, status, submission-time, and Kaggle URL fields, but no score or elapsed time. It is sent once for a newly detected non-terminal submission. It is not sent for first-run backlog or for a submission already `COMPLETE`/`ERROR` when first detected.

The Kaggle API does not expose the exact scoring completion time. The reported elapsed time is therefore the time from submission until this bot first detects the completed submission with a score. It can be longer than the actual scoring time by up to the polling interval.

## Requirements

1. Kaggle API credentials, normally either `~/.config/kaggle/kaggle.json` or the `KAGGLE_USERNAME` / `KAGGLE_KEY` environment variables.
2. A Discord channel Webhook URL.
3. Python 3.10 or newer.

Install dependencies:

```bash
pip install -r requirements.txt
```

## Configuration

Copy the example file and edit `.env` (`.env` is ignored by git):

```bash
cp .env_example .env
```

`.env` can contain the Discord Webhook URL, Kaggle competition, Kaggle API credentials, polling interval, filters, and behavior flags. See `.env_example` for all supported variables. This bot uses a Discord Webhook, not a Discord Bot token. Direct Python runs load `.env` automatically when it exists, and command-line arguments override environment variables.

At minimum set:

- `DISCORD_WEBHOOK_URL`
- `KAGGLE_COMPETITION`
- either `KAGGLE_USERNAME` / `KAGGLE_KEY` or `KAGGLE_CONFIG_DIR` pointing to a directory containing `kaggle.json`

Started notifications are enabled by default. Set `KAGGLE_NOTIFY_STARTED=false` or pass `--no-notify-started` to disable them; `--notify-started` enables them explicitly. A submission first detected while started notifications are disabled is not notified later if they are re-enabled.

## Dry run

Print notifications without sending them to Discord:

```bash
python kaggle_submit_timer_bot.py enveda-CASMI26-molecule-id-mass-spectra \
  --dry-run --once --notify-existing
```

## Run the monitor

Poll every 5 minutes using `.env`, or pass the competition and options explicitly:

```bash
python kaggle_submit_timer_bot.py
python kaggle_submit_timer_bot.py enveda-CASMI26-molecule-id-mass-spectra --interval 300
```

Monitor only selected submissions:

```bash
python kaggle_submit_timer_bot.py enveda-CASMI26-molecule-id-mass-spectra \
  --ref 59868045

python kaggle_submit_timer_bot.py enveda-CASMI26-molecule-id-mass-spectra \
  --description-contains casmi26-ensfuse
```

## Notification examples

```text
**Submission started**
competition: `enveda-CASMI26-molecule-id-mass-spectra`
description: casmi26-ensfuse-s3np-cos535opt-20261214 v1: ...
ref: `59868045`
status: `PENDING`
submitted at:
- UTC: 2026-12-14 13:02:57
- JST: 2026-12-14 22:02:57 (JST)
- New York: 2026-12-14 08:02:57 (EST)
- London: 2026-12-14 13:02:57 (GMT)
https://www.kaggle.com/competitions/enveda-CASMI26-molecule-id-mass-spectra/submissions
```

```text
**Submission complete**
competition: `enveda-CASMI26-molecule-id-mass-spectra`
description: casmi26-ensfuse-s3np-cos535opt-20261214 v1: ...
ref: `59868045`
status: `COMPLETE`
submitted at:
- UTC: 2026-12-14 13:02:57
- JST: 2026-12-14 22:02:57 (JST)
- New York: 2026-12-14 08:02:57 (EST)
- London: 2026-12-14 13:02:57 (GMT)
public score: 0.569
time from submission to completion detected: 8h 53m 10s
https://www.kaggle.com/competitions/enveda-CASMI26-molecule-id-mass-spectra/submissions
```

## Duplicate prevention

Notification state is stored in `.kaggle_submit_timer_bot_state.json` by default. A submission that was already notified is not sent again, even if you change and later restore filters. Backlog detection is tracked separately for each competition and filter combination.

Submissions that already have a score when the bot first starts are treated as backlog and are not notified by default. Use `--notify-existing` to notify them. This backlog skip is tracked separately, so you can later restart with `--notify-existing` and still send those notifications once. `--notify-existing` applies only to completion/error notifications, not started notifications.

Started notifications use a separate `started_notified` flag in the state file. Entries loaded from older state files do not have this flag and are treated as past submissions, so upgrading does not send started notifications for them.

## Docker Compose

Docker Compose requires `.env`; create it from `.env_example` first:

```bash
cp .env_example .env
```

All settings are read from `.env`. If you use `kaggle.json` instead of `KAGGLE_USERNAME` / `KAGGLE_KEY`, either set `KAGGLE_CONFIG_DIR` to the directory containing it or place it in `./kaggle-config/`. `.env`, `kaggle-config/`, and the state file are ignored by git.

Start:

```bash
docker compose up -d
```

View logs:

```bash
docker compose logs -f
```

## Test

```bash
python -m unittest -v test_kaggle_submit_timer_bot.py
```
