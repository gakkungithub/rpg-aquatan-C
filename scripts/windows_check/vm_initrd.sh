#!/bin/busybox sh
# 仮想マシンの起動直後に動く。本体のディスクをつなぎ、vm_guest.sh に移る
B=/bin/busybox
$B mount -t proc proc /proc
$B mount -t sysfs sys /sys
$B mount -t devtmpfs dev /dev
for module in /modules/*; do $B insmod "$module"; done
waited=0
until [ -b /dev/vda ] || [ "$waited" -ge 20 ]; do $B sleep 1; waited=$((waited + 1)); done
$B mount -t ext4 /dev/vda /root || { echo "ディスクをつなげません"; $B poweroff -f; }
for dir in proc sys dev; do $B mount --move "/$dir" "/root/$dir"; done
exec $B switch_root /root /bin/sh /check/vm_guest.sh
