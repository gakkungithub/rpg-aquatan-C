#!/usr/bin/env bash
# build_windows.sh で作った Windows 版の配布物を、Mac の中でできる方法で確かめる (約10分。Apple Silicon の Mac と Docker が必要)。
#   1. 配布する zip の中身が、手元のファイルと一致するか
#   2. WSL 環境を Mac の CPU 用に作り、コンテナの中で起動して、ゲームの起動・コンテナの制限・全ステージの自動プレイを確かめる
#   3. 配布する x86_64 のゲームを仮想マシンで動かし、全ステージの自動プレイを確かめる
#   4. 2 と 3 の行動の順番が、macOS 版と同じかを比べる
# ランチャー (.bat / .ps1)、WSL への取り込み、WSLg の画面と音、実際の速さは、Windows の実機でしか確かめられない。
# 使い方: APP_VERSION=0.1.0 ./scripts/check_windows.sh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

APP_VERSION="${APP_VERSION:?APP_VERSION=<版> を指定してください}"
PACKAGE_NAME="AquaDungeonC-${APP_VERSION}-windows-x64"
PACKAGE_ZIP="dist/${PACKAGE_NAME}.zip"
WORK_DIR="$ROOT_DIR/build/windows_check"
RESULT_DIR="$WORK_DIR/result"
CHECK_DIR="$WORK_DIR/check"
GAME_IMAGE=cpd-wincheck-game:latest
WSL_IMAGE=cpd-wincheck-wsl:latest
VM_IMAGE=cpd-wincheck-vm:latest
WSL_CONTAINER=cpd-wincheck-wsl
VM_CONTAINER=cpd-wincheck-vm

[[ "$(uname -sm)" == "Darwin arm64" ]] || fail "Apple Silicon の Mac で実行してください"
docker info >/dev/null || fail "Docker が動いていません。Docker を起動してから実行してください"
[[ -f "$PACKAGE_ZIP" ]] || fail "$PACKAGE_ZIP がありません。先に scripts/build_windows.sh を実行してください"
[[ -x .venv/bin/python ]] || fail ".venv がありません。先に scripts/setup_mac.sh を実行してください"
LLDB_PYTHONPATH="$(xcrun lldb -P)" || fail "Xcode Command Line Tools の LLDB がありません"
if lsof -nP -iTCP:9999 -sTCP:LISTEN >/dev/null; then fail "ポート 9999 が使われています。遊んでいるゲームを終了してください"; fi

cleanup() {
    # 途中で止めたときに、この確認で始めたものを残さない
    local jobs_left
    jobs_left="$(jobs -p)"
    [[ -z "$jobs_left" ]] || kill $jobs_left 2>/dev/null || true
    docker rm -f -v "$WSL_CONTAINER" "$VM_CONTAINER" >/dev/null 2>&1 || true
    docker rmi "$GAME_IMAGE" "$WSL_IMAGE" "$VM_IMAGE" >/dev/null 2>&1 || true
}
trap cleanup EXIT

rm -rf "$WORK_DIR"
mkdir -p "$RESULT_DIR" "$WORK_DIR/context/wsl" "$WORK_DIR/input"
cp -R scripts/windows_check "$CHECK_DIR"
cp -R mapdata_for_distribute "$CHECK_DIR/stages"
echo "$APP_VERSION" > "$CHECK_DIR/VERSION"

info "配布物の中身を確かめます"
unzip -q "$PACKAGE_ZIP" -d "$WORK_DIR"
PACKAGE_DIR="$WORK_DIR/$PACKAGE_NAME"
WSL_ARCHIVE="$PACKAGE_DIR/aquadungeonc-wsl.tar.gz"
EXPECTED="$(printf '{"version": "%s", "sha256": "%s"}' "$APP_VERSION" "$(shasum -a 256 "$WSL_ARCHIVE" | cut -d ' ' -f1)")"
[[ "$(cat "$PACKAGE_DIR/package.json")" == "$EXPECTED" ]] || fail "package.json の版か SHA256 が、中身と一致しません"
for file in AquaDungeonC.bat Manage.bat launcher.ps1 README.txt; do
    cmp "packaging/windows/$file" "$PACKAGE_DIR/$file" || fail "$file が手元のファイルと違います"
done
tar -xzf "$WSL_ARCHIVE" -C "$WORK_DIR/input" opt/aquadungeon usr/local/bin/aquadungeon etc/wsl.conf etc/docker/daemon.json
rm "$WSL_ARCHIVE"
while read -r packed source; do
    cmp "$WORK_DIR/input/$packed" "$source" || fail "$packed が手元の $source と違います"
done <<'FILES'
opt/aquadungeon/docker/compose.yaml docker/compose.yaml
opt/aquadungeon/docker/compose.wsl.yaml docker/compose.wsl.yaml
opt/aquadungeon/docker/seccomp-lldb.json docker/seccomp-lldb.json
usr/local/bin/aquadungeon docker/wsl/aquadungeon
etc/wsl.conf docker/wsl/wsl.conf
etc/docker/daemon.json docker/wsl/daemon.json
FILES
mv "$WORK_DIR/input/opt/aquadungeon/game-image.tar.gz" "$WORK_DIR/input/game-image.tar.gz"

