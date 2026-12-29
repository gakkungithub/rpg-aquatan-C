#!/bin/sh
# 配布用のゲームのイメージ (x86_64) の中身をディスクにして、仮想マシンで全ステージを自動プレイする (scripts/check_windows.sh が使う)。
#   /input/game-image.tar.gz: 配布する zip から取り出したイメージ、/result: 結果
set -eu

VM_TIMEOUT_SEC=1200
cd /vm
gzip -dc /input/game-image.tar.gz > image.tar
skopeo --insecure-policy copy -q docker-archive:image.tar oci:image:game
skopeo inspect --config docker-archive:image.tar --format "{{range .Config.Env}}export '{{.}}'
{{end}}" > image_env.sh
rm image.tar
umoci raw unpack --image image:game disk
rm -rf image

# 配布するイメージと、WSL 環境の確認に使ったイメージのゲームが同じかを、呼び出し元が比べる
(cd disk/app && sh /check/source_hash.sh) > /result/x86_64_source.txt

cp -r /check disk/check
cp image_env.sh disk/check/
mkdir -p disk/result
chmod 777 disk/result
mke2fs -q -t ext4 -d disk disk.img 3500M
rm -rf disk

timeout "$VM_TIMEOUT_SEC" qemu-system-x86_64 -M q35 -cpu max -accel tcg,thread=multi -smp 6 -m 4096 \
    -nographic -no-reboot -net none -kernel vmlinuz -initrd initrd.gz -append "console=ttyS0 quiet panic=-1" \
    -drive file=disk.img,if=virtio,format=raw,cache=unsafe || echo "仮想マシンが時間内に終わりませんでした"
mkdir -p /result/x86_64
e2fsck -fy disk.img >/dev/null 2>&1 || true
debugfs -R "rdump /result /tmp" disk.img 2>/dev/null
cp /tmp/result/*.json /result/x86_64/
