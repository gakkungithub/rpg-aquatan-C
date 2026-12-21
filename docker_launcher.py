"""`simple.py --docker` の処理

Windows 用と同じ Docker の構成 (docker/compose.yaml) の Linux コンテナでゲームを起動し、
画面はブラウザ (noVNC) で表示する。Windows の実機がなくても、macOS で Linux 版の動作を確かめるために使う。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import webbrowser

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
COMPOSE_FILE = os.path.join(ROOT_DIR, "docker", "compose.yaml")
NOVNC_URL = "http://localhost:6080/vnc.html"
NOVNC_BROWSER_URL = f"{NOVNC_URL}?autoconnect=true&resize=scale"
# 初回はイメージのビルドに数分かかるので、ブラウザを開くまで長めに待つ
READY_TIMEOUT_SEC = 900
READY_POLL_SEC = 1.0
# Ctrl+C の後、docker compose がコンテナを止めて消すのを待つ時間
STOP_TIMEOUT_SEC = 30


def error(message_ja: str, message_en: str) -> None:
    print(f"[docker] {message_ja}\n[docker] {message_en}", flush=True)


def is_novnc_ready() -> bool:
    try:
        with urllib.request.urlopen(NOVNC_URL, timeout=1) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False


def wait_until_novnc_ready(process: subprocess.Popen) -> bool:
    """noVNC が応答するまで待つ (コンテナが先に終わった場合と、時間切れの場合は False)"""
    deadline = time.monotonic() + READY_TIMEOUT_SEC
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        if is_novnc_ready():
            return True
        time.sleep(READY_POLL_SEC)
    error(f"{READY_TIMEOUT_SEC} 秒待っても {NOVNC_URL} が応答しません。ブラウザで手動で開いてください。",
          f"{NOVNC_URL} did not respond within {READY_TIMEOUT_SEC} seconds. Open it in your browser manually.")
    return False


def run_in_docker() -> int:
    """コンテナでゲームを起動し、終わるまで待つ。終了コードを返す"""
    if not os.path.isfile(COMPOSE_FILE):
        error(f"{COMPOSE_FILE} が見つかりません。", f"{COMPOSE_FILE} is not found.")
        return 1
    if shutil.which("docker") is None:
        error("docker コマンドが見つかりません。Docker Desktop をインストールしてください。",
              "The docker command is not found. Install Docker Desktop.")
        return 1
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        error("Docker が起動していません。Docker Desktop を起動してから、もう一度実行してください。",
              "Docker is not running. Start Docker Desktop and run again.")
        return 1
    if is_novnc_ready():
        error(f"{NOVNC_URL} は既に使われています。前に起動したコンテナを止めてから実行してください。",
              f"{NOVNC_URL} is already in use. Stop the container started before and run again.")
        return 1

    command = ["docker", "compose", "-f", COMPOSE_FILE, "run", "--rm", "--build", "--service-ports", "novnc"]
    process = subprocess.Popen(command, cwd=ROOT_DIR)
    try:
        if wait_until_novnc_ready(process):
            print(f"[docker] ブラウザで {NOVNC_BROWSER_URL} を開きます。終了するには Ctrl+C を押してください。", flush=True)
            print(f"[docker] Opening {NOVNC_BROWSER_URL} in your browser. Press Ctrl+C to quit.", flush=True)
            webbrowser.open(NOVNC_BROWSER_URL)
        return process.wait()
    except KeyboardInterrupt:
        # Ctrl+C は同じプロセスグループの docker compose にも届き、コンテナを止めて消す (--rm)
        try:
            return process.wait(timeout=STOP_TIMEOUT_SEC)
        except subprocess.TimeoutExpired:
            process.terminate()
            return process.wait()
