# kaggle_submit_timer_bot

[日本語版 README](README.ja.md)

A lightweight bot that polls Kaggle submissions and posts a Discord Webhook notification when a submission reaches `COMPLETE` and a public/private score becomes available.

Each notification includes:

- competition / description / ref / status
- submission time in UTC, JST, New York, and London
- public score / private score
- elapsed time from submission until the score was detected
- Kaggle URL

The Kaggle API does not expose the exact scoring completion time. The reported elapsed time is therefore the time from submission until this bot first detects the completed submission with a score. It can be longer than the actual scoring time by up to the polling interval.

## Requirements

1. Kaggle API credentials, normally either `~/.config/kaggle/kaggle.json` or the `KAGGLE_USERNAME` / `KAGGLE_KEY` environment variables.
2. A Discord channel Webhook URL.
3. Python 3.10 or newer.

Install dependencies:

```bash
pip install -r requirements.txt
```

## Dry run

Print notifications without sending them to Discord:

```bash
python kaggle_submit_timer_bot.py enveda-CASMI26-molecule-id-mass-spectra \
  --dry-run --once --notify-existing
```

## Run the monitor

Poll every 5 minutes:

```bash
export DISCORD_WEBHOOK_URL='https://discord.com/api/webhooks/...'
python kaggle_submit_timer_bot.py enveda-CASMI26-molecule-id-mass-spectra --interval 300
```

Monitor only selected submissions:

```bash
python kaggle_submit_timer_bot.py enveda-CASMI26-molecule-id-mass-spectra \
  --ref 59868045

python kaggle_submit_timer_bot.py enveda-CASMI26-molecule-id-mass-spectra \
  --description-contains casmi26-ensfuse
```

## Notification example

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

Submissions that already have a score when the bot first starts are treated as backlog and are not notified by default. Use `--notify-existing` to notify them. This backlog skip is tracked separately, so you can later restart with `--notify-existing` and still send those notifications once.

## Docker Compose

Create `.env` (it is ignored by git):

```bash
DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
KAGGLE_COMPETITION=enveda-CASMI26-molecule-id-mass-spectra
KAGGLE_MONITOR_INTERVAL=300
# If your Kaggle API config is in ~/.config/kaggle:
# KAGGLE_CONFIG_DIR=/home/USER/.config/kaggle
```

If `KAGGLE_CONFIG_DIR` is not set, create `./kaggle-config/` and place `kaggle.json` there. Both are ignored by git.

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
