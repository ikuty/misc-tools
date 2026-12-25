#!/bin/bash
# GitHub Actions から SSH の強制コマンド(authorized_keys の command=)で呼ばれる。
# 渡せるのはコミット SHA だけ。前の版の SHA を渡すと、その版に戻せる。
set -euo pipefail

main() {
    local sha="${SSH_ORIGINAL_COMMAND:-${1:-}}"
    if [[ ! "$sha" =~ ^[0-9a-f]{40}$ ]]; then
        echo "[deploy] コミット SHA(40桁)を指定してください" >&2
        exit 1
    fi
    local image="ghcr.io/ikuty/google-health-mcp:${sha}"

    cd "$HOME/misc-tools"
    git fetch origin main
    git reset --hard origin/main
    cd tools/google-health-mcp

    docker pull "$image"
    docker tag "$image" google-health-mcp:current
    docker compose up -d --remove-orphans

    sleep 5
    if [[ "$(docker inspect -f '{{.State.Running}} {{.RestartCount}}' google-health-mcp)" != "true 0" ]]; then
        echo "[deploy] mcp が起動していません" >&2
        docker compose logs --tail 30 mcp >&2
        exit 1
    fi
    docker image prune -f >/dev/null || true
    echo "[deploy] 完了: ${sha}"
}

# 実行中に git reset でこのファイルが置き換わっても影響しないように、全体を読んでから実行する
main "$@"
exit
