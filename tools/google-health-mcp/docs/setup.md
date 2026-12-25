# セットアップ

Google の認可を取り、`scripts/probe.py` で取得できるデータを確認します。`probe.py` は Python 3.9 以上で動きます。

## 準備（初回のみ）

1. Google Health アプリに、対象の Google アカウント（Workspace ではない個人アカウント）でログインしておく
2. [Google Cloud Console](https://console.cloud.google.com/) でプロジェクトを作り、「Google Health API」を有効にする
3. Google Auth Platform を設定する
   - 対象（Audience）: User type は「外部」、公開ステータスは「テスト」。テストユーザーに自分を追加する
   - データアクセス（Data Access）: 次の4つのスコープを追加する（いずれも `https://www.googleapis.com/auth/` に続く部分）
     - `googlehealth.activity_and_fitness.readonly`
     - `googlehealth.health_metrics_and_measurements.readonly`
     - `googlehealth.sleep.readonly`
     - `googlehealth.nutrition.readonly`
4. OAuth クライアントを「ウェブ アプリケーション」で作り、承認済みのリダイレクト URI に `http://localhost:8931/callback` を登録する
5. クライアントの JSON をダウンロードし、`data/client_secret.json` として置く（`data/` は git 管理外）

## 実行

```bash
cd tools/google-health-mcp
python3 scripts/probe.py
```

ブラウザで同意すると、データ型ごとの件数・期間・取得元が表示されます。測定値は画面に出さず、`data/probe/` に保存します。

## 本番への公開

「テスト」状態で発行した refresh token は7日で失効するため、定期収集する場合は公開ステータスを「本番」にします。

1. ブランディングに、ホームページとプライバシーポリシーの URL、承認済みドメインを入力する。ロゴは登録しない（ブランド審査が必要になる）
2. 「対象」で「アプリを公開」を押す。審査は申請しない
3. `data/token.json` を消して `probe.py` を実行し、同意し直す
