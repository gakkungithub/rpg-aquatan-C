# Windows 版で配布する専用 WSL 環境の中身 (Debian 13 + Docker Engine + 圧縮したゲームのイメージ)。
# コンテナとしては使わず、scripts/build_windows.sh がファイル一式を tar に書き出し、Windows で wsl --import する。
# ビルドのコンテキストは、同スクリプトが必要なファイルだけを集めた build/windows/context
FROM debian:trixie-slim

ENV DEBIAN_FRONTEND=noninteractive
ADD --chmod=644 https://download.docker.com/linux/debian/gpg /etc/apt/keyrings/docker.asc
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends ca-certificates \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian trixie stable" \
        > /etc/apt/sources.list.d/docker.list \
    && apt-get update && apt-get install -y --no-install-recommends \
        # libpam-systemd がないと、WSL の起動のたびに systemd のユーザーセッションの警告が出る
        systemd systemd-sysv libpam-systemd dbus iptables procps \
        docker-ce docker-ce-cli containerd.io docker-compose-plugin \
    && rm -rf /var/lib/apt/lists/* \
    # WSL が管理するもの (ネットワーク、/tmp の WSLg のソケット) と競合するサービスを止める
    && systemctl mask systemd-resolved.service systemd-networkd.service tmp.mount \
        systemd-tmpfiles-setup.service systemd-tmpfiles-clean.service systemd-tmpfiles-clean.timer \
        systemd-tmpfiles-setup-dev.service systemd-tmpfiles-setup-dev-early.service \
    && systemctl enable docker.service containerd.service

COPY wsl/wsl.conf /etc/wsl.conf
# Docker 29 からの既定の保存方式 (containerd) は、イメージを展開前と展開後の両方で持ち、ディスクを約2倍使うので、従来の方式にする
COPY wsl/daemon.json /etc/docker/daemon.json
COPY --chmod=755 wsl/aquadungeon /usr/local/bin/aquadungeon
COPY compose.yaml compose.wsl.yaml seccomp-lldb.json /opt/aquadungeon/docker/
COPY VERSION game-image.tar.gz /opt/aquadungeon/
