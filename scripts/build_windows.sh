#!/usr/bin/env bash
# Windows (x86_64) 版で配布する専用 WSL 環境を作る。Docker が動いている Mac か Linux で実行する。
#   1. ゲームのイメージを x86_64 用に作り、圧縮して保存する
#   2. Debian + Docker Engine にそのイメージを入れた WSL 環境を作る
#   3. dist/AquaDungeonC-<版>-windows-x64-wsl.tar.gz に書き出す (Windows で wsl --import する)
# 使い方: APP_VERSION=0.1.0 ./scripts/build_windows.sh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

APP_VERSION="${APP_VERSION:-0.1.0}"
PLATFORM=linux/amd64
# 開発用のイメージ (c-programming-dungeon:latest) を上書きしないように、別の名前にする
IMAGE=aquadungeonc-windows:latest
WORK_DIR=build/windows
CONTEXT_DIR="$WORK_DIR/context"
OUTPUT="dist/AquaDungeonC-${APP_VERSION}-windows-x64-wsl.tar.gz"

docker info >/dev/null || fail "Docker が動いていません。Docker を起動してから実行してください"
[[ ! -e "$OUTPUT" ]] || fail "$OUTPUT がすでにあります。APP_VERSION を変えるか、このファイルを移してください"

rm -rf "$CONTEXT_DIR"
mkdir -p "$CONTEXT_DIR/wsl" dist

info "ゲームのイメージを作ります ($PLATFORM)"
docker build --platform "$PLATFORM" -f docker/Dockerfile -t "$IMAGE" .
IMAGE_ARCH="$(docker image inspect "$IMAGE" --format '{{.Architecture}}')"
[[ "$IMAGE_ARCH" == "amd64" ]] || fail "イメージが x86_64 用ではありません ($IMAGE_ARCH)"

info "ゲームのイメージを圧縮します"
docker save "$IMAGE" | gzip > "$CONTEXT_DIR/game-image.tar.gz"

info "専用 WSL 環境を作ります"
cp docker/compose.yaml docker/compose.wsl.yaml docker/seccomp-lldb.json "$CONTEXT_DIR/"
cp docker/wsl/wsl.conf docker/wsl/daemon.json docker/wsl/aquadungeon "$CONTEXT_DIR/wsl/"
echo "$APP_VERSION" > "$CONTEXT_DIR/VERSION"
# 途中で失敗しても、不完全なファイルを配布物の名前で残さない
docker build --platform "$PLATFORM" -f docker/wsl/Dockerfile --output type=tar,dest=- "$CONTEXT_DIR" \
    | gzip > "$WORK_DIR/wsl.tar.gz"
gzip -t "$WORK_DIR/wsl.tar.gz"
mv "$WORK_DIR/wsl.tar.gz" "$OUTPUT"

info "完成: $OUTPUT ($(du -h "$OUTPUT" | cut -f1))"
