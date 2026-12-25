# kaggle_submit_timer_bot

[English README](README.md)

Kaggle の提出一覧を定期ポーリングし、新しい提出を最初に検知したときと、提出が `COMPLETE` になり public/private score が出たタイミングで Discord Webhook へ通知する軽量ボットです。

完了通知には次を含みます。

- competition / description / ref / status
- 提出時刻（UTC/JST/New York/London）
- public score / private score
- 提出からスコア検知までにかかった時間
- Kaggle URL

`Submission started` 通知には、competition、description、ref、status、提出時刻、Kaggle URL を同じ形式で含みますが、スコアと経過時間は含みません。新しく検知した未完了の提出に1回だけ送られます。初回バックログや、初検知時点で `COMPLETE` / `ERROR` だった提出には送られません。

Kaggle API は完了時刻そのものを返さないため、時間は「提出時刻から、このボットがスコア付き完了を最初に検知した時刻」までです。ポーリング間隔分だけ長く出ることがあります。

## 準備

1. Kaggle API 認証情報を用意します。通常は `~/.config/kaggle/kaggle.json`、または環境変数 `KAGGLE_USERNAME` / `KAGGLE_KEY` です。
2. Discord チャンネルの Webhook URL を用意します。
3. Python 3.10 以降で依存関係を入れます。

```bash
pip install -r requirements.txt
```

## 設定

例をコピーして `.env` を編集します（`.env` は git 管理外です）。

```bash
cp .env_example .env
```

`.env` には Discord Webhook URL、Kaggleコンペ、Kaggle API認証情報、ポーリング間隔、絞り込み条件、動作フラグをまとめられます。対応している変数は `.env_example` を参照してください。このボットは Discord Botトークンではなく Discord Webhook を使います。Python直接実行でも `.env` があれば自動で読み込み、コマンドライン引数は環境変数より優先されます。

最低限必要な設定:

- `DISCORD_WEBHOOK_URL`
- `KAGGLE_COMPETITION`
- `KAGGLE_USERNAME` / `KAGGLE_KEY`、または `kaggle.json` を含むディレクトリへの `KAGGLE_CONFIG_DIR`

開始通知は既定で有効です。無効化するには `KAGGLE_NOTIFY_STARTED=false` または `--no-notify-started` を使います。明示的に有効化する場合は `--notify-started` です。開始通知が無効な状態で初めて検知した提出には、後から再有効化しても開始通知を送りません。

## 動作確認

Discord へ送らず通知文だけ確認する場合:

```bash
python kaggle_submit_timer_bot.py enveda-CASMI26-molecule-id-mass-spectra \
  --dry-run --once --notify-existing
```

`.env` の設定で監視する場合、またはコンペ名とオプションを明示する場合:

```bash
python kaggle_submit_timer_bot.py
python kaggle_submit_timer_bot.py enveda-CASMI26-molecule-id-mass-spectra --interval 300
```

特定の提出だけ見る場合:

```bash
python kaggle_submit_timer_bot.py enveda-CASMI26-molecule-id-mass-spectra \
  --ref 59868045

python kaggle_submit_timer_bot.py enveda-CASMI26-molecule-id-mass-spectra \
  --description-contains casmi26-ensfuse
```

## 通知例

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

## 通知の重複防止

状態は既定で `.kaggle_submit_timer_bot_state.json` に保存します。通知済みの提出には、絞り込み条件を変更して元に戻した場合でも再送信しません。初回バックログの判定はコンペと絞り込み条件の組み合わせごとに管理されます。

初回起動時にすでにスコア付き完了だった提出は、過去分の大量通知を避けるため通知しません。通知したい場合は `--notify-existing` を付けてください。この見送り状態は通知済みとは別に記録されるため、後から `--notify-existing` 付きで再起動すれば一度だけ通知できます。`--notify-existing` は完了/ERROR通知だけに適用され、開始通知には適用されません。

開始通知は状態ファイル内の `started_notified` フラグで管理します。古い状態ファイルのエントリにはこのフラグがないため過去の提出として扱い、アップグレード時に開始通知を送りません。

## Docker Compose

Docker Compose では `.env` が必須です。先に `.env_example` から作成してください。

```bash
cp .env_example .env
```

設定はすべて `.env` から読み込みます。`KAGGLE_USERNAME` / `KAGGLE_KEY` ではなく `kaggle.json` を使う場合は、`KAGGLE_CONFIG_DIR` にそのディレクトリを設定するか、`./kaggle-config/` に配置してください。`.env`、`kaggle-config/`、状態ファイルは git 管理外です。

起動:

```bash
docker compose up -d
```

ログ確認:

```bash
docker compose logs -f
```

## テスト

```bash
python -m unittest -v test_kaggle_submit_timer_bot.py
```
