"""ヒントに従って1つのステージを最後まで自動で進め、結果と行動の順番を JSON に書き出す (scripts/check_windows.sh が使う)。

画面は使わず、ゲームの代わりに LLDB サーバと通信する。macOS、WSL 環境のコンテナ、x86_64 の仮想マシンで同じものを動かす。
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

PORT = 9999         # c-backdoor.py が待ち受けるポート
MAX_ACTIONS = 1500  # 同じ場所を回り続けたときに止めるための上限
# 環境ごとの行動の順番を比べられるように、サーバの乱数の種を固定して起動する
SERVER_LAUNCHER = ("import os, random, runpy, sys; random.seed(20261230); sys.argv = sys.argv[1:]; "
                   "sys.path[0] = os.path.dirname(sys.argv[0]); runpy.run_path(sys.argv[0], run_name='__main__')")
# ヒントの分岐の結果を、行動のメッセージのどの項目に入れるか
RESULT_KEYS = {"if": "true_condition_index", "switch": "true_case_index",
               "while": "condition", "do_while": "condition", "for": "condition"}
STDIN_VALUES = {"s": "abc", "c": "y"}  # scanf の変換指定ごとの入力。ほかは数値


class PlayError(Exception):
    """ステージを最後まで進められなかった"""


def game_constant(root: str, name: str):
    """simple.py の定数を読む (import すると pygame の初期化などが動くため、代入の式だけを評価する)"""
    with open(f"{root}/simple.py", encoding="utf-8") as f:
        tree = ast.parse(f.read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == name:
            return eval(compile(ast.Expression(node.value), "simple.py", "eval"), {"sys": sys})
    raise PlayError(f"{name} is not found in simple.py")


def run_tool(command: list[str], timeout: float, **kwargs) -> None:
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, **kwargs)
    if result.returncode != 0:
        raise PlayError(f"{command[0]} failed: {(result.stderr or result.stdout)[-500:]}")


def find_functions(node) -> dict[str, dict]:
    """マップデータから、関数へ遷移するときに送る情報を関数名ごとに集める"""
    functions: dict[str, dict] = {}
    if isinstance(node, dict):
        if {"name", "x", "y", "args", "line"} <= set(node):
            functions[node["name"]] = node
        children = list(node.values())
    else:
        children = node if isinstance(node, list) else []
    for child in children:
        for name, function in find_functions(child).items():
            functions.setdefault(name, function)
    return functions


class ServerConnection:
    def __init__(self, server: subprocess.Popen, timeout: float):
        self.buffer = ""
        deadline = time.monotonic() + timeout
        while True:
            try:
                self.socket = socket.create_connection(("localhost", PORT), timeout=timeout)
                return
            except OSError as e:
                if server.poll() is not None or time.monotonic() > deadline:
                    raise PlayError(f"could not connect to the server: {e!r}") from e
                time.sleep(0.1)

    def send(self, message: dict) -> None:
        self.socket.sendall((json.dumps(message) + "\n").encode())

    def receive(self) -> dict:
        while True:
            try:
                message, end = json.JSONDecoder().raw_decode(self.buffer)
                self.buffer = self.buffer[end:].lstrip()
                return message
            except json.JSONDecodeError:
                data = self.socket.recv(65536)
                if not data:
                    raise PlayError("disconnected from the server") from None
                self.buffer += data.decode()


def action_from_hint(hint: dict, trace: list[str]) -> dict:
    if hint["kind"] == "item":
        trace.append(f"item:{hint['item']['line']}:{hint['item']['name']}")
        return {"item": hint["item"], "start": 0, "end": 99999}
    if hint["kind"] == "stdin":
        trace.append("stdin")
        conversions = re.findall(r"%[\d.*hl]*([a-zA-Z])", hint["scanf_format"])
        return {"stdin": " ".join(STDIN_VALUES.get(c, "7") for c in conversions) + "\n"}
    trace.append(f"{hint['type']}:{hint['line']}")
    execution_info = {"type": hint["type"], "line": hint["line"]}
    if hint["type"] in RESULT_KEYS:
        execution_info[RESULT_KEYS[hint["type"]]] = hint.get("result", -1 if hint["type"] == "if" else None)
    if hint["type"] == "if":
        execution_info["condition_line"] = hint["line"]
    return {"execution_info": execution_info}


def play(connection: ServerConnection, functions: dict[str, dict], skip: bool, trace: list[str]) -> None:
    message = connection.receive()
    for _ in range(MAX_ACTIONS):
        if message["status"] in ("error", "ng"):
            raise PlayError(f"{message['status']}: {message.get('message')}")
        if message.get("is_finished"):
            return
        if "func_skip_index" in message:
            name = message["skip_bonus_target"]["func"]
            trace.append(f"call:{name}")
            if skip:
                action = {"skip": True}
            elif name in functions:
                action = {"skip": False, "func_warp": functions[name]}
            else:
                raise PlayError(f"the function {name} is not in the map data")
        elif "loop_skip" in message:
            action = {"skip": skip}
        else:
            connection.send({"hint_request": True})
            response = connection.receive()
            if response["status"] == "error":
                message = response
                continue
            if response.get("hint") is None:
                raise PlayError("the server gave no hint")
            action = action_from_hint(response["hint"], trace)
        connection.send(action)
        message = connection.receive()
    raise PlayError(f"not finished after {MAX_ACTIONS} actions")


def play_stage(args: argparse.Namespace, work_dir: str, trace: list[str]) -> None:
    data_dir, debuggee_dir = f"{work_dir}/mapdata", f"{work_dir}/work"
    os.makedirs(debuggee_dir)
    shutil.copytree(f"{args.root}/mapdata_for_distribute/{args.stage}", f"{data_dir}/{args.stage}")
    program = f"{data_dir}/{args.stage}/{args.stage}"
    env = {**os.environ, "RPG_DATA_DIR": data_dir}
    # チュートリアルは、ゲームと同じく生成済みのマップデータを使う
    if not args.stage.startswith("tutorial"):
        run_tool(["clang-format", game_constant(args.root, "CLANG_FORMAT_STYLE"), "-i", f"{program}.c"], args.timeout)
        run_tool([args.game_python, "c-flowchart.py", "-p", args.stage, "-c", f"{program}.c"], args.timeout,
                 cwd=f"{args.root}/mapdata_generator", env=env)
    run_tool([*game_constant(args.root, "C_COMPILE_COMMAND"), "-o", program, f"{program}.c"], args.timeout)
    with open(f"{program}.json", encoding="utf-8") as f:
        functions = find_functions(json.load(f))

    with open(f"{work_dir}/server.log", "w", encoding="utf-8") as log:
        server = subprocess.Popen([os.environ["LLDB_PYTHON"], "-c", SERVER_LAUNCHER,
                                   f"{args.root}/debugger-C/c-backdoor.py", "--name", program],
                                  cwd=debuggee_dir, env=env, stdout=log, stderr=log)
        try:
            play(ServerConnection(server, args.timeout), functions, args.skip == 1, trace)
        finally:
            server.kill()
            server.wait()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage")
    parser.add_argument("skip", type=int, choices=(0, 1), help="1: 関数とループをスキップする")
    parser.add_argument("--root", required=True, help="ゲームのソースの場所")
    parser.add_argument("--game-python", required=True, help="マップ生成部を動かす Python")
    parser.add_argument("--out", required=True, help="結果の JSON を書き出すフォルダ")
    parser.add_argument("--timeout", type=float, default=60, help="1回の応答などを待つ秒数")
    args = parser.parse_args()
    if "LLDB_PYTHONPATH" not in os.environ:
        os.environ["LLDB_PYTHONPATH"] = subprocess.check_output(["lldb-19", "-P"], text=True).strip()

    trace: list[str] = []
    error, server_log = None, ""
    with tempfile.TemporaryDirectory(prefix="autoplay") as work_dir:
        try:
            play_stage(args, work_dir, trace)
        except (PlayError, OSError, subprocess.TimeoutExpired) as e:
            error = f"{type(e).__name__}: {e}"
            if os.path.exists(f"{work_dir}/server.log"):
                with open(f"{work_dir}/server.log", encoding="utf-8", errors="replace") as f:
                    server_log = f.read()[-3000:]
    os.makedirs(args.out, exist_ok=True)
    with open(f"{args.out}/{args.stage}.{args.skip}.json", "w", encoding="utf-8") as f:
        json.dump({"error": error, "trace": trace, "server_log": server_log}, f, ensure_ascii=False, indent=1)
    print(f"{args.stage} skip={args.skip} actions={len(trace)} {error or 'finished'}", flush=True)


if __name__ == "__main__":
    main()
