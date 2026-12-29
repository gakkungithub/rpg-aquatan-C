#!/bin/sh
# 仮想マシンの中で1つのステージを自動プレイする。サーバのポートが重ならないように、独立したネットワークの中で動かす
python3 - <<'P'
import fcntl, socket, struct
# lo を有効にする (イメージには ip コマンドがない)。0x8914: SIOCSIFFLAGS、0x41: IFF_UP | IFF_RUNNING
fcntl.ioctl(socket.socket(), 0x8914, struct.pack("16sH14s", b"lo", 0x41, b""))
P
cd /tmp
exec setpriv --reuid 1000 --regid 1000 --clear-groups python3 /check/autoplay.py "$1" "$2" \
    --root /app --game-python /opt/venv/bin/python --out /result --timeout 200 </dev/null
