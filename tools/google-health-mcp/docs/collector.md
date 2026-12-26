# 収集（collector）

## 同期の方針

`collector` は常駐し、ループで同期する。モードは2つ。

| モード | 実行方法 | 取得する期間 |
|---|---|---|
| 通常 | 常駐。起動時と、その後1時間ごと。合間に MCP の `sync_now` の依頼にも応える | 直近3日（体重・体脂肪・栄養は件数が少ないので直近30日）。最後の成功がそれより前なら、そこから |
| full-refresh | 手動。`docker compose run --rm collector --full-refresh` | 過去の全期間。`--months 2026-12 2026-11` のように月を指定できる |

- どちらも、取り直した期間のデータは置き換えて、修正と削除を反映する
- 通常モードの期間より前の修正・削除・遅れて届いたデータは、full-refresh で反映する
- full-refresh は、新しい月から順に、月ごとに全部のデータ型を取る。途中で止めても、新しい月は揃う
- 置き換えはデータ型と月の単位で行う。失敗した分は既存のデータを残す
- 集計 API（`rollUp` / `dailyRollUp`）は1回の期間が14日または90日までなので分割する
- レート制限（未審査アプリはユーザーあたり毎秒2.5回）より下の間隔で呼び、制限に達したら指数バックオフで再試行する
- データ型ごとの最終成功時刻と認証エラーを DB に記録し、MCP の `get_data_status` で確認できるようにする
- Webhook による通知もあるが、初期版では使わない

## 手元での実行

Python 3.11 以上が必要です。収集は追加のライブラリを使いません。認証情報は `data/` のファイルを読みます（[setup.md](setup.md)）。

```bash
cd tools/google-health-mcp
export PYTHONPATH=src

# 通常モードを1回だけ
python3.12 -m google_health_mcp.collector --once

# 指定した月を、新しい月から取り直す
python3.12 -m google_health_mcp.collector --full-refresh --months 2026-12 2026-11

# 型を絞る
python3.12 -m google_health_mcp.collector --full-refresh --types sleep weight --months 2026-12

# テスト
.venv/bin/python -m unittest discover -s tests   # MCP と共通。.venv の作り方は mcp.md
```

全期間の full-refresh は時間がかかります。Mac で実行する場合は、`caffeinate -i` を付けてスリープを防ぎます。

ikuty.com で動かす方法は [deploy.md](deploy.md) を参照してください。

## 設定

| 環境変数 | 内容 | 省略時 |
|---|---|---|
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | OAuth クライアント | `data/client_secret.json` |
| `GOOGLE_REFRESH_TOKEN` | refresh token | `data/token.json` |
| `DATA_DIR` | 上記ファイルを置くディレクトリ | `data` |
| `DB_PATH` | SQLite ファイル | `<DATA_DIR>/health.db` |
| `TZ_NAME` | 日付の区切りに使うタイムゾーン | `Asia/Tokyo` |
| `SYNC_INTERVAL_MINUTES` | 通常モードの間隔 | `60` |
