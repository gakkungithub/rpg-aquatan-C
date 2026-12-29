# x86_64 の仮想マシン (QEMU) を動かすための道具 (scripts/check_windows.sh が使う)。
# Mac の Docker の x86_64 エミュレーションでは ptrace が働かず、LLDB がブレークポイントで止まれないので、カーネルごと動かす。
FROM debian:trixie-slim

ENV DEBIAN_FRONTEND=noninteractive
RUN dpkg --add-architecture amd64 && apt-get update && apt-get install -y --no-install-recommends \
        qemu-system-x86 seabios e2fsprogs cpio kmod xz-utils skopeo umoci \
    && mkdir /vm && cd /vm \
    && kernel="$(apt-cache depends linux-image-cloud-amd64:amd64 | awk '/Depends: linux-image/ {print $2; exit}')" \
    && apt-get download "${kernel%:amd64}:amd64" busybox-static:amd64 \
    && dpkg-deb -x linux-image-*.deb kernel && dpkg-deb -x busybox-static_*.deb busybox \
    && rm -rf ./*.deb /var/lib/apt/lists/*

COPY vm_initrd.sh /vm/
# 起動直後のディスク (initrd) には、本体のディスクを読むためのモジュールだけを入れる
RUN set -eu; cd /vm; release="$(ls kernel/usr/lib/modules)"; \
    mkdir -p modules/lib initrd/bin initrd/modules initrd/proc initrd/sys initrd/dev initrd/root; \
    mv kernel/usr/lib/modules modules/lib/modules; depmod -b modules "$release"; \
    for name in virtio_pci virtio_blk ext4; do \
        modprobe -d modules -S "$release" --show-depends "$name" | awk '/^insmod/ {print $2}'; \
    done | awk '!seen[$0]++' > module_files; \
    number=100; while read -r file; do \
        number=$((number + 1)); target="initrd/modules/$number-$(basename "$file" .xz)"; \
        case "$file" in *.xz) xz -dc "$file" > "$target" ;; *) cp "$file" "$target" ;; esac; \
    done < module_files; \
    cp "$(find busybox -path '*bin/busybox' -type f | head -1)" initrd/bin/busybox; \
    install -m 755 vm_initrd.sh initrd/init; \
    (cd initrd && find . | cpio -o -H newc | gzip) > initrd.gz; \
    cp kernel/boot/vmlinuz-* vmlinuz; rm -rf kernel modules busybox initrd
