# C言語プログラムダンジョンを Linux で動かすイメージ (Windows では Docker Desktop で動かす)。
# ゲーム本体・マップ生成部・LLDB サーバの3つをこのコンテナの中で動かす。
# Debian 13 (trixie) は python3 が 3.13 で、python3-lldb も同じ Python 用なので、ゲームとサーバで同じ Python を使える。
FROM debian:trixie-slim

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        # ゲーム本体・マップ生成部 (.venv) と LLDB サーバ。
        # `lldb-19 -P` のモジュールは liblldb.so へのリンクで、そのファイルは liblldb-19-dev にしか含まれない
        python3 python3-venv python3-lldb-19 lldb-19 liblldb-19-dev \
        # ステージの開始時に使う外部ツール (clang・clang-format・dot)。gcc は clang がリンクに使う
        clang gcc libc6-dev clang-format graphviz \
        # pip の libclang にはない stddef.h などのコンパイラ組み込みのヘッダ
        libclang-common-19-dev \
        # pygame (SDL2) が実行時に読み込む画面・音のライブラリ
        libx11-6 libxext6 libxrender1 libxcursor1 libxi6 libxrandr2 libxss1 libxkbcommon0 \
        libwayland-client0 libwayland-cursor0 libwayland-egl1 libdecor-0-0 libgl1 libegl1 libpulse0 \
        # ブラウザで表示する場合 (CPD_DISPLAY_MODE=novnc) の仮想の画面と VNC
        xvfb x11vnc novnc websockify \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# ソースは root の持ち物にして、プレイヤー (と実行される C プログラム) からは書き換えられないようにする
COPY . /app
RUN useradd --create-home --uid 1000 player \
    && mkdir -p /data && chown player:player /data

ENV CPD_USER_DATA_DIR=/data \
    LLDB_PYTHON=/usr/bin/python3 \
    LLDB_DEBUGSERVER_PATH=/usr/lib/llvm-19/bin/lldb-server \
    CPD_CLANG_BUILTIN_INCLUDE=/usr/lib/llvm-19/lib/clang/19/include \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MPLCONFIGDIR=/tmp/matplotlib

USER player
WORKDIR /app
VOLUME ["/data"]
ENTRYPOINT ["/bin/sh", "/app/docker/entrypoint.sh"]
