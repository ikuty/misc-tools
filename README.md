# misc-tools

雑多なツールを置くモノレポです。ツールごとに独立して開発・ビルド・デプロイします。

## ツール一覧

| ツール | 内容 | 状態 |
|---|---|---|
| [google-health-mcp](tools/google-health-mcp/) | Google Health のデータを定期収集し、MCP で公開する | 収集と MCP を実装済み。未デプロイ |

## ディレクトリ構成

```
.
├── .github/workflows/       # CI/CD。ファイル名は <tool名>-ci.yml / <tool名>-deploy.yml
└── tools/
    └── <tool名>/
        ├── README.md        # 概要と状態、docs/ への案内
        ├── docs/            # 設計・セットアップ・運用などの詳細
        ├── src/
        ├── tests/
        ├── Dockerfile
        ├── compose.yaml
        └── .env.example     # 必要な環境変数の名前だけを書く
```

## ツールを追加するときの規約

- `tools/<tool名>/`（kebab-case）の中で完結させる。依存関係の定義もツールごとに持つ
- ツール間で直接参照しない。共通化が必要になった時点で `libs/` を作る
- ワークフローは `paths: ['tools/<tool名>/**']` で絞り、他のツールの変更では動かないようにする
  （GitHub Actions の制約上、ワークフローはリポジトリ直下の `.github/workflows/` に置く）
- このリポジトリは public。秘密情報と収集したデータはコミットしない
- 上の一覧に1行追加する

## ブランチ戦略

- `main` と短命の `feature/*` だけを使う。`stg` / `dev` は作らない
- `feature/*` は `main` から切り、PR で CI（テストと Docker ビルド）を通してからマージする
- `main` へのマージで、変更のあったツールだけをデプロイする
- イメージにはコミット SHA のタグを付け、前の版を指定して戻せるようにする
