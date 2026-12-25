# google-health-mcp

Google Health に格納された自分のヘルスケアデータを定期的に収集して SQLite に保存し、
MCP サーバとして公開するツールです。利用者は本人1人だけを想定します。

## 状態

| 部分 | 状態 |
|---|---|
| 収集（collector） | 実装済み。手元で動作を確認 |
| MCP サーバ | 実装済み。手元で動作を確認 |
| Docker / GitHub Actions | 作成済み。未デプロイ |

## ドキュメント

| ファイル | 内容 |
|---|---|
| [docs/architecture.md](docs/architecture.md) | 構成、MCP サーバ、認証とアクセス制御、デプロイ |
| [docs/setup.md](docs/setup.md) | Google Cloud の設定と、取得できるデータの確認 |
| [docs/collector.md](docs/collector.md) | 同期の方針、実行方法、設定 |
| [docs/mcp.md](docs/mcp.md) | MCP のツール、目標の判定 |
| [docs/deploy.md](docs/deploy.md) | ikuty.com へのデプロイと運用 |
| [docs/data.md](docs/data.md) | 収集対象、テーブル、指標名、注意点 |

## 未確定の事項

1. **未審査のまま「本番」公開した状態で、refresh token が7日を超えて使えるか。**
   2026-12-25 に本番公開後に発行した token には、期限の指定がなかった。2027-01-02 以降に使えることを確認する
2. ~~使っているデバイス・アプリのデータが API で取得できるか~~ 2026-12-25 に `scripts/probe.py` で取得を確認した
3. SQLite ファイルのバックアップ方法
