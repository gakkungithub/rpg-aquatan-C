#!/bin/sh
# 仮想マシンの中の最初のプロセス。全ステージを自動プレイして電源を切る。結果は /result に残す
. /check/image_env.sh
export HOME=/home/player
mkdir -p /dev/pts /dev/shm
# LLDB は、実行するプログラムの標準入出力に疑似端末 (/dev/pts) を使う
mount -t devpts -o gid=5,mode=620,ptmxmode=666 devpts /dev/pts
for dir in /dev/shm /tmp /run; do mount -t tmpfs tmpfs "$dir"; done
chmod 1777 /tmp /dev/shm
echo "127.0.0.1 localhost" > /etc/hosts
echo "仮想マシンの起動: $(uname -m)"

for stage in /check/stages/*/; do
    for skip in 0 1; do echo "$(basename "$stage") $skip"; done
done | xargs -P 6 -L 1 unshare -n sh /check/vm_play.sh
sync
echo o > /proc/sysrq-trigger
sleep 10
