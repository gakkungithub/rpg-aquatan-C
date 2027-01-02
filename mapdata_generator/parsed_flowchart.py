"""マップ生成の 2 段階 (解析 → 配置) の間で、解析結果を保存・読み込みする

解析 (parse.py の AST2Flowchart) には libclang と graphviz が必要なので、配布版のアプリではビルド時に済ませておく
(scripts/prebuild_maps.py)。アプリはプレイ時に配置 (generate_bit_map.py の BitMapGenerator) だけを行い、
遊ぶたびに異なるマップを作る。配置は解析結果と <stage>.dot だけで動く (pydot は .dot を読むだけで dot コマンドは使わない)。
"""
from __future__ import annotations
import pickle
from typing import Any

# AST2Flowchart の属性のうち BitMapGenerator に渡すもの (引数の順番どおり)
PARSED_ATTRS = (
    "func_info_dict",
    "gvar_info",
    "var_info",
    "expr_node_info",
    "room_size_info",
    "gotoRoom_list",
    "execution_info",
    "line_info_dict",
)
PARSED_SUFFIX = "_parsed.pickle"


def save_parsed(ast_to_flowchart: Any, path: str) -> None:
    with open(path, "wb") as f:
        pickle.dump({name: getattr(ast_to_flowchart, name) for name in PARSED_ATTRS}, f)


def load_parsed(path: str) -> dict[str, Any]:
    # 読み込むのはアプリに同梱した (ビルド時に自分で作った) ファイルだけ
    with open(path, "rb") as f:
        return pickle.load(f)


def generate_map(program_name: str, parsed: dict[str, Any], is_english: bool, is_universal: bool, level: int, save_image: bool = True) -> None:
    """解析結果から部屋・通路・イベントを配置し、マップデータを書き出す (出力先は generate_bit_map.DATA_DIR)"""
    from generate_bit_map import BitMapGenerator
    from rpg_aquatan_utils.types.level_settings import LEVEL_SETTINGS
    BitMapGenerator(
        program_name,
        *(parsed[name] for name in PARSED_ATTRS),
        is_english,
        is_universal,
        LEVEL_SETTINGS[level]["wall_decoration_rate"],
        save_image=save_image,
    ).start_tracking()
