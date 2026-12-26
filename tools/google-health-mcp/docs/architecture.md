# 設計

## 構成

```
Google Health API
      │ HTTPS（定期取得）
      ▼
┌─ ikuty.com (Docker) ─────────────────────────────┐
│  collector ──書き込み──▶ SQLite(volume) ◀──読み取り── mcp │
│                                                  ▲   │
│  nginx（ikuty-theme/infra） ─────────────────────┘   │
└──────────────────────────────────────────────────┘
      ▲ HTTPS
claude.ai / Claude モバイル
```

| サービス | 役割 |
|---|---|
| `collector` | Google Health API からデータを取得して SQLite に upsert する |
| `mcp` | streamable HTTP の MCP サーバ。参照は読み取り専用で、`sync_now` の依頼だけを DB に書く |

2つのサービスは同じイメージを使い、起動コマンドで切り替えます。言語は Python です。

### DB を SQLite にする理由

`collector` の書き込みと `mcp` の読み取りが別プロセスで同時に起きます。SQLite は WAL モードでこれを扱えますが、
DuckDB は書き込みプロセスがある間、別プロセスから同じファイルを開けません。
データ量は個人1人分なので、集計性能も SQLite で足りる見込みです。

## MCP サーバ

[mcp.md](mcp.md) を参照。

## 認証とアクセス制御

### Google への認可（OAuth 2.0）

- Google Cloud でプロジェクトを作り、Google Health API を有効化して OAuth クライアントを作成する
- 初回の同意は手元で行い、得られた refresh token をサーバの `.env` に置く
- **同意画面が「テスト」状態のままだと、refresh token は7日で失効する。** 「本番」に公開する
- 「本番」への公開には、ブランディングにホームページとプライバシーポリシーの URL が必要。審査は申請しない
- Google Health のスコープは制限付き（Restricted）。一般公開には審査と年次のセキュリティ評価が必要で、
  未審査のアプリは100ユーザーまで。本人だけが使う場合の免除規定は、公式ドキュメントでは確認できていない

### MCP クライアントからの接続

既存の `mart-mcp` と同じ多層の制限にします。健康データなので、認証なしでは公開しません。

- nginx で Anthropic の送信元 IP（`160.79.104.0/21` と `153.61.208.0/20`。[公式の一覧](https://platform.claude.com/docs/en/api/ip-addresses)）だけを許可する。
  この範囲は自分専用ではないため、これだけでは保護にならない
- MCP サーバで Bearer トークンを検証する
- コンテナのポートはホストに公開しない
- nginx のログにリクエスト本文と認証ヘッダを残さない

## デプロイ

GitHub Actions でイメージをビルドして ghcr.io に push し、SSH で ikuty.com に反映します。

- ワークフロー: `.github/workflows/google-health-mcp-ci.yml` / `google-health-mcp-deploy.yml`
- SSH は、デプロイ用コマンドだけを実行できる専用の鍵（forced command）を使う
- コンテナは、nginx と同じ外部ネットワーク `wordpress-infra_wordpress-network` に参加する
- nginx の設定は `ikuty-theme` リポジトリの `infra/nginx/` で管理する。
  `test.ikuty.com/mcp` は `mart-mcp` が使っているため、同じ server ブロック（`sites-enabled/test-mcp.conf`）に
  `location = /health/mcp` を追加する。DNS と証明書の追加は不要
