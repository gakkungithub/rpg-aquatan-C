'''ゲームのレベルごとの設定 (ゲーム本体とLLDBサーバで共有する)'''
from __future__ import annotations

from typing import TypedDict


class LevelSettings(TypedDict):
    initial_hp: int  # ステージ開始時のHP
    initial_mp: int  # ステージ開始時のMP (0ならヒントを使えない)
    initial_rp: int  # ステージ開始時の巻き戻しのポイント (ゲーム開始時点への巻き戻しには使わない)
    extra_var_quiz_count: int  # 変数クイズで、通常の問題数に加えて出す問題数 (候補の数を超えては出さない)
    func_skip_refusal_rate: float  # 関数のスキップを拒否する確率の初期値 (0なら拒否しない)
    func_skip_refusal_max: int  # 1回のステージで関数のスキップを拒否する回数の上限
    loop_skip_stop_rate: float  # ループのスキップ中、繰り返しの始まりごとにスキップを止める(失敗させる)確率の初期値 (0なら止めない)
    loop_skip_stop_max: int  # ループ文の1回の実行で、スキップを止める回数の上限 (止めた1回分はプレイヤーが進める)
    decoy_treasure_rate: float  # 変数宣言の部屋 (本物の宝箱がある部屋) のうち、おとりの宝箱を1つ置く部屋の割合
    wall_decoration_rate: float  # マップの壁のうち、飾り (ジュエル・花・色違いのタイル・化石) を置く割合


MIN_LEVEL = 1
MAX_LEVEL = 3

LEVEL_SETTINGS: dict[int, LevelSettings] = {
    1: LevelSettings(initial_hp=100, initial_mp=20, initial_rp=5, extra_var_quiz_count=0, func_skip_refusal_rate=0.0, func_skip_refusal_max=0,
                     loop_skip_stop_rate=0.0, loop_skip_stop_max=0, decoy_treasure_rate=0.0, wall_decoration_rate=0.02),
    2: LevelSettings(initial_hp=50, initial_mp=7, initial_rp=3, extra_var_quiz_count=0, func_skip_refusal_rate=0.5, func_skip_refusal_max=3,
                     loop_skip_stop_rate=0.3, loop_skip_stop_max=1, decoy_treasure_rate=0.25, wall_decoration_rate=0.04),
    3: LevelSettings(initial_hp=30, initial_mp=0, initial_rp=1, extra_var_quiz_count=1, func_skip_refusal_rate=0.7, func_skip_refusal_max=5,
                     loop_skip_stop_rate=0.4, loop_skip_stop_max=2, decoy_treasure_rate=0.5, wall_decoration_rate=0.06),
}

# スキップを止める(拒否する)確率の計算に使う値。確率は、止める処理の行数・今までに止めた回数・ゲーム開始から実行した行数が
# 大きいほど下がる (止めるほどプレイ時間が延びるため。特に再帰関数)。ただし0にはせず、下限で止める
SKIP_STOP_MIN_RATE = 0.05
SKIP_STOP_DECAY_PER_STOP = 0.7  # 1回止めるごとに確率に掛ける値
SKIP_STOP_BODY_LINES_SCALE = 10  # 処理の行数がこの値のとき、確率が半分になる
SKIP_STOP_EXECUTED_LINES_SCALE = 300  # ゲーム開始から実行した行数がこの値のとき、確率が半分になる


def skip_stop_rate(initial_rate: float, body_lines: int, stop_count: int, executed_lines: int) -> float:
    '''スキップを止める確率 (initial_rate が0なら0)'''
    if initial_rate <= 0:
        return 0.0
    rate = (
        initial_rate
        * SKIP_STOP_BODY_LINES_SCALE / (SKIP_STOP_BODY_LINES_SCALE + body_lines)
        * SKIP_STOP_DECAY_PER_STOP ** stop_count
        * SKIP_STOP_EXECUTED_LINES_SCALE / (SKIP_STOP_EXECUTED_LINES_SCALE + executed_lines)
    )
    return max(rate, SKIP_STOP_MIN_RATE)


# ループのスキップを止める確率に掛ける、そのスキップで飛ばした繰り返しの回数による値 (飛ばした回数がこの値のとき半分)。
# 飛ばした回数が多いほど止まりやすくして、止まる繰り返しを後ろ寄りにする
LOOP_SKIP_STOP_SKIPPED_ITERATIONS_SCALE = 3


def loop_skip_stop_rate(initial_rate: float, body_lines: int, stop_count: int, skipped_iterations: int) -> float:
    '''ループのスキップを止める確率 (initial_rate が0なら0)。ゲーム開始から実行した行数では下げない'''
    if initial_rate <= 0:
        return 0.0
    rate = max(
        initial_rate * SKIP_STOP_BODY_LINES_SCALE / (SKIP_STOP_BODY_LINES_SCALE + body_lines) * SKIP_STOP_DECAY_PER_STOP ** stop_count,
        SKIP_STOP_MIN_RATE
    )
    return rate * skipped_iterations / (skipped_iterations + LOOP_SKIP_STOP_SKIPPED_ITERATIONS_SCALE)


# 「スキップしない」を選んだときに、ワープ装置の暴走で飛ばしたループを止める確率 (全レベル共通)。
# 飛ばした繰り返しの回数 × この値で、LOOP_JUMP_MAX_ITERATIONS 回飛ばしたら必ず止める
LOOP_JUMP_STOP_RATE_PER_ITERATION = 0.15
LOOP_JUMP_MAX_ITERATIONS = 7


def loop_jump_stop_rate(skipped_iterations: int) -> float:
    '''「スキップしない」を選んで飛ばしたループを、その繰り返しで止める確率'''
    if skipped_iterations >= LOOP_JUMP_MAX_ITERATIONS:
        return 1.0
    return min(LOOP_JUMP_STOP_RATE_PER_ITERATION * skipped_iterations, 1.0)
