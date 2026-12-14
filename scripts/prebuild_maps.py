"""配布版のアプリに同梱する、解析済みのステージを用意する。

リポジトリのルートで実行する:
    .venv/bin/python scripts/prebuild_maps.py [出力先 (既定: build/prebuilt_mapdata)]

ステージ選択画面のステージ (simple.py の StageButtonWindow.code_names) ごとに、日本語/英語の 2 通りで
C ソースを整形・解析し (libclang・graphviz が必要な段階)、<出力先>/<ja|en>/<ステージ>/ に
整形済みの C ソース・<stage>.dot・解析結果 (<stage>_parsed.pickle) を保存する。
アプリはプレイ時にこれを使って部屋の配置だけを生成する (simple.py の prepare_prebuilt_mapdata を参照)。
チュートリアルは生成済みのマップデータを <出力先>/fixed/ にコピーする。
"""
import ast
import os
import shutil
import subprocess
import sys
import tempfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_DIR = os.path.join(ROOT_DIR, "mapdata_for_distribute")
GENERATOR_DIR = os.path.join(ROOT_DIR, "mapdata_generator")
TUTORIALS = ("tutorial", "tutorial_en")
# 言語 → c-flowchart.py に渡すオプション (simple.py の prepare_prebuilt_mapdata と対応させる)。
# カラーユニバーサルデザインはプレイ時の配置で反映されるので、ここでは分けない
LANGUAGES = {"ja": [], "en": ["-e"]}
# チュートリアル (固定のマップ) でゲームが読むファイル
RUNTIME_SUFFIXES = (".c", ".json", "_expression.json", "_line.json", ".ini")
# プレイ時の配置に使うファイル (フローチャートの画像は不要)
PARSED_SUFFIXES = (".c", ".dot", "_parsed.pickle")


def read_from_simple_py() -> tuple[list[str], str]:
    """simple.py からステージ一覧と clang-format のスタイルを読み取る (二重管理を避けるため)"""
    tree = ast.parse(open(os.path.join(ROOT_DIR, "simple.py"), encoding="utf-8").read())
    stages = style = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name == "code_names":
                stages = ast.literal_eval(node.value)
            elif name == "CLANG_FORMAT_STYLE":
                style = ast.literal_eval(node.value)
    if stages is None or style is None:
        sys.exit("simple.py から code_names または CLANG_FORMAT_STYLE を読み取れませんでした")
    return stages, style


def copy_files(src_dir: str, dst_dir: str, stage: str, suffixes: tuple[str, ...]) -> None:
    os.makedirs(dst_dir, exist_ok=True)
    for suffix in suffixes:
        src = os.path.join(src_dir, stage + suffix)
        if not os.path.exists(src):
            sys.exit(f"{src} がありません")
        shutil.copy2(src, os.path.join(dst_dir, stage + suffix))


def main() -> None:
    out_dir = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT_DIR, "build", "prebuilt_mapdata"))
    stages, style = read_from_simple_py()
    if os.path.exists(out_dir):
        shutil.rmtree(out_dir)

    for tutorial in TUTORIALS:
        copy_files(os.path.join(SOURCE_DIR, tutorial), os.path.join(out_dir, "fixed", tutorial), tutorial, RUNTIME_SUFFIXES)

    for language, options in LANGUAGES.items():
        for stage in stages:
            with tempfile.TemporaryDirectory() as work_dir:
                stage_dir = os.path.join(work_dir, stage)
                os.makedirs(stage_dir)
                cfile = os.path.join(stage_dir, stage + ".c")
                shutil.copy2(os.path.join(SOURCE_DIR, stage, stage + ".c"), cfile)
                subprocess.run(["clang-format", style, "-i", cfile], check=True)
                result = subprocess.run(
                    [sys.executable, "c-flowchart.py", "-p", stage, "-c", cfile, *options, "--parse-only"],
                    cwd=GENERATOR_DIR, env=dict(os.environ, RPG_DATA_DIR=work_dir),
                    capture_output=True, text=True)
                if result.returncode != 0:
                    sys.exit(f"{stage} ({language}) の解析に失敗しました:\n{result.stderr}")
                copy_files(stage_dir, os.path.join(out_dir, language, stage), stage, PARSED_SUFFIXES)
            print(f"parsed {language}/{stage}")
    print(f"done: {out_dir}")


if __name__ == "__main__":
    main()
