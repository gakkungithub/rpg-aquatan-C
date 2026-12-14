#!/usr/bin/env bash
# macOS (Apple Silicon + Homebrew) で開発・実行環境を整える。何度実行してもよい。
#   1. Xcode Command Line Tools と Homebrew の確認
#   2. Brewfile の外部ツールを導入
#   3. .venv を作り requirements.txt を導入
#   4. mapdata/ がなければ mapdata_for_distribute/ からコピー
#   5. LLDB サーバ用の Python と LLDB モジュールの場所を .local_env に書き出す
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

# --- 1. 前提ツール --------------------------------------------------------
[[ "$(uname -s)" == "Darwin" ]] || fail "このスクリプトは macOS 専用です"

if ! xcode-select -p >/dev/null 2>&1; then
    fail "Xcode Command Line Tools がありません。'xcode-select --install' を実行してから再度実行してください (gcc と LLDB の debugserver に必要)"
fi
command -v brew >/dev/null 2>&1 || fail "Homebrew がありません。https://brew.sh/ の手順で導入してから再度実行してください"

# --- 2. Homebrew のパッケージ --------------------------------------------
info "Brewfile のパッケージを導入します"
brew bundle --file="$ROOT_DIR/Brewfile"

# --- 3. Python 仮想環境 ---------------------------------------------------
PYTHON313="$(brew --prefix python@3.13)/bin/python3.13"
[[ -x "$PYTHON313" ]] || fail "$PYTHON313 が見つかりません"

if [[ ! -x .venv/bin/python ]]; then
    info ".venv を作成します"
    "$PYTHON313" -m venv .venv
fi
info "requirements.txt のパッケージを導入します"
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

# --- 4. ステージの作業用コピー ---------------------------------------------
# mapdata_for_distribute/ は管理対象なので、リネームせずにコピーする
if [[ ! -d mapdata ]]; then
    info "mapdata_for_distribute/ を mapdata/ にコピーします"
    cp -R mapdata_for_distribute mapdata
else
    info "mapdata/ は既にあるのでそのまま使います"
fi

# --- 5. LLDB サーバの設定 -------------------------------------------------
# LLDB の Python モジュールはビルドした Python のバージョン専用なので、
# モジュール名 (_lldb.cpython-3XY-darwin.so) から対応する Python を決める
LLDB_BIN="$(brew --prefix llvm@20)/bin/lldb"
[[ -x "$LLDB_BIN" ]] || fail "$LLDB_BIN が見つかりません"
LLDB_PYTHONPATH="$("$LLDB_BIN" -P)"
LLDB_SO="$(ls "$LLDB_PYTHONPATH"/lldb/_lldb.cpython-*-darwin.so 2>/dev/null | head -n 1 || true)"
[[ -n "$LLDB_SO" ]] || fail "$LLDB_PYTHONPATH に LLDB の Python モジュールが見つかりません"

LLDB_PY_TAG="$(basename "$LLDB_SO" | sed -E 's/^_lldb\.cpython-([0-9]+)-darwin\.so$/\1/')"
LLDB_PY_VERSION="${LLDB_PY_TAG:0:1}.${LLDB_PY_TAG:1}"
# LLDB サーバと共有型定義 (rpg_aquatan_utils/types) は、配布版が使う Apple の LLDB に合わせて Python 3.9 以上で動く
if (( ${LLDB_PY_TAG:1} < 9 )); then
    fail "LLDB が Python $LLDB_PY_VERSION 用です。LLDB サーバには Python 3.9 以上が必要です"
fi

if ! brew list --versions "python@$LLDB_PY_VERSION" >/dev/null 2>&1; then
    info "LLDB に合わせて python@$LLDB_PY_VERSION を導入します"
    brew install "python@$LLDB_PY_VERSION"
fi
LLDB_PYTHON="$(brew --prefix "python@$LLDB_PY_VERSION")/bin/python$LLDB_PY_VERSION"
[[ -x "$LLDB_PYTHON" ]] || fail "$LLDB_PYTHON が見つかりません"

info "LLDB を読み込めるか確認します"
PYTHONPATH="$LLDB_PYTHONPATH" "$LLDB_PYTHON" -c 'import lldb; print(lldb.SBDebugger.GetVersionString().splitlines()[0])' \
    || fail "$LLDB_PYTHON から LLDB を読み込めませんでした"

cat > .local_env <<EOF
# scripts/setup_mac.sh が生成 (この Mac 専用の設定。git 管理対象外)
LLDB_PYTHON=$LLDB_PYTHON
LLDB_PYTHONPATH=$LLDB_PYTHONPATH
EOF
info ".local_env を書き出しました"

cat <<'EOF'

セットアップが完了しました。リポジトリのルートで次のコマンドを実行するとゲームが起動します:

    .venv/bin/python simple.py

初めてステージに入ったとき、macOS がデバッグ (開発者ツール) の許可を求めることがあります。
EOF
