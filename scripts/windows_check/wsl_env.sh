#!/bin/sh
# WSL 環境のコンテナの中で、起動と制限を確かめ、全ステージを自動プレイする (scripts/check_windows.sh が使う)。
# wsl_env.service から始める。結果は /result に書き出す
set -eu

VERSION="$(cat /check/VERSION)"
TEST_IMAGE=cpd-wincheck-game:latest       # この Mac の CPU 用に作ったゲームのイメージ
GAME_IMAGE=aquadungeonc-windows:latest    # aquadungeon が読み込むイメージの名前
ARCHIVE=/opt/aquadungeon/game-image.tar.gz
DATA_DIR=/var/lib/aquadungeon/data
export COMPOSE_FILE=/opt/aquadungeon/docker/compose.yaml:/opt/aquadungeon/docker/compose.wsl.yaml

ok() { echo "合格: $*"; }
fail() { echo "失敗: $*" >&2; exit 1; }

waited=0
until docker info >/dev/null 2>&1; do
    [ "$waited" -lt 60 ] || { journalctl -u docker.service --no-pager -n 20 >&2; fail "Docker Engine が起動しません"; }
    sleep 1
    waited=$((waited + 1))
done
ok "Docker Engine の起動"

[ "$(aquadungeon version)" = "$VERSION" ] || fail "版の番号が違います: $(aquadungeon version)"
echo '{"tutorial": {"1": {"score": 3, "no_mp_clear": false}}}' > /tmp/record.json
base64 /tmp/record.json | aquadungeon import-record achievement.json
cmp -s /tmp/record.json "$DATA_DIR/achievement.json" || fail "取り込んだ記録が元と違います"
if echo x | aquadungeon import-record ../other >/dev/null 2>&1; then fail "記録ではないファイル名を受け付けました"; fi
ok "版の番号と記録の取り込み"

# 配布版と同じ名前で圧縮し直し、初回の起動 (イメージの読み込み) から確かめられるようにする
docker load -q -i "$ARCHIVE" >/dev/null
docker tag "$TEST_IMAGE" "$GAME_IMAGE"
docker save "$GAME_IMAGE" | gzip -1 > /tmp/game-image.tar.gz
mkdir -p /mnt/wslg/.X11-unix /tmp/screen
# WSLg の代わりの画面
docker run -d --rm --name screen --user 0 --entrypoint Xvfb -v /tmp/screen:/screen \
    -v /mnt/wslg/.X11-unix:/tmp/.X11-unix "$TEST_IMAGE" :0 -screen 0 1100x820x24 -nolisten tcp -ac -fbdir /screen >/dev/null
docker rmi "$GAME_IMAGE" >/dev/null
mv /tmp/game-image.tar.gz "$ARCHIVE"
sleep 2
cp /tmp/screen/Xvfb_screen0 /tmp/blank.xwd

aquadungeon start > /result/start.log 2>&1 &
waited=0
while cmp -s /tmp/screen/Xvfb_screen0 /tmp/blank.xwd; do
    [ "$waited" -lt 90 ] || { cat /result/start.log >&2; fail "ゲームの画面が出ません"; }
    sleep 1
    waited=$((waited + 1))
done
sleep 4
cp /tmp/screen/Xvfb_screen0 /result/screen.xwd
container="$(docker ps -q --filter name=wslg-run)"
[ -n "$container" ] || { cat /result/start.log >&2; fail "ゲームがすぐに終了しました"; }
[ ! -e "$ARCHIVE" ] || fail "読み込んだ後も、圧縮したイメージが残っています"
ok "初回の起動と画面の表示"

limits="$(docker inspect "$container" --format '{{.HostConfig.ReadonlyRootfs}} {{.HostConfig.NetworkMode}} {{.HostConfig.CapDrop}} {{.HostConfig.Privileged}} {{gt .HostConfig.Memory 0}} {{.HostConfig.PidsLimit}}')"
[ "$limits" = "true none [ALL] false true 256" ] || fail "コンテナの制限が想定と違います: $limits"
ok "コンテナの制限"
docker stop -t 5 "$container" >/dev/null
docker stop -t 1 screen >/dev/null

# 実際に遊ぶときと同じ制限の中で動かす。コンテナの /tmp ではプログラムを実行できないので、作業用のファイルもゲームと同じく /data に置く
for stage in /check/stages/*/; do
    for skip in 0 1; do echo "$(basename "$stage") $skip"; done
done | xargs -P 4 -L 1 sh -c '
    docker compose run --rm -T -e TMPDIR=/data -v /check:/check:ro --entrypoint python3 wslg \
        /check/autoplay.py "$0" "$1" --root /app --game-python /opt/venv/bin/python --out /data/autoplay \
        2>/tmp/compose.$0.$1.log </dev/null || cat /tmp/compose.$0.$1.log >&2'
mkdir -p /result/wsl
cp "$DATA_DIR"/autoplay/*.json /result/wsl/
