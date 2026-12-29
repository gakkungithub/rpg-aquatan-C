"""自動プレイの結果を集計し、行動の順番を macOS 版と比べる (scripts/check_windows.sh が使う)。

使い方: compare.py <ステージのフォルダ> <結果のフォルダ>  (結果のフォルダの中は macos / wsl / x86_64)
"""
from __future__ import annotations

import json
import os
import sys

ENVIRONMENTS = {"macos": "macOS", "wsl": "WSL 環境 (ARM64)", "x86_64": "仮想マシン (x86_64)"}


def load(path: str) -> dict:
    if not os.path.exists(path):
        return {"error": "結果がありません", "trace": [], "server_log": ""}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main() -> None:
    stage_dir, result_dir = sys.argv[1:3]
    runs = [f"{stage}.{skip}" for stage in sorted(os.listdir(stage_dir))
            if os.path.isdir(f"{stage_dir}/{stage}") for skip in (0, 1)]
    if not runs:
        sys.exit(f"ステージがありません: {stage_dir}")
    has_problem = False
    macos = {run: load(f"{result_dir}/macos/{run}.json") for run in runs}
    for folder, label in ENVIRONMENTS.items():
        if not os.path.isdir(f"{result_dir}/{folder}"):
            print(f"{label}: 自動プレイの結果がありません")
            has_problem = True
            continue
        results = {run: load(f"{result_dir}/{folder}/{run}.json") for run in runs}
        failed = [run for run in runs if results[run]["error"]]
        different = [run for run in runs if run not in failed and not macos[run]["error"]
                     and results[run]["trace"] != macos[run]["trace"]]
        print(f"{label}: 最後まで進んだ {len(runs) - len(failed)}/{len(runs)}、macOS 版と順番が違う {len(different)}")
        for run in failed:
            print(f"  失敗 {run}: {' '.join(results[run]['error'].split())}")
        for run in different:
            print(f"  順番が違う {run}")
        has_problem = has_problem or bool(failed or different)
    sys.exit(1 if has_problem else 0)


if __name__ == "__main__":
    main()