info "確認用のイメージを作ります"
docker build -q --platform linux/arm64 -f scripts/windows_check/vm.Dockerfile -t "$VM_IMAGE" scripts/windows_check >/dev/null &
VM_BUILD_JOB=$!
docker build -q --platform linux/arm64 -f docker/Dockerfile -t "$GAME_IMAGE" . >/dev/null
docker save "$GAME_IMAGE" | gzip -1 > "$WORK_DIR/context/game-image.tar.gz"
cp docker/compose.yaml docker/compose.wsl.yaml docker/seccomp-lldb.json "$WORK_DIR/context/"
cp docker/wsl/wsl.conf docker/wsl/daemon.json docker/wsl/aquadungeon "$WORK_DIR/context/wsl/"
echo "$APP_VERSION" > "$WORK_DIR/context/VERSION"
docker build -q --platform linux/arm64 -f docker/wsl/Dockerfile -t "$WSL_IMAGE" "$WORK_DIR/context" >/dev/null
wait "$VM_BUILD_JOB" || fail "仮想マシンのイメージを作れませんでした"
rm -r "$WORK_DIR/context"
docker run --rm --platform linux/arm64 -v "$CHECK_DIR:/check:ro" --entrypoint sh "$GAME_IMAGE" /check/source_hash.sh \
    > "$RESULT_DIR/arm64_source.txt"

play_on_macos() {
    local stage skip
    export LLDB_PYTHON=/usr/bin/python3 LLDB_PYTHONPATH PYTHONDONTWRITEBYTECODE=1
    for stage in mapdata_for_distribute/*/; do
        for skip in 0 1; do
            .venv/bin/python scripts/windows_check/autoplay.py "$(basename "$stage")" "$skip" \
                --root "$ROOT_DIR" --game-python "$ROOT_DIR/.venv/bin/python" --out "$RESULT_DIR/macos"
        done
    done
}

check_wsl_environment() {
    # /var/lib/docker: 中の Docker Engine が使う場所。コンテナのファイルシステムには重ねられないので、使い捨てのボリュームにする
    docker run --rm --privileged --platform linux/arm64 --name "$WSL_CONTAINER" -v /var/lib/docker \
        -v "$CHECK_DIR/wsl_env.service:/etc/systemd/system/wsl_env.service:ro" \
        -v "$CHECK_DIR:/check:ro" -v "$RESULT_DIR:/result" "$WSL_IMAGE" /sbin/init --unit=wsl_env.service
}

play_on_virtual_machine() {
    docker run --rm --platform linux/arm64 --name "$VM_CONTAINER" -v "$CHECK_DIR:/check:ro" \
        -v "$WORK_DIR/input:/input:ro" -v "$RESULT_DIR:/result" "$VM_IMAGE" sh /check/vm_run.sh
}

info "macOS・WSL 環境・x86_64 の仮想マシンで、全ステージを自動プレイします (経過: $RESULT_DIR/*.log)"
play_on_macos > "$RESULT_DIR/macos.log" 2>&1 & MACOS_JOB=$!
check_wsl_environment > "$RESULT_DIR/wsl_boot.log" 2>&1 & WSL_JOB=$!
play_on_virtual_machine > "$RESULT_DIR/x86_64.log" 2>&1 & VM_JOB=$!
STATUS=0
wait "$MACOS_JOB" || { echo "macOS 版の確認が途中で止まりました"; STATUS=1; }
wait "$WSL_JOB" || { echo "WSL 環境の確認が途中で止まりました"; STATUS=1; }
grep -E '^(合格|失敗)' "$RESULT_DIR/wsl.log" || true
wait "$VM_JOB" || { echo "仮想マシンの確認が途中で止まりました"; STATUS=1; }

info "結果"
if ! cmp -s "$RESULT_DIR/arm64_source.txt" "$RESULT_DIR/x86_64_source.txt"; then
    echo "配布する zip の中のゲームが、手元のファイルと違います。変更した後に、ビルドし直していない可能性があります"
    STATUS=1
fi
.venv/bin/python scripts/windows_check/compare.py mapdata_for_distribute "$RESULT_DIR" || STATUS=1
if [[ -f "$RESULT_DIR/screen.xwd" ]]; then
    PYGAME_HIDE_SUPPORT_PROMPT=1 .venv/bin/python scripts/windows_check/screenshot.py "$RESULT_DIR/screen.xwd" "$RESULT_DIR/screen.png" || STATUS=1
    rm "$RESULT_DIR/screen.xwd"
fi
rm -rf "$WORK_DIR/input" "$PACKAGE_DIR" "$CHECK_DIR"
[[ "$STATUS" == 0 ]] || fail "問題が見つかりました。ログ: $RESULT_DIR"
info "全て合格しました。起動した画面: $RESULT_DIR/screen.png"
echo "Windows の実機でしか確かめられないもの: ランチャー、WSL への取り込み、WSLg の画面と音、実際の速さ"
