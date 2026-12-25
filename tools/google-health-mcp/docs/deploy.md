# デプロイ

`main` に `tools/google-health-mcp/**` の変更が入ると、GitHub Actions がテスト、イメージのビルドと ghcr.io への push、
ikuty.com への反映を順に行います。

## 初回の準備

1. **リポジトリを置く:** VPS で `git clone https://github.com/ikuty/misc-tools.git ~/misc-tools`
2. **設定を置く:** `~/misc-tools/tools/google-health-mcp/` に次の2つを作る（どちらも git 管理外）
   - `.env`（権限 600）: `.env.example` の項目
   - `config/goals.json`: 目標値（形式は [mcp.md](mcp.md)）。コンテナから読めるように 644 にする
3. **デプロイ用の鍵を作る:** 公開鍵を VPS の `~/.ssh/authorized_keys` に次の形で追加し、秘密鍵を
   GitHub の Secrets `GOOGLE_HEALTH_DEPLOY_SSH_KEY` に登録する

   ```
   restrict,command="~/misc-tools/tools/google-health-mcp/deploy/deploy.sh" ssh-ed25519 AAAA... google-health-deploy
   ```

4. **ghcr.io から pull できることを確認する:** VPS はログインせずに pull する。失敗する場合はパッケージを public にする。
   イメージに秘密情報と健康データは含まれない
5. **初回のデプロイ:** 1の clone が `deploy/deploy.sh` の追加より前の場合は、VPS で一度 `git pull` してから実行する
6. **nginx:** `ikuty-theme` の `infra/nginx/sites-enabled/test-mcp.conf` に `location = /health/mcp` を追加し、
   VPS で `nginx -t` を確認してから `nginx -s reload` する

## 操作（VPS の `~/misc-tools/tools/google-health-mcp` で実行）

```bash
docker compose ps
docker compose logs -f collector

# 過去分の取り込み(SSH を切っても続く)
docker compose run -d --name health-full-refresh collector --full-refresh
docker logs -f health-full-refresh
```

前の版に戻すには、そのコミットの SHA を指定して `deploy/deploy.sh <SHA>` を実行します。

## クライアントの登録

claude.ai のカスタムコネクタに、URL `https://test.ikuty.com/health/mcp` と、
`Authorization: Bearer <MCP_TOKEN>` のリクエストヘッダを登録します。
