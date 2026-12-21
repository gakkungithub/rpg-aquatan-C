#!/bin/sh
# コンテナの起動時に、データの準備と LLDB の設定をしてからゲームを起動する
set -eu

DATA_DIR="${CPD_USER_DATA_DIR:-/data}"

# ステージの作業用コピー (scripts/setup_mac.sh の mapdata/ と同じ役割)。
# 記録はボリュームに残るので、まだないステージだけをコピーし、遊んだステージのデータは上書きしない
mkdir -p "$DATA_DIR/mapdata"
for stage_dir in /app/mapdata_for_distribute/*/; do
    stage_name="$(basename "$stage_dir")"
    if [ ! -e "$DATA_DIR/mapdata/$stage_name" ]; then
        cp -R "$stage_dir" "$DATA_DIR/mapdata/$stage_name"
    fi
done

# LLDB サーバが読み込む LLDB の Python モジュールの場所 (simple.py の load_debugger_settings が読む)
LLDB_PYTHONPATH="$(lldb-19 -P)"
export LLDB_PYTHONPATH

if [ "${CPD_DISPLAY_MODE:-}" = "novnc" ]; then
    # 仮想の画面に描き、ブラウザ (http://localhost:6080/vnc.html) で表示する。
    # VNC はコンテナの中の localhost だけで待ち受け、外には websockify のポートだけを出す
    # 画面はステージの画面 (各ステージの .ini の [screen]) と同じ 1024x768。ウィンドウマネージャがないと、
    # ステージ選択 (800x600) の位置のまま広がって下が切れるので、ウィンドウを左上に固定する
    Xvfb :99 -screen 0 1024x768x24 -nolisten tcp >/tmp/xvfb.log 2>&1 &
    export DISPLAY=:99
    export SDL_VIDEO_WINDOW_POS=0,0
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        [ -e /tmp/.X11-unix/X99 ] && break
        sleep 0.5
    done
    # macOS の Safari は矢印キーをテンキーの矢印 (KP_Up など) として送り、ゲームが移動に使えないので、普通の矢印に置き換える。
    # NumLock がオンのテンキーの数字 (KP_2 など) は別の keysym なので置き換わらない
    x11vnc -display :99 -localhost -forever -shared -nopw -quiet -rfbport 5900 \
        -remap KP_Up-Up,KP_Down-Down,KP_Left-Left,KP_Right-Right >/tmp/x11vnc.log 2>&1 &
    websockify --web /usr/share/novnc 6080 localhost:5900 >/tmp/websockify.log 2>&1 &
    echo "ブラウザで http://localhost:6080/vnc.html を開いてください (Open http://localhost:6080/vnc.html in your browser)"
fi

cd /app
exec /opt/venv/bin/python simple.py
