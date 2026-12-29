#!/usr/bin/env bash
# 配布版の macOS アプリを作る。先に scripts/setup_mac.sh で開発環境を整えておくこと。
#   1. build/prebuilt_mapdata にマップデータを事前生成する
#   2. packaging/app_icon.png に macOS のアイコンの余白を付け (app_icon.py。不透明な正方形の絵なら角も丸める)、アプリのアイコン build/AppIcon.icns を作る
#   3. PyInstaller で dist/AquaDungeon C.app を作る (簡易署名)
#   4. 配布用の zip (dist/AquaDungeonC-<版>-macos-arm64.zip) を作る
# 使い方: APP_VERSION=0.1.0 ./scripts/build_app.sh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

[[ "$(uname -m)" == "arm64" ]] || fail "Apple Silicon の Mac でビルドしてください"
PYTHON=.venv/bin/python
[[ -x "$PYTHON" ]] || fail ".venv がありません。先に scripts/setup_mac.sh を実行してください"
export APP_VERSION="${APP_VERSION:-0.1.0}"

info "ビルド用のパッケージを導入します"
"$PYTHON" -m pip install -r requirements-build.txt

info "マップデータを事前生成します"
"$PYTHON" scripts/prebuild_maps.py build/prebuilt_mapdata

info "アプリのアイコンを作ります"
# packaging/app_icon.png に macOS のアイコンの余白を付け (不透明な正方形の絵なら角も丸める)、各サイズに縮めて .icns にまとめる
[[ -f packaging/app_icon.png ]] || fail "packaging/app_icon.png がありません"
mkdir -p build
ICON_SRC=build/app_icon_macos.png
"$PYTHON" app_icon.py packaging/app_icon.png "$ICON_SRC"
ICONSET=build/AppIcon.iconset
rm -rf "$ICONSET"
mkdir -p "$ICONSET"
for size in 16 32 128 256 512; do
    sips -z "$size" "$size" "$ICON_SRC" --out "$ICONSET/icon_${size}x${size}.png" > /dev/null
    sips -z $((size * 2)) $((size * 2)) "$ICON_SRC" --out "$ICONSET/icon_${size}x${size}@2x.png" > /dev/null
done
iconutil -c icns "$ICONSET" -o build/AppIcon.icns

info "アプリを作ります"
"$PYTHON" -m PyInstaller --noconfirm --clean \
    --distpath dist --workpath build/pyinstaller \
    packaging/CProgrammingDungeon.spec

APP="dist/AquaDungeon C.app"
[[ -d "$APP" ]] || fail "$APP が作られませんでした"
codesign --verify --deep "$APP" || fail "アプリの署名の検証に失敗しました"

ZIP="dist/AquaDungeonC-${APP_VERSION}-macos-arm64.zip"
rm -f "$ZIP"
# ditto はアプリの署名や拡張属性を保ったまま zip にする
ditto -c -k --keepParent "$APP" "$ZIP"
info "完成: $ZIP"
