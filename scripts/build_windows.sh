#!/usr/bin/env bash
# Windows (x86_64) 版の配布物を作る。Docker が動いている Mac か Linux で実行する。
#   1. ゲームのイメージを x86_64 用に作り、圧縮して保存する
#   2. Debian + Docker Engine にそのイメージを入れた WSL 環境を作る
#   3. ランチャー (packaging/windows/) と一緒に、dist/AquaDungeonC-<版>-windows-x64.zip にまとめる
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
PACKAGE_NAME="AquaDungeonC-${APP_VERSION}-windows-x64"
PACKAGE_DIR="$WORK_DIR/package/$PACKAGE_NAME"
OUTPUT="dist/${PACKAGE_NAME}.zip"

docker info >/dev/null || fail "Docker が動いていません。Docker を起動してから実行してください"
[[ ! -e "$OUTPUT" ]] || fail "$OUTPUT がすでにあります。APP_VERSION を変えるか、このファイルを移してください"

rm -rf "$CONTEXT_DIR" "$WORK_DIR/package"
mkdir -p "$CONTEXT_DIR/wsl" "$PACKAGE_DIR" dist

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
docker build --platform "$PLATFORM" -f docker/wsl/Dockerfile --output type=tar,dest=- "$CONTEXT_DIR" \
    | gzip > "$PACKAGE_DIR/aquadungeonc-wsl.tar.gz"
gzip -t "$PACKAGE_DIR/aquadungeonc-wsl.tar.gz"

info "ランチャーと一緒に zip にまとめます"
cp packaging/windows/AquaDungeonC.bat packaging/windows/Manage.bat packaging/windows/launcher.ps1 \
    packaging/windows/README.txt "$PACKAGE_DIR/"
SHA256="$(shasum -a 256 "$PACKAGE_DIR/aquadungeonc-wsl.tar.gz" | cut -d ' ' -f1)"
printf '{"version": "%s", "sha256": "%s"}\n' "$APP_VERSION" "$SHA256" > "$PACKAGE_DIR/package.json"
# 途中で失敗しても、不完全なファイルを配布物の名前で残さない。中身は圧縮済みなので、zip では圧縮しない (-0)
rm -f "$WORK_DIR/package.zip"
(cd "$WORK_DIR/package" && zip -q -0 -r -X ../package.zip "$PACKAGE_NAME")
mv "$WORK_DIR/package.zip" "$OUTPUT"

info "完成: $OUTPUT ($(du -h "$OUTPUT" | cut -f1))"
