#!/usr/bin/env python3
"""RPGあくあたん"""
from __future__ import annotations
import argparse
import codecs
import ctypes
import ctypes.util
import os
import subprocess
import shutil
import random
import sys
import socket
import json
import time
import traceback
import math
import re
from configparser import ConfigParser
import import_lib
import app_paths
from app_paths import resource_path
from typing import TypedDict, Literal, NamedTuple
from dataclasses import dataclass
from abc import abstractmethod

import_lib.ensure_package("pygame")

import pygame
import pygame.freetype
import pygame.gfxdraw
from pygame.locals import *

import app_icon

from rpg_aquatan_utils.types.expr_descriptions import *
from rpg_aquatan_utils.types.execution_info import *
from rpg_aquatan_utils.types.json_data_type import *
from rpg_aquatan_utils.types.level_settings import LEVEL_SETTINGS, MAX_LEVEL, MIN_LEVEL, LevelSettings

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# 書き込むデータの場所は app_paths で決める (配布版のアプリでは ~/Library/Application Support/ 以下)
DATA_DIR = app_paths.DATA_DIR
# ステージごとのクリア記録 (点数とMPを使わずにクリアしたか)
ACHIEVEMENT_FILE = app_paths.user_data_path("achievement.json")
# 以前の記録ファイル。achievement.json がまだないときに、記録を引き継ぐためにだけ読む (書き換えも削除もしない)
LEGACY_SCORE_FILE = app_paths.user_data_path("score.json")
LEGACY_NO_MP_CLEAR_FILE = app_paths.user_data_path("no_mp_clear.json")
# 配布版のアプリに同梱する、ビルド時に解析済みのステージ (scripts/prebuild_maps.py が生成する)。
# ある場合は libclang・graphviz を使う解析を行わず、プレイ時は部屋の配置だけを生成する
PREBUILT_MAPDATA_DIR = resource_path("prebuilt_mapdata")
# scripts/setup_mac.sh が書き出す、この Mac 用の LLDB サーバの設定
LOCAL_ENV_FILE = os.path.join(BASE_DIR, ".local_env")
# .local_env がない従来の環境向け (debugger-C/lldb の同梱 LLDB を使う)
DEFAULT_LLDB_PYTHON = "/opt/homebrew/opt/python@3.13/bin/python3.13"
# 文と閉じ波括弧が同じ行にあるとLLDBはその行で1回しか止まらず、void関数の終了を区別できないため、空の関数以外は1行にまとめない
CLANG_FORMAT_STYLE = "--style={BasedOnStyle: LLVM, AllowShortFunctionsOnASingleLine: Empty}"
# サーバは行情報を頼りに1行ずつ進めるので、Linux でも macOS の gcc (中身は Apple clang) と同じ行情報になるようにコンパイルする。
# 本物の gcc は do の行や中身が空の if に命令を割り当てず、return f(); の残りの処理を次の } の行に割り当てるため、サーバが行を見失う。
#   -fast-isel=false: x86_64 の clang が、次の行へ続くだけの分岐 (do の行など) を省かないようにする
#   -fno-builtin: 標準ライブラリ関数の呼び出しを別の関数 (printf を puts など) に置き換えず、ソースどおりに残す
C_COMPILE_COMMAND = (["gcc", "-g"] if sys.platform == "darwin"
                     else ["clang", "-g", "-fno-builtin", "-mllvm", "-fast-isel=false"])

FONT_DIR = "./font/"
FONT_NAME = "PixelMplus12-Bold.ttf"
ICON_DIR = "icons"  # ボタンやウィンドウに描く小さな画像
GUIDE_IMAGE_DIR = "guide_imgs"  # ポーズ画面と README の説明画像

# fpsはデフォルト
MAX_FRAME_PER_SEC = 24

GS = 32

DOWN = 0
LEFT = 1
RIGHT = 2
UP = 3
# 向きごとの1マス先への移動量
DIRECTION_DELTA: dict[int, tuple[int, int]] = {DOWN: (0, 1), LEFT: (-1, 0), RIGHT: (1, 0), UP: (0, -1)}

TRANS_COLOR = (190, 179, 145)  # マップチップの透明色

SBW_WIDTH = 800
SBW_HEIGHT = 600

MSGWND = None
DIMWND = None
STATUSWND = None
ITEMWND = None

PLAYER = None

BUTTON_WIDTH = 50
PATH = app_paths.user_data_path("foot_print.csv")

cmd = ""
mouse_down = False
# 操作方法 ("keyboard": キーボード・マウス、"touch": タッチ)。ステージ選択画面で選び、ステージ中は変えられない
# タッチを選ぶと画面上の矢印ボタンなどを表示し、キーボード・マウスを選ぶと表示しない (どちらでもキーとクリックは受け付ける)
INPUT_MODE = "keyboard"
# 遊んでいるステージのレベル (ステージ選択画面で選んだレベル。チュートリアルは常に MIN_LEVEL)
GAME_LEVEL = MIN_LEVEL
# 色覚サポート (ステージ選択画面のボタンで切り替える)。オンなら、ボタンなどの色を、どの色覚でも見分けやすい組み合わせにし、
# 色だけで見分ける表示には形の違いも付ける
COLOR_SUPPORT = False
# 色覚サポートでの警告の文字の色 (暗い背景の赤は1型の色覚では暗く見えるので、明るい橙にする)
SUPPORT_WARNING_COLOR = pygame.Color(255, 140, 90)
# 色覚サポートでのボタンの色。赤・緑・青・水色のボタンの代わりに使う (上の2つは白い文字、下の2つは黒い文字を載せる)
SUPPORT_ORANGE = (190, 70, 0)
SUPPORT_BLUE = (0, 100, 190)
SUPPORT_YELLOW = (240, 200, 60)
SUPPORT_SKY_BLUE = (110, 195, 245)


def level_settings() -> LevelSettings:
    return LEVEL_SETTINGS[GAME_LEVEL]


def statement_type_label(statement_type: str) -> str:
    """メッセージやログに出す構文の種類 (do_while を do while と書く)"""
    return statement_type.replace("_", " ")


class LogEntry(NamedTuple):
    """ログの1件"""
    line: int | None  # 関係する行番。なければ None
    text: str
    icon: pygame.Surface | None  # 行動の相手のキャラ・イベントの画像
    expr: str | None  # text に含まれる計算式。折り返しの決まりがほかの文と違う
    is_one_line: bool  # 折り返さずに1行で書くか


def manual_clear_bonus_key(manual_clear: ManualClearInfo) -> tuple[str, str, int]:
    """自力で進めたボーナスを1度だけにするための記録のキー (関数は再帰でも1度だけにするため、行は見ない)"""
    return (manual_clear["kind"], manual_clear["func"], manual_clear["line"] if manual_clear["kind"] == "loop" else 0)

def hp_warning_threshold() -> int:
    """HPの警告を出し始めるHP (このHP以下で警告する)"""
    return max(level_settings()["initial_hp"] * HP_WARNING_PERCENT // 100, DAMAGE_AMOUNT)

# ウィンドウに×ボタンがあるか (Docker のブラウザ版は、ウィンドウの枠がなく×ボタンもない)
# 説明文では、ゲームのフォントの「×」が小さくて読みにくいので、全角の「Ｘ」を使う
HAS_CLOSE_BUTTON = os.environ.get("CPD_DISPLAY_MODE") != "novnc"

LONGPRESS_EVENT = pygame.USEREVENT + 1
# 矢印キー・WASDキーまたは矢印ボタンをこの時間(ミリ秒)押し続けるとダッシュになる
DASH_HOLD_MS = 600
# キーボード・マウスでは、移動と、選択肢・巻き戻す行・ポーズ画面のページの選択に、矢印キーと WASD キーの両方を使える
# (向き 'd', 'l', 'r', 'u' → (矢印キー, 文字のキー))
MOVE_KEYS = {"d": (K_DOWN, K_s), "l": (K_LEFT, K_a), "r": (K_RIGHT, K_d), "u": (K_UP, K_w)}


def move_key_direction(key: int) -> str | None:
    """押されたキーが表す向きを返す (矢印キーと WASD キーのどちらでもなければ None)"""
    return next((direction for direction, keys in MOVE_KEYS.items() if key in keys), None)


def held_move_key_direction(allow_letter_keys: bool) -> str | None:
    """押し続けている矢印キー・WASD キーの向きを返す

    コマンドウィンドウに文字を打っている間 (allow_letter_keys が偽) と、Cmd などを押している間は、
    WASD キーを移動に使わない (矢印キーは文字の入力に使わないので、そのまま移動に使う)
    """
    pressed_keys = pygame.key.get_pressed()
    allow_letter_keys = allow_letter_keys and not (pygame.key.get_mods() & (KMOD_META | KMOD_CTRL | KMOD_ALT))
    for direction, (arrow_key, letter_key) in MOVE_KEYS.items():
        if pressed_keys[arrow_key] or (allow_letter_keys and pressed_keys[letter_key]):
            return direction
    return None
# マウスホイール1目盛り分(トラックパッドでは同じ量の2本指スクロール)でスクロールするピクセル数
WHEEL_SCROLL_PIXELS = 45
# 次に取るべき行動のヒントを得るのに消費するMP
HINT_MP_COST = 1
ROLLBACK_RP_COST = 1  # 巻き戻し1回で消費するポイント (ゲーム開始時点への巻き戻しでは消費しない)
# 巻き戻すと、巻き戻し先から今までにミスで受けたダメージをこの値で割った分 (切り捨て) を回復する
ROLLBACK_HEAL_DIVISOR = 2
# 巻き戻しの再実行の応答を待つ上限 (秒)。記録した操作を最初から実行し直すので、通常の応答より長く待つ
ROLLBACK_TIMEOUT_SEC = 120
# 巻き戻しの再実行を待つ間、画面とOSのイベントを更新する間隔 (秒)
ROLLBACK_POLL_SEC = 0.1
# 巻き戻しの再実行がこの秒数を超えたら、待っていることを画面に出す (すぐ終わるときにちらつかせないため)
ROLLBACK_WAITING_SHOW_SEC = 0.5
# HPの警告 (警告音と画面の赤み) を出し始める、初期HPに対する割合 (%)。ただし、ミス1回で0になるHPでは必ず出す
HP_WARNING_PERCENT = 30
# コマンドの候補の隠しコマンド (そのレベルで満点とMPを使わないクリアを達成したステージでだけ使える)
SECRET_COMMAND = "aaqqututna"
# 1回のミスで減るHP
DAMAGE_AMOUNT = 10
# 関数をスキップせずに自力で最後まで進めて抜けたとき、ループの1回分を自力で進め終えたときに回復するHP (初期HPを超えては回復しない)
MANUAL_CLEAR_HEAL_AMOUNT = 10
# ヒントの対象を照合するときに、分岐の結果と比べるExecutionInfoの項目 (ここにない処理は種類と行番だけで照合する)
HINT_RESULT_KEYS = {"if": "true_condition_index", "while": "condition", "do_while": "condition", "for": "condition", "switch": "true_case_index"}

@dataclass(frozen=True)
class CheckedFuncLocation:
    map_name: str
    func_name: str
    line: int
    var_name: str | None = None

@dataclass(frozen=True)
class CheckedFuncState:
    func_name: str
    return_value: str | None
    checked: bool


def copy_checked_funcs(checked_funcs: dict[CheckedFuncLocation, list[list[CheckedFuncState]]]) -> dict[CheckedFuncLocation, list[list[CheckedFuncState]]]:
    """確認済みの関数の記録を、中の一覧まで写す (記録は一覧に追加して更新するので、浅い写しでは巻き戻しの履歴と共有してしまう)"""
    return {location: [list(states) for states in layers] for location, layers in checked_funcs.items()}

# 長押し処理をするためのメソッド (200m秒後に長押しイベントをキューに追加する = キューの中の複数の処理が順に実行されていく)
def start_timer():
    pygame.time.set_timer(LONGPRESS_EVENT, 200)
def end_timer():
    pygame.time.set_timer(LONGPRESS_EVENT, 0)

class DebuggerSetupError(Exception):
    """デバッグシステムを起動する環境が整っていない (メッセージをステージ選択画面に表示する)"""

def apple_lldb_settings() -> tuple[str, str]:
    """Xcode Command Line Tools の LLDB と、それに対応する /usr/bin/python3 を使う (配布版のアプリの既定)"""
    # Command Line Tools がないと /usr/bin/python3 や gcc はインストールを促すだけなので、先に確かめる
    if subprocess.run(["xcode-select", "-p"], capture_output=True).returncode != 0:
        raise DebuggerSetupError(
            "Xcode Command Line Tools is required.\nRun \"xcode-select --install\" in Terminal, then choose the stage again." if ISENGLISH
            else "Xcode Command Line Tools が必要です。\nターミナルで「xcode-select --install」を実行してから、もう一度ステージを選んでください。")
    result = subprocess.run(["xcrun", "lldb", "-P"], capture_output=True, text=True)
    pythonpath = result.stdout.strip()
    if result.returncode != 0 or not pythonpath:
        raise DebuggerSetupError(
            f"Failed to find LLDB of Xcode Command Line Tools: {result.stderr.strip()}" if ISENGLISH
            else f"Xcode Command Line Tools の LLDB が見つかりません: {result.stderr.strip()}")
    return "/usr/bin/python3", pythonpath

def load_debugger_settings() -> tuple[str, str | None]:
    """LLDB サーバを動かす Python と LLDB の Python モジュールの場所を返す
    (環境変数 > .local_env > 配布版のアプリでは Apple の LLDB、開発時は従来の既定値)"""
    settings: dict[str, str] = {}
    if os.path.exists(LOCAL_ENV_FILE):
        with open(LOCAL_ENV_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                key, sep, value = line.partition("=")
                if sep:
                    settings[key.strip()] = value.strip()
    python = os.environ.get("LLDB_PYTHON") or settings.get("LLDB_PYTHON")
    pythonpath = os.environ.get("LLDB_PYTHONPATH") or settings.get("LLDB_PYTHONPATH")
    if python is None and pythonpath is None and app_paths.IS_FROZEN:
        return apple_lldb_settings()
    return python or DEFAULT_LLDB_PYTHON, pythonpath

class MapPreparationError(Exception):
    """配布版のアプリでマップデータを用意できなかった (メッセージをステージ選択画面に表示する)"""

def prepare_prebuilt_mapdata(stage_name: str, color_support: bool):
    """配布版のアプリで、同梱の解析結果から DATA_DIR にステージのマップデータを用意する

    チュートリアルは固定のマップデータをコピーする。他のステージは言語に合う解析結果 (C ソース・.dot・解析結果) を
    コピーしてから部屋の配置を生成するので、遊ぶたびに異なるマップになる (色覚サポートは配置の段階で反映される)
    """
    is_tutorial = stage_name in ("tutorial", "tutorial_en")
    variant = "fixed" if is_tutorial else ("en" if ISENGLISH else "ja")
    src = os.path.join(PREBUILT_MAPDATA_DIR, variant, stage_name)
    if not os.path.isdir(src):
        raise MapPreparationError(f"The map data for this stage was not found: {src}" if ISENGLISH
                                  else f"このステージのマップデータが見つかりません: {src}")
    shutil.copytree(src, os.path.join(DATA_DIR, stage_name), dirs_exist_ok=True)
    if not is_tutorial:
        generate_map_layout(stage_name, color_support)

def generate_map_layout(stage_name: str, color_support: bool):
    """解析結果から部屋・通路・イベントを配置する (マップ生成部をゲームと同じプロセスで動かす)"""
    # アプリでは sys.executable がアプリ本体なので c-flowchart.py を別プロセスで動かせない
    generator_dir = resource_path("mapdata_generator")
    if generator_dir not in sys.path:
        sys.path.insert(0, generator_dir)
    import generate_bit_map
    from parsed_flowchart import PARSED_SUFFIX, load_parsed, generate_map
    from rpg_aquatan_utils.types.map_data_generator import set_error_msg_language

    set_error_msg_language(ISENGLISH)
    generate_bit_map.DATA_DIR = DATA_DIR
    try:
        parsed = load_parsed(os.path.join(DATA_DIR, stage_name, stage_name + PARSED_SUFFIX))
        # 確認用のマップ画像は出力しない (アプリには matplotlib を入れていない)
        generate_map(stage_name, parsed, ISENGLISH, color_support, GAME_LEVEL, save_image=False)
    except SystemExit as e:
        # マップ生成部は set_sys_exit_error_msg (SystemExit) で利用者向けのメッセージを出して終了する
        raise MapPreparationError(str(e.code)) from e
    except Exception as e:
        traceback.print_exc()
        raise MapPreparationError(f"Failed to generate the map data: {e!r}" if ISENGLISH
                                  else f"マップ生成に失敗しました: {e!r}") from e

class DebuggerError(Exception):
    """デバッグシステムとの処理を続けられないエラー (ステージを終了し、メッセージをステージ選択画面に表示する)"""

def stop_server(server: subprocess.Popen, timeout: float = 3.0):
    """起動したサーバを止め、終了を確認する (終了しなければ強制終了する)"""
    if server.poll() is not None:
        return
    server.terminate()
    try:
        server.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        print("The server did not stop, so it was killed" if ISENGLISH else "サーバが終了しないため強制終了しました")
        server.kill()
        server.wait()

def quit_game(server: subprocess.Popen, mapname: str):
    """足跡ファイルに終了を記録し、サーバを止めてゲームを終了する"""
    PLAYER.fp.write(f"end, {mapname},{PLAYER.x}, {PLAYER.y}\n")
    PLAYER.fp.close()
    stop_server(server)
    sys.exit()

def update_window_caption():
    """ウィンドウ名をゲーム名と、選択中の言語の副題にする (Linux では常に英語の副題)"""
    # Windows 版 (WSLg) のタイトルバーは WSLg 側のフォントで描かれ、日本語が文字化けするので、Linux では英語にする
    pygame.display.set_caption("AquaDungeon C - Explore C Programs with Aquatan" if ISENGLISH or sys.platform == "linux"
                               else "AquaDungeon C ― あくあたんと C プログラムのダンジョン")

def show_tutorial_help():
    """チュートリアルで現在の行に対応する説明を表示する"""
    linenum = PLAYER.sender.programCodeWindow.linenum
    PLAYER.help_line_number_aquired.append(linenum)
    help_dict = PLAYER.help_dict_en if ISENGLISH else PLAYER.help_dict
    MSGWND.set('\f'.join('\n'.join(help_message_list) for help_message_list in help_dict[linenum][0]))

def scroll_offset(offset: int, d: int, view_size: int, content_size: int) -> int:
    """ドラッグ量dだけスクロールした後のオフセット (先頭側は10、末尾側は内容の端までに制限する)"""
    if d < 0 and offset + content_size > view_size:
        return max(offset + d, view_size - content_size)
    if d >= 0 and offset < 10:
        return min(offset + d, 10)
    return offset


def wheel_scroll_amount(event: pygame.event.Event) -> tuple[int, int]:
    """MOUSEWHEEL イベントを、ドラッグと同じ向き (内容が指の動きについてくる向き) の移動量 (dx, dy) に変換する

    トラックパッドの小さな動きは整数の x, y では 0 になるため、小数の precise_x, precise_y を使う。
    SDL の x は右へスクロールするときに正なので、内容を左へ動かすよう符号を反転する
    """
    return round(-event.precise_x * WHEEL_SCROLL_PIXELS), round(event.precise_y * WHEEL_SCROLL_PIXELS)


def ensure_mixer():
    """音声の出力先につながらないときは、警告を出して音なしで続ける

    pygame.init() は音声の初期化に失敗しても例外を出さず、後の pygame.mixer.Sound で落ちるため
    (Windows の WSLg では、2回目以降の起動で音声サーバにつながらないことがある)。
    """
    if pygame.mixer.get_init() is not None:
        return
    try:
        pygame.mixer.init()
        return
    except pygame.error as e:
        print(f"音声を使えないため、音なしで続けます: {e}")
        print(f"Audio is not available. Continuing without sound: {e}", flush=True)
    os.environ["SDL_AUDIODRIVER"] = "dummy"
    pygame.mixer.init()


def disable_close_shortcut():
    """macOS で、SDL が作るメニューの Close から Cmd+W の割り当てを外す

    「w」は移動のキーなので、Cmd と一緒に押し間違えただけでゲームが終わらないようにする
    (メニューの割り当ては pygame から変えられず、イベントでは閉じるボタンと見分けられないので、AppKit を直接呼ぶ)
    """
    if sys.platform != "darwin" or pygame.display.get_driver() != "cocoa":
        return
    objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
    objc.objc_getClass.restype = objc.sel_registerName.restype = ctypes.c_void_p
    objc.objc_getClass.argtypes = objc.sel_registerName.argtypes = [ctypes.c_char_p]

    def send(receiver, selector: str, *args, restype=ctypes.c_void_p, argtypes=()):
        method = ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)(("objc_msgSend", objc))
        return method(receiver, objc.sel_registerName(selector.encode()), *args)

    def ns_string(text: str):
        return send(objc.objc_getClass(b"NSString"), "stringWithUTF8String:", text.encode(), argtypes=(ctypes.c_char_p,))

    menu = send(send(objc.objc_getClass(b"NSApplication"), "sharedApplication"), "windowsMenu")
    if not menu:
        return
    for i in range(send(menu, "numberOfItems", restype=ctypes.c_long)):
        item = send(menu, "itemAtIndex:", i, argtypes=(ctypes.c_long,))
        if send(send(item, "keyEquivalent"), "UTF8String", restype=ctypes.c_char_p) == b"w":
            send(item, "setKeyEquivalent:", ns_string(""), argtypes=(ctypes.c_void_p,))


def main():
    """Main"""
    global MSGWND, PLAYER, DIMWND, STATUSWND, ITEMWND, ISENGLISH, SMANAGER, cmd, INPUT_MODE, GAME_LEVEL, COLOR_SUPPORT
    global SCR_RECT, SCR_WIDTH, SCR_HEIGHT, MIN_MAP_SIZE, TXTBOX_HEIGHT

    app_paths.ensure_user_dirs()
    pygame.init()
    ensure_mixer()
    # ウィンドウと Dock のアイコン (開発時に Python のアイコンが出ないようにする。アプリでは Info.plist のアイコンも使われる)。
    # Dock は渡した画像をそのまま描くので、アプリのアイコンと同じく余白を付ける (四隅まで描いた不透明な絵なら角も丸める)
    pygame.display.set_icon(app_icon.make_app_icon(resource_path(os.path.join("packaging", "app_icon.png"))))
    SMANAGER = SoundManager()

    error_message_list: list[str] = []
    is_debugger_error = False  # error_message_list がデバッグシステムのエラーか (False ならマップ生成のエラー)
    # ゲーム終了後にステージ選択画面へ戻っても、選択中の言語と色覚サポートの設定を維持する
    ISENGLISH = False
    color_support = False
    game_level = MIN_LEVEL  # ステージ選択画面で選んだレベル
    # 初めて遊ぶ人へのチュートリアルの案内は、起動中に1回だけ出す
    # (途中でやめて戻ったときや、エラーでチュートリアルを始められないときに、何度も出して先に進めなくしないため)
    is_first_guide_checked = False
    while True:
        screen = pygame.display.set_mode((SBW_WIDTH, SBW_HEIGHT), DOUBLEBUF | HWSURFACE)
        update_window_caption()
        disable_close_shortcut()
        # 文字の入力はキーの番号から作り (CommandWindow.read_input)、SDL の文字入力 (TEXTINPUT) を使わない。
        # 有効のままだと macOS の入力メソッドとつながり、処理で止まっている間に連絡に失敗したログ (IMKCFRunLoopWakeUpReliable) が出るので止める
        pygame.key.stop_text_input()

        SBWND = StageButtonWindow(error_message_list, is_debugger_error, color_support, game_level)
        SBWND.show()
        # foot_print.csv はステージに入っただけで作られるので、何かをクリアした記録 (チュートリアルを含む) の有無で判定する
        if not is_first_guide_checked:
            is_first_guide_checked = True
            if not SBWND.achievements:
                SBWND.first_guide.show()
        SBWND.draw(screen)
        pygame.display.update()

        # region ステージ選択メニュー
        stage_name: str | None = None
        button_name = None
        sbw_scroll_mouse_pos = None
        mouse_down = False
        scroll_start = False
        # レベル選択のキャラを動かすため、入力がなくても毎フレーム描き直す
        stage_select_clock = pygame.time.Clock()

        try:
            SMANAGER.play_bgm("stage_button_window", 0.7)

            while stage_name is None:
                for event in pygame.event.get():
                    if event.type == QUIT:
                        print("Game was terminated" if ISENGLISH else "ゲームを終了しました")
                        sys.exit()
                    track_mouse_press(event)

                    # エラーダイアログ表示中はダイアログのみ操作可能にし、ステージ選択の入力は受け付けない
                    if SBWND.error_dialog.is_visible:
                        SBWND.error_dialog.handle_event(event)
                        continue

                    # 初めて遊ぶ人への案内の表示中も、案内の中の操作だけを受け付ける
                    if SBWND.first_guide.is_visible:
                        guide_action = SBWND.first_guide.handle_event(event)
                        if guide_action in ("japanese", "english") and ISENGLISH != (guide_action == "english"):
                            SMANAGER.play_se("button_io")
                            ISENGLISH = guide_action == "english"
                            update_window_caption()
                            SBWND.load_sb()
                        elif guide_action in ("keyboard", "touch") and guide_action != INPUT_MODE:
                            SMANAGER.play_se("button_io")
                            INPUT_MODE = guide_action
                        elif guide_action == "start":
                            stage_index = 0
                            SBWND.hide()
                            stage_name = "tutorial_en" if ISENGLISH else "tutorial"
                            break
                        continue

                    # 操作方法の選択 (k: キーボード・マウス、t: タッチ)
                    if event.type == KEYDOWN and SBWND.is_visible and event.key in (K_k, K_t):
                        new_input_mode = "keyboard" if event.key == K_k else "touch"
                        if new_input_mode != INPUT_MODE:
                            SMANAGER.play_se("button_io")
                            INPUT_MODE = new_input_mode

                    # レベルの選択 (←/→ キーと a/d キー。Cmd などを押している間は受け付けない)
                    if (event.type == KEYDOWN and SBWND.is_visible and not (event.mod & (KMOD_META | KMOD_CTRL | KMOD_ALT))
                            and (level_key_direction := move_key_direction(event.key)) in ("l", "r")):
                        if SBWND.level_window.change_level(-1 if level_key_direction == "l" else 1):
                            SMANAGER.play_se("level_down" if level_key_direction == "l" else "level_up")
                            game_level = SBWND.level_window.level
                            SBWND.load_sb()

                    # region mouse click event
                    if event.type == pygame.MOUSEBUTTONDOWN:
                        if event.button == 1 and SBWND.is_visible:
                            mouse_down = True
                            button_name = SBWND.is_clicked(event.pos)
                            sbw_scroll_mouse_pos = event.pos
                    elif event.type == pygame.MOUSEBUTTONUP:
                        if event.button == 1 and SBWND.is_visible:
                            if button_name == "color_support":
                                if SBWND.is_clicked(event.pos) ==  "color_support":
                                    SMANAGER.play_se("button_io")
                                    SBWND.color_support = not SBWND.color_support
                                    COLOR_SUPPORT = color_support = SBWND.color_support
                                    SBWND.load_sb()
                            elif button_name in ("keyboard mode", "touch mode"):
                                if SBWND.is_clicked(event.pos) == button_name and button_name != f"{INPUT_MODE} mode":
                                    SMANAGER.play_se("button_io")
                                    INPUT_MODE = "keyboard" if button_name == "keyboard mode" else "touch"
                            elif button_name in ("level left", "level right"):
                                if (SBWND.is_clicked(event.pos) == button_name
                                        and SBWND.level_window.change_level(-1 if button_name == "level left" else 1)):
                                    SMANAGER.play_se("level_down" if button_name == "level left" else "level_up")
                                    game_level = SBWND.level_window.level
                                    SBWND.load_sb()
                            elif button_name == "switch_language":
                                if SBWND.is_clicked(event.pos) == "switch_language":
                                    SMANAGER.play_se("button_io")
                                    ISENGLISH = not ISENGLISH
                                    update_window_caption()
                                    SBWND.load_sb()
                            # ステージのボタンと同じ一覧にあるので、スクロールのために動かしたときは始めない
                            elif button_name == "tutorial" and not scroll_start:
                                if SBWND.is_clicked(event.pos) == "tutorial":
                                    stage_index = 0
                                    SBWND.hide()
                                    stage_name = "tutorial_en" if ISENGLISH else "tutorial"
                            elif button_name in ("bgm slider", "se slider"):
                                SBWND.sm_window.apply_volume(button_name)
                            # button_nameがNoneなら何も実行しない (0の場合があるので、button_name is not Noneと明確にする必要がある)
                            elif button_name is not None and scroll_start == False and button_name == SBWND.is_clicked(event.pos):
                                stage_index = button_name + 1
                                SBWND.hide()
                                stage_name = SBWND.code_names[button_name]
                            elif scroll_start:
                                SMANAGER.play_se("scroll")

                            mouse_down = False
                            scroll_start = False

                    # トラックパッドの2本指スクロールまたはマウスホイールでステージ一覧をスクロールする
                    # 一覧は横にしか動かないので、縦ホイールしかないマウスでも動かせるよう縦の量も横に足す
                    elif event.type == pygame.MOUSEWHEEL and SBWND.is_visible:
                        if SBWND.stage_window.contains(pygame.mouse.get_pos()):
                            wheel_dx, wheel_dy = wheel_scroll_amount(event)
                            SBWND.stage_window.scroll(wheel_dx + wheel_dy)

                    if mouse_down and event.type == pygame.MOUSEMOTION:
                        scroll_start = True

                        if button_name in ("bgm slider", "se slider"):
                            SBWND.sm_window.drag_knob(button_name, event.pos[0])
                        else:
                            SBWND.stage_window.scroll(event.pos[0] - sbw_scroll_mouse_pos[0])
                            sbw_scroll_mouse_pos = event.pos

                SBWND.level_window.update()
                SBWND.stage_select_guide.update()
                SBWND.draw(screen)
                pygame.display.update()
                stage_select_clock.tick(MAX_FRAME_PER_SEC)
        except Exception:
            continue
        # endregion

        GAME_LEVEL = MIN_LEVEL if stage_name in ("tutorial", "tutorial_en") else game_level

        # デバッグシステムを動かせるかを先に確かめる (Command Line Tools がないと gcc がインストールを促すダイアログを出すため)
        is_debugger_error = True
        try:
            lldb_python, lldb_pythonpath = load_debugger_settings()
        except DebuggerSetupError as e:
            error_message_list = str(e).split("\n")
            continue
        if not os.path.exists(lldb_python):
            error_message_list = ([f"Python for the debugging system was not found: {lldb_python}",
                                   "Run scripts/setup_mac.sh to set up the environment."] if ISENGLISH
                                  else [f"デバッグシステム用の Python が見つかりません: {lldb_python}",
                                        "scripts/setup_mac.sh を実行して環境を整えてください。"])
            continue

        # region マップデータ生成
        is_debugger_error = False
        programpath = f"{DATA_DIR}/{stage_name}/{stage_name}"
        cfile = f"{programpath}.c"

        try:
            if os.path.isdir(PREBUILT_MAPDATA_DIR):
                # 配布版のアプリは C の解析をビルド時に済ませているので、配置だけを生成する
                prepare_prebuilt_mapdata(stage_name, SBWND.color_support)
            # チュートリアルマップは固定のマップデータを既に生成しているのでマップデータ生成システムを起動する必要はない
            elif stage_name not in ("tutorial", "tutorial_en"):
                subprocess.run(["clang-format", CLANG_FORMAT_STYLE, "-i", cfile])
                # cファイルを解析してマップデータを生成する (-u: カラーユニバーサルデザイン、-e: 英語、--level: 壁の飾りの量)
                cfcode = [sys.executable, "c-flowchart.py", "-p", stage_name, "-c", cfile, "--level", str(GAME_LEVEL)]
                if SBWND.color_support:
                    cfcode.append("-u")
                if ISENGLISH:
                    cfcode.append("-e")
                # 書き込み先を app_paths に合わせる (CPD_USER_DATA_DIR でリポジトリの外に置く場合があるため)
                generator_env = {**os.environ, "RPG_DATA_DIR": DATA_DIR}
                result = subprocess.run(cfcode, cwd=resource_path("mapdata_generator"), env=generator_env,
                                        check=True, capture_output=True, text=True)
                print(result.stdout)

            subprocess.run([*C_COMPILE_COMMAND, "-o", programpath, cfile])
        except subprocess.CalledProcessError as e:
            # ゲーム側が対応できないコードはステージ画面上に出力する
            error_message = e.stderr.removesuffix('\n')
            if not error_message:
                error_message = (f"Failed to generate the map data (exit code {e.returncode})" if ISENGLISH
                                 else f"マップ生成に失敗しました (終了コード {e.returncode})")
            error_message_list = error_message.split('\n')
            print("stdout:", e.stdout)
            print("stderr:", e.stderr)
            continue
        except MapPreparationError as e:
            error_message_list = str(e).split('\n')
            continue

        error_message_list = []
        SMANAGER.stop_bgm()
        SMANAGER.play_se("stage_entry")
        # サーバを立てる
        c_backdoor_code = [lldb_python, resource_path("debugger-C/c-backdoor.py"), "--name", programpath]
        if ISENGLISH:
            c_backdoor_code.append("--english")
        c_backdoor_code.extend(["--level", str(GAME_LEVEL)])
        server_env = os.environ.copy()
        if lldb_pythonpath:
            server_env["LLDB_PYTHONPATH"] = lldb_pythonpath
        server_env["RPG_DATA_DIR"] = DATA_DIR
        if app_paths.IS_FROZEN:
            # サーバのソースはアプリの中にあるので、__pycache__ を書き込んで署名を壊さないようにする
            server_env["PYTHONDONTWRITEBYTECODE"] = "1"
        # サーバの作業フォルダがデバッグ対象のプログラムの作業フォルダになる
        server = subprocess.Popen(c_backdoor_code, cwd=app_paths.DEBUGGEE_WORK_DIR, env=server_env)
        # endregion

        # サーバとの通信を続けられないエラーではステージを終了し、エラー内容をステージ選択画面に表示する (スコアは記録しない)
        try:
            # region マップの初期設定
            config = ConfigParser()
            config.read(f"{DATA_DIR}/{stage_name}/{stage_name}.ini")
            SCR_WIDTH = int(config.get('screen', 'width'))
            SCR_HEIGHT = int(config.get('screen', 'height'))

            SCR_RECT = pygame.Rect(0, 0, SCR_WIDTH, SCR_HEIGHT)
            TXTBOX_HEIGHT = 40
            TXTBOX_RECT = pygame.Rect(0, SCR_HEIGHT - TXTBOX_HEIGHT, SCR_WIDTH, TXTBOX_HEIGHT)

            RIGHT_WND_WIDTH = 300
            ## ミニマップの表示座標を設定する
            MIN_MAP_SIZE = 256
            MMAP_RECT = pygame.Rect(SCR_WIDTH - RIGHT_WND_WIDTH - MIN_MAP_SIZE - 20, SCR_HEIGHT - MIN_MAP_SIZE - 20, MIN_MAP_SIZE, MIN_MAP_SIZE)

            ## デバッグコードの表示座標を設定する
            MIN_CODE_SIZE_Y = 440
            MCODE_RECT = pygame.Rect(SCR_WIDTH - RIGHT_WND_WIDTH - 10, SCR_HEIGHT - MIN_CODE_SIZE_Y - 10, RIGHT_WND_WIDTH, MIN_CODE_SIZE_Y)

            screen = pygame.display.set_mode(SCR_RECT.size, DOUBLEBUF | HWSURFACE)
            pygame.key.stop_text_input()  # ウィンドウを作り直したときも止める (理由はステージ選択画面と同じ)

            PAUSEWND = PauseWindow(SCR_RECT)
            # ×ボタンでは WINDOWCLOSE の後に QUIT が届く。QUIT だけのとき (Cmd+Q やコンテナの停止) は、確認せずに終了する
            is_close_button_pressed = False
            # コマンド入力ウィンドウ
            CMNDWND = CommandWindow(TXTBOX_RECT)  # 作った時点で閉じている (hide() を呼ぶと閉じる音が鳴る)
            # endregion

            load_charachips()
            load_mapchips()

            # region キャラクターの初期設定
            init_player_chara = str(config.get("game", "player"))
            init_player_x = int(config.get("game", "player_x"))
            init_player_y = int(config.get("game", "player_y"))
            mapname = str(config.get("game", "map"))

            ## コードウィンドウを作る
            PCODEWND = ProgramCodeWindow(MCODE_RECT, mapname)
            PCODEWND.show()

            sender = EventSender(PCODEWND)

            PLAYER = Player(init_player_chara, (init_player_x, init_player_y), DOWN, sender)
            first_result = sender.receive_json()
            if "is_end" in first_result:
                quit_game(server, mapname)

            PLAYER.func = first_result["first_func"]

            ITEMWND_RECT = pygame.Rect(SCR_WIDTH - RIGHT_WND_WIDTH - 10, 10, RIGHT_WND_WIDTH, SCR_HEIGHT - MIN_CODE_SIZE_Y - 30)
            ITEMWND = ItemWindow(ITEMWND_RECT, PLAYER)
            ITEMWND.show()

            for item in items_from(first_result["gvars"]):
                PLAYER.common_itembag.add(item)

            fieldmap = Map(mapname)
            fieldmap.add_chara(PLAYER)

            # region ウィンドウの設定
            MSGWND = MessageWindow(pygame.Rect(BUTTON_WIDTH * 3 + 70 , SCR_HEIGHT // 4 * 3, SCR_WIDTH // 2 - 30, SCR_HEIGHT // 4 - 10), sender)

            if fieldmap.name in ("tutorial", "tutorial_en"):
                show_tutorial_help()

            DIMWND = DimWindow(pygame.Rect(0, 0, SCR_WIDTH, SCR_HEIGHT + TXTBOX_HEIGHT), screen)

            STATUSWND = StatusWindow(pygame.Rect(10, 10, SCR_WIDTH // 5 - 10, 100), PLAYER, stage_index)
            STATUSWND.show()

            # ミニマップを作る
            MMAPWND = MiniMapWindow(MMAP_RECT, mapname)
            MMAPWND.show()

            # コマンドの候補ウィンドウ。メッセージウィンドウと同じ場所 (左端と下端をそろえる) に出し、選んだ後のメッセージが同じ場所に続くようにする
            stage_achievement = get_achievement(SBWND.achievements, mapname, GAME_LEVEL)
            # チュートリアルの記録は、初めて遊ぶ人かの判定のためだけに残す
            is_secret_command_unlocked = (mapname not in ("tutorial", "tutorial_en")
                                          and stage_achievement["score"] == 5 and stage_achievement["no_mp_clear"])
            CMDSELWND = CommandSelectWindow(MSGWND.x, MSGWND.y + MSGWND.height, is_secret_command_unlocked)

            # 操作説明ウィンドウ
            CTRLGWND = ControllerGuideWindow(pygame.Rect(10, 120, SCR_WIDTH // 5 - 10, 150), CMNDWND, CMDSELWND)
            CTRLGWND.show()

            # 今までのアクションのログウィンドウ
            LOGWND = LogWindow(pygame.Rect(10, 280, SCR_WIDTH // 5 - 10, 370))
            LOGWND.show()

            BTNWND = ArrowButtonWindow(CMNDWND, CMDSELWND)
            # 画面上の矢印ボタンなどは、タッチを選んだときだけ表示する
            if INPUT_MODE == "touch":
                BTNWND.show()
            # タッチを選んだときにコマンドウィンドウの入力に使う画面上のキーボード。左側のウィンドウとソースコードの間 (マップの上) に置く
            OSKWND = OnScreenKeyboard(SCR_WIDTH // 5, SCR_WIDTH - RIGHT_WND_WIDTH - 10, SCR_HEIGHT - TXTBOX_HEIGHT - 4, CMNDWND)
            mouse_down = False
            # endregion

            clock = pygame.time.Clock()
            PLAYER.fp.write("start," + mapname + "," + str(PLAYER.x)+", " + str(PLAYER.y) + "\n")
            PLAYER.fp.write(f"input_mode,{INPUT_MODE}\n")
            PLAYER.fp.write(f"level,{GAME_LEVEL}\n")

            # ドラッグでスクロールしているウィンドウ (scroll_game_window の target) -> 前回のマウスの位置
            # ウィンドウが重なっていた場合は、DRAG_SCROLL_TARGETS の前にあるウィンドウをスクロールする
            drag_scroll_mouse_pos: dict[str, tuple[int, int]] = {}
            DRAG_SCROLL_TARGETS = ("program code", "item", "guide", "log", "code element")

            def run_command(command: str, parameter: str):
                """コマンドを実行する (候補ウィンドウで選んだもの、またはコマンドウィンドウに打ったもの)"""
                if command == "rollback":
                    PLAYER.request_rollback()
                # 同じマップ内の任意の座標にワープする (デバッグ用。候補ウィンドウには出さず、コマンドウィンドウもstdinの入力にしか使わないので止めている)
                # elif command == "goto":
                #     dest_x, dest_y = parameter.split(",", 1)
                #     DIMWND.show(200, 'warp')
                #     fieldmap.warp_player(mapname, int(dest_x), int(dest_y))
                #     PLAYER.fp.write(f"goto, {mapname},{PLAYER.x}, {PLAYER.y}\n")
                elif command == "stdin":
                    try:
                        sender.send_event(Game2DebuggerEvent(stdin = f"{parameter}\n"))
                        stdin_result = sender.receive_json()
                        # 形式に合わない入力 (ng) は履歴に残らないので、ログにも足さない
                        if stdin_result["status"] != "ng":
                            PLAYER.add_log(f"Input \"{parameter}\" by stdin" if ISENGLISH else f"stdinで「{parameter}」を入力", icon = Character.images[PLAYER.name][0])
                        if MSGWND.pending_skip_type is not None:
                            # スキップ中のscanfへの入力なら、応答はスキップの完了か次の入力要求になる
                            MSGWND.handle_skip_result(MSGWND.pending_skip_type, stdin_result, fieldmap, is_resumed = True)
                        else:
                            if stdin_result["status"] == "ok":
                                # 今回更新した変数以外の計算コメントは全て消去する
                                PLAYER.remove_all_itemvalue_comment()
                                PLAYER.update_item_values(stdin_result["items"])

                            MSGWND.set(stdin_result['message'])
                    except (IndexError, ValueError):
                        MSGWND.set("ERROR...")
                elif command == SECRET_COMMAND and is_secret_command_unlocked:
                    MSGWND.set("Make aquatan\nGrate Again!!!")
                else:
                    MSGWND.set("Undefined command")

            def decide_command_candidate(index: int):
                """候補ウィンドウの候補に決める。stdinは値を打つコマンドウィンドウを開き、ほかはすぐに実行する"""
                command = CMDSELWND.decide(index)
                if command == "stdin":
                    CMNDWND.show(("stdin", "stdin"))
                elif command == "close":
                    SMANAGER.play_se("command_close")
                else:
                    run_command(command, "")

            def open_command_candidates():
                # 移動の途中で開くとマスの間で止まってしまうので、マスに収まっているときだけ開く
                if not MSGWND.is_visible and not CMNDWND.is_visible and not PLAYER.moving:
                    CMDSELWND.show()

            def run_forward_action():
                """前方の扉を開けるか、キャラに話しかける (前方に何もなければ Forward ボタンは灰色で、キーでも何もしない)"""
                if PLAYER.forward_action is None:
                    return
                close_item_popups()
                if not PLAYER.unlock(fieldmap):
                    PLAYER.talk(fieldmap)

            def close_item_popups():
                """タップで出したアイテムの情報を閉じる (開いた後にプレイヤーが動く・足元や前方を調べるときに呼ぶ)"""
                ITEMWND.close_popups()

            def scroll_game_window(target: str, dx: int, dy: int):
                """ゲーム中のウィンドウを、ドラッグまたはホイールの量だけスクロールする"""
                if target == "program code":
                    PCODEWND.offset_y = scroll_offset(PCODEWND.offset_y, dy, PCODEWND.view_height, PCODEWND.maxY)
                    PCODEWND.offset_x = scroll_offset(PCODEWND.offset_x, dx, PCODEWND.view_width, PCODEWND.local_right_edge_x)
                elif target == "item":
                    ITEMWND.offset_y = scroll_offset(ITEMWND.offset_y, dy, ITEMWND.view_height, ITEMWND.local_bottom_edge_y)
                    # 横にスクロールするのは、ポインタの指す先の一覧を出している間だけ
                    if ITEMWND.SCROLL_X:
                        ITEMWND.offset_x = scroll_offset(ITEMWND.offset_x, dx, ITEMWND.view_width, ITEMWND.local_right_edge_x)
                elif target == "guide":
                    CTRLGWND.offset_y = scroll_offset(CTRLGWND.offset_y, dy, CTRLGWND.view_height, CTRLGWND.local_bottom_edge_y)
                elif target == "log":
                    LOGWND.offset_y = scroll_offset(LOGWND.offset_y, dy, LOGWND.view_height, LOGWND.local_bottom_edge_y)
                    LOGWND.offset_x = scroll_offset(LOGWND.offset_x, dx, LOGWND.view_width, LOGWND.local_right_edge_x)
                elif target == "code element":
                    crnt_codeElementWindow = PLAYER.codeElementWindow_list[PLAYER.codeElementWindow_index]
                    if dy < 0:
                        crnt_codeElementWindow.offset_y = max(crnt_codeElementWindow.offset_y+dy, crnt_codeElementWindow.initial_offset_y)
                    elif dy >= 0 and not crnt_codeElementWindow.is_bottom_edge:
                        crnt_codeElementWindow.offset_y += dy
                    if dx < 0:
                        crnt_codeElementWindow.offset_x = max(crnt_codeElementWindow.offset_x+dx, crnt_codeElementWindow.initial_offset_x)
                    elif dx >= 0 and not crnt_codeElementWindow.is_right_edge:
                        crnt_codeElementWindow.offset_x += dx

            def game_window_under_cursor(pos: tuple[int, int]) -> str | None:
                """ホイールでスクロールする、カーソルの下にあるウィンドウ (クリック時の判定と違い、状態を変えない)"""
                if PLAYER.codeElementWindow_list and not MSGWND.is_visible:
                    crnt_codeElementWindow = PLAYER.codeElementWindow_list[PLAYER.codeElementWindow_index]
                    if crnt_codeElementWindow.is_visible and crnt_codeElementWindow.contains(pos):
                        return "code element"
                for target, window in (("program code", PCODEWND), ("item", ITEMWND), ("guide", CTRLGWND), ("log", LOGWND)):
                    if window.is_visible and window.contains(pos):
                        return target
                return None

            button_name = None
            # ファイルの表示は、開いた後にプレイヤーが1マスでも動いたら閉じる (ワープなどで位置が変わったときも同じ)。
            # 足元や前方を調べたときは、それぞれのキー・ボタンの処理で閉じる
            last_player_tile = (PLAYER.x, PLAYER.y)
            while PLAYER.game_status == "playing":
                clock.tick(MAX_FRAME_PER_SEC)

                if PLAYER.status["HP"] <= 0 and not MSGWND.is_visible:
                    SMANAGER.stop_bgm()
                    SMANAGER.play_se("game_over")
                    MSGWND.set(*(("Your HP ran off,,, \nGAME OVER !!", (["Go back to the Stage-Select Menu"], 'finished')) if ISENGLISH else
                                 ("プレイヤーのライフが尽きました、、、\nGAME OVER !!", (["ステージ選択画面に戻る"], 'finished'))))

                if len(PLAYER.sender.removed_items):
                    fieldmap.restore_treasures(PLAYER.sender.removed_items)
                    PLAYER.sender.removed_items = []
                fieldmap.update_decoys(PLAYER.sender.programCodeWindow.linenum, pygame.Rect(calc_offset(PLAYER), SCR_RECT.size))

                # メッセージの表示中は、キーをメッセージを進めるのに使う
                if MSGWND.is_visible:
                    ITEMWND.is_search_focused = False
                # タッチを選んでいて文字を打つ間 (コマンドウィンドウとアイテムの検索) は、画面キーボードを出し、重なる矢印ボタンなどは隠す
                is_osk_active = INPUT_MODE == "touch" and ((CMNDWND.is_visible and not MSGWND.is_visible) or ITEMWND.is_search_focused)
                BTNWND.is_visible = INPUT_MODE == "touch" and not is_osk_active

                # 押し続けている矢印ボタンを伝え、長押しでダッシュになるようにする
                PLAYER.held_move_button = button_name if button_name in ("down", "left", "right", "up") else None
                PLAYER.is_typing = CMNDWND.is_visible or ITEMWND.is_search_focused

                # メッセージを出さない処理 (breakのワープなど) で受け取ったボーナスのメッセージは、ここで出す
                if MSGWND.bonus_messages and not MSGWND.is_visible:
                    MSGWND.set("")

                # メッセージウィンドウと候補ウィンドウの表示中は更新を中止 (候補を選ぶ矢印キーで動かないようにする)
                if not MSGWND.is_visible and not CMDSELWND.is_visible:
                    fieldmap.update()
                    # チュートリアルステージではhelp用のメッセージがあり、それを表示させる
                    if fieldmap.name in ("tutorial", "tutorial_en") and PLAYER.sender.programCodeWindow.linenum not in PLAYER.help_line_number_aquired:
                        show_tutorial_help()
                elif PLAYER.damage_motion:
                    PLAYER.update(fieldmap)

                PLAYER.update_hp_effect()
                MSGWND.update()
                if (PLAYER.x, PLAYER.y) != last_player_tile:
                    last_player_tile = (PLAYER.x, PLAYER.y)
                    close_item_popups()
                offset = calc_offset(PLAYER)
                if DIMWND.is_visible:
                    DIMWND.dim()
                    pygame.display.update()
                    continue

                fieldmap.draw(screen, offset)
                MSGWND.draw(screen)
                STATUSWND.draw(screen)

                LOGWND.draw(screen, fieldmap.name in ("tutorial", "tutorial_en"))
                ITEMWND.draw(screen)
                BTNWND.draw(screen)
                # ミニマップだけは、メッセージウィンドウと被る場所に表示されるので、メッセージウィンドウ表示中には表示しない
                if not MSGWND.is_visible:
                    MMAPWND.draw(screen, fieldmap)

                PCODEWND.draw(screen, fieldmap)

                CTRLGWND.draw(screen, bool(MSGWND.choice_messages))

                draw_string(screen, SCR_WIDTH-60, 10, f"{PLAYER.x},{PLAYER.y}", pygame.Color(255, 255, 255, 128))  # プレイヤー座標

                if not MSGWND.is_visible:
                    CMNDWND.draw(screen)
                    CMDSELWND.draw(screen)
                if is_osk_active:
                    OSKWND.draw(screen)
                # 関数名の吹き出しは操作ガイドのウィンドウなどに重なるので、最後に描く
                STATUSWND.draw_func_name_tooltip(screen)
                ITEMWND.draw_info(screen)
                ITEMWND.wand_glow.draw(screen, (PLAYER.rect.centerx - offset[0], PLAYER.rect.centery - offset[1]))

                for event in pygame.event.get():
                    track_mouse_press(event)
                    if event.type == pygame.WINDOWCLOSE:
                        is_close_button_pressed = True
                    elif event.type == QUIT:
                        if not is_close_button_pressed:
                            quit_game(server, mapname)
                        is_close_button_pressed = False
                        SMANAGER.play_se("pause_open")
                        PAUSEWND.show_quit_confirm()
                    elif event.type == KEYDOWN:
                        # タッチパネルを選んだときは、パソコンのキーボードからの入力を受け付けない (画面キーボードの入力だけを使う)
                        if INPUT_MODE == "touch" and not getattr(event, "is_on_screen_key", False):
                            continue
                        if ITEMWND.is_search_focused:
                            ITEMWND.read_search_key(event)
                            continue
                        if CMNDWND.is_visible and not MSGWND.is_visible:
                            cmd = ""
                            mouse_down = False

                            if (result := CMNDWND.read_input(screen, event)) is None:
                                continue

                            command, _, parameter = result.partition(' ')
                            if command != "":
                                run_command(command, parameter)
                            continue

                        # 候補ウィンドウの表示中は、キーを候補の選択だけに使う
                        if CMDSELWND.is_visible and not MSGWND.is_visible:
                            if move_key_direction(event.key) in ("u", "d"):
                                CMDSELWND.change_selection(-1 if move_key_direction(event.key) == "u" else 1)
                            elif event.key in (K_SPACE, K_RETURN, K_z):
                                decide_command_candidate(CMDSELWND.selecting_index)
                            elif event.key == K_c:
                                CMDSELWND.hide()
                            continue

                        if event.key == K_c:
                            open_command_candidates()
                        elif event.key == K_p:
                            SMANAGER.play_se("pause_open")
                            PAUSEWND.show()
                        elif event.key == K_m:
                            # MPを消費して次に取るべき行動のヒントを得るかを確認する
                            PLAYER.request_hint()
                        elif event.key == K_r:
                            # RPを消費して巻き戻す (ゲーム開始時点へは無償)。できないときは、ステータスのボタンと同じく何もしない
                            if PLAYER.can_use_rollback():
                                PLAYER.request_rollback()
                        elif event.key == K_f:
                            # 足元にあるのが宝箱かワープゾーンかを調べる (何もなければ Foot ボタンと同じく何もしない)
                            if not MSGWND.is_visible and PLAYER.is_foot_action_valid:
                                close_item_popups()
                                if PLAYER.search(fieldmap):
                                    continue
                        elif event.key == K_SPACE or event.key == K_RETURN or event.key == K_z:
                            # メッセージウィンドウ表示中なら次ページへ (前方は調べないので閉じない)、そうでなければドアを開けるか話す
                            if MSGWND.is_visible:
                                if not MSGWND.is_choice_by_button_only():
                                    MSGWND.next(fieldmap)
                            else:
                                run_forward_action()
                        elif move_key_direction(event.key) in ("l", "r") and bool(MSGWND.choice_messages) and not MSGWND.is_choice_by_button_only():
                            MSGWND.change_choice_message(-1 if move_key_direction(event.key) == "l" else 1)
                        elif move_key_direction(event.key) in ("d", "u") and PCODEWND.rollback_index is not None:
                            PCODEWND.select_rollback_line(-1 if move_key_direction(event.key) == "u" else 1)
                    # マウス押下時のアクション
                    elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                        # 画面キーボードの上のクリックは、キー入力だけに使う
                        if is_osk_active and OSKWND.press(event.pos):
                            continue
                        # コマンドウィンドウの「閉じる」ボタン。押した位置と離した位置の両方がボタンの上なら閉じる
                        CMNDWND.is_close_pressed = not MSGWND.is_visible and CMNDWND.is_close_button_at(event.pos)
                        if CMNDWND.is_close_pressed:
                            continue
                        # 情報のウィンドウはほかのウィンドウに重なるので、そのボタンを押したら、下のウィンドウは押さない
                        if ITEMWND.press(event.pos, not (MSGWND.is_visible or CMNDWND.is_visible or CMDSELWND.is_visible)):
                            continue
                        MSGWND.pressed_choice_index = MSGWND.choice_index_at(event.pos)
                        CMDSELWND.pressed_index = CMDSELWND.item_at(event.pos) if not MSGWND.is_visible else None
                        mouse_down = True
                        start_timer()
                        if PCODEWND.is_visible:
                            if PCODEWND.is_cursor_in_window(event.pos) == "scroll":
                                drag_scroll_mouse_pos["program code"] = event.pos
                        if ITEMWND.is_visible and ITEMWND.contains(event.pos):
                            drag_scroll_mouse_pos["item"] = event.pos
                        if CTRLGWND.is_visible:
                            if CTRLGWND.is_cursor_in_window(event.pos):
                                drag_scroll_mouse_pos["guide"] = event.pos
                        if LOGWND.is_visible:
                            if LOGWND.is_cursor_in_window(event.pos):
                                drag_scroll_mouse_pos["log"] = event.pos
                        if PLAYER.is_scrollable_code_element_window(event.pos):
                            drag_scroll_mouse_pos["code element"] = event.pos
                        if (cmd := BTNWND.is_clicked(pygame.mouse.get_pos())) is not None:
                            if CMNDWND.is_visible and cmd not in ("left", "right", "up", "down"):
                                button_name = None
                                cmd = None
                            # 候補ウィンドウの表示中は、Commandボタン (閉じる) 以外のボタンを使わない
                            if CMDSELWND.is_visible and cmd != "command":
                                button_name = None
                                cmd = None
                            if cmd not in ("action", "foot"):
                                button_name = cmd

                        # メッセージの表示中は、矢印ボタンで選択肢(←/→)と巻き戻す行(↑/↓)を選ぶ (移動には使わない)
                        if cmd in ("left", "right", "up", "down") and MSGWND.is_visible:
                            if cmd in ("left", "right") and MSGWND.choice_messages and not MSGWND.is_choice_by_button_only():
                                MSGWND.change_choice_message(-1 if cmd == "left" else 1)
                            elif cmd in ("up", "down") and PCODEWND.rollback_index is not None:
                                PCODEWND.select_rollback_line(-1 if cmd == "up" else 1)
                            cmd = ""
                            button_name = None

                    # マウスを離した時のアクション
                    elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                        if CMNDWND.is_close_pressed:
                            CMNDWND.is_close_pressed = False
                            if CMNDWND.is_close_button_at(event.pos):
                                CMNDWND.hide()
                            continue
                        ITEMWND.release(event.pos)
                        mouse_down = False

                        end_timer()

                        # 押したときと同じ選択肢の上で離したら、その選択肢に決める
                        if MSGWND.pressed_choice_index is not None and MSGWND.pressed_choice_index == MSGWND.choice_index_at(event.pos):
                            MSGWND.selecting_choice_index = MSGWND.pressed_choice_index
                            MSGWND.next(fieldmap)
                        MSGWND.pressed_choice_index = None

                        # 押したときと同じ候補の上で離したら、その候補に決める
                        if CMDSELWND.pressed_index is not None and CMDSELWND.pressed_index == CMDSELWND.item_at(event.pos) and not MSGWND.is_visible:
                            decide_command_candidate(CMDSELWND.pressed_index)
                        CMDSELWND.pressed_index = None

                        # 候補ウィンドウの表示中は、ステータスのボタンも使わない
                        if not CMDSELWND.is_visible:
                            if STATUSWND.is_hint_button_clicked(event.pos):
                                PLAYER.request_hint()
                            if STATUSWND.is_rollback_button_clicked(event.pos) and PLAYER.can_use_rollback():
                                PLAYER.request_rollback()
                        STATUSWND.handle_func_row_tap(event.pos)

                        if cmd == BTNWND.is_clicked(event.pos):
                            if cmd == "pause":
                                SMANAGER.play_se("pause_open")
                                PAUSEWND.show()
                            elif cmd == "command":
                                if CMDSELWND.is_visible:
                                    CMDSELWND.hide()
                                else:
                                    open_command_candidates()

                        drag_scroll_mouse_pos.clear()
                        button_name = None

                    # トラックパッドの2本指スクロールまたはマウスホイールで、カーソルの下のウィンドウをスクロールする
                    elif event.type == pygame.MOUSEWHEEL:
                        if (target := game_window_under_cursor(pygame.mouse.get_pos())) is not None:
                            if target == "program code":
                                # ドラッグと同じく、プレイヤーがスクロールしたら現在の行への自動スクロールを止める
                                PCODEWND.is_auto_scroll = False
                            scroll_game_window(target, *wheel_scroll_amount(event))

                    if mouse_down:
                        if event.type == pygame.MOUSEMOTION:
                            if (target := next((t for t in DRAG_SCROLL_TARGETS if t in drag_scroll_mouse_pos), None)) is not None:
                                # 操作説明のウィンドウは横にスクロールしない (scroll_game_window が dx を使わない)
                                prev_x, prev_y = drag_scroll_mouse_pos[target]
                                scroll_game_window(target, event.pos[0] - prev_x, event.pos[1] - prev_y)
                                drag_scroll_mouse_pos[target] = event.pos

                        if button_name is not None:
                            if button_name != BTNWND.is_clicked(pygame.mouse.get_pos()):
                                button_name = None
                                cmd = None
                            else:
                                cmd = button_name

                    if cmd == "foot":
                        cmd = ""
                        # 足元にあるのが宝箱かワープゾーンかを調べる (何もなければボタンは灰色で、何もしない)
                        if not MSGWND.is_visible and PLAYER.is_foot_action_valid:
                            close_item_popups()
                            PLAYER.search(fieldmap)
                    elif cmd == "action":
                        cmd = ""
                        if MSGWND.is_visible:
                            if not MSGWND.is_choice_by_button_only():
                                MSGWND.next(fieldmap)
                        else:
                            run_forward_action()

                while PAUSEWND.is_visible:
                    PAUSEWND.draw(screen)
                    pygame.display.update()
                    for event in pygame.event.get():
                        track_mouse_press(event)
                        if event.type == pygame.WINDOWCLOSE:
                            is_close_button_pressed = True
                            continue
                        if event.type == QUIT:
                            if is_close_button_pressed:
                                is_close_button_pressed = False
                                PAUSEWND.show_quit_confirm()
                                continue
                            stop_server(server)
                            print("Game was terminated" if ISENGLISH else "ゲームを終了しました")
                            sys.exit()

                        # 終了の確認を出している間は、確認の2つのボタンだけを受け付ける
                        if PAUSEWND.is_quit_confirm_visible:
                            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                                if PAUSEWND.keep_playing_button_rect.collidepoint(event.pos):
                                    SMANAGER.play_se("pause_close")
                                    PAUSEWND.is_quit_confirm_visible = False
                                    PAUSEWND.hide()
                                elif PAUSEWND.decide_quit_button_rect.collidepoint(event.pos):
                                    print("Game was terminated" if ISENGLISH else "ゲームを終了しました")
                                    quit_game(server, mapname)
                            continue

                        # キーボード・マウスを選んだときは、p でゲームに戻り (ポーズを開くキーと同じなので、押し間違えてもゲームに戻るだけ)、
                        # Q でステージ選択画面に戻る (進み具合を失うので、p とは離れたキーにして押し間違いを防ぐ)。←/→ (a/d) で操作説明のページを切り替える
                        if event.type == KEYDOWN and INPUT_MODE == "keyboard" and PAUSEWND.is_visible:
                            if event.key == K_p:
                                SMANAGER.play_se("pause_close")
                                PAUSEWND.hide()
                            elif event.key == K_q:
                                SMANAGER.play_se("pause_close")
                                PAUSEWND.hide()
                                PLAYER.game_status = "quitted"
                            elif move_key_direction(event.key) in ("l", "r"):
                                PAUSEWND.change_guide_page(-1 if move_key_direction(event.key) == "l" else 1)

                        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and PAUSEWND.is_visible:
                            if (button_name := PAUSEWND.sm_window.scroll_knob(event.pos)):
                                continue

                            if PAUSEWND.button_toGame_rect.collidepoint(event.pos):
                                SMANAGER.play_se("pause_close")
                                PAUSEWND.hide()
                            elif PAUSEWND.button_toStageSelect_rect.collidepoint(event.pos):
                                SMANAGER.play_se("pause_close")
                                PAUSEWND.hide()
                                PLAYER.game_status = "quitted"
                            elif PAUSEWND.button_quit_rect.collidepoint(event.pos):
                                SMANAGER.play_se("pause_open")
                                PAUSEWND.show_quit_confirm()
                            elif PAUSEWND.button_left.get_clicked_button_name(event.pos):
                                PAUSEWND.change_guide_page(-1)
                            elif PAUSEWND.button_right.get_clicked_button_name(event.pos):
                                PAUSEWND.change_guide_page(1)
                        elif event.type == MOUSEBUTTONUP:
                            PAUSEWND.sm_window.apply_volume(button_name)
                            button_name = None

                        if button_name in ("bgm slider", "se slider") and event.type == pygame.MOUSEMOTION:
                            PAUSEWND.sm_window.drag_knob(button_name, event.pos[0])

                    offset = calc_offset(PLAYER)
                    fieldmap.draw(screen, offset)

                pygame.display.flip()

            # チュートリアルも記録し、次の起動からは案内 (FirstGuideWindow) を出さない
            if PLAYER.game_status == "goaled":
                record_goal(SBWND.achievements, mapname, GAME_LEVEL, PLAYER.status["HP"], PLAYER.status["MP"])
        except (DebuggerError, ConnectionError, TimeoutError) as e:
            traceback.print_exc()
            if isinstance(e, ConnectionError):
                error_message = "The connection to the debugging system was lost." if ISENGLISH else "デバッグシステムとの接続が切れました。"
            else:
                error_message = str(e)
            error_message_list = error_message.split("\n")
            is_debugger_error = True
        finally:
            SMANAGER.stop_se("hp_warning")
            SMANAGER.stop_bgm()
            stop_server(server)


def draw_string(screen, x, y, string, color):
    """画面上に文字列を表示"""
    font_height = 16
    surf, rect = pygame.freetype.Font(resource_path(FONT_DIR + FONT_NAME), 18).render(string, color)
    screen.blit(surf, (x, y+(font_height-4)-rect[3]))


def read_chip_table(chip_dir: str) -> list[list[str]]:
    """画像のフォルダにある、画像とidの対応表 (<フォルダ名>.dat) を読み、コメント行を除いた各行をカンマで分割して返す"""
    with open(resource_path(os.path.join(chip_dir, f"{chip_dir}.dat")), "r", encoding="utf-8") as fp:
        return [line.rstrip().split(",") for line in fp if not line.startswith("#")]


def load_charachips():
    """キャラクターチップをロードしてCharacter.imagesに格納"""
    for data in read_chip_table("charachip"):
        Character.images[data[1]] = split_image(load_image("charachip", f"{data[1]}.png", TRANS_COLOR))


def load_mapchips():
    """マップチップをロードしてMap.imagesに格納 (画像のidの若い順に登録するので、idは配列の添字と一致する)"""
    for _, name, movable, transparent, *_ in read_chip_table("mapchip"):
        # transparent: 背景を透明にするか？
        Map.images.append(load_image("mapchip", f"{name}.png", -1 if int(transparent) == 0 else TRANS_COLOR))
        Map.movable_type.append(int(movable))

    for data in read_chip_table("backgroundchip"):
        Map.bg_images.append(pygame.transform.smoothscale(load_image("backgroundchip", f"{data[1]}.png", -1).convert_alpha(), (32, 32)))

class ItemChips():
    """アイテムの型ごとのアイコン"""
    # 配列のアイコン。名前の始まる位置がそろうように、要素の型によらず同じ大きさにする
    ARRAY_CHIP_SIZE = (40, 24)
    ARRAY_ELEMENT_MAX_SIZE = (22, 20)
    ARRAY_BRACKET_COLOR = (255, 255, 255)
    ARRAY_BRACKET_OUTLINE_COLOR = (0, 0, 0)
    ARRAY_BRACKET_ARM = 5  # [ ] の横線の長さ
    # 配列の要素数の部分。int (*)[3] は配列へのポインタなので、")" の後の [ ] は含めない
    ARRAY_SUFFIX_PATTERN = re.compile(r"(?<!\))(?:\[[^\]]*\])+")

    def __init__(self):
        self.type_modifier_UI_map: dict[str, dict[frozenset[str], pygame.Surface]] = {
            'int' : {
                frozenset() : self.load_itemChip('jewel2l-5.png'),
                frozenset(['long']) : self.load_itemChip('jewel2l-3.png'),
                frozenset(['long', 'long']) : self.load_itemChip('jewel2l-4.png'),
                frozenset(['short']) : self.load_itemChip('jewel2l-2.png'),
                frozenset(['unsigned']) : self.load_itemChip('jewel2b-5.png'),
                frozenset(['unsigned', 'long']) : self.load_itemChip('jewel2b-3.png'),
                frozenset(['unsigned', 'long', 'long']) : self.load_itemChip('jewel2b-4.png'),
                frozenset(['unsigned', 'short']) : self.load_itemChip('jewel2b-2.png'),
            },
            'char' : {frozenset() : pygame.transform.smoothscale(load_image('mapchip', 'foods-25.png'), (32,32))},
            'float' : {frozenset() : pygame.transform.smoothscale(load_image('mapchip', 'foods-35.png'), (28, 28))},
            'double' : {
                frozenset() : pygame.transform.smoothscale(load_image('mapchip', 'foods-33.png'), (24,24)),
                frozenset(['long']) : load_image('mapchip', 'foods-33.png'),
            },
            'other' : {frozenset() : self.load_itemChip('jewel2t-5.png')}
        }

        self.const_UI_map: dict[bool, pygame.Surface] = {True : pygame.transform.smoothscale(self.load_itemChip('shield.png'), (12,12)), False: None}
        # 毎フレーム使うので、型ごとに一度だけ作る
        self.chip_cache: dict[str, tuple[pygame.Surface, pygame.Surface | None]] = {}
        self.fitted_chip_cache: dict[tuple[str, int], pygame.Surface] = {}

    def load_itemChip(self, name):
        return load_image('itemchip', name)

    def get_chip(self, type_name: str) -> tuple[pygame.Surface, pygame.Surface | None]:
        """型のアイコンと、const なら鍵のアイコンを返す。配列は、要素の型のアイコンを [ ] で囲む"""
        if (chip := self.chip_cache.get(type_name)) is None:
            element_type, array_count = self.ARRAY_SUFFIX_PATTERN.subn("", type_name)
            icon, const_overlay = self.get_element_chip(element_type)
            chip = self.chip_cache[type_name] = (self.make_array_chip(icon) if array_count else icon, const_overlay)
        return chip

    @classmethod
    def is_array(cls, type_name: str) -> bool:
        return cls.ARRAY_SUFFIX_PATTERN.search(type_name) is not None

    def get_fitted_chip(self, type_name: str, size: int) -> pygame.Surface:
        """周りの余白を除き、高さ size に収まるように縮めたアイコン (const なら鍵付き)"""
        if (fitted := self.fitted_chip_cache.get((type_name, size))) is None:
            icon, const_overlay = self.get_chip(type_name)
            icon = icon.subsurface(icon.get_bounding_rect())
            width, height = icon.get_size()
            # 配列の [ ] は横に長いので、幅は高さの 1.7 倍まで使う
            scale = min(size / height, size * 1.7 / width, 1)
            fitted = pygame.transform.smoothscale(icon, (round(width * scale), round(height * scale)))
            if const_overlay is not None:
                fitted.blit(const_overlay, const_overlay.get_rect(topright=fitted.get_rect().topright))
            self.fitted_chip_cache[(type_name, size)] = fitted
        return fitted

    def make_array_chip(self, element_icon: pygame.Surface) -> pygame.Surface:
        """要素の型のアイコンを [ ] で囲んだ、配列のアイコンを作る"""
        element_icon = element_icon.subsurface(element_icon.get_bounding_rect())
        width, height = element_icon.get_size()
        max_width, max_height = self.ARRAY_ELEMENT_MAX_SIZE
        if (scale := min(max_width / width, max_height / height)) < 1:
            element_icon = pygame.transform.smoothscale(element_icon, (round(width * scale), round(height * scale)))

        chip = pygame.Surface(self.ARRAY_CHIP_SIZE, pygame.SRCALPHA)
        rect = chip.get_rect()
        chip.blit(element_icon, element_icon.get_rect(center=rect.center))
        arm, height = self.ARRAY_BRACKET_ARM, rect.height - 2
        lines = [pygame.Rect(x, 1, 2, height) for x in (1, rect.right - 3)]
        lines += [pygame.Rect(x, y, arm, 2) for x in (1, rect.right - 1 - arm) for y in (1, rect.height - 3)]
        # 値が変わった行の水色の帯の上でも見えるように、先に黒い縁を描く
        for line in lines:
            chip.fill(self.ARRAY_BRACKET_OUTLINE_COLOR, line.inflate(2, 2))
        for line in lines:
            chip.fill(self.ARRAY_BRACKET_COLOR, line)
        return chip

    def get_element_chip(self, type_name: str) -> tuple[pygame.Surface, pygame.Surface | None]:
        """配列ではない型のアイコンと、const なら鍵のアイコンを返す"""
        tokens = type_name.strip().split()

        is_const = 'const' in tokens
        tokens = [t for t in tokens if t != 'const']

        base_types = ['int', 'char', 'float', 'double', '_Bool', 'bool']

        base_type = None
        struct_type = None

        tokens_to_remove = []
        for t in tokens:
            if '*' in t and t != "FILE":
                return pygame.transform.smoothscale(self.load_itemChip('pointer.png'), (24,24)), None
            if t == "FILE":
                return pygame.transform.smoothscale(self.load_itemChip('file.png'), (48,48)), None
            if t in base_types:
                base_type = t
                tokens_to_remove.append(t)
            if 'struct' in t:
                struct_type = 'struct'

        if struct_type is not None:
            return pygame.transform.smoothscale(self.load_itemChip('struct.png'), (20,20)), self.const_UI_map[is_const]

        tokens = [t for t in tokens if t not in tokens_to_remove]

        if base_type is None:
            base_type = 'int'

        modifier_set = frozenset(tokens)

        base_icon = self.type_modifier_UI_map.get(base_type, self.type_modifier_UI_map['other']).get(modifier_set, self.type_modifier_UI_map['other'][frozenset()])
        return base_icon, self.const_UI_map[is_const]


def items_from(variable_infos: list) -> list[Item]:
    """宣言された変数の情報からアイテムを作る"""
    return [Item(info["name"], info["line"], info["declared_value"]) for info in variable_infos]


def calc_offset(p):
    """オフセット(全体マップ中の相対マップ位置)を計算する"""
    offset_x = p.rect.topleft[0] - SCR_RECT.width//2
    offset_y = p.rect.topleft[1] - SCR_RECT.height//2
    return offset_x, offset_y


def load_image(imgdir, file, colorkey=None):
    """画像をロードする"""
    file = os.path.join(imgdir, file)
    try:
        image = pygame.image.load(resource_path(file))
    except pygame.error as message:
        print("Cannot load image:", file)
        raise SystemExit(message)

    if colorkey is not None:
        if colorkey == -1:
            image = image.convert_alpha()
        else:
            image = image.convert()
            image.set_colorkey(colorkey, RLEACCEL)
    else:
        image = image.convert_alpha()

    return image


class DecoyTreasureData(TypedDict):
    """おとりの宝箱 (ステージの開始時にゲームが置く)"""
    name: str  # 宝箱に付ける、その部屋では宣言されないほかの変数の名前
    line: int  # 置いた部屋 (変数宣言の部屋) の宣言の行番 (宣言が複数行にわたるときは最初の行)
    end: int  # 宣言の最後の行
    shown_from: int  # この行から end までの間、マップに置いてよい (同じ関数の1つ前の宣言の部屋の行。なければ line)
    is_placed: bool  # マップに置いたか (マップを読み込み直したとき、画面の中でも置き直すため)
    has_entered_range: bool  # 今の行が、置いてよい期間に入ったことがあるか
    is_finished: bool  # 置いてよい期間が終わったか (終わったら、ループで同じ行に戻っても置かない)
    func: str
    x: int
    y: int
    is_opened: bool


class StageAchievement(TypedDict):
    score: int  # 最後にクリアしたときの点数 (0〜5)
    no_mp_clear: bool  # MPを使わずにクリアしたことがあるか (一度 True になったら戻さない)


# ステージ名 -> レベル -> クリア記録 (achievement.json ではレベルは文字列のキーになる)
Achievements = dict[str, dict[int, StageAchievement]]


def _read_json(path: str):
    """JSON を読む。ファイルがなければ None を返す"""
    try:
        with open(path, 'r') as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def _is_stage_achievement(record) -> bool:
    return isinstance(record, dict) and isinstance(record.get("score"), int) and isinstance(record.get("no_mp_clear"), bool)


def load_achievements() -> Achievements:
    """ステージ名 -> レベル -> クリア記録 を読む。壊れている場合は ValueError / OSError を送出する"""
    data = _read_json(ACHIEVEMENT_FILE)
    if data is not None:
        if not isinstance(data, dict):
            raise ValueError(f"{ACHIEVEMENT_FILE}: expected an object, got {type(data).__name__}")
        achievements: Achievements = {}
        for stage, records in data.items():
            # レベルを導入する前の形式 (ステージ名 -> クリア記録) は、レベル1の記録として読む
            if _is_stage_achievement(records):
                achievements[stage] = {MIN_LEVEL: records}
                continue
            if not isinstance(records, dict):
                raise ValueError(f"{ACHIEVEMENT_FILE}: invalid records for {stage}: {records!r}")
            achievements[stage] = {}
            for level, record in records.items():
                if not (level.isdigit() and _is_stage_achievement(record)):
                    raise ValueError(f"{ACHIEVEMENT_FILE}: invalid record for {stage} (level {level}): {record!r}")
                achievements[stage][int(level)] = record
        return achievements

    # achievement.json がまだなければ、以前の score.json と no_mp_clear.json からレベル1の記録として引き継ぐ (どちらもなければ記録なし)
    achievements = {}
    scores = _read_json(LEGACY_SCORE_FILE) or {}
    if not isinstance(scores, dict) or not all(isinstance(score, int) for score in scores.values()):
        raise ValueError(f"{LEGACY_SCORE_FILE}: expected an object of stage names to scores")
    no_mp_clear_stages = _read_json(LEGACY_NO_MP_CLEAR_FILE) or []
    if not isinstance(no_mp_clear_stages, list):
        raise ValueError(f"{LEGACY_NO_MP_CLEAR_FILE}: expected a list of stage names")
    for stage in set(scores) | set(no_mp_clear_stages):
        achievements[stage] = {MIN_LEVEL: StageAchievement(score=scores.get(stage, 0), no_mp_clear=stage in no_mp_clear_stages)}
    return achievements


def get_achievement(achievements: Achievements, stage: str, level: int) -> StageAchievement:
    return achievements.get(stage, {}).get(level, StageAchievement(score=0, no_mp_clear=False))


def record_goal(achievements: Achievements, stage: str, level: int, hp: int, mp: int):
    """ゴールしたステージのそのレベルの記録を更新し、achievement.json に保存する"""
    settings = LEVEL_SETTINGS[level]
    record = get_achievement(achievements, stage, level)
    # 初期HPがレベルで異なるので、初期HPに対する残りHPの割合で点数を決める
    record["score"] = max(hp * 5 // settings["initial_hp"], 1) if hp > 0 else 0
    # 点数と違い、一度取ったバッジは後のプレイの結果で消さない。
    # MPはヒントにしか使わず巻き戻しでも戻らないので、ゴール時に初期値のままならMPを使わずにクリアしたことになる
    # (初期MPが0のレベルも、MPを使わずにクリアしたことに変わりはないので対象にする)
    record["no_mp_clear"] = record["no_mp_clear"] or (hp > 0 and mp == settings["initial_mp"])
    achievements.setdefault(stage, {})[level] = record

    # 全ステージの記録が1つのファイルにあるので、書き込みの途中で終了しても壊れないよう、一時ファイルに書いてから置き換える
    tmp_path = ACHIEVEMENT_FILE + ".tmp"
    with open(tmp_path, 'w') as f:
        json.dump(achievements, f, ensure_ascii=False, indent=1)
    os.replace(tmp_path, ACHIEVEMENT_FILE)


_UI_IMAGE_CACHE: dict[str, pygame.Surface] = {}


def load_ui_image(name: str) -> pygame.Surface:
    """毎フレーム描く UI 画像を、初めて使うときに一度だけ読み込んで使い回す
    (convert_alpha は画面の設定後でないと呼べないため、モジュールの読み込み時には読まない)"""
    if name not in _UI_IMAGE_CACHE:
        _UI_IMAGE_CACHE[name] = load_image(ICON_DIR, name)
    return _UI_IMAGE_CACHE[name]


# ステータスのアイコン
STATUS_ICON_FILES = {"place": "status_place.png", "HP": "status_hp.png", "MP": "status_mp.png", "RP": "status_rp.png"}


def load_status_icon(name: Literal["place", "HP", "MP", "RP"], height: int) -> pygame.Surface:
    """ステータスのアイコンを、縦横比を保って height の高さで読み込む"""
    image = load_image(ICON_DIR, STATUS_ICON_FILES[name])
    return pygame.transform.smoothscale(image, (round(image.get_width() * height / image.get_height()), height))


# region 厚みのあるボタン
# マウスのボタン (指) を押した位置。離すと None に戻す
MOUSE_PRESS_POS: tuple[int, int] | None = None
DISABLED_BUTTON_COLOR = pygame.Color(48, 48, 58)
DISABLED_BUTTON_EDGE_COLOR = pygame.Color(85, 85, 98)


def track_mouse_press(event: pygame.event.Event):
    """押している間のボタンを沈めて描くために、押した位置を覚える (イベントを処理する全てのループで呼ぶ)"""
    global MOUSE_PRESS_POS
    if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
        MOUSE_PRESS_POS = event.pos
    elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
        MOUSE_PRESS_POS = None


def typed_char(event: pygame.event.Event) -> str | None:
    """KEYDOWN で打った半角の文字 (空白を除く)。文字のキーでないときは None"""
    if event.mod & (KMOD_CTRL | KMOD_META):
        return None
    char = getattr(event, "unicode", "")
    # 日本語入力がオンだと文字が届かないので、キーから求める。変数名に「-」はないので、そのキーは「_」とみなす
    if not (char.isascii() and char.isprintable() and char):
        char = "_" if event.key == K_MINUS else chr(event.key) if 32 < event.key < 127 else ""
    return char.strip() or None


def is_button_held(screen_rect: pygame.Rect) -> bool:
    """画面上の範囲 screen_rect のボタンを押し始めて、まだその上で押しているか"""
    return MOUSE_PRESS_POS is not None and screen_rect.collidepoint(MOUSE_PRESS_POS) and screen_rect.collidepoint(pygame.mouse.get_pos())


def raised_button_depth(height: int) -> int:
    """ボタンの高さに合わせた厚み"""
    return min(max(height // 8, 3), 6)


def draw_raised_button(surface: pygame.Surface, rect: pygame.Rect, color, is_held: bool = False, is_enabled: bool = True, radius: int = 6) -> pygame.Rect:
    """厚みのあるボタンを rect に収まるように描き、ラベルやアイコンを置く面の範囲を返す

    押している間は面を下げて少し暗くし、使えないボタンは厚みのない暗い面にする
    """
    depth = raised_button_depth(rect.height)
    face = pygame.Rect(rect.x, rect.y, rect.width, rect.height - depth)
    if not is_enabled:
        face.y += depth
        pygame.draw.rect(surface, DISABLED_BUTTON_COLOR, face, border_radius=radius)
        pygame.draw.rect(surface, DISABLED_BUTTON_EDGE_COLOR, face, 1, border_radius=radius)
        return face

    color = pygame.Color(color)
    black, white = pygame.Color(0, 0, 0), pygame.Color(255, 255, 255)
    if is_held:
        face.y += depth - 1
    side = pygame.Rect(face.x, face.y, face.width, rect.bottom - face.y)
    pygame.draw.rect(surface, color.lerp(black, 0.45), side, border_radius=radius)
    pygame.draw.rect(surface, color.lerp(black, 0.15) if is_held else color, face, border_radius=radius)
    if not is_held:
        # 面の上端の光
        pygame.draw.line(surface, color.lerp(white, 0.6), (face.left + radius, face.top + 1), (face.right - radius - 1, face.top + 1), 2 if rect.height >= 24 else 1)
    return face


def draw_raised_circle(surface: pygame.Surface, rect: pygame.Rect, color, is_held: bool = False, is_enabled: bool = True) -> tuple[int, int]:
    """丸いボタンを、draw_raised_button と同じ厚みの付け方で描き、面の中心を返す"""
    depth = min(max(rect.width // 12, 2), 5)
    radius = (rect.width - depth) // 2 - 1
    center_x, top_y = rect.centerx, rect.top + radius + 1
    color = pygame.Color(color)
    face_y = top_y + (depth if not is_enabled else depth - 1 if is_held else 0)
    if is_enabled:
        side_color = color.lerp(pygame.Color(0, 0, 0), 0.45)
        for y in range(face_y + 1, top_y + depth + 1):
            pygame.gfxdraw.filled_circle(surface, center_x, y, radius, side_color)
            pygame.gfxdraw.aacircle(surface, center_x, y, radius, side_color)
        if is_held:
            color = color.lerp(pygame.Color(0, 0, 0), 0.15)
    pygame.gfxdraw.filled_circle(surface, center_x, face_y, radius, color)
    pygame.gfxdraw.aacircle(surface, center_x, face_y, radius, color)
    return center_x, face_y
# endregion


def split_image(image):
    """128x128のキャラクターイメージを32x32の16枚のイメージに分割
    分割したイメージを格納したリストを返す"""
    image_list: list[pygame.Surface] = []
    for i in range(0, 128, GS):
        for j in range(0, 128, GS):
            surface = pygame.Surface((GS, GS))
            surface.blit(image, (0, 0), (j, i, GS, GS))
            surface.convert()
            surface.set_colorkey(surface.get_at((0, 0)), RLEACCEL)
            image_list.append(surface)
    return image_list


class Map:
    """マップオブジェクト"""
    # main()のload_mapchips()でセットされる
    images: list[pygame.Surface] = []  # マップチップ（ID->イメージ）
    bg_images: list[pygame.Surface] = []
    movable_type = []  # マップチップが移動可能か？（0:移動不可, 1:移動可）

    def __init__(self, name: str):
        self.name: str = ""
        self.row: int = -1  # 行数
        self.col: int = -1  # 列数
        self.map: list[list[int]] = []  # マップデータ（2次元リスト）
        self.charas: list[Character] = []  # マップにいるキャラクターリスト
        self.events: list[Event] = []  # マップにあるイベントリスト
        self.helps: dict[tuple[int, int], str] = {}
        self.floor: int = 0
        self.red_overlay = pygame.Surface((SCR_WIDTH, SCR_HEIGHT), pygame.SRCALPHA)
        # ダメージ・回復で一瞬差し込む色
        self.hp_flash_overlay = pygame.Surface((SCR_WIDTH, SCR_HEIGHT), pygame.SRCALPHA)
        # おとりの宝箱 (ステージの開始時に一度だけ決める。マップに置くのは、今の行で宣言する部屋のものだけ。update_decoys)
        self.decoy_data: list[DecoyTreasureData] | None = None
        # 前のフレームの画面の位置 (おとりを置くときに、ワープや巻き戻しで画面が切り替わったかを見るため)
        self.last_decoy_view_rect: pygame.Rect | None = None

        self.load_map_data(name)

    def load_new_map(self, dest_map: str):
        """dest_mapでマップを初期化"""
        self.charas = []
        self.events = []
        self.load_map_data(dest_map)

    def add_chara(self, chara):
        """キャラクターをマップに追加する"""
        self.charas.append(chara)

    def update(self):
        """マップの更新"""
        # マップにいるキャラクターの更新
        for chara in self.charas:
            chara.update(self)  # mapを渡す

    def draw(self, screen: pygame.Surface, offset: tuple[int,int]):
        """マップを描画する"""
        offset_x, offset_y = offset
        # マップの描画範囲を計算
        start_x = offset_x // GS
        end_x = start_x + SCR_RECT.width//GS + 1
        start_y = offset_y // GS
        end_y = start_y + SCR_RECT.height//GS + 1

        # マップの描画
        for y in range(start_y, end_y):
            for x in range(start_x, end_x):
                # マップの範囲外はデフォルトイメージで描画
                # この条件がないとマップの端に行くとエラー発生
                if x < 0 or y < 0 or x > self.col-1 or y > self.row-1:
                    screen.blit(self.images[self.default], (x*GS-offset_x, y*GS-offset_y))
                    continue

                if 3200 <= self.map[y][x] <= 3299:
                    screen.blit(self.images[32], (x*GS-offset_x, y*GS-offset_y))
                    screen.blit(self.bg_images[self.map[y][x] % 100], (x*GS-offset_x, y*GS-offset_y))
                elif self.map[y][x] == 16000:
                    screen.blit(self.images[160], (x*GS-offset_x, y*GS-offset_y))
                    screen.blit(self.bg_images[100], (x*GS-offset_x, y*GS-offset_y))
                elif 50300 <= self.map[y][x] <= 50399:
                    screen.blit(self.images[503], (x*GS-offset_x, y*GS-offset_y))
                    screen.blit(self.bg_images[101 + self.map[y][x] % 100], (x*GS-offset_x, y*GS-offset_y))
                else:
                    screen.blit(self.images[self.map[y][x]], (x*GS-offset_x, y*GS-offset_y))

        # チュートリアルの次の行動の対象と、MPを消費して得たヒントの対象を点滅させる
        is_visible = (pygame.time.get_ticks() // 300) % 5 != 0
        tutorial_help_pos = None
        if self.name in ("tutorial", "tutorial_en") and PLAYER.sender.programCodeWindow.linenum in PLAYER.help_dict:
            tutorial_help_pos = PLAYER.help_dict[PLAYER.sender.programCodeWindow.linenum][2]

        def is_hidden_by_blink(target: Character | Event) -> bool:
            return not is_visible and (target.pos() == tutorial_help_pos or any(target is hint_target for hint_target in PLAYER.hint_targets))

        # このマップにあるイベントを描画
        for event in self.events:
            if not is_hidden_by_blink(event):
                event.draw(screen, offset)
        # このマップにいるキャラクターを描画
        for chara in self.charas:
            if isinstance(chara, Player) or not is_hidden_by_blink(chara):
                chara.draw(screen, offset)

        # 条件・関数ウィンドウはイベント・キャラクターより上に描画したいので、上のループの後に描画する
        if len(PLAYER.codeElementWindow_list):
            PLAYER.codeElementWindow_list[PLAYER.codeElementWindow_index].draw(screen)

        if PLAYER.status["HP"] <= (threshold := hp_warning_threshold()):
            # 警告を出し始めるHPで薄く、0に近づくほど濃くする
            self.red_overlay.fill((255, 0, 0, 110 - max(PLAYER.status["HP"], 0) * 90 // threshold))
            screen.blit(self.red_overlay, (0, 0))

        if PLAYER.hp_effect_frames > 0:
            # 透けるように薄い色を差し込み、演出の終わりに向けてさらに薄くする
            alpha = Player.HP_FLASH_MAX_ALPHA * PLAYER.hp_effect_frames // Player.HP_EFFECT_FRAMES
            self.hp_flash_overlay.fill((*PLAYER.hp_flash_color, alpha))
            screen.blit(self.hp_flash_overlay, (0, 0))

    @staticmethod
    def is_decorated_wall(chip: int) -> bool:
        """飾り(ジュエル・花・化石)を重ねた壁か？ (番号が movable_type の範囲外なので、参照する前に除く)"""
        return 3200 <= chip <= 3299 or chip == 16000 or 50300 <= chip <= 50399

    def is_movable(self, x: int, y: int):
        """(x,y)は移動可能か？"""
        # マップ範囲内か？
        if x < 0 or x > self.col-1 or y < 0 or y > self.row-1:
            return False

        if self.is_decorated_wall(self.map[y][x]):
            return False

        # マップチップは移動可能か？
        if self.movable_type[self.map[y][x]] == 0:
            return False

        # キャラクターと衝突しないか？
        if self.get_chara(x, y):
            return False

        # イベントと衝突しないか？
        if (event := self.get_event(x, y)) is not None and self.movable_type[event.mapchip] == 0:
            if not isinstance(event, SmallDoor) or event.status != 1:
                return False

        return True

    def get_chara(self, x: int, y: int):
        """(x,y)にいるキャラクターを返す。いなければNone"""
        for chara in self.charas:
            if chara.pos() == (x, y):
                return chara
        return None

    def get_event(self, x: int, y: int):
        """(x,y)にあるイベントを返す。なければNone"""
        for event in self.events:
            if event.pos() == (x, y):
                return event
        return None

    def find_hint_targets(self, hint: NextActionHint) -> list[Character | Event]:
        """ヒントの次の行動に対応するキャラクター・イベントを返す"""
        if hint["kind"] == "item":
            item = hint["item"]
            return [event for event in self.events if isinstance(event, Treasure) and (event.name, event.start) == (item["name"], item["line"])]

        if hint["kind"] != "execution":
            return []

        targets: list[Character | Event] = []
        for target in (*self.charas, *self.events):
            if isinstance(target, CharaExpression):
                execution_info = expression_detail["execution_info"] if (expression_detail := target.comments.get(str(hint["line"]))) else None
            elif isinstance(target, (CharaCheckCondition, CharaReturn, MoveEvent)):
                execution_info = target.execution_info
            else:
                continue

            if execution_info is None or execution_info["type"] != hint["type"] or execution_info["line"] != hint["line"]:
                continue

            # 分岐の結果が未確定 (関数の解析待ち) なら、その行のどのキャラクターでも関数のスキップの確認に進むので全て対象にする
            if "result" in hint and (result_key := HINT_RESULT_KEYS.get(hint["type"])) is not None and execution_info.get(result_key) != hint["result"]:
                continue

            targets.append(target)

        return targets

    def remove_event(self, event: Event):
        """eventを削除する"""
        self.events.remove(event)
        if isinstance(event, Treasure):
            self.layout_treasure_labels()

    def layout_treasure_labels(self):
        """宝箱の名前の表示が、ほかの名前の表示や宝箱と重ならない位置を決める (宝箱が増減したときに呼ぶ)

        宝箱は動かないので、毎フレームではなく宝箱が増減したときだけ決める。
        上の宝箱から順に、通常の位置 (宝箱の上)、宝箱の下、さらに上… の候補のうち、重ならない最初の位置にする
        """
        treasures = sorted((event for event in self.events if isinstance(event, Treasure)), key = lambda t: (t.y, t.x))
        placed_labels: list[pygame.Rect] = []
        for treasure in treasures:
            other_images = [other.rect for other in treasures if other is not treasure]
            candidates = treasure.get_label_candidates()
            treasure.label_rect = next(
                (rect for rect in candidates if rect.collidelist(placed_labels) == -1 and rect.collidelist(other_images) == -1),
                candidates[0]
            )
            placed_labels.append(treasure.label_rect)

    def restore_treasures(self, removed_items: list[tuple[str, int]]):
        """スコープから外れて取り除かれたアイテムの宝箱を再び置く (入れ子のfor文の初期化式の変数など、再び宣言される変数を取得できるようにする)"""
        for data in self.treasure_data:
            if (data["name"], data["start"]) not in removed_items:
                continue
            if PLAYER.find_item_belong_to_player(data["name"], data["start"]) is not None:
                continue
            if any(isinstance(event, Treasure) and (event.name, event.start) == (data["name"], data["start"]) for event in self.events):
                continue
            self.events.append(Treasure((int(data["x"]), int(data["y"])), data["name"], data["start"], data["end"], data["func"], data["func_groups"], self.name.lower()))
        self.layout_treasure_labels()

    def load_map_data(self, name: str):
        """json形式のマップ・イベントを読み込む"""
        file = os.path.join(DATA_DIR, name.lower(), name.lower() + ".json")
        with codecs.open(file, "r", "utf-8") as fp:
            json_data: MapData = json.load(fp)

        if self.name != name:
            self.execution_lines = {int(start): end for start, end in json_data["execution_lines"].items()}
        self.name = name

        self.row = json_data["row"]
        self.col = json_data["col"]
        self.default = json_data["default"]

        if self.floor != json_data["floor"]:
            # bgm設定
            SMANAGER.stop_bgm()
            if self.name in ("tutorial", "tutorial_en"):
                SMANAGER.play_bgm("tutorial", 0.3)
            elif json_data["floor"] == 31: # sand
                SMANAGER.play_bgm("sand_stage_bgm")
            elif json_data["floor"] == 390: # brick
                SMANAGER.play_bgm("brick_stage_bgm")
            elif json_data["floor"] == 43: # grass
                SMANAGER.play_bgm("grass_stage_bgm", 0.3)
            else: # 402 = iron
                SMANAGER.play_bgm("iron_stage_bgm")

        self.floor = json_data["floor"]
        self.map = json_data["map"]
        self.events = []
        self.charas = []

        mapname = self.name.lower()
        self.treasure_data = [data for data in json_data["events"] if data["type"] == "TREASURE"]
        for data in json_data["characters"]:
            pos, direction, message = (int(data["x"]), int(data["y"])), int(data["dir"]), data["message"]
            if data["type"] == "CHARAEXPRESSION":  # 計算式のチェックを行うキャラクター
                self.charas.append(CharaExpression(data["name"], pos, direction, message, data["func"], data["comments"], mapname))
            elif data["type"] == "CHARARETURN":  # キャラクター+遷移元に戻る
                self.charas.append(CharaReturn(data["name"], pos, direction, message, data["execution_info"], data["func"], data["detail"], mapname))
            elif data["type"] == "CHARACHECKCONDITION":  # 条件式のチェックを行うキャラクター
                self.charas.append(CharaCheckCondition(data["name"], pos, direction, int(data["moveDir"]), message, data["execution_info"], data["func"], data["detail"], mapname))

        for data in json_data["events"]:
            pos = (int(data["x"]), int(data["y"]))
            if data["type"] == "TREASURE":  # 宝箱 (一度取得したアイテムの宝箱は現れないようにする)
                if PLAYER.find_item_belong_to_player(data["name"], data["start"]) is None:
                    self.events.append(Treasure(pos, data["name"], data["start"], data["end"], data["func"], data["func_groups"], mapname))
            elif data["type"] == "SDOOR":  # 小さいドア
                self.events.append(SmallDoor(pos, data["dir"]))
            elif data["type"] == "MOVE":  # マップ間移動イベント
                self.events.append(MoveEvent(pos, int(data["mapchip"]), data["dest_map"], (int(data["dest_x"]), int(data["dest_y"])), data["execution_info"], data["func"], data["detail"], mapname))

        if self.decoy_data is None:
            self.decoy_data = self.create_decoy_data()
        self.layout_treasure_labels()

    def update_decoys(self, current_line: int | None, view_rect: pygame.Rect):
        """今の行で宣言する部屋 (と1つ前の宣言の部屋) のおとりの宝箱だけをマップに置く (メインループで毎フレーム呼ぶ)

        全てのおとりを置くと、次に取る変数と同じ名前の宝箱が、本物とほかの部屋のおとりの2つ以上あるように見えてしまうため。
        後から現れる宝箱はおとりだと分かってしまうので、置くのは画面 (view_rect。マップ上の座標) の外にあるときか、
        ワープや巻き戻しで画面が切り替わったとき (前のフレームから2マスより大きく動いた。歩きやダッシュでは1フレームに1マスも動かない) だけにする。
        外すのはその部屋の宣言が終わった後なので、すぐに外す。
        一度期間が終わったおとりは置き直さない (ミニマップの点が後から現れると、おとりだと分かってしまうため。get_minimap_decoy_positions)
        """
        last = self.last_decoy_view_rect
        is_view_switched = last is None or abs(view_rect.x - last.x) > GS * 2 or abs(view_rect.y - last.y) > GS * 2
        self.last_decoy_view_rect = view_rect.copy()
        for decoy in self.decoy_data or []:
            is_in_range = not decoy["is_opened"] and not decoy["is_finished"] and current_line is not None and decoy["shown_from"] <= current_line <= decoy["end"]
            if is_in_range:
                decoy["has_entered_range"] = True
            elif decoy["has_entered_range"]:
                decoy["is_finished"] = True
            # 名前の表示は宝箱の上下に数段ずれることがあるので、その分も画面にかかるかを見る
            decoy_area = pygame.Rect(decoy["x"] * GS, decoy["y"] * GS, GS, GS).union(Treasure.get_default_label_rect(decoy["x"], decoy["y"], decoy["name"])).inflate(GS * 2, GS * 6)
            # 一度置いたおとりは、関数の部屋へのワープなどでマップを読み込み直しても、画面の中で置き直す
            decoy["is_placed"] = is_in_range and (decoy["is_placed"] or is_view_switched or not view_rect.colliderect(decoy_area))
            is_shown = decoy["is_placed"]
            event = self.get_event(decoy["x"], decoy["y"])
            if is_shown and not isinstance(event, DecoyTreasure):
                self.events.append(DecoyTreasure((decoy["x"], decoy["y"]), decoy["name"], decoy["line"], decoy["func"], self.name.lower()))
                self.layout_treasure_labels()
            elif not is_shown and isinstance(event, DecoyTreasure):
                self.remove_event(event)

    def get_minimap_decoy_positions(self) -> list[tuple[int, int]]:
        """ミニマップに点を描く、まだマップに置いていないおとりの宝箱の位置

        ミニマップは画面より広く映すので、置いたときに点が現れるとおとりだと分かってしまう。
        そのため、開けていない、期間が終わっていないおとりは、ステージの開始時から点を描いておく
        """
        return [(decoy["x"], decoy["y"]) for decoy in self.decoy_data or []
                if not decoy["is_opened"] and not decoy["is_finished"] and not decoy["is_placed"]]

    def create_decoy_data(self) -> list[DecoyTreasureData]:
        """レベルに応じて、変数宣言の部屋 (本物の宝箱がある部屋) の一部に、ほかの変数の名前を付けたおとりの宝箱を1つずつ置く"""
        rooms: dict[tuple[str, int, int], list[TreasureData]] = {}
        for data in self.treasure_data:
            rooms.setdefault((data["func"], data["start"], data["end"]), []).append(data)
        if (decoy_room_num := int(len(rooms) * level_settings()["decoy_treasure_rate"] + 0.5)) == 0:
            return []

        decoy_data: list[DecoyTreasureData] = []
        used_positions: set[tuple[int, int]] = set()
        for (func, line, end), room_treasures in random.sample(list(rooms.items()), len(rooms)):
            if len(decoy_data) >= decoy_room_num:
                break
            # 現れる瞬間を見られないよう、1つ前の宣言の部屋の行から置いてよいことにする (置くのは画面の外にあるときだけ。update_decoys)
            previous_room = max((key for key in rooms if key[0] == func and key[1] < line), key = lambda key: key[1], default = None)
            shown_from = previous_room[1] if previous_room is not None else line
            # 同じ関数のほかの行で宣言される変数の名前を優先し、なければほかの関数・グローバル変数の名前を使う。
            # 置いてよい間に次に取る変数 (この部屋と1つ前の部屋の変数) と同じ名前にならないよう、それらの名前は使わない
            room_names = {data["name"] for data in room_treasures} | {data["name"] for data in rooms.get(previous_room, [])}
            same_func_names = sorted({data["name"] for data in self.treasure_data if data["func"] == func} - room_names)
            other_names = sorted({data["name"] for data in self.treasure_data} - room_names)
            if not (candidates := same_func_names or other_names):
                continue
            name = random.choice(candidates)
            if (pos := self.find_decoy_position(room_treasures, used_positions, name)) is None:
                continue
            used_positions.add(pos)
            decoy_data.append(DecoyTreasureData(name = name, line = line, end = end, shown_from = shown_from, func = func, x = pos[0], y = pos[1], is_opened = False, is_placed = False, has_entered_range = False, is_finished = False))
        return decoy_data

    def find_decoy_position(self, room_treasures: list[TreasureData], used_positions: set[tuple[int, int]], name: str) -> tuple[int, int] | None:
        """本物の宝箱の近く (3マス以内) で、部屋の中 (周りの8マスのうち6マス以上が床) の空いた床を探す

        名前の表示が、本物の宝箱の名前の表示や宝箱と重ならない床を優先する (なければ、本物の宝箱と隣り合わない床)
        """
        def is_floor(x: int, y: int) -> bool:
            if not (0 <= x < self.col and 0 <= y < self.row):
                return False
            # 壁などの特殊なマップチップの番号は movable_type の範囲外なので、先に除く (is_movable と同じ順)
            chip = self.map[y][x]
            return not self.is_decorated_wall(chip) and self.movable_type[chip] != 0

        def is_label_clear(x: int, y: int) -> bool:
            label = Treasure.get_default_label_rect(x, y, name)
            image = pygame.Rect(x * GS, y * GS, GS, GS)
            for t in self.treasure_data:
                tx, ty = int(t["x"]), int(t["y"])
                other_label = Treasure.get_default_label_rect(tx, ty, t["name"])
                if label.colliderect(other_label) or label.colliderect(pygame.Rect(tx * GS, ty * GS, GS, GS)) or other_label.colliderect(image):
                    return False
            return True

        candidates: list[tuple[int, int]] = []
        for data in room_treasures:
            tx, ty = int(data["x"]), int(data["y"])
            for dy in range(-3, 4):
                for dx in range(-3, 4):
                    x, y = tx + dx, ty + dy
                    if (dx, dy) == (0, 0) or abs(dx) + abs(dy) > 3 or (x, y) in used_positions or not is_floor(x, y):
                        continue
                    if self.get_event(x, y) is not None or self.get_chara(x, y) is not None:
                        continue
                    if any(max(abs(int(t["x"]) - x), abs(int(t["y"]) - y)) < 2 for t in self.treasure_data):
                        continue
                    if sum(is_floor(x + ax, y + ay) for ax in (-1, 0, 1) for ay in (-1, 0, 1) if (ax, ay) != (0, 0)) < 6:
                        continue
                    candidates.append((x, y))
        if (clear_candidates := [pos for pos in candidates if is_label_clear(*pos)]):
            return random.choice(clear_candidates)
        return random.choice(candidates) if candidates else None

    def open_decoy(self, decoy: DecoyTreasure):
        """おとりの宝箱を開けた (巻き戻しても置き直さない)"""
        for data in self.decoy_data or []:
            if (data["x"], data["y"]) == decoy.pos():
                data["is_opened"] = True
        self.remove_event(decoy)

    def warp_player(self, map_name: str, dest_x: int, dest_y: int):
        if PLAYER is None:
            sys.exit("player is not found")

        self.load_new_map(map_name)  # 移動先のマップで再構成
        PLAYER.set_pos(dest_x, dest_y, DOWN)  # プレイヤーを移動先座標へ
        self.add_chara(PLAYER)  # マップに再登録


class Character:
    """一般キャラクタークラス"""
    speed = 8  # 1フレームの移動ピクセル数
    animcycle = MAX_FRAME_PER_SEC // 4  # アニメーション速度 //の後の数字を増やすと早くなる
    frame = 0
    # キャラクターイメージ（mainで初期化）
    # キャラクター名 -> 分割画像リストの辞書
    images: dict[str, list[pygame.Surface]] = {}
    DAMAGE_FONT_SIZE = 20
    damage_font: pygame.freetype.Font | None = None

    def __init__(self, name: str, pos: tuple[int, int], direction: Literal[0, 1, 2, 3], message: str):
        self.name = name  # プレイヤー名（ファイル名と同じ）
        self.image = self.images[name][0]  # 描画中のイメージ
        self.x, self.y = pos  # 座標（単位：マス）
        self.rect = self.image.get_rect(topleft=(self.x*GS, self.y*GS))
        self.vx, self.vy = 0, 0  # 移動速度
        self.moving = False  # 移動中か？
        self.direction: Literal[0,1,2,3] = direction  # 向き
        self.message = message  # メッセージ
        self.damage_label = ""  # ダメージ・回復のラベル
        self.damage_color = (255, 0, 0, 255)

    def pos(self):
        """座標を返す"""
        return (self.x, self.y)

    def set_speed(self, s: int):
        """移動スピードを設定"""
        self.speed = s

    def update(self, mymap: Map):
        """キャラクター状態を更新する。
        mapは移動可能かの判定に必要。"""
        if self.moving:
            self.move_pixels()

        # キャラクターアニメーション（frameに応じて描画イメージを切り替える）
        self.frame += 1
        self.image = self.images[self.name][self.direction * 4 + (self.frame // self.animcycle  % 4)]

    def move_pixels(self) -> bool:
        """ピクセル移動を1フレーム分進める。マスにきっちり収まって移動が完了したら True を返す"""
        self.rect.move_ip(self.vx, self.vy)
        if self.rect.left % GS == 0 and self.rect.top % GS == 0:
            self.moving = False
            self.x = self.rect.left // GS
            self.y = self.rect.top // GS
            return True
        return False

    def draw(self, screen: pygame.Surface, offset: tuple[int, int]):
        """オフセットを考慮してプレイヤーを描画"""
        offset_x, offset_y = offset
        px = self.rect.topleft[0]
        py = self.rect.topleft[1]
        screen.blit(self.image, (px-offset_x, py-offset_y))
        if not self.damage_label:
            return
        # フォントは全キャラで共有する (pygame.freetype の初期化後でないと作れないので、初めて使うときに作る)
        if Character.damage_font is None:
            Character.damage_font = pygame.freetype.Font(resource_path(FONT_DIR + FONT_NAME), self.DAMAGE_FONT_SIZE)
        label_x, label_y = px-offset_x+32, py-offset_y
        if COLOR_SUPPORT:
            # 床の色によらず読めるよう、黒い縁を付ける
            outline, _ = Character.damage_font.render(self.damage_label, (0, 0, 0))
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1)):
                screen.blit(outline, (label_x + dx, label_y + dy))
        screen.blit(Character.damage_font.render(self.damage_label, self.damage_color)[0], (label_x, label_y))

    def set_pos(self, x: int, y: int, direction: Literal[0,1,2,3]):
        """キャラクターの位置と向きをセット"""
        self.x, self.y = x, y
        self.rect = self.image.get_rect(topleft=(self.x*GS, self.y*GS))
        self.direction = direction


class PlayerFuncHistory(TypedDict):
    mapname: str
    x: int
    y: int
    line: int
    func: str

class PlayerStatus(TypedDict):
    HP: int
    MP: int
    RP: int  # 巻き戻しのポイント
    AGI: int

class OpenedDoor(TypedDict):
    x: int
    y: int
    direction: Literal[0,1,2,3]

class MovingCharaCheckCondition(TypedDict):
    x: int
    y: int
    avoiding_x: int
    avoiding_y: int
    avoiding_dir: Literal[0,1,2,3]


class Player(Character):
    """プレイヤークラス"""
    FONT_SIZE = 12
    # ダメージ・回復のラベルと、画面に差し込む色を出すフレーム数
    HP_EFFECT_FRAMES = 7
    HP_FLASH_MAX_ALPHA = 128
    DAMAGE_LABEL_COLOR = (255, 0, 0, 255)
    HEAL_LABEL_COLOR = (0, 255, 0, 255)
    SUPPORT_DAMAGE_LABEL_COLOR = (255, 240, 120, 255)  # 薄い赤が重なっても読める明るい黄色 (色覚サポート用)
    DAMAGE_FLASH_COLOR = (255, 120, 120)
    HEAL_FLASH_COLOR = (120, 255, 120)

    def __init__(self, name: str, pos: tuple[int, int], direction: int, sender: EventSender):
        Character.__init__(self, name, pos, direction, None)
        self.font = pygame.freetype.Font(resource_path(FONT_DIR + FONT_NAME), self.FONT_SIZE)
        self.damage_motion: list[int] = []
        self.hp_effect_frames = 0
        self.hp_flash_color = self.DAMAGE_FLASH_COLOR
        self.waitingMove = None
        self.move_history: list[PlayerFuncHistory] = []
        self.status = PlayerStatus(HP = level_settings()["initial_hp"], MP = level_settings()["initial_mp"], RP = level_settings()["initial_rp"], AGI = 8)
        self.itembag = ItemBag()
        self.common_itembag = ItemBag()
        self.sender : EventSender = sender
        # スモールドアを扉を閉じるために記憶
        self.opened_door: OpenedDoor | None = None
        # プレイヤーが条件式通過した後に条件式確認キャラが元の位置に戻るために記憶する
        self.ccchara: MovingCharaCheckCondition | None = None

        # 遷移済みの関数の情報を記憶
        # ワープゾーンまたは宝箱の計算式におけるチェック済みの関数を確認するための辞書
        self.checked_funcs: dict[CheckedFuncLocation, list[list[CheckedFuncState]]] = {}
        self.checking_func: list[tuple[CheckedFuncLocation, FuncWarp, int]] = []
        # 全ての関数の確認が完了したらすぐに消すのではなく、メッセージウィンドウが消えてから消す。そのための変数
        self.completed_checked_func_location: CheckedFuncLocation | None = None

        # 間違えた時に、次に進むべき処理内容をヒントとして登録しておき、プレイヤーが参照するときに表示できるようにする
        self.analyzed_comments: AnalyzedComments | None = None
        # MPを消費して得たヒントの対象 (点滅させ、ミニマップで矢印を向ける)。プログラムの状態が進んだら消す
        self.hint_targets: list[Character | Event] = []

        self.game_status = "playing"
        self.codeElementWindow_list: list[CodeElementWindow] = []
        self.codeElementWindow_index = 0
        self.std_messages = []
        self.address_to_fname = {}
        self.func: str | None = None
        self.helps_aquired: list[tuple[int, int]] = []
        # 自力で進めたボーナスを受け取った関数・ループ (同じ関数・ループでは1回のステージに1度だけ。巻き戻しでも戻さない)
        self.manual_clear_bonus_keys: set[tuple[str, str, int]] = set()
        # ミスで受けたダメージの累計。巻き戻すと巻き戻し先の値に戻す (回復済みのダメージを再び回復しないため)
        self.mistake_damage = 0
        self.is_foot_action_valid: bool = False
        # 前方に話しかけるキャラ ("talk") か、開けられる閉じた扉 ("open") があるか (Forward ボタンのラベルと操作ガイドに使う)
        self.forward_action: Literal["talk", "open"] | None = None
        self.log_lists: list[LogEntry] = []
        # 最後に出したスキップするかの質問の対象の関数・ループ (スキップの結果のログに使う)
        self.skip_target: ManualClearInfo | None = None
        # 最後に行動が受け付けられた相手の画像。スキップや遷移など、その行動の結果のログにも使う
        self.action_icon: pygame.Surface | None = None

        self.sender.programCodeWindow.history.append(
            ProgramHistory(
                message = "",
                line = 0,
                x = self.x,
                y = self.y,
                door = None,
                ccchara = None,
                checked_funcs = {},
                checking_func = [],
                func = "main",
                log_lists = [],
                move_history = [],
                mistake_damage = 0
            )
        )

        self.help_dict: dict[int, tuple[list[list[str]], list[str], tuple[int, int]]] = {
            3: ([["関数をスキップしなければ、その関数に応じた部屋に遷移します!!"]], ["再び計算式キャラクター", "と話せ!!"], (13,6)),
            4: ([["黒色のキャラクターに話しかけると「return」に対応して元の部屋に戻ることができます!!"]], ["黒色のキャラクターに話しかけて", "ワープ前の部屋に戻れ!!"], (13,3)),
            9: ([["ようこそ!C言語ダンジョンの世界へ!!"],["青の帽子のキャラクターがあなたです!!"],["これからチュートリアルを開始します!!"],["まずは右にある宝箱を取ってみましょう!!"]], ["アイテム「test」を取得せよ!!"], (27,27)),
            11: ([["取得したアイテムは右上のアイテムウィンドウで確認できます!!"], ["次は左上のアイテムを取りに行きましょう!!(矢印キー・WASDキー・矢印ボタンを押し続けるとダッシュになります)"]], ["アイテム「c」を取得せよ!!"], (19,20)),
            14: ([["アイテムには種類(変数の型)があり、", "アイコンが異なります!!"], ["値が更新されたアイテムには水色の枠が付いており、", "カーソルを当てる(タッチパネルではタップする)と、", "その内容を確認できます!!"], ["次はドアを開けて、キャラクターに話しかけてみましょう!!"], ["条件が正しいキャラクターに話しかけるとその先に進めます!!(今回は右のキャラが正しいです!!)"]], ["右のキャラクターに話しかけよ!!"], (26,19)),
            20: ([["次は全身白色のキャラクターに話しかけてみましょう!!"], ["彼らはプログラムの計算式を司っていて、話しかけるとその計算式を実行してくれます!!"]], ["計算式キャラクターに", "話しかけろ!!"], (27,17)),
            24: ([["次はアイテム「finalResult」を取得しましょう!!"], ["どうやら計算式にtestCheckという関数が含まれているそうですね、、、"],
                 ["スキップできる関数やループをスキップせずに自力で", f"最後まで進めると、HPが減っていれば最大{MANUAL_CLEAR_HEAL_AMOUNT}回復します!!"]], ["アイテム「finalResult」を", "取得せよ!!"], (5,11)),
            27: ([["あとは、茶色のキャラクターに話しかけてゴールするだけです!!"], ["操作に不安があるなら今までの処理を逆戻し(rollback)して確認してみましょう!!", "(rキーかステータスの巻き戻しボタンで、RPを消費して巻き戻せます!!)"], ["巻き戻すと、巻き戻し先から今までのミスで減ったHPの半分が回復します!!"]], ["ゴールキャラクターに", "話しかけろ!!"], (6,9)),
        }
        self.help_dict_en: dict[int, tuple[list[list[str]], list[str], tuple[int, int]]] = {
            3: ([["If you don't skip function, you warp to the room of function !!"]], ["Talk to the white", "character again !!"], (13,6)),
            4: ([["With talking to the black character, as like \"return\", you can go back to the room you came from !!"]], ["Talk to the black character to be back the room you came from !!"], (13,3)),
            9: ([["Welcome to the C Dungeon Game !!"], ["You are a character with a blue hat !!"], ["Let's begin tutorial !!"],["Move right with the right key (or d key) onto the treasure box !!", "Then, open the box with \"f\" key for item !!"]], ["Get item \"test\" !!"], (27,27)),
            11: ([["You got item !!"], ["You can check the item on the right-top window !!"], ["Get item left-top the next !! (keep holding an arrow key, WASD key or arrow button to dash)"]], ["Get item \"c\" !!"], (19,20)),
            14: ([["There are types of items (variables)", "Different icons for different types !!"], ["Items with a new value have a light blue frame.", "Hover over an item (tap it on a touch panel) to check the value !!"], ["Next, open the right door, and talk to the character with a correct C condition over the door !!"]], ["Talk to the right character !!"], (26,19)),
            20: ([["Talk to a white character next!!"], ["They are supervisors of C expressions, and do the expressions for you !!"], ["Similar to condition check, you can understand about the expressions on a red string !!"]], ["Talk to the white", "exp character !!"], (27,17)),
            24: ([["Open a treasure box after getting in the right warp zone !!"], ["It looks like the expression contains a function \"testCheck\"..."],
                 ["Go through a function or", "loop by yourself without", "skipping it, and you", f"recover up to {MANUAL_CLEAR_HEAL_AMOUNT} HP", "if your HP is not full !!"]], ["Get item \"finalResult\" !!"], (5,11)),
            27: ([["Then, the final mission is... to talk to a brown Goal character !!"], ["But, if you are nervous with how-to-play, check it going the past !!"], ["You can go back the past with \"r\" key or Rollback button in status !!", "(it uses RP !!)"], ["Rolling back recovers half", "of the HP lost by mistakes", "since that point !!"]], ["Talk to the brown", "Goal Character !!"], (6,9)),
        }
        self.help_line_number_aquired: list[int] = []

        # 次に動くと思われる進行方向
        self.directions: tuple[tuple[str, int, int, int],...] = (
            ('d', DOWN, 0, 1),
            ('l', LEFT, -1, 0),
            ('r', RIGHT, 1, 0),
            ('u', UP, 0, -1),
        )
        # 向いている方向の1マス先を取得
        self.facing_directions = DIRECTION_DELTA

        # 押し続けている矢印ボタンの名前 (メインループが毎フレーム設定する)
        self.held_move_button: str | None = None
        # コマンドウィンドウを開いているか (文字を打つ間は WASD キーで動かないように、メインループが毎フレーム設定する)
        self.is_typing = False
        # 押し続けている移動の向き ('d', 'l', 'r', 'u') と押し始めた時刻
        self.hold_direction: str | None = None
        self.hold_start_ms = 0

        self.fp = open(PATH, mode='w')

    def update(self, mymap: Map):
        """プレイヤー状態を更新する。
        mapは移動可能かの判定に必要。"""
        self.codeElementWindow_list = []
        self.is_foot_action_valid = False
        self.forward_action = None

        # 移動中も押し続けているかを追い、離したら押し始めの時刻をやり直す
        is_dash = self.update_move_hold()

        # プレイヤーの移動処理
        if self.moving:
            if self.move_pixels():
                SMANAGER.play_se({43: "grass_walk", 31: "sand_walk", 402: "iron_walk", 390: "steel_walk"}.get(mymap.map[self.y][self.x], "walk"))
        elif self.damage_motion:
            self.rect.move_ip(self.damage_motion.pop(0), 0)
        elif self.waitingMove is not None:
            dest_map = self.waitingMove.dest_map
            dest_x = self.waitingMove.dest_x
            dest_y = self.waitingMove.dest_y
            self.waitingMove = None

            DIMWND.show(200, 'warp')
            mymap.warp_player(dest_map, dest_x, dest_y)
        else:
            # ここで自動移動の判定
            direction = None

            # コマンドまたは矢印ボタンによる移動入力
            global cmd
            if cmd in ("down", "left", "right", "up"):
                direction = cmd[0]
                cmd = "\0"

            # 矢印ボタンを押し続けている間は、長押しイベントを待たずにキーと同じく途切れずに移動する (待つとダッシュしても速くならない)
            if direction is None and self.held_move_button is not None:
                direction = self.held_move_button[0]

            # コマンドまたは矢印ボタンの入力(cmd入力)がなければキー移動だと考える (タッチパネルを選んだときはキーで動かさない)
            if direction is None and INPUT_MODE == "keyboard":
                # キー入力 (cmd移動/自動移動がない時のみ許す => 同時入力は受け付けない)
                direction = held_move_key_direction(not self.is_typing)

            self.set_speed(16 if is_dash else 8)

            move_direction = None

            for key, facing, dx, dy in self.directions:
                if direction == key:
                    move_direction = (facing, dx, dy)
                    break

            if move_direction is not None:
                self.direction, dx, dy = move_direction

                next_x = self.x + dx
                next_y = self.y + dy

                # 1マス先が移動可能
                if mymap.is_movable(next_x, next_y):
                    # 2マス先も移動可能
                    if mymap.is_movable(self.x + dx * 2, self.y + dy * 2):
                        self.set_next_move(dx * self.speed, dy * self.speed)
                    else:
                        self.set_next_move(dx * 8, dy * 8)
            elif direction is None and not MSGWND.choice_messages:
                # 接触イベントチェック
                event = mymap.get_event(*self.pos())
                if isinstance(event, (MoveEvent, Treasure)):
                    self.append_code_element_window(event.codeElementWindow)

                dx, dy = self.facing_directions[self.direction]
                next_x = self.x + dx
                next_y = self.y + dy

                player_pos = self.pos()
                if event is None and player_pos in mymap.helps and not MSGWND.is_visible:
                    MSGWND.set(mymap.helps[player_pos], (None, 'help'))
                    self.helps_aquired.append(player_pos)
                    mymap.helps.pop(player_pos)

                chara = mymap.get_chara(next_x, next_y)
                if isinstance(chara, (CharaCheckCondition, CharaReturn)):
                    self.append_code_element_window(chara.codeElementWindow)
                elif isinstance(chara, CharaExpression):
                    self.append_code_element_window(chara.codeElementWindow_dict.get(str(self.sender.programCodeWindow.linenum)))

            if self.moving and self.ccchara and (self.ccchara["x"], self.ccchara["y"]) == self.pos():
                chara = mymap.get_chara(self.ccchara["avoiding_x"], self.ccchara["avoiding_y"])
                if isinstance(chara, CharaCheckCondition) and chara.initial_direction != self.direction:
                    chara.back_to_init_pos()
                    self.ccchara = None
                    self.close_opened_door(mymap)

        # 移動のキーを押したまま壁やキャラに向かって止まっているときも、前方に話しかけたり扉を開けたりできるようにする
        if not self.moving and not MSGWND.choice_messages:
            self.update_action_targets(mymap)

        self.set_speed(8)

        # キャラクターアニメーション（frameに応じて描画イメージを切り替える）
        self.frame += 1
        self.image = self.images[self.name][self.direction * 4+(self.frame // self.animcycle % 4)]

    def update_action_targets(self, mymap: Map):
        """足元と前方に調べる対象があるかを決める (Foot / Forward のボタンとキーは、対象がなければ何もしない)"""
        self.is_foot_action_valid = isinstance(mymap.get_event(*self.pos()), (MoveEvent, Treasure))

        facing_x, facing_y = self.facing_pos()
        # 扉を開ける処理 (unlock) は話しかけるより先に行うので、閉じた扉があれば扉を優先する
        if isinstance((event := mymap.get_event(facing_x, facing_y)), SmallDoor) and not event.status:
            self.forward_action = "open"
        elif isinstance(mymap.get_chara(facing_x, facing_y), (CharaCheckCondition, CharaReturn, CharaExpression)):
            self.forward_action = "talk"

    def update_move_hold(self) -> bool:
        """移動の入力を押し続けている向きを記録し、ダッシュになる時間を過ぎたかを返す

        矢印ボタンの移動入力(cmd)は長押しイベントのたびにしか届かず、1マスの移動の合間に途切れるため、
        cmdではなくボタンとキーを押している状態から判定する
        """
        held_direction = self.held_move_button[0] if self.held_move_button is not None else None
        if held_direction is None and INPUT_MODE == "keyboard":
            held_direction = held_move_key_direction(not self.is_typing)

        now = pygame.time.get_ticks()
        if held_direction != self.hold_direction:
            self.hold_direction = held_direction
            self.hold_start_ms = now
        return held_direction is not None and now - self.hold_start_ms >= DASH_HOLD_MS

    def set_next_move(self, vx: int, vy: int):
        self.vx, self.vy = vx, vy
        self.moving = True

    def search(self, mymap: Map):
        """足もとに宝箱またはワープゾーンがあるか調べる"""
        event = mymap.get_event(*self.pos())
        if isinstance(event, DecoyTreasure):
            # おとりの宝箱はサーバに送らず、間違ったアクションと同じダメージを与える (巻き戻しても戻さない)。
            # 効果音は、宝箱を開ける音とダメージの音の代わりに、おとりの音だけを鳴らす
            SMANAGER.play_se("decoy")
            mymap.open_decoy(event)
            message = (
                f"You opened the chest !!\nWhoa! It was a decoy chest !!\f\"{event.name}\" is not a variable declared in line {event.start}..."
                if ISENGLISH else
                f"宝箱を開けた！\nなんと! おとりの宝箱だった!!\f「{event.name}」は {event.start}行目で宣言される変数ではありません..."
            )
            if self.status["HP"] > 0:
                self.damage(se = None)
                message += "\fPLAYER took 10 damage !!" if ISENGLISH else "\fプレイヤーに10ダメージ !!"
            MSGWND.set(message)
            self.add_log(f"Opened a decoy chest \"{event.name}\"" if ISENGLISH else f"おとりの宝箱「{event.name}」を開けた", icon = event.image, is_one_line = True)
            self.fp.write(f"decoy_open, {mymap.name},{self.x}, {self.y},{event.name}\n")
            return True
        if isinstance(event, Treasure):
            # 宝箱を開けることの情報を送信する
            self.sender.send_event(Game2DebuggerEvent(item = ItemInfo(name = event.name, line = event.start), start = event.start, end = event.end))

            if (received_event := self.sender.receive_json()) is None:
                return False

            if received_event['status'] == "ok":
                self.add_skipped_funcs(received_event["skipped_function_list"], mymap.name, event.func, event.start, event.name)

                if self.handle_func_skip_request(received_event, event):
                    self.fp.write("itemget, " + mymap.name + "," + str(self.x)+", " + str(self.y) + "," + event.name + "\n")
                    return True

                # 値が変わった変数が送られてこない場合(同じ行の宣言がまだ残っている場合)はコメントを初期化する
                # (送られてきた場合は、EventSender.receive_jsonで初期化した上で変数ごとのコメントを登録済み)
                if "vars_w_value_changed" not in received_event:
                    self.remove_all_itemvalue_comment()

                event.open(received_event["item"])

                self.add_log(f"Item \"{event.name}\" was acquired" if ISENGLISH else f"アイテム「{event.name}」を取得", event.start, is_one_line = True)

                self.set_completed_checked_func_location(mymap.name, event.func, event.start, event.name)

                mymap.remove_event(event)
                MSGWND.set(f"You got item \"{event.name}\"" if ISENGLISH else f"宝箱を開けた！\n「{event.name}」を手に入れた！")
                self.fp.write("itemget, " + mymap.name + "," + str(self.x)+", " + str(self.y) + "," + event.name + "\n")
            else:
                MSGWND.set(received_event['message'])

            return True
        elif isinstance(event, MoveEvent):
            if event.execution_info:
                self.sender.send_event(Game2DebuggerEvent(execution_info = event.execution_info))

                if (received_event := self.sender.receive_json()) is None:
                    return False

                if received_event['status'] == "ok":
                    self.add_skipped_funcs(received_event["skipped_function_list"], mymap.name, event.func, event.execution_info["line"])

                    # 関数のスキップ
                    if self.handle_func_skip_request(received_event, event):
                        return True

                    self.add_log_of_action(event.execution_info)

                    # 繰り返し文のスキップ
                    if received_event.get("loop_skip", False):
                        MSGWND.set(self.skip_question_message(received_event), (["Yes", "No"] if ISENGLISH else ["はい", "いいえ"], 'loop_skip'))
                    else:
                        self.set_completed_checked_func_location(mymap.name, event.func, event.execution_info["line"])

                    self.warp_by(mymap, event)
                else:
                    MSGWND.set(received_event['message'])
                return True
            # 便宜上のワープ ( = execution_infoがない )
            self.warp_by(mymap, event)
            return True

        MSGWND.set("nothing on foot" if ISENGLISH else "足元には何もない。")
        return False

    def warp_by(self, mymap: Map, event: MoveEvent):
        """ワープゾーンの移動先にワープする"""
        DIMWND.show(200, 'warp')
        mymap.warp_player(event.dest_map, event.dest_x, event.dest_y)
        self.fp.write(f"jump, {event.dest_map},{self.x}, {self.y}\n")

    def facing_pos(self) -> tuple[int, int]:
        """向いている方向のとなりの座標"""
        dx, dy = self.facing_directions[self.direction]
        return self.x + dx, self.y + dy

    def unlock(self, mymap: Map):
        """キャラクターが向いている方向にドアがあるか調べる"""
        # その方向に閉じたドアがあるか？ (開いているなら「扉がない」と判定させる)
        if not isinstance((event := mymap.get_event(*self.facing_pos())), SmallDoor) or event.status != 0:
            return False

        if event.direction == self.direction:
            event.open()
            self.close_opened_door(mymap)
            self.opened_door = OpenedDoor(x = event.x, y = event.y, direction = event.direction)
        else:
            MSGWND.set("Cannot open this door from this side !!" if ISENGLISH else "この方向から扉は開けられません!!")
        return True

    def close_opened_door(self, mymap: Map):
        if self.opened_door is None:
            return

        if not isinstance((door := mymap.get_event(self.opened_door["x"], self.opened_door["y"])), SmallDoor):
            return

        door.close()
        self.opened_door = None

    def talk(self, mymap: Map):
        """キャラクターが向いている方向のとなりにキャラクターがいるか調べる"""
        if (chara := mymap.get_chara(*self.facing_pos())) is None:
            MSGWND.set("Nobody is in this direction" if ISENGLISH else "そのほうこうには　だれもいない。")
            return False

        # キャラクターがいればプレイヤーの方向へ向ける
        chara.direction = {DOWN: UP, LEFT: RIGHT, RIGHT: LEFT, UP: DOWN}[self.direction]
        chara.update(mymap)  # 向きを変えたので更新

        # 計算式キャラクターについては、どの変数の値が変わったかをプレイヤーに答えさせることで、それぞれのアクションを区別化する
        if isinstance(chara, CharaExpression):
            if chara.linenum is None:
                chara.linenum = self.sender.programCodeWindow.linenum

            if (comment := chara.comments.get(str(chara.linenum), None)):
                self.sender.send_event(Game2DebuggerEvent(execution_info = comment["execution_info"]))
                received_event = self.sender.receive_json()

                if received_event is None:
                    return False

                if received_event['status'] == "ng":
                    MSGWND.set(received_event['message'])
                    return True

                if comment["execution_info"]["line"]:
                    self.add_skipped_funcs(received_event["skipped_function_list"], mymap.name, chara.func, comment["execution_info"]["line"])

                if self.handle_func_skip_request(received_event, chara):
                    return True

                vars_quiz_count = 0
                var_quiz_list: list[tuple[tuple[str,...], bool]] = []

                # 計算式の副作用演算子によって値が変わった変数(部分計算のコメントが付いている変数)をクイズの対象にする
                # (コメント自体はEventSender.receive_jsonで登録済み)
                for item_w_value_changed in received_event["vars_w_value_changed"]:
                    if item_w_value_changed["comment"] is None:
                        continue

                    varname = item_w_value_changed["item"]["name"]
                    line = item_w_value_changed["item"]["line"]
                    path = item_w_value_changed["path"]

                    if self.find_item_belong_to_player(varname, line) is None:
                        continue

                    vars_quiz_count += 1

                    var_path = (varname, *path)
                    if len(var_quiz_list) < 3:
                        var_quiz_list.append((var_path, True))
                        continue

                    if (r := random.randint(0, vars_quiz_count - 1)) < 3:
                        var_quiz_list[r] = (var_path, True)

                self.set_completed_checked_func_location(mymap.name, chara.func, chara.linenum)

                hoverComment_list = chara.codeElementWindow_dict[str(chara.linenum)].hoverComment_list

                if len(hoverComment_list) != 1:
                    sys.exit("an expression character has to have a hover comment list with one element")

                expression_hoverComment_list = hoverComment_list[0]
                if len(expression_hoverComment_list) == 0:
                    sys.exit("an expression character has to have one or more hover comments")

                log_comment = expression_hoverComment_list[-1]["expr"]

                self.add_log(
                    f"Executed expression {log_comment}" if ISENGLISH else f"計算式「{log_comment}」を実行しました",
                    chara.linenum,
                    expr = log_comment
                )

                if len(received_event.get("vars_w_value_unchanged", [])):
                    for var_w_value_unchanged in received_event["vars_w_value_unchanged"]:
                        var_quiz_list.append(((var_w_value_unchanged["item"]["name"], *var_w_value_unchanged["path"]), False))
                    ''' 
                    変数の値が更新されたかどうかのクイズを設定する。選択は共通して「はい」、「いいえ」のみなので、これだけ渡しておく。
                    その上で、クイズを出す変数をMSGWNDに登録しておく。
                    '''
                    quiz_count = min(len(var_quiz_list), math.ceil(len(var_quiz_list)/2) + level_settings()["extra_var_quiz_count"])
                    MSGWND.var_quiz_list = random.sample(var_quiz_list, quiz_count)
                    MSGWND.set("Variable QUIZ!!" if ISENGLISH else "変数クイズ !!", (["Yes", "No"] if ISENGLISH else ["はい", "いいえ"], 'var_quiz'), se = "quiz")
                else:
                    # とりあえずprintfであるかどうかに関わらず同じメッセージを入れる
                    MSGWND.set(chara.message)
            else:
                self.sender.send_event(Game2DebuggerEvent())
                received_event = self.sender.receive_json()
                MSGWND.set(received_event["message"])

            chara.linenum = None
        elif isinstance(chara, CharaCheckCondition):
            if not (chara.initial_direction, self.direction) in ((DOWN, UP), (UP, DOWN), (LEFT, RIGHT), (RIGHT, LEFT)):
                MSGWND.set("Not exit here" if ISENGLISH else "ここは　出口ではありません。")
                return False

            if chara.moving: # 条件キャラが道を開けようとしているところ
                return False

            if chara.avoiding: # 条件確認して当キャラクターが道を開けてくれているとき
                MSGWND.set("Condition checked !! Please get in !!" if ISENGLISH else "条件を確認済みです!!　どうぞお通りください!!")
                return True

            self.sender.send_event(Game2DebuggerEvent(execution_info = chara.execution_info))
            received_event = self.sender.receive_json()

            if received_event is None: # 結果を取得できない場合
                MSGWND.set("That's not the right move now !!" if ISENGLISH else "今はその行動をするときではありません!!")
                return False

            if received_event['status'] == "ng": # 間違った行動をした場合
                MSGWND.set(
                    (
                        "HP -10 if you do a wrong action for a C step execution... \fKeep your HP above 0!!"
                        if ISENGLISH else
                        "間違ったアクションを実行すると10ダメージ受けてしまいます、、、\fHPが0になるとゲームオーバーなので気をつけましょう!!"
                    ) if mymap.name in ("tutorial", "tutorial_en") else received_event['message']
                )
            else:
                self.add_skipped_funcs(received_event["skipped_function_list"], mymap.name, chara.func, chara.execution_info["line"])

                if self.handle_func_skip_request(received_event, chara):
                    return True

                self.add_log_of_action(chara.execution_info)

                if received_event.get("loop_skip", False):
                    MSGWND.set(self.skip_question_message(received_event), (["Yes", "No"] if ISENGLISH else ["はい", "いいえ"], 'loop_skip'))
                else:
                    self.ccchara = chara.set_checked()

                    MSGWND.set("Condition checked !! Please get in !!" if ISENGLISH else "条件を確認済みです!!　どうぞお通りください!!")

                    self.set_completed_checked_func_location(mymap.name, chara.func, chara.execution_info["line"])
        elif isinstance(chara, CharaReturn):
            self.sender.send_event(Game2DebuggerEvent(execution_info = chara.execution_info))
            received_event = self.sender.receive_json()

            if received_event['status'] == 'ok':
                self.add_skipped_funcs(received_event["skipped_function_list"], mymap.name, chara.func, chara.execution_info["line"])

                if self.handle_func_skip_request(received_event, chara):
                    return True

                # main以外のreturnキャラ (void関数の終了も含む)
                if self.move_history:
                    self.set_completed_checked_func_location(mymap.name, chara.func, chara.execution_info["line"])

                    move = self.move_history.pop(-1)
                    self.itembag.items.pop(-1)
                    self.remove_all_itemvalue_comment()
                    # 戻り値の計算式の副作用で値が変わった、呼び出し元の変数のコメントを登録し直す
                    self.set_itemvalue_comments(received_event.get("vars_w_value_changed", []))
                    self.add_log(f"Came back to function \"{move['func']}\" from function \"{chara.func}\"" if ISENGLISH else f"関数「{chara.func}」 から 関数「{move['func']}」に帰還")

                    self.update_item_values(received_event["items"])

                    self.append_analyzed_func_state(received_event["return_value"])

                    self.func = move["func"]
                    self.waitingMove = chara
                    self.waitingMove.dest_map = move['mapname']
                    self.waitingMove.dest_x = move['x']
                    self.waitingMove.dest_y = move['y']
                    self.fp.write("moveout, " + mymap.name + "," + str(self.x)+", " + str(self.y) + "\n")
                    MSGWND.set(chara.message)
                    return True

                # mainのreturnキャラ
                if received_event.get("is_finished") is None:
                    sys.exit("is_finished is not found in a sent event of return statement")

                SMANAGER.stop_bgm()
                SMANAGER.play_se("goal")
                self.add_log("Here is a goal" if ISENGLISH else "ゴールに辿り着いた")

                if mymap.name in ("tutorial", "tutorial_en"):
                    # キーボード・マウスでは画面にPauseボタンを出さないので、pキーで案内する
                    pause_guide_en, pause_guide_ja = ("the Pause button left-bottom", "左下のPauseボタン") if INPUT_MODE == "touch" else ("\"p\" key", "pキー")
                    received_event['message'] += (
                        f"\fThe tutorial is over !!\fCheck how to play this game with {pause_guide_en} !!\n(There is also a button back to the Stage-Select menu)\fNow begins the Dungeon Game !!"
                        if ISENGLISH else
                        f"\fこれでチュートリアルは終了です!!\fゲーム途中で分からない操作があれば{pause_guide_ja}で確認しましょう!!\n(ステージ選択画面に戻るボタンもその画面にあります)\fでは、C言語ダンジョンを楽しんでください!!"
                    )

                MSGWND.set(received_event['message'], (["Back to the Stage-Select menu"] if ISENGLISH else ["ステージ選択画面に戻る"], 'finished'))
                self.fp.write("finished\n")
                return True

            MSGWND.set(received_event['message'])

        return True

    def handle_func_skip_request(self, received_event: Debugger2GameEvent, object: Event | Character) -> bool:
        '''
        デバッガ側からfunc_skipリクエストがあれば、func_skipするか否かをプレイヤーが選べるようにする
        リクエストがない(= 関数自体はない) のであれば、本メソッドの呼び出し元にFalseを返す(ない場合の次の処理に進ませるため)
        '''
        # 正しい行動をしたときは必ずここを通るので、ログに描く相手をここで覚える
        self.action_icon = Character.images[object.name][0] if isinstance(object, Character) else object.image

        if (func_skip_index := received_event.get("func_skip_index")) is None:
            return False

        self.set_checking_function(object, func_skip_index)

        MSGWND.set(self.skip_question_message(received_event), (["Yes", "No"] if ISENGLISH else ["はい", "いいえ"], "func_skip"))

        return True

    def skip_question_message(self, received_event: Debugger2GameEvent) -> str:
        """スキップするかの質問に、自力で進めたときのボーナスで回復できるなら、そのことを添える

        回復しない場合 (HPが満タン、そのループ・関数のボーナスを受け取り済み) は添えない。
        質問の応答で同時に受け取ったボーナスは適用済みなので、その後のHPと記録で判定する
        """
        message = received_event["message"]
        target = received_event.get("skip_bonus_target")
        self.skip_target = target
        if (target is None or self.status["HP"] >= level_settings()["initial_hp"]
                or manual_clear_bonus_key(target) in self.manual_clear_bonus_keys):
            return message
        # 自動の折り返しで語の途中が切れないよう、メッセージウィンドウの1行に収まる長さで改行する
        if target["kind"] == "function":
            notice = (f"Exit the function yourself\nto recover up to {MANUAL_CLEAR_HEAL_AMOUNT} HP !!" if ISENGLISH
                      else f"自力で関数を抜け出すと、HPが最大{MANUAL_CLEAR_HEAL_AMOUNT}回復します!!")
        else:
            notice = (f"Do 1 iteration by yourself\nto recover up to {MANUAL_CLEAR_HEAL_AMOUNT} HP !!" if ISENGLISH
                      else f"1回分を自力で進めると、HPが最大{MANUAL_CLEAR_HEAL_AMOUNT}回復します!!")
        # 質問は最後のページにあるので、選択肢と同時に見えるよう同じページに添える
        return f"{message}\n{notice}"

    def add_skip_log(self, skip_type: Literal["loop_skip", "func_skip"], skip_result: Debugger2GameEvent, is_skip_chosen: bool):
        """スキップするかの質問に答えた結果 (スキップした、途中で止まった、ランダムな繰り返しまで飛ばした) をログに足す"""
        if (target := self.skip_target) is None:
            return
        if skip_type == "func_skip":
            self.add_log(f"Skipped function \"{target['func']}\"" if ISENGLISH else f"関数「{target['func']}」の処理をスキップ")
            return

        line, loop_type = target["line"], statement_type_label(target["loop_type"])
        iteration = skip_result.get("iteration")
        if skip_result.get("loop_skip_stopped"):
            if skip_result.get("loop_jumped"):
                en = f"Jumped to iteration {iteration} of {loop_type} loop"
                ja = f"{loop_type}文の{iteration}回目のループまで飛ばした"
            else:
                en = f"Skip of {loop_type} loop stopped at iteration {iteration}"
                ja = f"{loop_type}文のスキップが{iteration}回目のループで止まった"
        elif is_skip_chosen:
            en, ja = f"Skipped {loop_type} loop", f"{loop_type}文をスキップ"
        else:
            en, ja = f"Jumped to the end of {loop_type} loop", f"{loop_type}文をループの最後まで飛ばした"
        self.add_log(en if ISENGLISH else ja, line)

    def add_log_of_action(self, execution_info: ExecutionInfo):
        exec_type, line = execution_info["type"], execution_info["line"]
        en_tf, ja_tf = ('true', '真') if execution_info.get("condition") else ('false', '偽')
        if exec_type == "if":
            if execution_info["true_condition_index"] != -1:
                line = execution_info["condition_line"]
                en, ja = "Checked if condition is true", "if文の条件が真であることを確認"
            elif execution_info["condition_line"]:
                en, ja = "Chose 'else' because all if conditions were false", "if文の条件が全て偽であるためにelseを選んだ"
            else:
                en, ja = "Got over if statement because all conditions were false", "if文の条件が全て偽であることを確認し、何も実行せず通過"
        elif exec_type == "while":
            en, ja = f"Checked while condition is {en_tf}", f"while文の条件が{ja_tf}であることを確認"
        elif exec_type == "do_while":
            if execution_info["condition"] is None:
                en, ja = "The first do while loop began", "最初のdo while処理が始まりました"
            else:
                en, ja = f"Checked do while condition is {en_tf}", f"do while文の条件が{ja_tf}であることを確認"
        elif exec_type == "for":
            en, ja = f"Checked for-condition is {en_tf}", f"for文の条件が{ja_tf}であることを確認"
        elif exec_type == "for_initializer":
            en, ja = "Checked for-initializer", "for文の初期化式を確認"
        elif exec_type == "for_change":
            en, ja = "Checked for-change", "for文の更新式を確認"
        elif exec_type == "switch":
            if execution_info["true_case_index"] != -1:
                en, ja = "Checked switch condition matched one of its cases", "switch文の条件に合致するcaseを発見"
            else:
                en, ja = "Checked switch condition did not match any of its cases", "switch文にて、条件式の値がいずれのcaseにも合致しなかった"
        elif exec_type == "break":
            en, ja = "Got out of a loop with break statement", "breakでループを1つ抜けました"
        elif exec_type == "continue":
            en, ja = "Enter into a next loop with continue statement", "continueで次のループに移ります"
        else:
            sys.exit("unknown execution-info type is found")

        self.add_log(en if ISENGLISH else ja, line)

    def restore_history(self, player_history: ProgramHistory):
        """巻き戻し先の履歴でプレイヤーの状態を復元する (暗転も行う)"""
        DIMWND.show(200, 'rollback')
        self.waitingMove = None
        self.move_history = []
        self.opened_door = player_history["door"]
        self.ccchara = player_history["ccchara"]
        # 復元した後の更新で履歴 (特に残るゲーム開始時点の履歴) を書き換えないように、写しを使う
        self.checked_funcs = copy_checked_funcs(player_history["checked_funcs"])
        self.checking_func = player_history["checking_func"].copy()
        self.codeElementWindow_list = []
        self.codeElementWindow_index = 0
        # 出力の記録 (std_messages) と開いているファイル (address_to_fname) は、巻き戻しの応答 (rollback_success) を
        # 受け取ったときに、サーバが実行し直した結果で作り直しているので、ここでは消さない
        self.func = player_history["func"]

    def update_item_values(self, variable_infos: list):
        """送られてきた変数の値をアイテムに反映する"""
        for variable_info in variable_infos:
            if (item := self.find_item_belong_to_player(variable_info["name"], variable_info["line"])) is not None:
                item.update_value(variable_info["variable_value"])

    # グローバル変数リスト→ローカル変数リスト
    def find_item_belong_to_player(self, name: str, line: int | str):
        return self.common_itembag.find(name, int(line)) or self.itembag.find(name, int(line))

    def add_local_item_layer(self, item_layer: list[Item]):
        self.itembag.items.append(item_layer)

    def remove_all_itemvalue_comment(self):
        self.common_itembag.remove_item_comments()
        self.itembag.remove_item_comments()

    # 副作用演算子によって値が変わった変数に、その部分計算のコメントを登録する
    def set_itemvalue_comments(self, vars_w_value_changed: list[VariablePartWithValue]):
        for item_w_value_changed in vars_w_value_changed:
            if (var_comment := item_w_value_changed["comment"]) is None:
                continue

            if (item := self.find_item_belong_to_player(item_w_value_changed["item"]["name"], item_w_value_changed["item"]["line"])) is None:
                continue

            # set_commentsは渡したpathを書き換えるので、コピーを渡す
            item.set_comments(item_w_value_changed["path"].copy(), var_comment)

    def append_code_element_window(self, code_element_window: CodeElementWindow | None):
        if code_element_window is None:
            return

        self.codeElementWindow_list.append(code_element_window)

    def is_scrollable_code_element_window(self, mouse_pos: tuple[int, int]):
        return len(self.codeElementWindow_list) != 0 and self.codeElementWindow_list[self.codeElementWindow_index].is_cursor_in_window(mouse_pos) == "scroll"

    def add_skipped_funcs(self, skipped_functions_list: list[list[str]] | None, map_name: str, func_name: str, line: int, var_name: str | None = None):
        if skipped_functions_list is None:
            return

        if (checked_func_location := CheckedFuncLocation(map_name, func_name, line, var_name)) not in self.checked_funcs:
            return

        # list[[a,b], [c,d]] に list[[], [], [e,f]]を追加
        checked_funcs = self.checked_funcs[checked_func_location]
        for i, skipped_functions in enumerate(skipped_functions_list):
            checked_function_state_list = [
                CheckedFuncState(func_name = skipped_func_name, return_value = None, checked = False)
                for skipped_func_name in skipped_functions
            ]

            if i < len(checked_funcs):
                checked_funcs[i].extend(checked_function_state_list)
            else:
                checked_funcs.append(checked_function_state_list)

    def set_completed_checked_func_location(self, map_name: str, func_name: str, line: int, var_name: str | None = None):
        if (checked_func_location := CheckedFuncLocation(map_name, func_name, line, var_name)) in self.checked_funcs:
            self.completed_checked_func_location = checked_func_location

    def append_analyzed_func_state(self, return_value: str):
        '''
        location: 
            map_name, func_name, line, var_name
        state:
            func_name, return_value, checked
        '''

        if len(self.checking_func) == 0:
            sys.exit("checking functions is not found")

        checking_func = self.checking_func.pop(-1)
        checked_func_location = checking_func[0]

        checked_func_state = CheckedFuncState(func_name = checking_func[1]["name"], return_value = return_value, checked = True)

        if checked_func_location not in self.checked_funcs:
            self.checked_funcs[checked_func_location] = []

        if (lacked_state_layer_num := checking_func[2] - len(self.checked_funcs[checked_func_location]) + 1) >= 1:
            self.checked_funcs[checked_func_location].extend([[] for _ in range(lacked_state_layer_num)])

        self.checked_funcs[checked_func_location][checking_func[2]].append(checked_func_state)

    def set_checking_function(self, object: Event | Character, index: int):
        if isinstance(object, (Treasure, MoveEvent)):
            if (codeElementWindow := object.codeElementWindow) is None:
                sys.exit("code element window is not found in function resource of event")
        elif isinstance(object, (CharaCheckCondition, CharaReturn)):
            codeElementWindow = object.codeElementWindow
        elif isinstance(object, CharaExpression):
            if (codeElementWindow := object.codeElementWindow_dict.get(str(object.linenum), None)) is None:
                sys.exit("code element window is not found in function resource of chara-expression")
        else:
            sys.exit("resource of function is not found")

        self.checking_func.append((codeElementWindow.location, codeElementWindow.get_latest_function(index), index))

    # analyzed_commentsの取り外しする
    def toggle_analyzed_comments(self, to_set: bool, analyzed_comments: AnalyzedComments | None):
        self.analyzed_comments = analyzed_comments if to_set else None

    def can_use_hint(self) -> bool:
        return self.status["MP"] >= HINT_MP_COST

    def can_use_rollback(self) -> bool:
        """巻き戻せるか (ゲーム開始時点への巻き戻しは、詰み対策のためRPがなくてもできる)"""
        return self.can_rollback_without_rp() or self.status["RP"] >= ROLLBACK_RP_COST

    def request_hint(self):
        """MPを消費して次に取るべき行動のヒントを得るかを確認する"""
        # MPが足りないときは、ステータスのボタンもキーも反応しない
        if MSGWND.is_visible or not self.can_use_hint():
            return

        MSGWND.set(
            f"Use {HINT_MP_COST} MP to get a hint for the next action ?" if ISENGLISH else f"MPを{HINT_MP_COST}消費して、次に取るべき行動のヒントを得ますか?",
            (["Yes", "No"] if ISENGLISH else ["はい", "いいえ"], 'hint')
        )

    def can_rollback_without_rp(self) -> bool:
        """まだ何も実行しておらず、ゲーム開始時点への巻き戻し (RPを消費しない) になるか"""
        return len(self.sender.programCodeWindow.history) <= 1

    def request_rollback(self):
        """巻き戻しを始める (行を選ぶ巻き戻しはRPが必要。ゲーム開始時点への巻き戻しは詰み対策のため無償)"""
        if MSGWND.is_visible:
            return

        # 中断中のスキップの途中の状態はゲーム側の履歴と対応しないので、入力を済ませてスキップを完了させる
        if MSGWND.pending_skip_type is not None:
            MSGWND.set("Input values for scanf by stdin command before rollback !!" if ISENGLISH else "巻き戻しの前に、stdinコマンドで\nscanfへの値を入力してください!!")
        elif self.can_rollback_without_rp():
            MSGWND.set(*(("Go back to right after the dungeon began ?\n(This does not use RP)", (['Yes', 'No'], 'rollback_to_init')) if ISENGLISH else
                         ("ゲーム開始時点に戻りますか?\n(RPは消費しません)", (['はい', 'いいえ'], 'rollback_to_init'))))
        elif self.status["RP"] < ROLLBACK_RP_COST:
            MSGWND.set("Not enough RP for a rollback..." if ISENGLISH else "巻き戻すためのRPが足りません、、、")
        else:
            self.sender.send_event(Game2DebuggerEvent(rollback_request = True))
            self.sender.receive_json()

    def receive_hint(self, mymap: Map):
        """サーバから次に取るべき行動を受け取り、その対象を点滅させる"""
        self.sender.send_event(Game2DebuggerEvent(hint_request = True))
        result = self.sender.receive_json()

        # スキップの選択中など、ヒントを出せないときはMPを消費しない
        if (hint := result.get("hint")) is None:
            MSGWND.set(result["message"])
            return

        self.status["MP"] -= HINT_MP_COST
        self.toggle_analyzed_comments(True, result.get("analyzed_comments"))
        self.hint_targets = mymap.find_hint_targets(hint)
        self.fp.write(f"hint, {mymap.name},{self.x}, {self.y}, {hint['kind']}\n")

        nearest_target = self.nearest_hint_target()
        if hint["kind"] == "stdin":
            message = (
                f"Next, input values for scanf !!\nUse the stdin command in the format ({hint['scanf_format']}) !!"
                if ISENGLISH else
                f"次はscanfへの入力です!!\nstdinコマンドで、フォーマット({hint['scanf_format']})\nに沿って値を入力しましょう!!"
            )
        elif hint["kind"] == "item":
            message = (
                f"Next, get item \"{hint['item']['name']}\" of line {hint['item']['line']} !!"
                if ISENGLISH else
                f"次は{hint['item']['line']}行目のアイテム「{hint['item']['name']}」を取得しましょう!!"
            )
            if nearest_target is not None:
                message += "\nOpen the blinking treasure box !!" if ISENGLISH else "\n点滅している宝箱を開けましょう!!"
        else:
            message = f"Next is the step of line {hint['line']} !!" if ISENGLISH else f"次は{hint['line']}行目の処理です!!"
            # 分岐の結果が関数の解析待ちで決まっていないときは、候補が全て点滅しているので、一番近い候補の真偽を示さない
            if "result" not in hint and hint["type"] in HINT_RESULT_KEYS:
                message += (
                    "\nWhich branch is taken is decided after checking the functions in the condition !!"
                    if ISENGLISH else
                    "\nどの分岐に進むかは、条件の中の関数を調べると分かります!!"
                )
            elif (code_element_window := get_hint_code_element_window(nearest_target, hint["line"])) is not None:
                message += f"\n\"{code_element_window.get_detail_text()}\"" if ISENGLISH else f"\n「{code_element_window.get_detail_text()}」"
            if isinstance(nearest_target, Character):
                message += "\nTalk to the blinking character !!" if ISENGLISH else "\n点滅しているキャラクターに話しかけましょう!!"
            elif nearest_target is not None:
                message += "\nCheck your feet on the blinking place !!" if ISENGLISH else "\n点滅している場所の上で足元を調べましょう!!"

        if nearest_target is not None:
            # 近いときは矢印がなく輪だけになるので、矢印には触れずに案内する
            message += "\fThe destination is shown on the mini map !!" if ISENGLISH else "\fミニマップに行き先を表示しました!!"

        # ヒントのメッセージは、ウィンドウを開く音の代わりにヒントの音を鳴らす
        MSGWND.set(message, se = "hint")

    def nearest_hint_target(self) -> Character | Event | None:
        """ヒントの対象のうち、プレイヤーに最も近いもの (分岐の結果が未確定のときは対象が複数ある)"""
        if not self.hint_targets:
            return None
        return min(self.hint_targets, key=lambda target: (target.x - self.x) ** 2 + (target.y - self.y) ** 2)

    def add_log(self, text: str, line: int | None = None, icon: pygame.Surface | None = None, expr: str | None = None, is_one_line: bool = False):
        """ログを足す。行番はログのウィンドウで分けて描くので、text には書かずに line で渡す

        icon: 最後の行動の相手の代わりに描く画像
        expr, is_one_line: 折り返し方 (LogEntry)
        """
        self.log_lists.insert(0, LogEntry(line, text, icon or self.action_icon, expr, is_one_line))

    def apply_manual_clear_bonuses(self, manual_clears: list[ManualClearInfo]):
        """自力で最後まで進めて抜けた関数と、自力で1回分を進め終えたループのボーナスとしてHPを回復し、メッセージを出す"""
        for manual_clear in manual_clears:
            key = manual_clear_bonus_key(manual_clear)
            if key in self.manual_clear_bonus_keys:
                continue
            self.manual_clear_bonus_keys.add(key)

            line = None
            if manual_clear["kind"] == "function":
                cleared = (f"You got out of function \"{manual_clear['func']}\" by yourself !!" if ISENGLISH
                           else f"関数 {manual_clear['func']} を自力で抜け出しました!!")
                log = cleared if ISENGLISH else f"関数「{manual_clear['func']}」を自力で抜け出しました!!"
            else:
                loop_type = statement_type_label(manual_clear["loop_type"])
                cleared = (f"You went through one iteration of the {loop_type} loop of line {manual_clear['line']} by yourself !!" if ISENGLISH
                           else f"{manual_clear['line']}行目の{loop_type}文の1回分を自力で進めました!!")
                log = f"You went through one iteration of the {loop_type} loop by yourself !!" if ISENGLISH else f"{loop_type}文の1回分を自力で進めました!!"
                line = manual_clear["line"]

            # HPが満タンで回復しなかったときは、メッセージを出さない (ログには残す)
            if (healed := self.heal(MANUAL_CLEAR_HEAL_AMOUNT)) > 0:
                bonus = f"Bonus: HP +{healed} !!" if ISENGLISH else f"ボーナスでHPが{healed}回復しました!!"
                MSGWND.bonus_messages.append((f"{cleared}\n{bonus}", "heal", healed))
            self.add_log(f"{log} (HP +{healed})", line, load_status_icon("HP", LogWindow.BONUS_ICON_HEIGHT))
            self.fp.write(f"manual_clear, {manual_clear['kind']}, {manual_clear['func']}, {manual_clear['line']}, {healed}\n")

    def heal(self, amount: int) -> int:
        """HPを初期HPまでの範囲で回復し、回復した量を返す"""
        previous_hp = self.status["HP"]
        if previous_hp <= 0:
            return 0
        self.status["HP"] = min(previous_hp + amount, level_settings()["initial_hp"])
        if previous_hp <= hp_warning_threshold() < self.status["HP"]:
            SMANAGER.stop_se("hp_warning")
        return self.status["HP"] - previous_hp

    def damage(self, amount: int = DAMAGE_AMOUNT, se: str | None = "incorrect_action"):
        """HPを減らす。se はダメージの効果音 (呼び出し元が別の効果音を鳴らすときは None)"""
        if se is not None:
            SMANAGER.play_se(se)
        previous_hp = self.status["HP"]
        self.status["HP"] -= amount
        self.mistake_damage += amount
        self.start_hp_effect(f"-{amount}", self.SUPPORT_DAMAGE_LABEL_COLOR if COLOR_SUPPORT else self.DAMAGE_LABEL_COLOR, self.DAMAGE_FLASH_COLOR)
        self.damage_motion = [2,2,2,-2,-2,-2,0]
        if self.status["HP"] <= 0:
            SMANAGER.stop_se("hp_warning")
        elif self.status["HP"] <= hp_warning_threshold() < previous_hp:
            SMANAGER.play_se_loop("hp_warning")

    def heal_rollback_mistake_damage(self, target_history: ProgramHistory):
        """巻き戻し先から今までにミスで受けたダメージの半分を回復し、ボーナスのメッセージを足す"""
        undone_damage = self.mistake_damage - target_history["mistake_damage"]
        self.mistake_damage = target_history["mistake_damage"]
        if (healed := self.heal(undone_damage // ROLLBACK_HEAL_DIVISOR)) <= 0:
            return
        MSGWND.bonus_messages.append((
            f"Recovered {healed} HP, half of the HP lost by mistakes !!" if ISENGLISH else f"ミスで減ったHPの半分({healed})を回復しました!!",
            "heal", healed
        ))
        self.fp.write(f"rollback_heal, {undone_damage}, {healed}\n")

    def show_heal_effect(self, amount: int):
        """回復のラベルと薄い緑を出す (キャラは揺らさない)"""
        self.start_hp_effect(f"+{amount}", self.HEAL_LABEL_COLOR, self.HEAL_FLASH_COLOR)

    def start_hp_effect(self, label: str, label_color: tuple[int, int, int, int], flash_color: tuple[int, int, int]):
        self.damage_label = label
        self.damage_color = label_color
        self.hp_flash_color = flash_color
        self.hp_effect_frames = self.HP_EFFECT_FRAMES

    def update_hp_effect(self):
        """ダメージ・回復の演出を1フレーム進める (メッセージ表示中も進めるため、update とは別に毎フレーム呼ぶ)"""
        if self.hp_effect_frames <= 0:
            return
        self.hp_effect_frames -= 1
        if self.hp_effect_frames == 0:
            self.damage_label = ""


class CachedFont(pygame.freetype.Font):
    """同じ文字列・色・大きさの描画結果を使い回すフォント (ウィンドウは毎フレーム同じ文字を描き直すため)

    返す Surface は共有しているので、呼び出し側で書き換えないこと。
    """
    MAX_CACHE_SIZE = 2000  # 超えたら全て捨てて作り直す

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.render_cache: dict[tuple, tuple[pygame.Surface, pygame.Rect]] = {}

    def render(self, text: str, fgcolor: pygame.Color | tuple[int, ...], size: float = 0) -> tuple[pygame.Surface, pygame.Rect]:
        # pygame.Color は辞書のキーにできないので tuple にする
        key = (text, tuple(fgcolor), size or self.size)
        if (cached := self.render_cache.get(key)) is None:
            if len(self.render_cache) >= self.MAX_CACHE_SIZE:
                self.render_cache.clear()
            cached = self.render_cache[key] = super().render(text, fgcolor, size=size)
        surface, rect = cached
        return surface, rect.copy()


class Window:
    """ウィンドウの基本クラス"""
    EDGE_WIDTH = 4  # 白枠の幅
    DRAW_BORDER = True  # 白枠を描くか (描かない場合も EDGE_WIDTH 分の余白は残す)

    def __init__(self, rect: pygame.Rect, font_size: int):
        self.width = rect[2]
        self.height = rect[3]
        self.x = rect[0]
        self.y = rect[1]

        self.font = CachedFont(resource_path(FONT_DIR + FONT_NAME), font_size)
        self.font_size = font_size

        self.surface = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
        self.rect: pygame.Rect = pygame.Rect(0, 0, self.width, self.height)  # 一番外側の白い矩形

        self.is_visible: bool = False  # ウィンドウを表示中か？

    def draw(self, bg: bool = True):
        """ウィンドウを描画"""
        if not self.is_visible:
            return
        if bg:
            self.surface.fill(Color(0, 0, 0, 150))
            if self.DRAW_BORDER:
                pygame.draw.rect(self.surface, pygame.Color(255,255,255,255), self.rect, self.EDGE_WIDTH)
        else:
            self.surface.fill(Color(0, 0, 0, 0))

    # 画面上に本ウィンドウを描画する
    def blit(self, screen: pygame.Surface):
        """blit"""
        screen.blit(self.surface, (self.x, self.y))

    def show(self):
        """ウィンドウを表示"""
        self.is_visible = True

    def hide(self):
        """ウィンドウを隠す"""
        self.is_visible = False

    def contains(self, pos: tuple[int, int]) -> bool:
        """画面上の座標 pos がウィンドウの範囲内にあるか"""
        return pygame.Rect(self.x, self.y, self.width, self.height).collidepoint(pos)


class ScrollableWindow(Window):
    STRING_COLOR = Color(255, 255, 255, 255)
    TITLE_COLOR = Color(100, 248, 248, 255)
    TITLE_FONT_SIZE = 20
    TITLE_HEIGHT = 20  # タイトルの行の高さ (内容はこの下に描く)
    # タイトルの左にアイコンを描くウィンドウでは、アイコンが収まるようにタイトルの行を高くする
    ICON_TITLE_HEIGHT = 28
    TITLE_ICON_SIZE = 32  # アイコンの高さ (マップのキャラや宝箱と同じ大きさ)
    TITLE_ICON_TOP = 6
    TITLE_ICON_TO_LABEL_GAP = 6
    BG_COLOR = Color(0, 0, 0, 150)  # Window.draw の背景色と同じ
    SCROLLBAR_COLOR = Color(255, 255, 255, 255)
    SCROLLBAR_TRACK_COLOR = Color(255, 255, 255, 60)
    # スクロールバー用に枠の内側へ確保する余白の幅 (バー本体はこの中に両側1pxずつ空けて描く)
    SCROLLBAR_GUTTER = 10
    # 横スクロールバーの余白がないウィンドウで、内容が下の白枠に接しないように空ける高さ
    BOTTOM_PADDING = 8
    MIN_KNOB_LENGTH = 16
    # スクロールする方向。スクロールしない方向にはスクロールバー用の余白を確保しない
    SCROLL_X = True
    SCROLL_Y = True

    def __init__(self, rect: pygame.Rect, font_size: int):
        Window.__init__(self, rect, font_size)

        self.offset_x = 10
        self.offset_y = 10
        self.local_right_edge_x = 0
        self.local_bottom_edge_y = 0
        self.title_icon: pygame.Surface | None = None

    def load_title_icon(self, file: str):
        """タイトルの左に描くアイコンを読み込む (TITLE_HEIGHT は ICON_TITLE_HEIGHT にしておくこと)"""
        image = load_image(ICON_DIR, file)
        image = image.subsurface(image.get_bounding_rect())
        if image.get_height() != self.TITLE_ICON_SIZE:
            image = pygame.transform.smoothscale(image, (round(image.get_width() * self.TITLE_ICON_SIZE / image.get_height()), self.TITLE_ICON_SIZE))
        self.title_icon = image

    @property
    def content_y_start(self) -> int:
        """内容の1行目の y 座標 (内容の中での座標。offset_y を足すとウィンドウ内の座標になる)"""
        return self.TITLE_HEIGHT + 4

    @property
    def view_width(self) -> int:
        """縦スクロールバーの余白を除いた、内容を表示できる幅"""
        return self.rect.width - (self.EDGE_WIDTH + self.SCROLLBAR_GUTTER if self.SCROLL_Y else 0)

    @property
    def view_height(self) -> int:
        """下の白枠と、横スクロールバーの余白 (なければ BOTTOM_PADDING) を除いた、内容を表示できる高さ"""
        return self.rect.height - self.EDGE_WIDTH - (self.SCROLLBAR_GUTTER if self.SCROLL_X else self.BOTTOM_PADDING)

    # offset_x, yにローカル座標x, yを加えて、文字列を出力する座標を取得する。
    def draw_string(self, x: int, y: int, string: str, color: pygame.Color | None = None):
        """文字列出力"""
        surf, rect = self.font.render(string, color or self.STRING_COLOR)
        if self.offset_y + y >= 10 + self.TITLE_HEIGHT:
            y += (self.font_size + 4 - rect.height) // 2
            self.surface.blit(surf, (self.offset_x + x, self.offset_y + y))
        self.local_right_edge_x = max(self.local_right_edge_x, x + rect.width+4)
        self.local_bottom_edge_y = max(self.local_bottom_edge_y, y + rect.height+4)

    # スクロールウィンドウの共通部分を描画する
    def draw_base(self, title: str, max_height: int | None = None, max_width: int|None=None):
        # まずはタイトル
        if title:
            self.font.size = self.TITLE_FONT_SIZE
            surf, _ = self.font.render(title, self.TITLE_COLOR)
            if self.title_icon is None:
                self.surface.blit(surf, (10, 10))
            else:
                self.surface.blit(self.title_icon, (10, self.TITLE_ICON_TOP))
                label_left = 10 + self.title_icon.get_width() + self.TITLE_ICON_TO_LABEL_GAP
                self.surface.blit(surf, surf.get_rect(midleft=(label_left, self.TITLE_ICON_TOP + self.TITLE_ICON_SIZE // 2)))
            self.font.size = self.font_size

        # 内容がスクロールバーと白枠に重ならないよう、余白にはみ出た内容を背景色で塗り直し、白枠も描き直してからバーを描く
        edge = self.EDGE_WIDTH
        if self.SCROLL_Y:
            self.surface.fill(self.BG_COLOR, pygame.Rect(self.view_width, edge, self.width - edge - self.view_width, self.height - edge * 2))
        self.surface.fill(self.BG_COLOR, pygame.Rect(edge, self.view_height, self.width - edge * 2, self.height - edge - self.view_height))
        if self.DRAW_BORDER:
            pygame.draw.rect(self.surface, self.SCROLLBAR_COLOR, self.rect, edge)

        if self.SCROLL_X:
            self._draw_scrollbar(False, self.offset_x, max_width or self.local_right_edge_x, self.view_width)
        if self.SCROLL_Y:
            self._draw_scrollbar(True, self.offset_y, max_height or self.local_bottom_edge_y, self.view_height)

    def _draw_scrollbar(self, is_vertical: bool, offset: int, content_size: int, view_size: int):
        """スクロールできる場合のみ、三角マーク(その方向へスクロールできる時だけ)と長方形のノブを描く"""
        can_scroll_back = offset < 10
        can_scroll_forward = offset + content_size > view_size
        if not (can_scroll_back or can_scroll_forward):
            return

        edge = self.EDGE_WIDTH
        thickness = self.SCROLLBAR_GUTTER - 2
        if is_vertical:
            # 縦バーはタイトル行の高さから、横バーの余白の手前まで
            cross = self.view_width + 1
            start, end = edge + 4, self.view_height - 2
        else:
            cross = self.view_height + 1
            start, end = edge + 4, self.view_width - 2

        # 三角マークの分を除いた範囲をノブが動く (三角マークが非表示でも位置がずれないよう、範囲は常に確保する)
        track_start, track_end = start + thickness + 2, end - thickness - 2
        track_length = max(track_end - track_start, 1)

        # 先頭側は offset=10、末尾側は scroll_offset と同じく view_size - content_size まで動ける
        scroll_range = max(10 - offset, content_size + 10 - view_size, 1)
        knob_length = min(max(track_length * view_size // (view_size + scroll_range), self.MIN_KNOB_LENGTH), track_length)
        knob_pos = track_start + round((track_length - knob_length) * min(max((10 - offset) / scroll_range, 0), 1))

        def to_rect(pos: int, length: int) -> pygame.Rect:
            return pygame.Rect(cross, pos, thickness, length) if is_vertical else pygame.Rect(pos, cross, length, thickness)

        pygame.draw.rect(self.surface, self.SCROLLBAR_TRACK_COLOR, to_rect(track_start, track_length), border_radius=2)
        pygame.draw.rect(self.surface, self.SCROLLBAR_COLOR, to_rect(knob_pos, knob_length), border_radius=2)

        if can_scroll_back:
            self._draw_triangle(to_rect(start, thickness), is_vertical, False)
        if can_scroll_forward:
            self._draw_triangle(to_rect(end - thickness, thickness), is_vertical, True)

    def _draw_triangle(self, rect: pygame.Rect, is_vertical: bool, is_forward: bool):
        """rect 内に、スクロールできる方向 (縦なら上/下、横なら左/右) を指す三角マークを描く"""
        if is_vertical:
            points = ([rect.topleft, rect.topright, rect.midbottom] if is_forward
                      else [rect.bottomleft, rect.bottomright, rect.midtop])
        else:
            points = ([rect.topleft, rect.bottomleft, rect.midright] if is_forward
                      else [rect.topright, rect.bottomright, rect.midleft])
        pygame.draw.polygon(self.surface, self.SCROLLBAR_COLOR, points)


class DimWindow:
    """薄暗いウインドウを作る"""
    def __init__(self, rect: pygame.Rect, screen: pygame.Surface):
        self.screen = screen
        self.width = rect[2]
        self.height = rect[3]
        self.x = rect[0]
        self.y = rect[1]
        self.surface = pygame.Surface((self.width, self.height), pygame.SRCALPHA)
        self.is_visible = False  # ウィンドウを表示中か？
        self.df = 0
        self.target_df = 0
        self.sound_type = None

    def dim(self):
        """ウィンドウを描画"""
        if not self.is_visible:
            return

        if self.target_df > self.df:
            self.df = self.df + 4
        else:
            self.target_df = 0
            self.df = 0
            if self.sound_type in ("skip", 'rollback'):
                SMANAGER.unpause_bgm()
            self.hide()
        self.surface.fill(Color(0, 0, 0, self.df))
        self.screen.blit(self.surface, (self.x, self.y))

    def show(self, df: int, sound_type: str | None = None):
        """薄暗さを設定してウィンドウを表示"""
        self.target_df = df
        if sound_type in ("skip", "rollback"):
            SMANAGER.pause_bgm()
        if sound_type in ("warp", "skip", "rollback"):
            SMANAGER.play_se(sound_type)
        self.sound_type = sound_type
        self.is_visible = True

    def hide(self):
        """ウィンドウを隠す"""
        self.is_visible = False


def get_hint_code_element_window(target: Character | Event | None, line: int) -> CodeElementWindow | None:
    """ヒントの対象が話しかけたとき(足元を調べたとき)に表示する説明のウィンドウ"""
    if isinstance(target, CharaExpression):
        return target.codeElementWindow_dict.get(str(line))
    if isinstance(target, (CharaCheckCondition, CharaReturn, MoveEvent)):
        return target.codeElementWindow
    return None

def var_path_to_expression(var_path: tuple[str, ...]) -> str:
    """変数名と子要素のパス (例: ('p', '*', 'x')) を C の式 (例: (*p).x) に変換する
    括弧の付け方は ItemValue.from_dict の var_name に合わせている"""
    expression = var_path[0]
    prev_part_kind: Literal["*", "[", "."] | None = None

    for part in var_path[1:]:
        if part == '*':
            # 添字・メンバ参照は * より優先順位が高いので、その結果を参照外しする場合は括弧で明示する
            expression = f"*({expression})" if prev_part_kind in ('[', '.') else f"*{expression}"
            prev_part_kind = '*'
            continue

        if prev_part_kind == '*':
            expression = f"({expression})"

        if part[0] == '[':
            expression = f"{expression}{part}"
            prev_part_kind = '['
        else:
            expression = f"{expression}.{part}"
            prev_part_kind = '.'

    return expression


class MessageWindow(Window):
    """メッセージウィンドウ"""

    LINE_HEIGHT = 2
    animcycle = MAX_FRAME_PER_SEC
    HIGHLIGHT_COLOR = (0, 0, 255)

    FONT_WIDTH = 16

    WHITE = pygame.Color(255, 255, 255, 255)
    RED = pygame.Color(255, 31, 31, 255)
    GREEN = pygame.Color(31, 255, 31, 255)
    BLUE = pygame.Color(31, 31, 255, 255)

    TEXT_MARGIN = 4

    # タッチパネルを選んだときの選択肢のボタン
    CHOICE_BUTTON_COLOR = (90, 90, 120)
    CHOICE_BUTTON_PADDING_X = 14
    CHOICE_BUTTON_PADDING_Y = 7
    CHOICE_BUTTON_MARGIN_TOP = 8  # 指で押しやすいよう、本文との間を空ける
    CHOICE_BUTTON_GAP = 16

    def __init__(self, rect: pygame.Rect, sender: EventSender):
        Window.__init__(self, rect, 18)
        self.color = self.WHITE
        self.baseline_from_center: int | None = None  # 行の縦の中央からベースラインまでの距離 (baseline_offset で初回に求める)

        self.sender = sender
        self.text_rect = self.rect.inflate(-self.TEXT_MARGIN*3, -self.TEXT_MARGIN*3)
        self.text: str = ""
        self.cur_page = 0
        self.cur_pos = 0
        self.next_flag = False
        self.hide_flag = False

        self.cursor = load_image(ICON_DIR, "cursor.png", -1)
        self.frame = 0

        # 1行の最大文字数
        self.max_chars_per_line = self.text_rect[2] // self.FONT_WIDTH

        # 1ページの最大行数（4行目は▼用）
        self.max_lines_per_page = self.text_rect[3] // self.font_size - 1

        # 1ページの最大文字数
        self.max_chars_per_page = self.max_chars_per_line * self.max_lines_per_page

        self.choice_messages: list[str] = []
        self.choice_type: str = ""
        self.selecting_choice_index: int = 0
        # 画面上の選択肢の範囲 (クリックで選ぶため、描画のたびに作り直す)
        self.choice_rects: list[pygame.Rect] = []
        # クリックし始めた選択肢 (同じ選択肢の上で離したときに決定する)
        self.pressed_choice_index: int | None = None
        # スキップ中にscanfへの入力を求められ、入力待ちで中断しているスキップの種類
        self.pending_skip_type: Literal["loop_skip", "func_skip"] | None = None
        # スキップするかの質問で「はい」を選んだか (scanfへの入力で中断した後も、スキップの結果のログに使う)
        self.is_skip_chosen = False

        self.new_std_messages: list[str] = []
        self.file_message = ""
        self.memory_message = ""
        self.str_messages: list[str] = []
        # 自力で関数・ループを抜けたボーナスと、ワープ装置が直ったことのメッセージと、そのページを出すときの効果音と回復したHP (回復しないものは0)
        # (処理のメッセージの後に出す)
        self.bonus_messages: list[tuple[str, str, int]] = []
        # ページの番号 → そのページを出すときの効果音 (ないページは message_window)
        self.page_se: dict[int, str] = {}
        # ページの番号 → そのページを出すときに回復の演出で示すHP (回復の音・メッセージと演出を合わせるため)
        self.page_heal: dict[int, int] = {}

        self.var_quiz_list: list[tuple[tuple[str, ...], bool]] = []
        self.var_quiz_answer = True

    def pop_bonus_messages_into(self, message_list: list[str], item_se: dict[int, str], item_heal: dict[int, int]):
        """ボーナスのメッセージを、ページの効果音・回復量とともにメッセージのページの後ろに移す"""
        for bonus_message, bonus_se, bonus_heal in self.bonus_messages:
            item_se[len(message_list)] = bonus_se
            if bonus_heal > 0:
                item_heal[len(message_list)] = bonus_heal
            message_list.append(bonus_message)
        self.bonus_messages = []

    def set(self, base_message: str, choice_message_info: tuple[list[str],str] | None = None, se: str = "message_window"):
        """メッセージをセットしてウィンドウを画面に表示する

        se は base_message の最初のページを出すときの効果音。ボーナスのメッセージは、それぞれの効果音 (回復など) をそのページで鳴らす。
        ほかのページは message_window
        """
        message_list: list[str] = []
        # message_list の要素の番号 → その要素の最初のページで鳴らす効果音
        item_se: dict[int, str] = {}
        item_heal: dict[int, int] = {}
        if base_message or len(self.new_std_messages) or len(self.str_messages) or len(self.file_message) or len(self.memory_message) or len(self.bonus_messages):
            if len(self.new_std_messages):
                message_list.append("\n".join(["Output:" if ISENGLISH else "コンソール出力:", *self.new_std_messages]))
                self.new_std_messages = []
            if len(self.str_messages):
                message_list.append("\n".join(self.str_messages))
                self.str_messages = []
            # 選択肢のある質問 (スキップするかなど) では、ボーナスのメッセージを質問より前に出す
            if choice_message_info is not None:
                self.pop_bonus_messages_into(message_list, item_se, item_heal)
            if len(base_message):
                item_se[len(message_list)] = se
                message_list.append(base_message)
            if len(self.file_message):
                message_list.append(self.file_message)
                self.file_message = ""
            if len(self.memory_message):
                message_list.append(self.memory_message)
                self.memory_message = ""
            self.pop_bonus_messages_into(message_list, item_se, item_heal)

        if choice_message_info is not None:
            # 選択肢を選ぶコメントウィンドウが表示されている時は要素ウィンドウを表示させない (画面全体がごちゃごちゃするのを防ぐため)
            PLAYER.codeElementWindow_list = []
            self.choice_messages, self.choice_type = choice_message_info
            if self.choice_type == "var_quiz":
                var_path, self.var_quiz_answer = self.var_quiz_list.pop(0)
                varname = var_path_to_expression(var_path)
                message_list.append(f"value of \"{varname}\" has changed ?" if ISENGLISH else f"「{varname}」 は 値が変わりましたか?")

        if len(message_list) == 0 and choice_message_info is None:
            return

        self.cur_pos = 0
        self.cur_page = 0
        self.next_flag = False
        self.hide_flag = False
        # 全角スペースで初期化
        self.text = ""
        # メッセージをセット (各要素の最初のページの番号を求め、そのページの効果音を決める)
        p = 0
        self.page_se = {}
        self.page_heal = {}
        message_chars: list[tuple[str, int | None]] = []
        for index, item in enumerate(message_list):
            if index > 0:
                message_chars.append(("\f", None))
            message_chars.extend((ch, index if i == 0 else None) for i, ch in enumerate(item))
        for ch, item_index in message_chars:
            if item_index is not None and item_index in item_se:
                self.page_se.setdefault(p // self.max_chars_per_page, item_se[item_index])
            if item_index is not None and item_index in item_heal:
                self.page_heal.setdefault(p // self.max_chars_per_page, item_heal[item_index])
            if ch == "\n":  # \nは改行文字
                self.text += "\n"
                self.text += "　" * (self.max_chars_per_line - (p+1) % self.max_chars_per_line)
                p = int(p//self.max_chars_per_line+1)*self.max_chars_per_line
            elif ch == "\f":  # \fは改ページ文字
                self.text += "\f"
                self.text += "　" * (self.max_chars_per_page - (p+1) % self.max_chars_per_page)
                p = int(p//self.max_chars_per_page+1)*self.max_chars_per_page
            else:
                self.text += ch
                p += 1

        self.start_page_effects(0)
        self.show()

    def start_page_effects(self, page: int):
        """ページを出すときの効果音を鳴らし、回復のページなら回復の演出を出す"""
        SMANAGER.play_se(self.page_se.get(page, "message_window"))
        if (healed := self.page_heal.get(page, 0)) > 0:
            PLAYER.show_heal_effect(healed)

    def update(self):
        """メッセージウィンドウを更新する
        メッセージが流れるように表示する"""
        self.frame += 1

        if not self.is_visible:
            return

        if self.next_flag or self.hide_flag:
            return

        self.cur_pos += 1  # 1文字流す
        # テキスト全体から見た現在位置
        p = self.cur_page * self.max_chars_per_page + self.cur_pos
        if len(self.text) == p:  # 最後の文字ならウィンドウ消去フラグを建てる
            self.hide_flag = True
        elif self.text[p] == "\n":  # 改行文字
            self.cur_pos += self.max_chars_per_line
            self.cur_pos = self.cur_pos//self.max_chars_per_line * self.max_chars_per_line
        elif self.text[p] == "\f":  # 改ページ文字
            self.cur_pos += self.max_chars_per_page
            self.cur_pos = self.cur_pos//self.max_chars_per_page * self.max_chars_per_page
        # 1ページの文字数に達したら▼を表示
        if self.cur_pos % self.max_chars_per_page == 0:
            self.next_flag = True

    def draw(self, screen: pygame.Surface):
        """メッセージを描画する
        メッセージウィンドウが表示されていないときは何もしない"""
        Window.draw(self)
        if not self.is_visible:
            return

        # 現在表示しているページのcur_posまでの文字を描画
        for i in range(self.cur_pos):
            ch = self.text[self.cur_page*self.max_chars_per_page+i]
            if ch == "\n" or ch == "\f":
                continue  # 制御文字は表示しない
            dx = self.text_rect[0] + self.FONT_WIDTH * (i % self.max_chars_per_line)
            dy = self.text_rect[1] + (self.LINE_HEIGHT + self.font_size) * (i // self.max_chars_per_line)
            self.draw_character(self.surface, (dx, dy), ch)

        self.choice_rects = []
        # 最後のページでない場合は▼を表示
        if (not self.hide_flag) and self.next_flag:
            if int(self.frame // self.animcycle) % 2 == 0:
                dx = self.text_rect[0] + self.max_chars_per_line//2 * self.FONT_WIDTH - self.FONT_WIDTH//2
                dy = self.text_rect[1] + (self.LINE_HEIGHT + self.font_size) * 4
                self.surface.blit(self.cursor, (dx, dy))
        elif self.hide_flag and self.choice_messages:
            dx = 5
            dy += self.font_size
            for i, text in enumerate(self.choice_messages):
                text_width = len(text) * self.FONT_WIDTH
                if INPUT_MODE == "touch":
                    # 押して選ぶボタンとして描く。まだ選んでいないので、選択中の印(ハイライト)は付けない
                    choice_rect = pygame.Rect(dx, dy + self.CHOICE_BUTTON_MARGIN_TOP, text_width + self.CHOICE_BUTTON_PADDING_X * 2, self.font_size + self.CHOICE_BUTTON_PADDING_Y * 2)
                    is_pressed = i == self.pressed_choice_index and choice_rect.move(self.x, self.y).collidepoint(pygame.mouse.get_pos())
                    face = draw_raised_button(self.surface, choice_rect, self.CHOICE_BUTTON_COLOR, is_pressed)
                    text_x, text_y = choice_rect.x + self.CHOICE_BUTTON_PADDING_X, face.centery - self.font_size // 2
                    next_dx = choice_rect.right + self.CHOICE_BUTTON_GAP
                else:
                    choice_rect = pygame.Rect(dx, dy, text_width, self.font_size + 4)
                    if i == self.selecting_choice_index:
                        pygame.draw.rect(self.surface, self.HIGHLIGHT_COLOR, choice_rect)
                    text_x, text_y = dx, dy
                    next_dx = dx + text_width + self.FONT_WIDTH
                for j, ch in enumerate(text):
                    self.draw_character(self.surface, (text_x + j * self.FONT_WIDTH, text_y), ch)
                self.choice_rects.append(choice_rect.move(self.x, self.y))
                dx = next_dx

        Window.blit(self, screen)

    def baseline_offset(self, y: int) -> int:
        """1文字を描く行の上端 y から、ベースラインの y 座標を求める"""
        if self.baseline_from_center is None:
            reference_rect = self.font.get_rect("あ")
            self.baseline_from_center = reference_rect.y - reference_rect.height // 2
        return y + self.font_size // 2 + self.baseline_from_center

    def draw_character(self, screen: pygame.Surface, pos: tuple[int, int], ch: str):
        """1文字だけ描画する"""
        if ch in [" ", "　"]:
            return

        x, y = pos
        try:
            surf, rect = self.font.render(ch, self.color)
            # 文字ごとに縦の中央へそろえると「_」が「-」の高さに来るので、全角文字を中央に置いたときのベースラインにそろえる
            screen.blit(surf, (x, self.baseline_offset(y) - rect.y))
        except KeyError:
            print(f"描画できない文字があります:{ch}")

    def is_waiting_for_choice(self) -> bool:
        """選択肢を表示して、プレイヤーが選ぶのを待っているか"""
        return self.is_visible and self.hide_flag and bool(self.choice_messages)

    def is_choice_by_button_only(self) -> bool:
        """選択肢をボタンを押すことでしか選べない状態か

        タッチパネルを選んだときは選択中の印を付けないので、印のない選択肢がキーや Forward ボタンで決まってしまわないようにする
        """
        return INPUT_MODE == "touch" and self.is_waiting_for_choice()

    def choice_index_at(self, pos: tuple[int, int]) -> int | None:
        """画面上の座標 pos にある選択肢の番号 (選択肢を表示していない、または選択肢の上でなければ None)"""
        if not self.is_waiting_for_choice():
            return None
        return next((i for i, rect in enumerate(self.choice_rects) if rect.collidepoint(pos)), None)

    def change_choice_message(self, dir: int):
        self.selecting_choice_index = (self.selecting_choice_index + dir) % len(self.choice_messages)
        SMANAGER.play_se("select_menu_cursor")

    def handle_skip_result(self, skip_type: Literal["loop_skip", "func_skip"], skip_result: Debugger2GameEvent, fieldmap: Map, is_resumed: bool = False):
        """
        スキップ要求、またはスキップ中のscanfへの入力に対する応答を処理する
        stdin_requestなら、stdinコマンドで入力されるまでスキップを中断する
        """
        if skip_result["status"] == "stdin_request":
            self.pending_skip_type = skip_type
            self.set(skip_result["message"])
            PLAYER.remove_all_itemvalue_comment()
            PLAYER.update_item_values(skip_result["items"])
            return

        # 入力がscanfのフォーマットに合わなかった場合など (スキップは中断したまま)
        if skip_result["status"] == "ng":
            self.set(skip_result["message"])
            return

        self.pending_skip_type = None
        PLAYER.add_skip_log(skip_type, skip_result, self.is_skip_chosen)

        # ループを飛ばすのが止まった (スキップの失敗、または「スキップしない」でランダムな繰り返しまで飛んだ)。
        # 次の繰り返しを条件の確認からプレイヤーに進めさせる
        if skip_result.get("loop_skip_stopped"):
            self.move_player_to_loop_condition(skip_result["line"], fieldmap)
            stop_kind = "loop_jumped" if skip_result.get("loop_jumped") else "loop_skip_stopped"
            PLAYER.fp.write(f"{stop_kind}, {fieldmap.name},{PLAYER.x}, {PLAYER.y}\n")
            # 「はい」でスキップが止まったときは、ワープ装置が壊れた
            self.set(skip_result["message"], se = "message_window" if skip_result.get("loop_jumped") else "broken_warp")
            PLAYER.remove_all_itemvalue_comment()
            PLAYER.update_item_values(skip_result["items"])
            return

        if is_resumed:
            DIMWND.show(200, "skip")

        if skip_type == "loop_skip":
            self.apply_loop_skip_result(skip_result, fieldmap)
        else:
            self.apply_func_skip_result(skip_result)

    def apply_loop_skip_result(self, skip_result: Debugger2GameEvent, fieldmap: Map):
        # スキップした先がbreak文だった場合 ( = breakでループを抜ける場合 )
        if (break_line_after_loop_skip := skip_result.get("break_line_after_loop_skip")) is not None:
            if "return_line_after_loop_skip" in skip_result:
                sys.exit("only one information for line after loop-skip")

            self.sender.programCodeWindow.linenum = break_line_after_loop_skip
            for event in fieldmap.events:
                if isinstance(event, MoveEvent) and event.execution_info and event.execution_info["line"] == break_line_after_loop_skip:
                    fieldmap.warp_player(fieldmap.name, *event.pos())
                    skip_result['message'] += f'\fmoved to break statement of line {break_line_after_loop_skip} !!' if ISENGLISH else f'\f{break_line_after_loop_skip}行のbreak前まで遷移しました!!'
                    break
        elif (return_line_after_loop_skip := skip_result.get("return_line_after_loop_skip")) is not None:
            self.sender.programCodeWindow.linenum = return_line_after_loop_skip
            for chara in fieldmap.charas:
                if isinstance(chara, CharaReturn) and chara.execution_info["line"] == return_line_after_loop_skip:
                    x, y = chara.pos()
                    warp_pos = [(x + dx, y + dy) for dx, dy in [(1, 0), (-1, 0), (0, 1), (0, -1)] if fieldmap.is_movable(x + dx, y + dy)]
                    if len(warp_pos) == 0:
                        sys.exit("warp position is not found")

                    fieldmap.warp_player(fieldmap.name, *random.choice(warp_pos))
                    skip_result['message'] += f'\fmoved to return statement of line {return_line_after_loop_skip} !!' if ISENGLISH else f'\f{return_line_after_loop_skip}行のreturn前まで遷移しました!!'
                    break
        else:
            line = skip_result["line"]
            for event in fieldmap.events:
                if isinstance(event, MoveEvent) and (execution_info := event.execution_info) and execution_info["line"] == line and execution_info.get("condition") is False:
                    fieldmap.warp_player(fieldmap.name, *event.pos())
                    break
            else:
                for chara in fieldmap.charas:
                    if isinstance(chara, CharaCheckCondition) and chara.execution_info["line"] == line and chara.execution_info.get("condition") is False:
                        dx, dy = DIRECTION_DELTA[chara.direction]
                        fieldmap.warp_player(fieldmap.name, chara.x + dx, chara.y + dy)
                        execution_info = chara.execution_info
                        break
                else:
                    execution_info = None
            if execution_info is not None:
                skip_result['message'] += f'\fmoved to end of the {statement_type_label(execution_info["type"])} statement line {line} !!' if ISENGLISH else f'\f{line}行の{statement_type_label(execution_info["type"])}文の終了直前まで遷移しました!!'

        self.set(skip_result['message'])
        PLAYER.remove_all_itemvalue_comment()
        PLAYER.update_item_values(skip_result["items"])

    def apply_func_skip_result(self, skip_result: Debugger2GameEvent):
        self.set(skip_result['message'])
        PLAYER.remove_all_itemvalue_comment()
        PLAYER.update_item_values(skip_result["items"])
        PLAYER.append_analyzed_func_state(skip_result["return_value"])

    def move_player_to_loop_condition(self, line: int, fieldmap: Map):
        """ループのスキップが止まったときに、プレイヤーが次の繰り返しの条件 (真) を確認できる位置にいるようにする

        条件がキャラ (while・for) ならプレイヤーはスキップを選んだときのままその前にいる。
        do-whileの条件 (真) は床のイベントで、踏むとループの先頭へワープ済みなので、そのイベントの隣に移す
        """
        if any(isinstance(chara, CharaCheckCondition) and chara.execution_info["line"] == line and chara.execution_info.get("condition") is True
               for chara in fieldmap.charas):
            return
        for event in fieldmap.events:
            if not (isinstance(event, MoveEvent) and (execution_info := event.execution_info)
                    and execution_info["line"] == line and execution_info.get("condition") is True):
                continue
            for dx, dy in DIRECTION_DELTA.values():
                x, y = event.x + dx, event.y + dy
                if fieldmap.is_movable(x, y) and fieldmap.get_event(x, y) is None:
                    fieldmap.warp_player(fieldmap.name, x, y)
                    return
        print(f"no position to check the condition of the loop of line {line} is found")

    def warp_into_checking_function(self, fieldmap: Map, message: str | None = None):
        """スキップしない関数 (確認中の関数) の処理へ遷移する

        message: 遷移の後に、サーバからの遷移のメッセージの代わりに出すメッセージ (スキップを拒否された (ワープ装置が壊れた) とき)
        """
        if len(PLAYER.checking_func) == 0:
            sys.exit("checking func info is not found")
        self.sender.send_event(Game2DebuggerEvent(skip = False, func_warp = PLAYER.checking_func[-1][1]))
        skip_result = self.sender.receive_json()
        next_func = skip_result["next_func"]
        PLAYER.add_log(f"Moved to function \"{next_func['name']}\"" if ISENGLISH else f"関数 「{next_func['name']}」 に遷移")
        PLAYER.add_local_item_layer(items_from(next_func["items"]))
        if message is None:
            self.set(skip_result['message'])
        else:
            self.set(message, se = "broken_warp")
        # 今は一つのファイルだけに対応しているので、マップ名は現在のマップと同じ
        PLAYER.move_history.append(PlayerFuncHistory(mapname = fieldmap.name, x = PLAYER.x, y = PLAYER.y, line = skip_result["from_line"], func = PLAYER.func))
        PLAYER.func = next_func["name"]
        DIMWND.show(200, 'warp')
        fieldmap.warp_player(fieldmap.name, next_func["x"], next_func["y"])
        PLAYER.fp.write(f"jump, {fieldmap.name},{PLAYER.x}, {PLAYER.y}\n")

    def next(self, fieldmap: Map):
        # メッセージを先に進める。ただし、選択メッセージの場合、全てのメッセージが表示されるまで次には行けないようにする (暴発阻止のため)
        if self.choice_messages and self.hide_flag:
            if self.choice_type == "loop_skip":
                # 「スキップしない」でもランダムな繰り返しまで飛ぶので、スキップと同じ形の応答を受け取る
                DIMWND.show(200, "skip")
                self.is_skip_chosen = self.choice_messages[self.selecting_choice_index] in ("はい", "Yes")
                self.sender.send_event(Game2DebuggerEvent(skip = self.is_skip_chosen))
                self.handle_skip_result("loop_skip", self.sender.receive_json(), fieldmap)
            elif self.choice_type == "func_skip":
                if self.choice_messages[self.selecting_choice_index] in ("はい", "Yes"):
                    self.is_skip_chosen = True
                    self.sender.send_event(Game2DebuggerEvent(skip = True))
                    skip_result = self.sender.receive_json()
                    if skip_result.get("func_skip_refused"):
                        # レベルによりスキップを拒否された (ワープ装置が壊れた) ので、すぐに関数へ遷移し、遷移の後に拒否のメッセージを出す
                        PLAYER.fp.write(f"func_skip_refused, {fieldmap.name},{PLAYER.x}, {PLAYER.y}\n")
                        self.warp_into_checking_function(fieldmap, skip_result["message"])
                    else:
                        DIMWND.show(200, "skip")
                        self.handle_skip_result("func_skip", skip_result, fieldmap)
                else:
                    self.warp_into_checking_function(fieldmap)
            elif self.choice_type == 'var_quiz':
                # 選んだ答えがクイズの答え(値が変わったか)と一致すれば正解、そうでなければダメージを与える
                if self.choice_messages[self.selecting_choice_index] in ("はい", "Yes"):
                    if self.var_quiz_answer:
                        SMANAGER.play_se("quiz_correct")
                        message = "CORRECT !!\nIts value has changed !!" if ISENGLISH else "正解です!!\n値は変わってます !!"
                    else:
                        message = "INCORRECT...\nIts value has not changed !!" if ISENGLISH else "不正解です...\n値は変わってません !!"
                        PLAYER.damage()
                else:
                    if self.var_quiz_answer:
                        message = "INCORRECT...\nIts value has changed !!" if ISENGLISH else "不正解です...\n値は変わってます !!"
                        PLAYER.damage()
                    else:
                        SMANAGER.play_se("quiz_correct")
                        message = "CORRECT !!\nIts value has not changed !!" if ISENGLISH else "正解です!!\n値は変わってません !!"
                # 次の問題があるならさらに追加する
                if len(self.var_quiz_list):
                    message += "\fNext Question !!" if ISENGLISH else "\f次の問題です !!"
                    self.selecting_choice_index = 0
                    self.set(message, (["Yes", "No"] if ISENGLISH else ["はい", "いいえ"], 'var_quiz'))
                    return
                else:
                    self.set(message)
            elif self.choice_type == 'rollback':
                if self.choice_messages[self.selecting_choice_index] in ("はい", "Yes"):
                    if self.sender.programCodeWindow.rollback_index is None:
                        sys.exit("rollback index is not found")

                    # 巻き戻しの応答には、実行し直した間に開閉したファイルが全て入るので、それで開いているファイルを作り直す
                    PLAYER.address_to_fname = {}
                    self.sender.send_event(Game2DebuggerEvent(rollback = True, index = self.sender.programCodeWindow.rollback_index-1))
                    rollback_result = self.sender.receive_json(is_rollback = True)
                    player_history = self.sender.programCodeWindow.history[self.sender.programCodeWindow.rollback_index]
                    self.sender.programCodeWindow.linenum = player_history["line"]

                    PLAYER.common_itembag = ItemBag()
                    for item in items_from(rollback_result["gvars"]):
                        PLAYER.common_itembag.add(item)
                    PLAYER.itembag = ItemBag()
                    if len(rollback_result["vars"]) != 0:
                        PLAYER.itembag.items.pop(0)
                    for variable_info_list in rollback_result["vars"]:
                        PLAYER.add_local_item_layer(items_from(variable_info_list))

                    PLAYER.restore_history(player_history)
                    PLAYER.log_lists = player_history["log_lists"]
                    PLAYER.move_history = player_history["move_history"]
                    self.sender.programCodeWindow.truncate_history(self.sender.programCodeWindow.rollback_index)
                    fieldmap.warp_player(fieldmap.name, player_history["x"], player_history["y"])
                    # RPは巻き戻しでも戻さない (巻き戻してやり直して何度も巻き戻せないようにするため)
                    PLAYER.status["RP"] -= ROLLBACK_RP_COST
                    PLAYER.heal_rollback_mistake_damage(player_history)
                    MSGWND.set(
                        f"Went back to right before line {player_history['line']} (RP -{ROLLBACK_RP_COST})" if ISENGLISH else
                        f"{player_history['line']}行目の処理の実行前まで巻き戻しました (RP -{ROLLBACK_RP_COST})"
                    )
                else:
                    self.sender.send_event(Game2DebuggerEvent(rollback = False))
                    self.sender.receive_json()
                    MSGWND.set("Stopped the rollback" if ISENGLISH else "巻き戻しを取り止めました")
                self.sender.programCodeWindow.rollback_index = None
            elif self.choice_type == 'hint':
                if self.choice_messages[self.selecting_choice_index] in ("はい", "Yes"):
                    PLAYER.receive_hint(fieldmap)
                else:
                    self.set("Stopped getting a hint" if ISENGLISH else "ヒントの取得を取り止めました")
            elif self.choice_type == 'rollback_to_init':
                if self.choice_messages[self.selecting_choice_index] in ("はい", "Yes"):
                    PLAYER.hint_targets = []
                    player_history = self.sender.programCodeWindow.history[0]
                    PLAYER.restore_history(player_history)
                    self.sender.programCodeWindow.truncate_history(1)
                    fieldmap.warp_player(fieldmap.name, player_history["x"], player_history["y"])
                    PLAYER.heal_rollback_mistake_damage(player_history)

                    MSGWND.set("Went back to right after the game began" if ISENGLISH else "ゲーム開始時点まで巻き戻しました")
                else:
                    MSGWND.set("Stopped the rollback" if ISENGLISH else "巻き戻しを取り止めました")
            elif self.choice_type == 'finished':
                PLAYER.game_status = "goaled"

            self.choice_messages = []
            self.choice_type = ""
            self.selecting_choice_index = 0
            return

        if not self.is_visible:
            return

        # 現在のページが最後のページだったらウィンドウを閉じる
        if self.hide_flag:
            if PLAYER.completed_checked_func_location:
                PLAYER.checked_funcs.pop(PLAYER.completed_checked_func_location, [])
                PLAYER.completed_checked_func_location = None
            self.hide()
        # ▼が表示されてれば次のページへ
        if self.next_flag:
            self.start_page_effects(self.cur_page + 1)
            self.cur_page += 1
            self.cur_pos = 0
            self.next_flag = False


class PauseWindow(Window):
    """ポーズウィンドウ (ゲーム/ステージ選択画面に戻るボタン、ゲームを終了するボタン、音量の設定、ページを切り替えて見る操作説明)"""
    TEXT_COLOR = (255, 255, 255)
    TO_GAME_BG_COLOR = (0, 0, 255)
    TO_GAME_FONT_COLOR = (255, 255, 255)
    TO_SSELECT_BG_COLOR = (255, 0, 0)
    TO_SSELECT_FONT_COLOR = (255, 255, 255)
    # 操作説明の画像の大きさ。画面全体を縮めた画像もあるので大きめにし、1ページに画像を2枚まで縦に並べる
    # 縦横比 5:4。画面 1024×768 で2枚並べても、下端が白枠の内側から10px以上空く
    GUIDE_IMAGE_SIZE = (275, 220)
    GUIDE_IMAGE_GAP = 8  # 縦に並べた画像の間隔
    GUIDE_IMAGE_TO_TEXT_GAP = 20  # 画像の右端から説明文の左端までの間隔
    GUIDE_TEXT_FONT_SIZE = 20  # 操作説明の文字の大きさ (一番長い行が右のページ切り替えボタンに重ならない大きさ)
    GUIDE_TEXT_LINE_GAP = 4  # 操作説明の行と行の間隔
    # ステージ選択画面に戻るボタンと見分けられる色にする
    QUIT_BG_COLOR = (70, 70, 70)
    QUIT_FONT_COLOR = (255, 255, 255)
    # ゲームを終了するかの確認
    QUIT_CONFIRM_SIZE = (520, 210)
    QUIT_CONFIRM_BG_COLOR = (20, 20, 20)
    QUIT_CONFIRM_OVERLAY_COLOR = (0, 0, 0, 170)
    QUIT_CONFIRM_WARNING_COLOR = (255, 225, 40)
    QUIT_CONFIRM_TITLE_FONT_SIZE = 26
    QUIT_CONFIRM_BUTTON_SIZE = (220, 54)
    QUIT_CONFIRM_PADDING = 30  # 白枠とボタンの間隔
    # 「Pause」ラベル、ゲーム/ステージ選択画面に戻るボタン・ゲームを終了するボタン、操作説明を、上から順に並べる
    SOUND_WINDOW_TO_TITLE_GAP = 20  # 音量の設定の下端から「Pause」ラベルの上端までの間隔
    TITLE_FONT_SIZE = 40
    TITLE_TO_MENU_BUTTON_GAP = 20  # 「Pause」ラベルの下端からボタンの上端までの間隔
    # 一番長い「ステージ選択画面に戻る (Q)」が MENU_BUTTON_FONT_SIZE のまま収まる幅
    MENU_BUTTON_SIZE = (270, 64)
    MENU_BUTTON_FONT_SIZE = 20
    MENU_BUTTON_GAP = 16  # 3つのボタンの間隔
    MENU_BUTTON_TO_GUIDE_GAP = 30  # ボタンの下端から操作説明の上端までの間隔
    GUIDE_PAGE_BUTTON_MARGIN = 40  # ページ切り替えボタンと画面の左右の端との間隔 (画像・説明文と重ならないよう外側に寄せる)
    GUIDE_PAGE_BUTTON_SIZE = 64  # ページ切り替えボタンの大きさ (ゲーム画面の矢印ボタン BUTTON_WIDTH とは別に決める)
    GUIDE_PAGE_LABEL_GAP = 6  # ページ切り替えボタンの下端から、その下に添えるキー名の上端までの間隔
    GUIDE_PAGE_LABEL_FONT_SIZE = 20  # ページ切り替えのキー名とページ番号の文字の大きさ
    GUIDE_LEFT_OFFSET = 360  # 画面の中央から操作説明の画像の左端までの距離 (画像と説明文が左右のボタンの間の中央に来るように決める)

    def __init__(self, rect):
        Window.__init__(self, rect, 16)

        self.sm_window = SoundManageWindow(pygame.Rect(self.rect.width * 4/5 - 10, 50, self.rect.width * 1/5, 90))
        # 「Pause」ラベルは、音量の設定の下端から間隔を空けて置く
        self.title_y = self.sm_window.y + self.sm_window.height + self.SOUND_WINDOW_TO_TITLE_GAP
        button_width, button_height = self.MENU_BUTTON_SIZE
        button_y = self.title_y + self.font.get_rect("Pause", size=self.TITLE_FONT_SIZE).height + self.TITLE_TO_MENU_BUTTON_GAP
        button_pitch = button_width + self.MENU_BUTTON_GAP
        buttons_left = (self.rect.width - (button_pitch * 3 - self.MENU_BUTTON_GAP)) // 2
        self.button_toGame_rect, self.button_toStageSelect_rect, self.button_quit_rect = (
            pygame.Rect(buttons_left + button_pitch * i, button_y, button_width, button_height) for i in range(3))
        # 終了すると進み具合を失うので、「ゲームを終了」を押したら確認を出し、「終了する」を押したときだけ終了する
        self.is_quit_confirm_visible = False
        self.quit_confirm_rect = pygame.Rect((0, 0), self.QUIT_CONFIRM_SIZE)
        self.quit_confirm_rect.center = self.rect.center
        confirm_buttons_bottom = self.quit_confirm_rect.bottom - 26
        self.keep_playing_button_rect = pygame.Rect((0, 0), self.QUIT_CONFIRM_BUTTON_SIZE)
        self.keep_playing_button_rect.bottomleft = (self.quit_confirm_rect.left + self.QUIT_CONFIRM_PADDING, confirm_buttons_bottom)
        self.decide_quit_button_rect = pygame.Rect((0, 0), self.QUIT_CONFIRM_BUTTON_SIZE)
        self.decide_quit_button_rect.bottomright = (self.quit_confirm_rect.right - self.QUIT_CONFIRM_PADDING, confirm_buttons_bottom)
        self.guide_top_y = button_y + button_height + self.MENU_BUTTON_TO_GUIDE_GAP  # 操作説明の1枚目の画像の上端
        # ポーズウィンドウはステージの開始時に作られ、ステージ中は INPUT_MODE が変わらないので、ここで操作方法に合う画像と説明文を選ぶ
        # (タッチパネルではパソコンのキーボードを受け付けないので、キーの代わりに画面上のボタンで説明する)
        is_touch = INPUT_MODE == "touch"
        guide_image_names = [("move", "dash"), ("door", "characheckcondition"), ("expression",), ("item_open", "warp"), (f"command_window_on_{INPUT_MODE}", "stdin"), ("game_quit",), ("status", f"hint_{INPUT_MODE}"), (f"rollback_{INPUT_MODE}", "rollback_heal"), ("click", "scroll"), ("goal",)]
        self.guide_images_list = [tuple(pygame.transform.smoothscale(load_image(GUIDE_IMAGE_DIR, f"{name}.png"), self.GUIDE_IMAGE_SIZE) for name in names) for names in guide_image_names]
        self.guide_texts_list = [
            [["矢印ボタンで移動します" if is_touch else "矢印キーかWASDキーで移動します"], ["矢印ボタンを押し続けるとダッシュします" if is_touch else "矢印キーかWASDキーを押し続けるとダッシュします"]],
            [["Forwardボタンは前方へのアクションです" if is_touch else "space/Enterキーは前方へのアクションです", "条件文のキャラに向かうドアを開けます"], ["条件文のキャラに話しかけます", "条件が合致しないとダメージです"]],
            [["次の処理が計算式のとき", "白色のキャラに話しかけて実行します"]],
            [["Footボタンで足元のアクションを行います" if is_touch else "fキーで足元のアクションを行います", "宝箱を開けると変数に応じたアイテム", "を取得できます"], ["ワープゾーンは条件文に対応しています", "合致する条件のワープゾーンに入りましょう"]],
            [["Commandボタンでコマンドの候補を出します" if is_touch else "cキーでコマンドの候補を出します", "rollbackを選ぶと、過去の処理に戻れます"], ["プログラムが入力待ちになったら", "stdinを選び、\"3 2\"のように値を入力します"]],
            [["ポーズ画面の「ゲームを終了」ボタンで", "ゲームを終了します"] + (["(ウィンドウのＸボタンでも終了できます)"] if HAS_CLOSE_BUTTON else [])],
            [["左上のハートはHP、巻貝はMP、渦巻きはRPです", "HPが0になるとゲームオーバーです"],
             ["ステータスの巻貝のボタンを押すと" if is_touch else "mキーかステータスの巻貝のボタンを押すと", f"MP{HINT_MP_COST}を消費して、次の行動のヒントが出ます",
              "次の行動のキャラや宝箱が点滅し、", "ミニマップの矢印で方向が分かります"]],
            [["渦巻きのボタンか、Commandボタンの" if is_touch else "rキーか渦巻きのボタン、またはcキーの", "候補のrollbackで巻き戻す行を選びます",
              f"RP{ROLLBACK_RP_COST}を消費して、選んだ行の", "処理の直前に戻れます"],
             ["巻き戻すと、巻き戻し先からのミスで", "減ったHPの半分を回復します"]],
            [["ウィンドウ内のボタンやアイテムは", "タップすると詳しい情報が見られます", "「▶」のあるアイテムは、もう一度", "タップすると中が見られます"] if is_touch else
             ["ボタンはクリック、アイテムは", "カーソルを当てて詳しい情報を見られます", "「▶」のあるアイテムは、", "クリックすると中が見られます"],
             ["ウィンドウの中は指でなぞると" if is_touch else "ウィンドウの中はドラッグや", "スクロールできます" if is_touch else "ホイールでスクロールできます"]],
            [["ダンジョンを進んでこの色の", "ゴールキャラを目指しましょう!!"]]
        ]
        self.guide_texts_list_en = [
            [["move with arrow buttons" if is_touch else "move with arrow keys or WASD keys"], ["keep holding an arrow button to dash" if is_touch else "keep holding an arrow or WASD key to dash"]],
            [["action to forward with Forward button" if is_touch else "action to forward with space or Enter key", "open a door to a conditional character"], ["talk to conditional characters", "get damaged if the condition is incorrect"]],
            [["if the next is expression,", "talk to a white character"]],
            [["Foot button for action on foot" if is_touch else "f key for action on foot", "open treasure box,", "then get item of variable"], ["warp zones are for conditions", "get into a warp zone with correct condition"]],
            [["Command button to show the commands" if is_touch else "c key to show the commands", "choose rollback to go back to the past"], ["when the program waits for input,", "choose stdin, then type like \"3 2\""]],
            [["push Quit game on the pause screen", "to quit the game"] + (["(the Ｘ button of the window also works)"] if HAS_CLOSE_BUTTON else [])],
            [["heart: HP, shell: MP, swirl: RP", "game is over as HP reaches 0"],
             ["push the shell button in status" if is_touch else "press m key or the shell button in status", f"spend {HINT_MP_COST} MP to get a hint of next action",
              "the next character or box blinks,", "the minimap arrow shows its direction"]],
            [["push the swirl button, or choose" if is_touch else "press r key, the swirl button, or choose", "rollback with Command button," if is_touch else "rollback in the commands (c key),",
              f"then choose a line and spend {ROLLBACK_RP_COST} RP", "to go back to just before it"],
             ["rollback recovers half of the HP", "lost by mistakes since that line"]],
            [["tap buttons or items to see details,", "tap an item with \"▶\" again to open it"] if is_touch else
             ["click buttons or hover over items", "to see more details,", "click an item with \"▶\" to open it"],
             ["slide a finger" if is_touch else "drag or use the wheel", "to scroll in windows"]],
            [["get deeper in a dungeon", "to a Goal character !!"]]
        ]
        self.guide_images_index = 0
        # ページ切り替えボタンは、2枚並びのページの画像と画像の間の高さに置く
        page_button_size = self.GUIDE_PAGE_BUTTON_SIZE
        page_button_y = self.guide_top_y + self.GUIDE_IMAGE_SIZE[1] + self.GUIDE_IMAGE_GAP // 2 - page_button_size // 2
        self.button_right = Button("arrow.png", self.rect.width - self.GUIDE_PAGE_BUTTON_MARGIN - page_button_size, page_button_y, 0, "right", page_button_size)
        self.button_left = Button("arrow.png", self.GUIDE_PAGE_BUTTON_MARGIN, page_button_y, 180, "left", page_button_size)
        self.guide_image_x = self.rect.width // 2 - self.GUIDE_LEFT_OFFSET

    def change_guide_page(self, step: int):
        """操作説明のページを step だけ進める (最後のページの次は最初のページに戻る)"""
        self.guide_images_index = (self.guide_images_index + step) % len(self.guide_images_list)
        SMANAGER.play_se("scroll")

    def draw(self, screen: pygame.Surface):
        """ポーズ画面を描画する"""
        if not self.is_visible:
            return

        Window.draw(self)

        surf, rect = self.font.render("Pause", self.TEXT_COLOR, size=self.TITLE_FONT_SIZE)
        self.surface.blit(surf, ((self.rect.width - rect[2]) // 2, self.title_y))

        # ゲームに戻るボタン、ステージ選択メニューに戻るボタン、ゲームを終了するボタン (キーボード・マウスを選んだときは、括弧内に使うキーを添える)
        # 終了には、押し間違いを防ぐためキーを割り当てない
        is_keyboard = INPUT_MODE == "keyboard"
        for button_rect, bg_color, label, key_name, font_color in (
            (self.button_toGame_rect, SUPPORT_BLUE if COLOR_SUPPORT else self.TO_GAME_BG_COLOR, "Back to game" if ISENGLISH else "ゲームに戻る", "P", self.TO_GAME_FONT_COLOR),
            (self.button_toStageSelect_rect, SUPPORT_ORANGE if COLOR_SUPPORT else self.TO_SSELECT_BG_COLOR, "Back to Stage select" if ISENGLISH else "ステージ選択画面に戻る", "Q", self.TO_SSELECT_FONT_COLOR),
            (self.button_quit_rect, self.QUIT_BG_COLOR, "Quit game" if ISENGLISH else "ゲームを終了", None, self.QUIT_FONT_COLOR),
        ):
            face = draw_raised_button(self.surface, button_rect, bg_color, is_button_held(button_rect))
            if key_name is not None:
                face = draw_button_key(self.surface, face, key_name, 2)
            # ボタン幅に収まらない場合は収まるまで文字を小さくする
            label_size = self.MENU_BUTTON_FONT_SIZE
            while label_size > 8 and self.font.get_rect(label, size=label_size).width > face.width - 20:
                label_size -= 1
            label_surf, _ = self.font.render(label, font_color, size=label_size)
            self.surface.blit(label_surf, label_surf.get_rect(center=face.center))

        guide_images = self.guide_images_list[self.guide_images_index]
        # 画像が1枚のページは、2枚並べたときの範囲の縦の中央 (ページ切り替えボタンと同じ高さ) に置く
        y = self.guide_top_y if len(guide_images) > 1 else self.guide_top_y + (self.GUIDE_IMAGE_SIZE[1] + self.GUIDE_IMAGE_GAP) // 2
        image_x = self.guide_image_x
        text_x = image_x + self.GUIDE_IMAGE_SIZE[0] + self.GUIDE_IMAGE_TO_TEXT_GAP

        for i, image in enumerate(guide_images):
            self.surface.blit(image, (image_x, y))
            text_y = y
            guide_texts = self.guide_texts_list_en if ISENGLISH else self.guide_texts_list
            for text in guide_texts[self.guide_images_index][i]:
                surf, rect = self.font.render(text, self.TEXT_COLOR, size=self.GUIDE_TEXT_FONT_SIZE)
                self.surface.blit(surf, (text_x,text_y))
                text_y += self.GUIDE_TEXT_FONT_SIZE + self.GUIDE_TEXT_LINE_GAP

            y += self.GUIDE_IMAGE_SIZE[1] + self.GUIDE_IMAGE_GAP

        self.button_left.draw(self.surface)
        self.button_right.draw(self.surface)
        # キーボード・マウスを選んだときは、ページを切り替えるキーをボタンの下に添える
        if is_keyboard:
            for button, key_labels in ((self.button_left, "←A"), (self.button_right, "→D")):
                for label, side in zip(key_labels, ("right", "left")):
                    key = pygame.transform.scale_by(key_icon(label), 1.5)
                    x = button.rect.centerx - 2 - key.get_width() if side == "right" else button.rect.centerx + 2
                    self.surface.blit(key, (x, button.rect.bottom + self.GUIDE_PAGE_LABEL_GAP))
        # 今のページ番号 / 全ページ数 を、右下 (右のページ切り替えボタンの真下) に表示する
        page_surf, _ = self.font.render(f"{self.guide_images_index + 1} / {len(self.guide_images_list)}", self.TEXT_COLOR, size=self.GUIDE_PAGE_LABEL_FONT_SIZE)
        self.surface.blit(page_surf, page_surf.get_rect(midbottom=(self.button_right.rect.centerx, self.rect.height - self.EDGE_WIDTH - 10)))

        self.sm_window.draw(self.surface)
        if self.is_quit_confirm_visible:
            self.draw_quit_confirm()

        Window.blit(self, screen)

    def show_quit_confirm(self):
        """ゲームを終了するかの確認を出す (ゲーム中に×ボタンを押したときは、ポーズ画面ごと出してゲームを止める)"""
        self.is_quit_confirm_visible = True
        self.show()

    def draw_quit_confirm(self):
        """ゲームを終了するかの確認を、ポーズ画面を暗くした上に描く"""
        overlay = pygame.Surface(self.surface.get_size(), pygame.SRCALPHA)
        overlay.fill(self.QUIT_CONFIRM_OVERLAY_COLOR)
        self.surface.blit(overlay, (0, 0))
        pygame.draw.rect(self.surface, self.QUIT_CONFIRM_BG_COLOR, self.quit_confirm_rect)
        pygame.draw.rect(self.surface, self.TEXT_COLOR, self.quit_confirm_rect, self.EDGE_WIDTH)

        center_x, top = self.quit_confirm_rect.centerx, self.quit_confirm_rect.top
        for text, size, color, center in (
            ("Quit the game?" if ISENGLISH else "ゲームを終了しますか?", self.QUIT_CONFIRM_TITLE_FONT_SIZE, self.TEXT_COLOR, (center_x, top + 42)),
            ("Your progress in this stage will be lost" if ISENGLISH else "このステージの進み具合は残りません", self.MENU_BUTTON_FONT_SIZE, self.QUIT_CONFIRM_WARNING_COLOR, (center_x, top + 80)),
        ):
            surf, _ = self.font.render(text, color, size=size)
            self.surface.blit(surf, surf.get_rect(center=center))
        for button_rect, bg_color, label, font_color in (
            (self.keep_playing_button_rect, SUPPORT_BLUE if COLOR_SUPPORT else self.TO_GAME_BG_COLOR, "Keep playing" if ISENGLISH else "ゲームを続ける", self.TO_GAME_FONT_COLOR),
            (self.decide_quit_button_rect, SUPPORT_ORANGE if COLOR_SUPPORT else self.TO_SSELECT_BG_COLOR, "Quit" if ISENGLISH else "終了する", self.TO_SSELECT_FONT_COLOR),
        ):
            face = draw_raised_button(self.surface, button_rect, bg_color, is_button_held(button_rect))
            surf, _ = self.font.render(label, font_color, size=self.MENU_BUTTON_FONT_SIZE)
            self.surface.blit(surf, surf.get_rect(center=face.center))


class WandGlow:
    """魔法の杖 (ポインタ) を振ったことを表す、薄紫の光。操作は止めずに、画面の上に重ねて描く"""
    FRAMES = 24
    PEAK_FRAME = 6  # ここまで明るくなり、後は消えていく
    COLOR = (105, 70, 145)  # 画面に足す色 (一番明るいとき)
    STAR_COLOR = (255, 240, 255)
    STARS = 12
    STAR_DISTANCE = 230  # 光の粒がプレイヤーから飛ぶ距離

    def __init__(self):
        self.frame = self.FRAMES

    def start(self):
        self.frame = 0

    def draw(self, screen: pygame.Surface, center: tuple[int, int]):
        """光を1フレーム分描いて進める。center はプレイヤーの画面上の位置"""
        if self.frame >= self.FRAMES:
            return
        self.frame += 1
        if self.frame <= self.PEAK_FRAME:
            strength = self.frame / self.PEAK_FRAME
        else:
            strength = (self.FRAMES - self.frame) / (self.FRAMES - self.PEAK_FRAME)
        # 色を足すので、暗い所も文字も、見えるまま明るくなる
        screen.fill([round(value * strength) for value in self.COLOR], special_flags=pygame.BLEND_RGB_ADD)

        progress = 1 - (1 - self.frame / self.FRAMES) ** 2
        for i in range(self.STARS):
            # 隣の粒と距離と大きさを変えて、散らばって見えるようにする
            distance = self.STAR_DISTANCE * progress * (0.55 + 0.45 * (i * 5 % 7) / 6)
            angle = math.tau * i / self.STARS
            position = (center[0] + distance * math.cos(angle), center[1] + distance * math.sin(angle))
            self.draw_star(screen, position, (8 + i * 3 % 6) * strength)

    def draw_star(self, screen: pygame.Surface, position: tuple[float, float], radius: float):
        """四方にとがった光の粒"""
        if radius < 1:
            return
        x, y = position
        waist = radius * 0.25
        points = [(x, y - radius), (x + waist, y - waist), (x + radius, y), (x + waist, y + waist),
                  (x, y + radius), (x - waist, y + waist), (x - radius, y), (x - waist, y - waist)]
        pygame.draw.polygon(screen, self.STAR_COLOR, points)


@dataclass
class ItemCell:
    """アイテムウィンドウの1マス"""
    # アイテムウィンドウの一番上の階層からの位置 (グローバル変数か, 変数名, 宣言の行) と子要素の名前の並び。
    # 巻き戻しでは ItemValue が作り直されるので、ItemValue そのものではなくこれで覚える
    path: tuple
    itemvalue: ItemValue
    label: str


class ItemWindow(ScrollableWindow):
    """アイテムウィンドウ。変数を正方形のマスで並べる

    マスには、今いる階層 (一番上か、開いた変数の中) の変数だけを出し、名前で検索したときは全ての階層から探して出す。
    ポインタの中では、マスの代わりに、指す先の配列などの値をオフセットごとに全て並べた一覧を出す。
    開いているファイルの FILE * の中では、ファイルの内容を出す。
    計算の解説が長くて情報のウィンドウに収まらないときは、変数を開くと (中の要素があれば、開いた後の「計算」ボタンで) 全て出す。
    詳しい情報は、キーボード・マウスではカーソルを当てたマス、タッチパネルではタップしたマスについて、左隣に出す
    """
    SCROLL_X = False
    TITLE_HEIGHT = ScrollableWindow.ICON_TITLE_HEIGHT
    WHITE = pygame.Color(255, 255, 255, 255)
    BLACK = pygame.Color(0, 0, 0, 255)
    CYAN = pygame.Color(100, 248, 248, 255)
    GRAY = pygame.Color(170, 170, 170, 255)
    YELLOW = pygame.Color(255, 220, 90, 255)
    GLOBAL_NAME_COLOR = pygame.Color(110, 230, 110, 255)

    COLUMNS = 4
    CELL_SIZE = 64
    CELL_GAP = 4
    CELL_COLOR = pygame.Color(38, 38, 58, 255)
    CELL_SELECTED_COLOR = pygame.Color(80, 80, 120, 255)
    CELL_BORDER_COLOR = pygame.Color(110, 110, 130, 255)
    CELL_ICON_SIZE = 24
    CELL_FONT_SIZE = 12
    BOTTOM_MARGIN = 2  # 一番下までスクロールしたときに、BOTTOM_PADDING に加えてマスの下に空ける余白
    TAP_MOVE_LIMIT = 6  # 押してからこれより動いたら、スクロールとみなしてマスを開かない (px)
    ELLIPSIS = ".."

    # タイトルと、スクロールするマスの間の行 (戻るボタンと今の階層、または検索の件数)
    NAV_ROW_TOP = 42
    NAV_ROW_HEIGHT = 28
    BACK_BUTTON_SIZE = (30, 24)
    NAV_FONT_SIZE = 16

    LIST_LINE_HEIGHT = 24
    LIST_POINTEE_COLOR = pygame.Color(60, 60, 160, 255)  # ポインタがそのまま指す先 (*p) の行の帯
    LIST_POINTEE_SELECTED_COLOR = pygame.Color(95, 95, 200, 255)
    LIST_EDGE_COLOR = pygame.Color(255, 170, 90, 255)  # 範囲の端を示す文
    # 計算の解説。計算式と、その内容の色を分ける
    CALC_EXPR_COLOR = pygame.Color(100, 248, 248, 255)
    CALC_TEXT_COLOR = pygame.Color(255, 255, 255, 255)
    CALC_LINE_HEIGHT = 20
    CALC_STEP_GAP = 11  # 計算の段階の間 (中央に横線を引く)
    CALC_TEXT_INDENT = 10
    CALC_BUTTON_SIZE = (58, 26)
    CALC_CACHE_SIZE = 200  # 超えたら全て捨てて作り直す
    INFO_MAX_CALC_LINES = 6  # 情報のウィンドウに出す、計算の解説の行数の上限

    FILE_NUMBER_GAP = 10  # ファイルの行番号と内容の間

    CLEAR_MARK_COLOR = pygame.Color(220, 60, 60, 255)

    SEARCH_BOX_WIDTH = 154
    SEARCH_BOX_HEIGHT = 26
    SEARCH_FONT_SIZE = 14
    SEARCH_TEXT_X = 26  # 虫めがねの右
    SEARCH_CLEAR_WIDTH = 24
    SEARCH_MAX_LEN = 40
    SEARCH_BOX_COLOR = pygame.Color(60, 60, 70, 255)

    INFO_WIDTH = 240
    INFO_GAP = 6
    INFO_PADDING = 12
    INFO_BG_COLOR = pygame.Color(16, 16, 40, 240)
    INFO_LINE_HEIGHT = 20
    INFO_FONT_SIZE = 14
    INFO_VALUE_X = 100
    INFO_MAX_MEMBERS = 8
    INFO_BUTTON_SIZE = (120, 28)

    def __init__(self, rect, player):
        ScrollableWindow.__init__(self, rect, self.NAV_FONT_SIZE)
        self.load_title_icon("title_item.png")
        self.player = player
        self.itemChips = ItemChips()
        self.fonts = {size: CachedFont(resource_path(FONT_DIR + FONT_NAME), size)
                      for size in {self.CELL_FONT_SIZE, self.SEARCH_FONT_SIZE, self.INFO_FONT_SIZE, self.NAV_FONT_SIZE}}
        self.wand_glow = WandGlow()

        # 開いている変数 (空なら一番上の階層) と、開く前のスクロール位置
        self.path: tuple = ()
        self.offsets_before_open: list[int] = []
        self.is_calc_shown = False  # 開いている変数の、計算の解説を出しているか
        self.last_item_counts: tuple[int, int] | None = None  # 関数の階層の数と、今の関数の変数の数

        self.search_text = ""
        self.is_search_focused = False
        right = self.view_width - 2
        self.search_rect = pygame.Rect(right - self.SEARCH_BOX_WIDTH, self.TITLE_ICON_TOP + 3, self.SEARCH_BOX_WIDTH, self.SEARCH_BOX_HEIGHT)
        self.search_clear_rect = pygame.Rect(self.search_rect.right - self.SEARCH_CLEAR_WIDTH, self.search_rect.y, self.SEARCH_CLEAR_WIDTH, self.search_rect.height)
        self.back_button_rect = pygame.Rect((10, self.NAV_ROW_TOP), self.BACK_BUTTON_SIZE)
        # 一覧を出しているポインタと、*p が上から何行目か。変わったら (開いたときと p++ など)、*p の行が見えるようにスクロールする
        self.list_position: tuple[tuple, int] | None = None

        # 内容を出しているファイルの名前と、読んだときの更新時刻と大きさ。変わったら読み直す
        self.file_state: tuple[str, tuple[int, int] | None] | None = None
        self.file_lines: list[str] = []

        self.calc_button_rect = pygame.Rect((0, self.NAV_ROW_TOP - 1), self.CALC_BUTTON_SIZE)
        self.calc_button_rect.right = right

        self.calc_steps_cache: dict[tuple[str, int], list[list[tuple[str, bool]]]] = {}

        # 以下は描くたびに作り直す。範囲は画面上の座標
        self.cells: list[tuple[pygame.Rect, ItemCell]] = []
        self.info_button_rect: pygame.Rect | None = None

        self.tapped_path: tuple | None = None  # タッチパネルで、情報を出しているマス
        self.pressed: tuple[object, tuple[int, int]] | None = None  # 押した対象と、押した位置

    # region 表示するマスを決める
    def root_cells(self) -> list[ItemCell]:
        """一番上の階層のマス (グローバル変数、今の関数のローカル変数の順)"""
        return [ItemCell(((is_global, item.name, item.line),), item.itemvalue, item.name)
                for is_global, bag in ((True, PLAYER.common_itembag), (False, PLAYER.itembag))
                for item in bag.get_current_item_layer()]

    def child_cells(self, cell: ItemCell) -> list[ItemCell]:
        if cell.itemvalue.type == "FILE *":
            return []
        return [ItemCell((*cell.path, key), child, child.display_name) for key, child in cell.itemvalue.children.items()]

    def find_cell(self, path: tuple) -> ItemCell | None:
        """path の変数のマス。もうアイテムにないときは None"""
        cells = self.root_cells()
        found = None
        for depth in range(1, len(path) + 1):
            found = next((cell for cell in cells if cell.path == path[:depth]), None)
            if found is None:
                return None
            cells = self.child_cells(found)
        return found

    def search_cells(self) -> list[ItemCell]:
        """名前 (people[1].age のような全体の名前) に検索の文字を含む変数。完全に一致したものを先頭に出す

        親の名前が一致したら、その子要素の名前も必ず一致するので、親だけを出す
        """
        query = self.search_text.strip().lower()
        found: list[ItemCell] = []

        def search(cells: list[ItemCell]):
            for cell in cells:
                if query in cell.itemvalue.var_name.lower():
                    found.append(ItemCell(cell.path, cell.itemvalue, cell.itemvalue.var_name))
                else:
                    search(self.child_cells(cell))

        search(self.root_cells())
        return sorted(found, key=lambda cell: cell.label.lower() != query)

    def is_searching(self) -> bool:
        return bool(self.search_text.strip())

    def update_path(self):
        """新しい変数を取ったときと関数を移ったときは一番上の階層に戻し、開いている変数がなくなったときは、残っている親まで戻る"""
        item_counts = (len(PLAYER.itembag.items), len(PLAYER.itembag.get_current_item_layer()))
        if self.last_item_counts is not None and (item_counts[0] != self.last_item_counts[0] or item_counts[1] > self.last_item_counts[1]):
            self.go_to_root()
        self.last_item_counts = item_counts

        while self.path and self.find_cell(self.path) is None:
            self.leave()
        # プログラムが進んで計算の解説がなくなったら、解説を出す前の所へ戻る
        if self.path and not self.has_long_calc(cell := self.find_cell(self.path)):
            self.is_calc_shown = False
            # ファイルを閉じたときも戻る
            if not self.child_cells(cell) and self.get_open_file(cell.itemvalue) is None:
                if cell.itemvalue.type == "FILE *":
                    SMANAGER.play_se("file_close")
                self.leave()

    def go_to_root(self):
        self.path = ()
        self.is_calc_shown = False
        self.offsets_before_open = []
        self.tapped_path = None
        self.offset_y = 10

    def leave(self):
        """1つ上の階層に戻る"""
        self.path = self.path[:-1]
        self.is_calc_shown = False
        self.tapped_path = None
        self.offset_y = self.offsets_before_open.pop() if self.offsets_before_open else 10

    def is_openable(self, cell: ItemCell) -> bool:
        """押すと、中の要素、ファイルの内容、計算の解説の全体のどれかが見られるか"""
        return self.get_open_file(cell.itemvalue) is not None or bool(self.child_cells(cell)) or self.has_long_calc(cell)

    def has_long_calc(self, cell: ItemCell) -> bool:
        """計算の解説が、情報のウィンドウに収まらない長さか

        FILE * は、押すとファイルの内容を出すので、解説は省略せずに情報のウィンドウに全て出す
        """
        if cell.itemvalue.type == "FILE *":
            return False
        steps = self.get_calc_steps(cell.itemvalue, self.INFO_WIDTH - self.INFO_PADDING * 2)
        return sum(len(step) for step in steps) > self.INFO_MAX_CALC_LINES

    def get_open_file(self, itemvalue: ItemValue) -> str | None:
        """itemvalue で開いているファイルの名前 (" で囲まれている)"""
        if itemvalue.type != "FILE *" or itemvalue.value is None:
            return None
        # サーバが送るアドレスの桁数は、巻き戻しの後などで違う (0x1f94... と 0x00000001f94...) ので、数値で比べる
        try:
            address = int(itemvalue.value, 16)
        except ValueError:
            return None
        return next((filename for file_address, filename in PLAYER.address_to_fname.items() if int(file_address, 16) == address), None)

    def open_cell(self, cell: ItemCell):
        """子要素、ファイルの内容、計算の解説のどれかを、ウィンドウの中に表示する"""
        if not self.is_openable(cell):
            return

        # 検索の結果から開いたときも、戻るボタンで親の階層へ順に戻れるようにする
        self.offsets_before_open = (self.offsets_before_open[:len(cell.path) - 1] if not self.is_searching() else [])
        self.offsets_before_open += [10] * (len(cell.path) - 1 - len(self.offsets_before_open)) + [10 if self.is_searching() else self.offset_y]
        self.path = cell.path
        self.is_calc_shown = not self.child_cells(cell) and self.get_open_file(cell.itemvalue) is None
        self.search_text = ""
        self.tapped_path = None
        self.offset_y = 10
        if cell.itemvalue.has_pointee():
            SMANAGER.play_se("open_pointer_window")
            self.wand_glow.start()
        elif cell.itemvalue.type == "FILE *":
            SMANAGER.play_se("file_open")

    def close_popups(self):
        """プレイヤーが動いたときなどに、タップで出した情報を閉じる"""
        self.tapped_path = None
    # endregion

    # region 操作
    def target_at(self, pos: tuple[int, int]) -> object:
        """画面上の座標 pos にある、押せるもの。マスなら、その path"""
        if self.info_button_rect is not None and self.info_button_rect.collidepoint(pos):
            return "info_button"
        local_pos = (pos[0] - self.x, pos[1] - self.y)
        if self.search_text and self.search_clear_rect.collidepoint(local_pos):
            return "search_clear"
        if self.search_rect.collidepoint(local_pos):
            return "search"
        if self.path and not self.is_searching():
            if self.back_button_rect.collidepoint(local_pos):
                return "back"
            if not self.is_calc_shown and self.calc_button_rect.collidepoint(local_pos) and self.has_long_calc(self.find_cell(self.path)):
                return "calc"
        return next((cell.path for rect, cell in self.cells if rect.collidepoint(pos)), None)

    def press(self, pos: tuple[int, int], can_type: bool) -> bool:
        """マウスを押したとき。ほかのウィンドウに重なる情報のボタンを押したときは True を返す

        can_type: 検索の文字を打てるか (メッセージの表示中やコマンドの入力中は、キーをそちらで使うので打てない)
        """
        target = self.target_at(pos)
        self.pressed = (target, pos)
        self.is_search_focused = can_type and target in ("search", "search_clear")
        return target == "info_button"

    def release(self, pos: tuple[int, int]):
        """マウスを離したとき。押したときと同じものの上なら実行する"""
        if self.pressed is None:
            return
        (target, pressed_pos), self.pressed = self.pressed, None
        if target != self.target_at(pos) or math.dist(pos, pressed_pos) > self.TAP_MOVE_LIMIT:
            return

        if target == "search_clear":
            self.search_text = ""
            self.offset_y = 10
        elif target == "back":
            cell = self.find_cell(self.path)
            if self.is_calc_shown and cell and self.child_cells(cell):
                self.is_calc_shown = False
                self.offset_y = 10
                return
            if cell and cell.itemvalue.has_pointee():
                SMANAGER.play_se("close_pointer_window")
            elif cell and cell.itemvalue.type == "FILE *":
                SMANAGER.play_se("file_close")
            self.leave()
        elif target == "calc":
            self.is_calc_shown = True
            self.tapped_path = None
            self.offset_y = 10
        elif target == "info_button":
            if self.tapped_path is not None and (cell := self.find_cell(self.tapped_path)):
                self.open_cell(cell)
        elif isinstance(target, tuple):
            # タッチパネルではカーソルを当てられないので、1回目のタップで情報を出し、2回目で開く
            if INPUT_MODE == "touch" and self.tapped_path != target:
                self.tapped_path = target
            elif (cell := self.find_cell(target)) is not None:
                if INPUT_MODE == "touch" and not self.is_openable(cell):
                    self.tapped_path = None
                self.open_cell(cell)
        elif target is None and self.contains(pos):
            self.tapped_path = None

    def read_search_key(self, event: pygame.event.Event):
        """検索の文字を打つ。Enter で入力を終える (絞り込みは残す)"""
        if event.key in (K_RETURN, K_KP_ENTER):
            self.is_search_focused = False
            return
        if event.key == K_BACKSPACE:
            self.search_text = self.search_text[:-1]
        elif (char := typed_char(event)) is not None and len(self.search_text) < self.SEARCH_MAX_LEN:
            self.search_text += char
        self.offset_y = 10
        self.tapped_path = None
    # endregion

    # region 描画
    def fit_text(self, text: str, size: int, max_width: int, color: pygame.Color, keeps_end: bool = False) -> pygame.Surface:
        """max_width に収まるように、後ろ (keeps_end なら前) を省略した文字"""
        font = self.fonts[size]
        surf = font.render(text, color)[0]
        while surf.get_width() > max_width and len(text) > 1:
            text = text[1:] if keeps_end else text[:-1]
            surf = font.render(self.ELLIPSIS + text if keeps_end else text + self.ELLIPSIS, color)[0]
        return surf

    def get_short_value(self, itemvalue: ItemValue) -> str:
        """マスに書く短い値。配列は [要素の数]、構造体は {メンバの数}、ポインタは指す先の値"""
        if itemvalue.type == "FILE *":
            return (self.get_open_file(itemvalue) or "")[1:-1]
        if (pointee := itemvalue.children.get('*')) is not None:
            return f"-> {self.get_short_value(pointee)}"
        if itemvalue.children:
            count = len(itemvalue.children)
            return f"[{count}]" if ItemChips.is_array(itemvalue.type or "") else f"{{{count}}}"
        return "???" if itemvalue.value is None else str(itemvalue.value)

    def has_changed(self, itemvalue: ItemValue) -> bool:
        """直前の行動で、この変数か子要素の値が変わったか (取ったばかりの変数も含む)"""
        return itemvalue.expression_comment is not None or any(self.has_changed(child) for child in itemvalue.children.values())

    def draw(self, screen):
        if not self.is_visible:
            return

        self.update_path()
        ScrollableWindow.draw(self)

        opened = self.find_cell(self.path) if self.path and not self.is_searching() else None
        if self.is_searching():
            cells = self.search_cells()
        elif opened is not None:
            cells = self.child_cells(opened) if not self.is_calc_shown else []
        else:
            cells = self.root_cells()
        # ポインタのポインタ (int **) では、指す先もさらに開けるので、ほかの変数と同じくマスを出す
        open_file = self.get_open_file(opened.itemvalue) if opened is not None else None
        is_list = opened is not None and opened.itemvalue.has_pointee() and not self.is_calc_shown and not self.child_cells(cells[0])
        # 長い名前や文字列も見られるように、一覧とファイルの内容は横にもスクロールする
        self.SCROLL_X = is_list or open_file is not None
        if not is_list:
            self.list_position = None
        if open_file is None:
            self.file_state = None
        has_nav_row = self.is_searching() or opened is not None
        cells_top = self.NAV_ROW_TOP + (self.NAV_ROW_HEIGHT if has_nav_row else 2)

        if opened is not None and self.is_calc_shown:
            self.draw_calc(opened.itemvalue, cells_top)
        elif is_list:
            self.draw_pointee_list(opened, cells[0], cells_top)
        elif open_file is not None:
            self.draw_file(open_file[1:-1], cells_top)
        else:
            self.draw_cells(cells, cells_top)

        if self.is_searching():
            count_text = (f"{len(cells)} found" if ISENGLISH else f"{len(cells)}件") if cells else ("Not found" if ISENGLISH else "見つかりません")
            self.surface.blit(self.fonts[self.SEARCH_FONT_SIZE].render(count_text, self.GRAY)[0], (12, self.NAV_ROW_TOP + 6))
        elif opened is not None:
            self.draw_nav_row(opened)
        self.draw_base("ITEM" if ISENGLISH else "アイテム")
        self.draw_search_box()

        ScrollableWindow.blit(self, screen)

    def draw_cells(self, cells: list[ItemCell], cells_top: int):
        # 内容の y 座標は、ほかのウィンドウと同じく offset_y が 10 のときに先頭が cells_top に来るように決める
        rows = math.ceil(len(cells) / self.COLUMNS)
        pitch = self.CELL_SIZE + self.CELL_GAP
        self.local_bottom_edge_y = cells_top - 10 + rows * pitch - self.CELL_GAP + self.BOTTOM_MARGIN
        # マスが減ったときに、何もない所までスクロールしたままにしない
        self.offset_y = min(10, max(self.offset_y, self.view_height - self.local_bottom_edge_y))

        view_rect = pygame.Rect(self.EDGE_WIDTH, cells_top, self.view_width - self.EDGE_WIDTH, self.view_height - cells_top)
        rects = [pygame.Rect(10 + i % self.COLUMNS * pitch, cells_top + self.offset_y - 10 + i // self.COLUMNS * pitch, self.CELL_SIZE, self.CELL_SIZE)
                 for i in range(len(cells))]
        # 見えている部分だけを押せるようにする
        self.cells = [(rect.clip(view_rect).move(self.x, self.y), cell) for rect, cell in zip(rects, cells) if rect.colliderect(view_rect)]
        selected = self.get_selected_cell()

        self.surface.set_clip(view_rect)
        for rect, cell in zip(rects, cells):
            if rect.colliderect(view_rect):
                self.draw_cell(rect, cell, selected is not None and cell.path == selected[1].path)
        self.surface.set_clip(None)

    def get_calc_steps(self, itemvalue: ItemValue, max_width: int) -> list[list[tuple[str, bool]]]:
        """計算の解説を、計算の段階ごとに、(文字, 計算式か) の行のリストに分ける"""
        if itemvalue.expression_comment is None:
            return []
        # 折り返しの計算は重く、毎フレーム何度も使うので、結果を使い回す
        key = (itemvalue.expression_comment[0], max_width)
        if (steps := self.calc_steps_cache.get(key)) is not None:
            return steps
        if len(self.calc_steps_cache) >= self.CALC_CACHE_SIZE:
            self.calc_steps_cache.clear()
        steps = self.calc_steps_cache[key] = []
        # サーバは計算の段階を改ページ文字で区切る。ヌル文字 (文字列の終わり) はフォントにないので \\0 と書く
        for text in itemvalue.expression_comment[0].replace("\0", "\\0").split("\f"):
            # 「計算式: 内容」の形。三項演算子の「 : 」では分けない
            expr, separator, content = re.match(r"(.*?)((?<! ): |$)(.*)", text, re.DOTALL).groups()
            if not separator:
                expr, content = "", text
            lines = [(line, True) for line in self.wrap_text(expr, max_width)] if expr else []
            lines += [(line, False) for line in self.wrap_text(content, max_width - (self.CALC_TEXT_INDENT if expr else 0))]
            steps.append(lines)
        return steps

    def draw_calc_steps(self, surface: pygame.Surface, steps: list[list[tuple[str, bool]]], x: int, y: int, width: int, max_lines: int | None = None) -> int:
        """計算の解説を、段階の間に横線を引いて描く。max_lines を超える分は描かない。描いた後の y 座標を返す"""
        font = self.fonts[self.INFO_FONT_SIZE]
        count = 0
        for i, step in enumerate(steps):
            if max_lines is not None and count >= max_lines:
                break
            if i > 0:
                pygame.draw.line(surface, self.CELL_BORDER_COLOR, (x, y + self.CALC_STEP_GAP // 2), (x + width, y + self.CALC_STEP_GAP // 2))
                y += self.CALC_STEP_GAP
            has_expr = step[0][1]
            for line, is_expr in step if max_lines is None else step[:max_lines - count]:
                surf = font.render(line, self.CALC_EXPR_COLOR if is_expr else self.CALC_TEXT_COLOR)[0]
                surface.blit(surf, surf.get_rect(midleft=(x if is_expr or not has_expr else x + self.CALC_TEXT_INDENT, y + self.CALC_LINE_HEIGHT // 2)))
                y += self.CALC_LINE_HEIGHT
                count += 1
        return y

    def draw_calc(self, itemvalue: ItemValue, top: int):
        """開いている変数の、計算の解説を全て描く"""
        width = self.view_width - 20
        steps = self.get_calc_steps(itemvalue, width)
        height = sum(len(step) for step in steps) * self.CALC_LINE_HEIGHT + (len(steps) - 1) * self.CALC_STEP_GAP
        self.local_bottom_edge_y = top - 10 + height + self.BOTTOM_MARGIN
        self.offset_y = min(10, max(self.offset_y, self.view_height - self.local_bottom_edge_y))
        self.cells = []
        self.surface.set_clip(pygame.Rect(self.EDGE_WIDTH, top, self.view_width - self.EDGE_WIDTH, self.view_height - top))
        self.draw_calc_steps(self.surface, steps, 10, top - 10 + self.offset_y, width)
        self.surface.set_clip(None)

    def get_pointee_rows(self, pointer: ItemValue) -> list[int | str]:
        """指す先の一覧に上から並べる行。オフセット (int) か、範囲の端を示す文 (str)"""
        pointee_values = pointer.pointee_values
        if pointee_values is None:
            return [0]

        def edge_text(more: int, is_before: bool) -> str:
            if not pointee_values["is_range_known"]:
                return "unknown area" if ISENGLISH else f"ここ{'より前' if is_before else 'から後'}は範囲不明"
            if more > 0:
                return f"{more} more" if ISENGLISH else f"{'前' if is_before else '後'}にあと{more}個"
            return "out of range" if ISENGLISH else f"ここ{'より前' if is_before else 'から後'}は範囲外"

        first = pointee_values["first_offset"]
        last = first + len(pointee_values["values"])
        rows = [edge_text(pointee_values["more_before"], True), *range(first, last), edge_text(pointee_values["more_after"], False)]
        # p++ などで配列の外に出たときも、*p の行は出す
        if first > 0:
            rows.insert(0, 0)
        elif last <= 0:
            rows.append(0)
        return rows

    def draw_pointee_list(self, opened: ItemCell, pointee: ItemCell, list_top: int):
        """ポインタの指す先の配列などの値を、オフセットごとに並べる。*p の行は、マスと同じく情報を出せる"""
        pointer = opened.itemvalue
        rows = self.get_pointee_rows(pointer)
        font = self.fonts[self.NAV_FONT_SIZE]
        line_height = self.LIST_LINE_HEIGHT
        pointee_index = rows.index(0)
        self.local_bottom_edge_y = list_top - 10 + len(rows) * line_height + 4

        if self.list_position != (position := (opened.path, pointee_index)):
            if self.list_position is None or self.list_position[0] != opened.path:
                self.offset_x = 10
                self.local_right_edge_x = 0
            self.list_position = position
            # *p の行を、見える範囲の縦の中央に置く (内容の端より先へはスクロールしない)
            self.offset_y = (list_top + self.view_height) // 2 - (list_top - 10 + pointee_index * line_height + line_height // 2)
        self.offset_y = min(10, max(self.offset_y, self.view_height - self.local_bottom_edge_y))

        def offset_name(offset: int) -> str:
            return pointee.itemvalue.var_name if offset == 0 else f"*({pointer.var_name}{offset:+})"

        offsets = [row for row in rows if isinstance(row, int)]
        # 幅は、文字が最も長くなる両端のオフセットの行で決まる
        value_x = max(font.get_rect(offset_name(offset)).width for offset in (offsets[0], offsets[-1])) + 16
        view_rect = pygame.Rect(self.EDGE_WIDTH, list_top, self.view_width - self.EDGE_WIDTH, self.view_height - list_top)
        rows_top = list_top - 10 + self.offset_y
        pointee_rect = pygame.Rect(view_rect.x, rows_top + pointee_index * line_height, view_rect.width, line_height)
        self.cells = [(pointee_rect.clip(view_rect).move(self.x, self.y), pointee)] if pointee_rect.colliderect(view_rect) else []

        self.surface.set_clip(view_rect)
        pygame.draw.rect(self.surface, self.LIST_POINTEE_COLOR if self.get_selected_cell() is None else self.LIST_POINTEE_SELECTED_COLOR, pointee_rect)
        if self.has_changed(pointee.itemvalue):
            pygame.draw.rect(self.surface, self.CYAN, pointee_rect, 2)

        def draw_text(text: str, x: int, y: int, color: pygame.Color):
            surf = font.render(text, color)[0]
            self.surface.blit(surf, surf.get_rect(midleft=(self.offset_x + x, y + line_height // 2)))
            self.local_right_edge_x = max(self.local_right_edge_x, x + surf.get_width() + 10)

        # 要素が多いこともあるので、見えている行だけを描く
        first_row = max(0, (list_top - rows_top) // line_height)
        for i, row in enumerate(rows[first_row:first_row + view_rect.height // line_height + 2], first_row):
            y = rows_top + i * line_height
            if isinstance(row, str):
                draw_text(row, 0, y, self.LIST_EDGE_COLOR)
                continue
            value = pointee.itemvalue.value if row == 0 else pointer.pointee_values["values"][row - pointer.pointee_values["first_offset"]]
            draw_text(offset_name(row), 0, y, self.WHITE)
            # サーバから数値のまま届く値もあるので、文字列にしてから描く
            draw_text("???" if value is None else str(value), value_x, y, self.GRAY if value is None else self.WHITE)
        self.surface.set_clip(None)

    def read_file(self, filename: str):
        """ファイルの内容を、開いたときと、プログラムが書き込んで変わったときだけ読む"""
        path = os.path.join(app_paths.DEBUGGEE_WORK_DIR, filename)
        try:
            stat = os.stat(path)
            state = (filename, (stat.st_mtime_ns, stat.st_size))
            if self.file_state == state:
                return
            # プログラムが書いた内容は UTF-8 とは限らないので、読めない文字は置き換える
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                self.file_lines = [line.expandtabs(4) for line in f.read().split("\n")]
            if self.file_lines[-1] == "":
                self.file_lines.pop()
        except OSError as e:
            state = (filename, None)
            if self.file_state == state:
                return
            print(f"[warning] failed to read {path}: {e}")
            self.file_lines = []
        if self.file_state is None or self.file_state[0] != filename:
            self.offset_x = 10
        self.file_state = state
        self.local_right_edge_x = 0

    def draw_file(self, filename: str, top: int):
        """FILE * で開いているファイルの内容を、行番号を付けて描く"""
        self.read_file(filename)
        font = self.fonts[self.NAV_FONT_SIZE]
        line_height = self.LIST_LINE_HEIGHT
        self.cells = []
        self.local_bottom_edge_y = top - 10 + max(1, len(self.file_lines)) * line_height + 4
        self.offset_y = min(10, max(self.offset_y, self.view_height - self.local_bottom_edge_y))
        view_rect = pygame.Rect(self.EDGE_WIDTH, top, self.view_width - self.EDGE_WIDTH, self.view_height - top)
        rows_top = top - 10 + self.offset_y

        self.surface.set_clip(view_rect)
        if not self.file_lines:
            if self.file_state[1] is None:
                text = "cannot read this file" if ISENGLISH else "ファイルを読めません"
            else:
                text = "(empty)" if ISENGLISH else "(空のファイル)"
            surf = font.render(text, self.GRAY)[0]
            self.surface.blit(surf, surf.get_rect(midleft=(10, rows_top + line_height // 2)))
        number_width = font.get_rect(str(len(self.file_lines))).width
        text_x = number_width + self.FILE_NUMBER_GAP
        # 行が多いこともあるので、見えている行だけを描く
        first_row = max(0, (top - rows_top) // line_height)
        for i, line in enumerate(self.file_lines[first_row:first_row + view_rect.height // line_height + 2], first_row):
            center_y = rows_top + i * line_height + line_height // 2
            number = font.render(str(i + 1), self.GRAY)[0]
            self.surface.blit(number, number.get_rect(midright=(self.offset_x + number_width, center_y)))
            if line:
                surf = font.render(line, self.WHITE)[0]
                self.surface.blit(surf, surf.get_rect(midleft=(self.offset_x + text_x, center_y)))
                self.local_right_edge_x = max(self.local_right_edge_x, text_x + surf.get_width() + 10)
        self.surface.set_clip(None)

    def draw_cell(self, rect: pygame.Rect, cell: ItemCell, is_selected: bool):
        itemvalue = cell.itemvalue
        pygame.draw.rect(self.surface, self.CELL_SELECTED_COLOR if is_selected else self.CELL_COLOR, rect, border_radius=6)
        if self.has_changed(itemvalue):
            pygame.draw.rect(self.surface, self.CYAN, rect, 3, border_radius=6)
        else:
            pygame.draw.rect(self.surface, self.WHITE if is_selected else self.CELL_BORDER_COLOR, rect, 2 if is_selected else 1, border_radius=6)

        icon = self.itemChips.get_fitted_chip(itemvalue.type or "", self.CELL_ICON_SIZE)
        self.surface.blit(icon, icon.get_rect(center=(rect.centerx, rect.y + 19)))
        if self.is_openable(cell):
            pygame.draw.polygon(self.surface, self.YELLOW, [(rect.right - 11, rect.y + 6), (rect.right - 5, rect.y + 10), (rect.right - 11, rect.y + 14)])

        max_width = rect.width - 8
        is_global = cell.path[0][0]
        # 検索の結果の people[0].age などは、後ろの方が違うので前を省略する
        name = self.fit_text(cell.label, self.CELL_FONT_SIZE, max_width, self.GLOBAL_NAME_COLOR if is_global else self.WHITE, self.is_searching())
        value = self.fit_text(self.get_short_value(itemvalue), self.CELL_FONT_SIZE, max_width, self.YELLOW)
        for surf, center_y in ((name, 40), (value, 53)):
            self.surface.blit(surf, surf.get_rect(center=(rect.centerx, rect.y + center_y)))

    def draw_nav_row(self, opened: ItemCell):
        """戻るボタンと今いる階層の名前を描く"""
        face = draw_raised_button(self.surface, self.back_button_rect, self.WHITE, is_button_held(self.back_button_rect.move(self.x, self.y)), radius=5)
        x, y = face.center
        pygame.draw.polygon(self.surface, self.BLACK, [(x + 4, y - 6), (x - 5, y), (x + 4, y + 6)])

        name_x = self.back_button_rect.right + 8
        name_right = self.view_width - 4
        if not self.is_calc_shown and self.has_long_calc(opened):
            face = draw_raised_button(self.surface, self.calc_button_rect, self.WHITE, is_button_held(self.calc_button_rect.move(self.x, self.y)), radius=5)
            label = self.fonts[self.INFO_FONT_SIZE].render("calc" if ISENGLISH else "計算", self.BLACK)[0]
            self.surface.blit(label, label.get_rect(center=face.center))
            name_right = self.calc_button_rect.left - 6
        title = opened.itemvalue.var_name
        if self.is_calc_shown:
            title = f"how {title} was set" if ISENGLISH else f"{title} の計算"
        elif (open_file := self.get_open_file(opened.itemvalue)) is not None:
            title = f"{title}: {open_file[1:-1]}"
        name = self.fit_text(title, self.NAV_FONT_SIZE, name_right - name_x, self.WHITE, True)
        self.surface.blit(name, name.get_rect(midleft=(name_x, self.back_button_rect.centery)))

    def draw_search_box(self):
        rect = self.search_rect
        is_active = self.is_search_focused or bool(self.search_text)
        pygame.draw.rect(self.surface, self.WHITE if is_active else self.SEARCH_BOX_COLOR, rect, border_radius=5)
        pygame.draw.rect(self.surface, self.CYAN if self.is_search_focused else self.GRAY, rect, 2, border_radius=5)
        mark_color = self.SEARCH_BOX_COLOR if is_active else self.GRAY
        pygame.draw.circle(self.surface, mark_color, (rect.x + 12, rect.y + 12), 5, 2)
        pygame.draw.line(self.surface, mark_color, (rect.x + 16, rect.y + 16), (rect.x + 20, rect.y + 20), 2)

        text_x = rect.x + self.SEARCH_TEXT_X
        max_width = self.search_clear_rect.left - text_x - 4
        if self.search_text:
            # 長いときは、打っている最後の方を見せる
            text = self.fit_text(self.search_text, self.SEARCH_FONT_SIZE, max_width, self.BLACK, True)
            x, y = self.search_clear_rect.center
            for direction in (-1, 1):
                pygame.draw.line(self.surface, self.CLEAR_MARK_COLOR, (x - 4, y - 4 * direction), (x + 4, y + 4 * direction), 2)
        elif self.is_search_focused:
            text = None
        else:
            text = self.fonts[self.SEARCH_FONT_SIZE].render("search name" if ISENGLISH else "名前で検索", self.GRAY)[0]
        if text is not None:
            self.surface.blit(text, text.get_rect(midleft=(text_x, rect.centery)))
        if self.is_search_focused and pygame.time.get_ticks() % 1000 < 600:
            cursor_x = text_x + (text.get_width() + 2 if text is not None else 0)
            pygame.draw.line(self.surface, self.BLACK, (cursor_x, rect.y + 5), (cursor_x, rect.bottom - 6), 2)

    def get_selected_cell(self) -> tuple[pygame.Rect, ItemCell] | None:
        """情報を出すマスと、その画面上の範囲"""
        if INPUT_MODE == "touch":
            return next(((rect, cell) for rect, cell in self.cells if cell.path == self.tapped_path), None)
        pos = pygame.mouse.get_pos()
        return next(((rect, cell) for rect, cell in self.cells if rect.collidepoint(pos)), None)

    def wrap_text(self, text: str, max_width: int) -> list[str]:
        """幅に収まるように折り返す。英数字と記号の続き (変数名や数値) の途中では、1行に収まらないときだけ折り返す"""
        font = self.fonts[self.INFO_FONT_SIZE]
        lines = []
        for line in text.split("\n"):
            current = ""
            for word in re.findall(r"[!-~]+|[^!-~]", line):
                if current and font.get_rect(current + word).width > max_width:
                    lines.append(current)
                    current = ""
                    if word == " ":
                        continue
                for char in word if font.get_rect(word).width > max_width else (word,):
                    if current and font.get_rect(current + char).width > max_width:
                        lines.append(current)
                        current = ""
                    current += char
            lines.append(current)
        return lines

    def get_info_rows(self, itemvalue: ItemValue) -> list[tuple[str, str]]:
        """情報のウィンドウに書く、項目の名前と内容"""
        if itemvalue.type == "FILE *":
            filename = self.get_open_file(itemvalue)
            return [("file" if ISENGLISH else "ファイル", filename[1:-1] if filename else ("not open" if ISENGLISH else "開いていない"))]
        if (pointee := itemvalue.children.get('*')) is not None:
            return [("address" if ISENGLISH else "アドレス", str(itemvalue.value)),
                    ("points to" if ISENGLISH else "指す先の値", self.get_short_value(pointee))]
        if itemvalue.children:
            count = len(itemvalue.children)
            if ItemChips.is_array(itemvalue.type or ""):
                return [("elements" if ISENGLISH else "要素の数", str(count) if ISENGLISH else f"{count}個")]
            return [("members" if ISENGLISH else "メンバの数", str(count) if ISENGLISH else f"{count}個")]
        return [("value" if ISENGLISH else "値", "???" if itemvalue.value is None else str(itemvalue.value))]

    def get_struct_members(self, itemvalue: ItemValue) -> list[ItemValue]:
        """構造体 (配列なら要素、ポインタなら指す先の構造体) のメンバ"""
        while itemvalue.children and ('*' in itemvalue.children or ItemChips.is_array(itemvalue.type or "")):
            itemvalue = next(iter(itemvalue.children.values()))
        return [] if itemvalue.type == "FILE *" else list(itemvalue.children.values())

    def get_info_min_top(self, x: int) -> int:
        """情報のウィンドウの上端の範囲。条件や計算式の説明のウィンドウが左に出ていれば、その下にする"""
        if PLAYER.codeElementWindow_list:
            window = PLAYER.codeElementWindow_list[PLAYER.codeElementWindow_index]
            if window.is_visible and window.x + window.width > x:
                return window.y + window.height + self.INFO_GAP
        return 10

    def draw_info(self, screen: pygame.Surface):
        """カーソルを当てた (タッチパネルではタップした) マスの変数の情報を、アイテムウィンドウの左に描く。ほかのウィンドウに重なるので最後に呼ぶ"""
        self.info_button_rect = None
        if not self.is_visible or (selected := self.get_selected_cell()) is None:
            return
        cell_rect, cell = selected
        itemvalue = cell.itemvalue
        type_name = itemvalue.type or ""
        font = self.fonts[self.INFO_FONT_SIZE]
        inner_width = self.INFO_WIDTH - self.INFO_PADDING * 2

        rows = self.get_info_rows(itemvalue)
        members = self.get_struct_members(itemvalue)
        shown_members = members[:self.INFO_MAX_MEMBERS]
        calc_steps = self.get_calc_steps(itemvalue, inner_width)
        calc_line_count = sum(len(step) for step in calc_steps)
        is_calc_cut = self.has_long_calc(cell)
        max_calc_lines = self.INFO_MAX_CALC_LINES if is_calc_cut else calc_line_count
        has_button = INPUT_MODE == "touch" and self.is_openable(cell)

        line_height = self.INFO_LINE_HEIGHT
        height = 48 + line_height * len(rows) + 6
        if members:
            height += line_height * (1 + len(shown_members) + (len(members) > len(shown_members)))
        if calc_steps:
            # 何段階目まで出るかで、横線の分の高さが変わる
            shown_steps, rest_lines = 0, max_calc_lines
            while shown_steps < len(calc_steps) and rest_lines > 0:
                rest_lines -= len(calc_steps[shown_steps])
                shown_steps += 1
            height += 8 + self.CALC_LINE_HEIGHT * (max_calc_lines + is_calc_cut) + self.CALC_STEP_GAP * (shown_steps - 1)
        if has_button:
            height += self.INFO_BUTTON_SIZE[1] + 8

        surface = pygame.Surface((self.INFO_WIDTH, height), pygame.SRCALPHA)
        pygame.draw.rect(surface, self.INFO_BG_COLOR, surface.get_rect(), border_radius=5)
        pygame.draw.rect(surface, self.YELLOW, surface.get_rect(), 3, border_radius=5)

        def draw_text(surf: pygame.Surface, x: int, line_top: int):
            surface.blit(surf, surf.get_rect(midleft=(x, line_top + line_height // 2)))

        icon = self.itemChips.get_fitted_chip(type_name, self.CELL_ICON_SIZE)
        surface.blit(icon, icon.get_rect(center=(30, 25)))
        name_x = 58
        name_width = self.INFO_WIDTH - name_x - self.INFO_PADDING
        draw_text(self.fit_text(itemvalue.var_name, self.NAV_FONT_SIZE, name_width, self.WHITE, True), name_x, 7)
        draw_text(self.fit_text(type_name, self.CELL_FONT_SIZE, name_width, self.CYAN), name_x, 25)

        y = 48
        for label, text in rows:
            draw_text(font.render(label, self.GRAY)[0], self.INFO_PADDING, y)
            draw_text(self.fit_text(text, self.INFO_FONT_SIZE, self.INFO_WIDTH - self.INFO_VALUE_X - self.INFO_PADDING, self.WHITE), self.INFO_VALUE_X, y)
            y += line_height
        if members:
            heading = ("in each struct" if ISENGLISH else "構造体の中身") if '*' in itemvalue.children or ItemChips.is_array(type_name) else ("inside" if ISENGLISH else "中身")
            draw_text(font.render(heading, self.GRAY)[0], self.INFO_PADDING, y)
            y += line_height
            for member in shown_members:
                icon = self.itemChips.get_fitted_chip(member.type or "", 16)
                surface.blit(icon, icon.get_rect(center=(30, y + line_height // 2)))
                draw_text(self.fit_text(member.display_name, self.INFO_FONT_SIZE, 76, self.WHITE), 50, y)
                draw_text(self.fit_text(member.type or "", self.CELL_FONT_SIZE, self.INFO_WIDTH - 132 - self.INFO_PADDING, self.CYAN), 132, y)
                y += line_height
            if (rest := len(members) - len(shown_members)) > 0:
                draw_text(font.render(f"and {rest} more" if ISENGLISH else f"ほか{rest}個", self.GRAY)[0], 50, y)
                y += line_height
        if calc_steps:
            y += 4
            pygame.draw.line(surface, self.CELL_BORDER_COLOR, (self.INFO_PADDING, y), (self.INFO_WIDTH - self.INFO_PADDING, y))
            y = self.draw_calc_steps(surface, calc_steps, self.INFO_PADDING, y + 4, inner_width, max_calc_lines)
            if is_calc_cut:
                if self.child_cells(cell):
                    hint = "... see calc inside" if ISENGLISH else "... 中の「計算」で全て表示"
                elif INPUT_MODE == "touch":
                    hint = "..." if ISENGLISH else "..."
                else:
                    hint = "... click to see all" if ISENGLISH else "... クリックで全て表示"
                draw_text(font.render(hint, self.YELLOW)[0], self.INFO_PADDING, y)
                y += self.CALC_LINE_HEIGHT

        x = self.x - self.INFO_GAP - self.INFO_WIDTH
        top = max(self.get_info_min_top(x), cell_rect.y)
        top = max(10, min(top, SCR_HEIGHT - 10 - height))
        if has_button:
            button = pygame.Rect((0, y + 4), self.INFO_BUTTON_SIZE)
            button.centerx = self.INFO_WIDTH // 2
            self.info_button_rect = button.move(x, top)
            face = draw_raised_button(surface, button, self.WHITE, is_button_held(self.info_button_rect))
            is_file = self.get_open_file(itemvalue) is not None
            if is_file:
                label = "open file" if ISENGLISH else "ファイルを見る"
            elif self.child_cells(cell):
                label = "look inside" if ISENGLISH else "中を見る"
            else:
                label = "see calc" if ISENGLISH else "計算を見る"
            label_surf = font.render(label, self.BLACK)[0]
            surface.blit(label_surf, label_surf.get_rect(center=face.center))
        screen.blit(surface, (x, top))
    # endregion


# region キーのアイコン
# 白いキーに黒い文字。暗い背景では縁がなくても目立つが、ボタンの上では面の色に関係なく見えるよう縁取りを付ける
KEY_ICON_SIZE = 18
KEY_ICON_DEPTH = 3  # 下の縁 (キーの厚み) の高さ
KEY_ICON_FACE_COLOR = (245, 245, 245)
KEY_ICON_EDGE_COLOR = (135, 135, 135)
KEY_ICON_LABEL_COLOR = (20, 20, 20)
KEY_ICON_OUTLINE_COLOR = (40, 40, 50)
KEY_ICON_LETTER_FONT_SIZE = 16
KEY_ICON_WORD_FONT_SIZE = 12
ARROW_KEY_POINTS = {
    "←": ((-4, 0), (3, -5), (3, 5)), "→": ((4, 0), (-3, -5), (-3, 5)),
    "↑": ((0, -4), (-5, 3), (5, 3)), "↓": ((0, 4), (-5, -3), (5, -3)),
}
# フォントの W と M は形が似ていて見分けにくいので、この2文字だけドットで描く (M は W の上下を逆にしたもの)
W_DOTS = ("XX.......XX", "XX.......XX", "XX.......XX", "XX...X...XX", "XX..XXX..XX",
          "XX.XX.XX.XX", "XXXX...XXXX", "XXX.....XXX", "XX.......XX")
_KEY_ICON_CACHE: dict[tuple, pygame.Surface] = {}


def key_icon(label: str, width: int = 0) -> pygame.Surface:
    """キーの形のアイコン。width を省略すると、1文字なら正方形、それ以外は文字の長さに合わせる"""
    if (icon := _KEY_ICON_CACHE.get((label, width))) is not None:
        return icon

    label_surf = None
    if label in ("W", "M"):
        label_surf = pygame.Surface((len(W_DOTS[0]), len(W_DOTS)), pygame.SRCALPHA)
        for y, row in enumerate(W_DOTS if label == "W" else reversed(W_DOTS)):
            for x, dot in enumerate(row):
                if dot == "X":
                    label_surf.set_at((x, y), KEY_ICON_LABEL_COLOR)
    elif label not in ARROW_KEY_POINTS:
        font_size = KEY_ICON_LETTER_FONT_SIZE if len(label) == 1 else KEY_ICON_WORD_FONT_SIZE
        label_surf, _ = pygame.freetype.Font(resource_path(FONT_DIR + FONT_NAME), font_size).render(label, KEY_ICON_LABEL_COLOR)

    icon_width = width or (KEY_ICON_SIZE if label_surf is None or len(label) == 1 else label_surf.get_width() + 10)
    icon = pygame.Surface((icon_width, KEY_ICON_SIZE), pygame.SRCALPHA)
    face_rect = pygame.Rect(0, 0, icon_width, KEY_ICON_SIZE - KEY_ICON_DEPTH)
    pygame.draw.rect(icon, KEY_ICON_EDGE_COLOR, icon.get_rect(), border_radius=4)
    pygame.draw.rect(icon, KEY_ICON_FACE_COLOR, face_rect, border_radius=4)
    if label_surf is None:
        center_x, center_y = face_rect.center
        pygame.draw.polygon(icon, KEY_ICON_LABEL_COLOR, [(center_x + x, center_y + y) for x, y in ARROW_KEY_POINTS[label]])
    else:
        icon.blit(label_surf, label_surf.get_rect(center=face_rect.center))
    _KEY_ICON_CACHE[(label, width)] = icon
    return icon


def outlined_key_icon(label: str, scale: int = 1) -> pygame.Surface:
    """ボタンの上に描く、縁取りのあるキーのアイコン"""
    cache_key = (label, "outlined", scale)
    if (icon := _KEY_ICON_CACHE.get(cache_key)) is None:
        key = key_icon(label)
        icon = pygame.Surface((key.get_width() + 2, key.get_height() + 2), pygame.SRCALPHA)
        pygame.draw.rect(icon, KEY_ICON_OUTLINE_COLOR, icon.get_rect(), border_radius=5)
        icon.blit(key, (1, 1))
        icon = _KEY_ICON_CACHE[cache_key] = pygame.transform.scale_by(icon, scale)
    return icon


BUTTON_KEY_MARGIN = 6


def draw_button_key(surface: pygame.Surface, face: pygame.Rect, label: str, scale: int = 1) -> pygame.Rect:
    """操作方法がキーボード・マウスのとき、ボタンの面の右端に押すキーを描き、ラベルを置ける残りの範囲を返す"""
    if INPUT_MODE != "keyboard":
        return face
    icon = outlined_key_icon(label, scale)
    icon_rect = icon.get_rect(midright=(face.right - BUTTON_KEY_MARGIN, face.centery))
    surface.blit(icon, icon_rect)
    return pygame.Rect(face.left, face.top, icon_rect.left - face.left, face.height)
# endregion


class StatusWindow(Window):
    """ステータスウィンドウ"""
    WHITE = pygame.Color(255, 255, 255, 255)
    RED = pygame.Color(255, 31, 31, 255)
    GREEN = pygame.Color(31, 255, 31, 255)
    BLUE = pygame.Color(31, 31, 255, 255)
    CYAN = pygame.Color(100, 248, 248, 255)
    # HP・MP・RPは、アイコンと値を1行に並べる。MPはヒント、RPは巻き戻しのボタンを兼ねるので、
    # 押せないHPと見分けられるよう、厚みのある白いボタンの上に描く
    BUTTON_COLOR = pygame.Color(244, 246, 250)
    BUTTON_VALUE_COLOR = pygame.Color(20, 40, 80)
    DISABLED_VALUE_COLOR = pygame.Color(130, 130, 130)
    DISABLED_ICON_ALPHA = 90
    STAGE_ROW_Y = 8
    STATUS_ROW_Y = 48
    STATUS_ROW_HEIGHT = 43
    HP_LEFT = 9
    HP_ICON_HEIGHT = 24
    BUTTON_ICON_HEIGHTS = {"MP": 32, "RP": 26}
    BUTTON_WIDTH = 58
    BUTTON_GAP = 3
    BUTTON_RIGHT_MARGIN = 6
    BUTTON_ICON_CENTER_X = 18  # ボタンの左端からアイコンの中心まで
    BUTTON_VALUE_X = 37  # ボタンの左端から値の左端まで
    # RPを消費しない間、巻き戻しのボタンの右上に重ねる「無料」の札
    FREE_TAG_COLOR = pygame.Color(0, 140, 60)
    FREE_TAG_FONT_SIZE = 12
    FREE_TAG_HEIGHT = 17
    FREE_TAG_OVERLAP = 2  # ボタンの上端に重ねる高さ (RPの値にかからない範囲)
    PLACE_ICON_HEIGHT = 18
    # 現在地の関数名は、入りきらないときだけ順に小さくし、最も小さくしても入らなければ省略する
    FUNC_NAME_FONT_SIZES = (16, 14, 12)
    FUNC_ROW_Y = 28
    FUNC_LABEL_TO_NAME_GAP = 6
    FUNC_NAME_RIGHT_MARGIN = 4
    ELLIPSIS = "…"
    # 縮小・省略した関数名の全体を出す吹き出し (タッチパネルではタップで出し、この時間で消す)
    TOOLTIP_BG_COLOR = pygame.Color(0, 0, 0, 220)
    TOOLTIP_PADDING = 6
    TOOLTIP_TOUCH_FRAMES = MAX_FRAME_PER_SEC * 3

    def __init__(self, rect: pygame.Rect, player: Player, stage_index: int):
        Window.__init__(self, rect, 16)
        self.color = self.WHITE
        self.player = player
        self.name = "AQUATAN" + self.player.name if ISENGLISH else "あくあたん" + self.player.name
        self.stage_index = stage_index
        self.hp_icon = load_status_icon("HP", self.HP_ICON_HEIGHT)
        # MPを消費して次に取るべき行動のヒントを得るボタンと、RPを消費して巻き戻すボタン (ウィンドウ内の座標)
        self.rollback_button_rect = pygame.Rect(self.width - self.BUTTON_RIGHT_MARGIN - self.BUTTON_WIDTH, self.STATUS_ROW_Y, self.BUTTON_WIDTH, self.STATUS_ROW_HEIGHT)
        self.hint_button_rect = self.rollback_button_rect.move(-self.BUTTON_WIDTH - self.BUTTON_GAP, 0)
        self.button_icons = {label: load_status_icon(label, height) for label, height in self.BUTTON_ICON_HEIGHTS.items()}
        self.free_tag = self.make_free_tag()

        self.place_icon = load_status_icon("place", self.PLACE_ICON_HEIGHT)
        self.func_name_x = 10 + self.place_icon.get_width() + self.FUNC_LABEL_TO_NAME_GAP
        self.func_name_fonts = {
            size: self.font if size == self.font_size else pygame.freetype.Font(resource_path(FONT_DIR + FONT_NAME), size)
            for size in self.FUNC_NAME_FONT_SIZES
        }
        # 関数名が変わったときだけ描き直す (関数名, 描く文字列, フォント, 縮小・省略したか)
        self.func_name_layout: tuple[str, str, pygame.freetype.Font, bool] | None = None
        # ホバーとタップで吹き出しを出す範囲 (ウィンドウ内の座標)。現在地の行全体
        self.func_row_rect = pygame.Rect(10, self.FUNC_ROW_Y, self.width - 10 - self.EDGE_WIDTH, self.font_size + 2)
        self.tooltip_touch_frames = 0

    def layout_func_name(self) -> tuple[str, str, pygame.freetype.Font, bool]:
        """現在地の関数名を、入る大きさのフォントと、必要なら省略した文字列で返す"""
        func_name = f"{self.player.func}"
        if self.func_name_layout is not None and self.func_name_layout[0] == func_name:
            return self.func_name_layout

        max_width = self.width - self.EDGE_WIDTH - self.FUNC_NAME_RIGHT_MARGIN - self.func_name_x
        for size in self.FUNC_NAME_FONT_SIZES:
            font = self.func_name_fonts[size]
            if font.get_rect(func_name).width <= max_width:
                self.func_name_layout = (func_name, func_name, font, size != self.font_size)
                return self.func_name_layout

        # 最も小さいフォントでも入らなければ、入るところまで残して省略する
        font = self.func_name_fonts[self.FUNC_NAME_FONT_SIZES[-1]]
        shown = func_name
        while shown and font.get_rect(shown + self.ELLIPSIS).width > max_width:
            shown = shown[:-1]
        self.func_name_layout = (func_name, shown + self.ELLIPSIS, font, True)
        return self.func_name_layout

    def draw_func_row(self):
        """現在地のアイコンの右に関数名を、縦の中央をそろえて描く"""
        self.surface.blit(self.place_icon, self.place_icon.get_rect(left=10, centery=self.func_row_rect.centery))
        _, shown, font, _ = self.layout_func_name()
        name_surf, name_rect = font.render(shown, self.CYAN)
        # 文字によって高さが違うので、小文字の高さを基準にそろえたベースラインに置く
        baseline = self.FUNC_ROW_Y + self.font_size - 2
        self.surface.blit(name_surf, (self.func_name_x, baseline - name_rect.y))

    def is_func_name_shortened(self) -> bool:
        return self.layout_func_name()[3]

    def is_func_row_at(self, pos: tuple[int, int]) -> bool:
        return self.is_visible and self.func_row_rect.collidepoint(pos[0] - self.x, pos[1] - self.y)

    def handle_func_row_tap(self, pos: tuple[int, int]):
        """タッチパネルで現在地の行をタップしたら、縮小・省略した関数名の吹き出しを出す (出ていれば消す)"""
        if INPUT_MODE != "touch" or not self.is_func_row_at(pos) or not self.is_func_name_shortened():
            return
        self.tooltip_touch_frames = 0 if self.tooltip_touch_frames > 0 else self.TOOLTIP_TOUCH_FRAMES

    def draw_func_name_tooltip(self, screen: pygame.Surface):
        """縮小・省略した関数名の全体を、現在地の行の下に吹き出しで描く (ほかのウィンドウより手前に描くこと)"""
        if not self.is_visible or not self.is_func_name_shortened():
            self.tooltip_touch_frames = 0
            return
        if INPUT_MODE == "touch":
            if self.tooltip_touch_frames <= 0:
                return
            self.tooltip_touch_frames -= 1
        elif not self.is_func_row_at(pygame.mouse.get_pos()):
            return

        text_surf, text_rect = self.font.render(self.layout_func_name()[0], self.CYAN)
        box = pygame.Rect(0, 0, text_rect.width + self.TOOLTIP_PADDING * 2, self.font_size + self.TOOLTIP_PADDING * 2)
        box.topleft = (self.x + self.func_name_x - self.TOOLTIP_PADDING, self.y + self.FUNC_ROW_Y + self.font_size + 4)
        # 画面の右端からはみ出す長い名前は、左へずらす
        box.right = min(box.right, screen.get_width() - 4)
        box.left = max(box.left, 4)

        bg = pygame.Surface(box.size, pygame.SRCALPHA)
        bg.fill(self.TOOLTIP_BG_COLOR)
        screen.blit(bg, box.topleft)
        pygame.draw.rect(screen, self.WHITE, box, 1)
        screen.blit(text_surf, (box.x + self.TOOLTIP_PADDING, box.y + self.TOOLTIP_PADDING + self.font_size - text_rect.height))

    def draw_string(self, x: int, y: int, string: str, color: pygame.Color):
        """文字列出力"""
        surf, rect = self.font.render(string, color)
        self.surface.blit(surf, (x, y+(self.font_size+2)-rect[3]))

    def draw_value(self, x: int, center_y: int, label: Literal["HP", "MP", "RP"], color: pygame.Color):
        surf, _ = self.font.render(f"{self.player.status[label]}", color)
        self.surface.blit(surf, surf.get_rect(left=x, centery=center_y))

    def draw_hp(self):
        center_y = self.STATUS_ROW_Y + self.STATUS_ROW_HEIGHT // 2
        self.surface.blit(self.hp_icon, self.hp_icon.get_rect(left=self.HP_LEFT, centery=center_y))
        warning_color = SUPPORT_WARNING_COLOR if COLOR_SUPPORT else self.RED
        color = warning_color if self.player.status["HP"] <= hp_warning_threshold() else self.WHITE
        self.draw_value(self.HP_LEFT + self.hp_icon.get_width() + 2, center_y, "HP", color)

    def make_free_tag(self) -> pygame.Surface:
        font = pygame.freetype.Font(resource_path(FONT_DIR + FONT_NAME), self.FREE_TAG_FONT_SIZE)
        text, text_rect = font.render("FREE" if ISENGLISH else "無料", self.WHITE)
        tag = pygame.Surface((text_rect.width + 8, self.FREE_TAG_HEIGHT), pygame.SRCALPHA)
        pygame.draw.rect(tag, self.WHITE, tag.get_rect(), border_radius=5)
        pygame.draw.rect(tag, self.FREE_TAG_COLOR, tag.get_rect().inflate(-2, -2), border_radius=4)
        tag.blit(text, text.get_rect(center=tag.get_rect().center))
        return tag

    def draw_status_button(self, rect: pygame.Rect, label: Literal["MP", "RP"], is_enabled: bool):
        """アイコンと値を書いたボタンを描く (使えないときは半透明にする)"""
        # 候補ウィンドウの表示中など、押しても反応しない場面でも、ポイントが残っているかを見せるため見た目は変えない
        face = draw_raised_button(self.surface, rect, self.BUTTON_COLOR, is_button_held(rect.move(self.x, self.y)), is_enabled, radius=7)
        icon = self.button_icons[label]
        icon.set_alpha(255 if is_enabled else self.DISABLED_ICON_ALPHA)
        self.surface.blit(icon, icon.get_rect(center=(face.left + self.BUTTON_ICON_CENTER_X, face.centery)))
        value_color = self.BUTTON_VALUE_COLOR if is_enabled else self.DISABLED_VALUE_COLOR
        if INPUT_MODE != "keyboard":
            self.draw_value(face.left + self.BUTTON_VALUE_X, face.centery, label, value_color)
            return
        # キーボード・マウスでは、右側に値と、押すキーを上下に並べる
        self.draw_value(face.left + self.BUTTON_VALUE_X, face.top + 10, label, value_color)
        key = outlined_key_icon({"MP": "M", "RP": "R"}[label])
        if not is_enabled:
            key = key.copy()
            key.set_alpha(self.DISABLED_ICON_ALPHA)
        self.surface.blit(key, key.get_rect(right=face.right - 2, bottom=face.bottom - 1))

    def draw(self, screen):
        """メッセージを描画する
        メッセージウィンドウが表示されていないときは何もしない"""
        if not self.is_visible:
            return

        Window.draw(self)
        self.draw_string(10, self.STAGE_ROW_Y, f"Stage {self.stage_index}" if ISENGLISH else f"ステージ {self.stage_index}", self.WHITE)
        self.draw_func_row()

        self.draw_hp()
        self.draw_status_button(self.hint_button_rect, "MP", self.player.can_use_hint())
        self.draw_status_button(self.rollback_button_rect, "RP", self.player.can_use_rollback())
        # 残りのRPだけを見ると消費すると思ってしまうので、消費しないことを札で示す (この間の関数名は main なので、札と重ならない)
        if self.player.can_rollback_without_rp():
            button = self.rollback_button_rect
            self.surface.blit(self.free_tag, self.free_tag.get_rect(right=button.right, bottom=button.top + self.FREE_TAG_OVERLAP))

        Window.blit(self, screen)

    def is_hint_button_clicked(self, pos: tuple[int, int]) -> bool:
        return self.is_visible and self.hint_button_rect.collidepoint(pos[0] - self.x, pos[1] - self.y)

    def is_rollback_button_clicked(self, pos: tuple[int, int]) -> bool:
        return self.is_visible and self.rollback_button_rect.collidepoint(pos[0] - self.x, pos[1] - self.y)


def draw_comment_icon(screen: pygame.Surface, rect: pygame.Rect, offset: tuple[int, int]):
    """次に実行する処理に対応するキャラクターの右上に吹き出しを描画する"""
    screen.blit(load_ui_image("comment.png"), (rect.topright[0] - 14 - offset[0], rect.topright[1] - 22 - offset[1]))


class CharaReturn(Character):
    '''戻り値用のキャラクター'''
    def __init__(self, name: str, pos: tuple[int, int], direction: Literal[0, 1, 2, 3], message: str, execution_info: ReturnExecutionInfo, func: str, comment_window_info: CommentWindowInfo, mapname):
        super().__init__(name, pos, direction, message)
        self.execution_info = execution_info
        self.func = func
        self.codeElementWindow = CodeElementWindow(
            comment_window_info = comment_window_info,
            location = (mapname, self.func, execution_info["line"], None),
            execution_info = execution_info
        )

    def draw(self, screen, offset):
        super().draw(screen, offset)
        if self.execution_info["line"] == PLAYER.sender.programCodeWindow.linenum:
            draw_comment_icon(screen, self.rect, offset)

class CharaCheckCondition(Character):
    '''条件文を確認するキャラクター'''
    def __init__(self, name: str, pos: tuple[int, int], direction: Literal[0,1,2,3], move_direction: int, message: str, execution_info: ExecutionInfo, func: str, comment_window_info: CommentWindowInfo, mapname: str):
        super().__init__(name, pos, direction, message)
        self.initial_direction: Literal[0,1,2,3] = direction
        self.move_direction = move_direction
        self.execution_info = execution_info
        self.func = func
        self.avoiding: bool = False
        self.codeElementWindow = CodeElementWindow(
            comment_window_info = comment_window_info,
            location = (mapname, self.func, execution_info["line"], None),
            execution_info = execution_info
        )

        self.direction_info: dict[Literal[0,1,2,3], tuple[int, int, Literal[0,1,2,3]]] = {
            DOWN:  (0, 1, UP),
            LEFT:  (-1, 0, RIGHT),
            RIGHT: (1, 0, LEFT),
            UP:    (0, -1, DOWN),
        }

    def update(self, mymap: Map):
        """キャラクター状態を更新する。
        mapは移動可能かの判定に必要。"""
        # マスにおさまったら、よけた後は進んだ向きの逆を向き、元の位置に戻ったら最初の向きに戻す
        if self.moving and self.move_pixels():
            if self.avoiding is True:
                self.direction = {DOWN: UP, LEFT: RIGHT, RIGHT: LEFT, UP: DOWN}[self.direction]
            else:
                self.direction = self.initial_direction
        # キャラクターアニメーション（frameに応じて描画イメージを切り替える）
        self.frame += 1
        self.image = self.images[self.name][self.direction * 4 + (self.frame // self.animcycle  % 4)]

    def draw(self, screen, offset):
        super().draw(screen, offset)
        if self.execution_info["line"] == PLAYER.sender.programCodeWindow.linenum:
            draw_comment_icon(screen, self.rect, offset)

    def set_checked(self):
        self.avoiding = True
        self.moving = True

        dx, dy, avoiding_dir = self.direction_info[self.move_direction]
        self.vx, self.vy = dx * self.speed, dy * self.speed
        self.direction = self.move_direction

        x, y = self.pos()

        return MovingCharaCheckCondition(x = x, y = y, avoiding_x = x + dx, avoiding_y = y + dy, avoiding_dir = avoiding_dir)

    def back_to_init_pos(self):
        self.avoiding = False
        self.moving = True

        dx, dy, _ = self.direction_info[self.direction]
        self.vx, self.vy = dx * self.speed, dy * self.speed


# 話しかけると頭に計算式が浮かぶようにすると良いかも?
class CharaExpression(Character):
    def __init__(self, name: str, pos: tuple[int, int], direction: int, message: str, func: str, comments: dict[str, ExpressionDetail], mapname: str):
        super().__init__(name, pos, direction, message)
        self.func = func
        self.comments = comments
        self.linenum: int | None = None
        self.codeElementWindow_dict: dict[str, CodeElementWindow] = {
            line:
            CodeElementWindow(
                comment_window_info = expr["expr"],
                location = (mapname, self.func, int(line), None),
                execution_info = expr["execution_info"]
            )
            for line, expr in comments.items()
        }

    def draw(self, screen, offset):
        super().draw(screen, offset)
        if str(PLAYER.sender.programCodeWindow.linenum) in self.codeElementWindow_dict:
            draw_comment_icon(screen, self.rect, offset)


class Event:
    def __init__(self, pos: tuple[int, int], mapchip: int):
        self.x, self.y = pos
        self.mapchip = mapchip

    def pos(self):
        return (self.x, self.y)

    @abstractmethod
    def draw(self, screen: pygame.Surface, offset: tuple[int, int]) -> None:
        pass


class MoveEvent(Event):
    """移動イベント"""
    def __init__(self, pos: tuple[int, int], mapchip: int, dest_map: str, dest_pos: tuple[int, int], execution_info: ExecutionInfo | None, func: str, comment_window_info: CommentWindowInfo | None, mapname: str):
        super().__init__(pos, mapchip)
        self.dest_map = dest_map  # 移動先マップ名
        self.dest_x, self.dest_y = dest_pos[0], dest_pos[1]  # 移動先座標
        self.execution_info = execution_info
        self.func = func
        self.image = Map.images[self.mapchip]
        self.rect = self.image.get_rect(topleft=(self.x*GS, self.y*GS))
        self.codeElementWindow = CodeElementWindow(
            comment_window_info = comment_window_info,
            location = (mapname, self.func, execution_info["line"], None),
            execution_info = execution_info
        ) if comment_window_info and execution_info else None

    def draw(self, screen: pygame.Surface, offset: tuple[int, int]):
        """オフセットを考慮してイベントを描画"""
        offset_x, offset_y = offset
        screen.blit(self.image, (self.rect.topleft[0]-offset_x, self.rect.topleft[1]-offset_y))
        if not self.execution_info or self.execution_info["line"] != PLAYER.sender.programCodeWindow.linenum:
            return
        px = self.rect.midtop[0] - 16
        py = self.rect.topright[1] - 28
        screen.blit(load_ui_image("reaction.png"), (px-offset_x, py-offset_y))


class CodeElementWindow(Window):
    """関数の遷移歴や条件文、計算式を表示するウィンドウ"""
    NOT_CHECKED_COLOR = (255, 0, 0)
    SKIPPED_CHECK_COLOR = (0, 0, 255)
    CHECKED_COLOR = (0, 255, 0)
    # 色覚サポートでの色。白い文字が読める暗さにし、色だけに頼らないよう、関数名の左に印も描く
    SUPPORT_NOT_CHECKED_COLOR = (190, 70, 0)
    SUPPORT_SKIPPED_CHECK_COLOR = (0, 100, 190)
    SUPPORT_CHECKED_COLOR = (0, 125, 95)
    CHECK_MARK_WIDTH = 18
    TEXT_COLOR = (255, 255, 255, 255)
    LINE_COLOR = (255, 255, 255, 255)
    CYAN = Color(100, 248, 248, 255)

    HOVER_TEXT_COLOR = (255, 255, 255, 255)
    HOVER_BG_COLOR = (255, 0, 0, 255)
    WHITE = (255, 255, 255, 255)
    TEXT_TOP = 13
    LINK_BUTTON_HEIGHT = 26
    LINK_BUTTON_PADDING_X = 8
    LINK_BUTTON_LINE_GAP = 9  # ボタンのある行の文字の下端から、次の行の文字の上端まで
    TOP = 10
    HEIGHT = 200  # 適当に決めた高さ

    def __init__(self, comment_window_info: CommentWindowInfo, location: tuple[str, str, int, str | None], execution_info: ExecutionInfo | None = None):
        # 300は右ウィンドウのサイズに合わせている(後々変えるかを考える)
        Window.__init__(self, pygame.Rect(SCR_WIDTH // 5 + 10, self.TOP, SCR_WIDTH // 5 * 4 - 300 - 20, self.HEIGHT), 18)

        self.location = CheckedFuncLocation(*location)
        self.comment_key = (execution_info["type"], execution_info["line"]) if execution_info else None

        self.func_groups = comment_window_info["func_groups"]
        self.detail = comment_window_info["detail"]
        self.comment_type = execution_info["type"] if execution_info is not None else ""

        self.left_arrow, _ = self.font.render("◀", (255, 255, 255, 255))
        self.right_arrow, _ = self.font.render("▶", (255, 255, 255, 255))
        self.left_rect = self.left_arrow.get_rect(center=(20, 140))
        self.right_rect = self.right_arrow.get_rect(center=(476, 140))

        self.separator_line_info: tuple[tuple[int, int], tuple[int, int], int] | None = None

        self.offset_x = 10
        self.offset_y = self.set_expression_comment(
            comment_window_info["detail"],
            comment_window_info["hover"],
            execution_info["type"] if execution_info is not None else ""
        )

        self.initial_offset_x = self.offset_x
        self.initial_offset_y = self.offset_y

        self.is_bottom_edge = True
        self.is_right_edge = True
        self.show()

    def set_expression_comment(
            self, detail: list[list[str]], hover: list[list[Comment]],
            comment_type: Literal[
                "if", "while", "do_while",
                "for", "for_initializer", "for_change",
                "switch", "continue", "break", "expression", "return"
            ] | Literal[""]
        ):
        self.hoverLink_info_list: list[tuple[pygame.Surface, pygame.Rect]] = []
        self.baseComment_info_list: list[tuple[pygame.Surface, pygame.Rect]] = []
        self.hoverComment_list = [self.get_hover_comment(h) for h in hover]

        x, y = 10, self.TEXT_TOP
        # 各行（'+'区切り）を処理

        for i, comment_by_line in enumerate(detail):
            for j, text in enumerate(comment_by_line):
                # 通常テキストを描画
                base_surf, _ = self.font.render(text, self.CYAN)
                base_rect = base_surf.get_rect(topleft=(x, y))
                self.baseComment_info_list.append((base_surf, base_rect))
                x = base_rect.right

                # 条件リンクを描画（最後以外）
                if j >= len(comment_by_line) - 1:
                    continue

                cond_surf, _ = self.font.render(
                    (
                        ("EXP" if ISENGLISH else "計算式")
                        if comment_type in ("expression", "for_initializer", "for_change", "return") else
                        ("Cond" if ISENGLISH else "条件")
                    ),
                    self.HOVER_TEXT_COLOR
                )
                button_rect = pygame.Rect(x + 4, 0, cond_surf.get_width() + self.LINK_BUTTON_PADDING_X * 2, self.LINK_BUTTON_HEIGHT)
                button_rect.centery = base_rect.centery
                self.hoverLink_info_list.append((cond_surf, button_rect))
                x = button_rect.right + 4

            # ボタンは文字より高いので、次の行と重ならないように行の間隔を空ける
            y = base_rect.bottom + (self.LINK_BUTTON_LINE_GAP if len(comment_by_line) > 1 else 4)
            # 最後の要素でなければ「かつ」を追加し、最後なら次に進めることを示す文を追加して改行する
            if comment_type == "if" and i < len(detail) - 1:
                tail = "AND" if ISENGLISH else "かつ"
            elif comment_type in ("break", "continue", "return"):
                tail = "then, you can get in" if ISENGLISH else "この先に進むと次の処理に移行します"
            elif comment_type in ("for_initializer", "for_change") or (comment_type == "do_while" and len(hover) == 0):
                tail = "then, you can get in" if ISENGLISH else "先に進みます"
            elif comment_type in ("if", "while", "do_while", "for", "switch"):
                tail = "then, you can get in" if ISENGLISH else "ならこの先に進みます"
            else:
                continue
            x = 10
            tail_surf, _ = self.font.render(tail, self.WHITE)
            tail_rect = tail_surf.get_rect(topleft=(x, y))
            self.baseComment_info_list.append((tail_surf, tail_rect))
            y = tail_rect.bottom + 4

        if y != self.TEXT_TOP:
            # 計算式コメントがあるなら計算式コメントと関数コメントの表示領域を区切る必要がある
            # ゆえに、その区切りラインを描画するためのスケール情報を取得する
            self.separator_line_info = ((10, y+4), (self.rect[2]-10, y+4), 4)
            return y + 12
        else:
            return y

    def get_reference_hover_comment(self, expr_part: ScalarVariablePart | StructVariablePart | ArrayVariablePart, expr_str_to_show_by_id: dict[int, str]):
        if expr_part["category"] == "scalar":
            reference = expr_part["name"]
        elif expr_part["category"] == "struct":
            reference = ".".join([*self.get_reference_hover_comment(expr_part["parent"], expr_str_to_show_by_id), *expr_part["members"]])
        else:
            # 計算結果を含めていない、計算式の文字列
            reference_str_base: list[str] = []
            # indexごとにresultを取得する(arrayの結果自体はここで取得する必要がない)
            for index_part in expr_part["indexes"]:
                if "expr_id" in index_part:
                    # expr_id
                    reference_str_base.append(f"[{expr_str_to_show_by_id[index_part['expr_id']]}]")
                elif "text" in index_part:
                    # text
                    reference_str_base.append(f"[{index_part['text']}]")
                else:
                    # reference
                    reference_str_base.append(f"[{self.get_reference_hover_comment(index_part, expr_str_to_show_by_id)}]")
            reference = ''.join([self.get_reference_hover_comment(expr_part["parent"], expr_str_to_show_by_id), *reference_str_base])

        return reference

    def get_reference_expr_comments(self, expr_part: ScalarVariablePart | StructVariablePart | ArrayVariablePart, hover_comment_list: list[HoverComment]):
        if expr_part["category"] == "scalar":
            # scalar variableの結果自体は取得する必要がない
            reference = expr_part["name"]
        elif expr_part["category"] == "struct":
            # struct variableの結果自体は取得する必要がない。
            struct_base = self.get_reference_expr_comments(expr_part["parent"], hover_comment_list)
            reference = '.'.join([struct_base, *expr_part["members"]])
        else: # array
            # 計算結果を含めていない、計算式の文字列
            reference_index_base_list: list[str] = []
            # indexごとにresultを取得する(arrayの結果自体はここで取得する必要がない)
            for index_part in expr_part["indexes"]:
                if "expr_id" in index_part:
                    # expr_id
                    reference_index_base_list.append(f"[{hover_comment_list[index_part['expr_id']]['expr']}]")
                else:
                    reference_index_base_list.append(f"[{index_part['text']}]")

            reference_top = self.get_reference_expr_comments(expr_part["parent"], hover_comment_list)
            reference = ''.join([reference_top, *reference_index_base_list])

        return reference

    def get_hover_comment(self, comment_list: list[Comment]) -> list[HoverComment]:
        # a (=5) + b (=4) のような、変数(計算式)とその値を表示する文字列を、途中式のidごとに記録する
        hover_comment_list: list[HoverComment] = []
        for comment in comment_list:
            expr_description = comment["comment"]

            condition_description_list: list[str] = []
            for line, condition in comment["execution_condition"].items():
                condition_str = hover_comment_list[int(line)]["expr"]
                condition_description_list.append(
                    f"{condition_str} is {'True' if condition else 'False'}"
                    if ISENGLISH else
                    f"{condition_str}が{'真' if condition else '偽'}"
                )

            if "func_name" in expr_description:
                ### 今は自作関数のみを考えている
                arg_list = [
                    arg_expr_part["text"]
                    if "text" in arg_expr_part else
                    hover_comment_list[arg_expr_part["expr_id"]]["expr"]
                    for arg_expr_part in expr_description["expr"]
                ]

                expr_str = f"{expr_description['func_name']}({', '.join(arg_list)})"

                if expr_description["is_custom"]:
                    description_str = expr_str
                else:
                    description_part_list = [
                        arg_expr_part["text"]
                        if "text" in arg_expr_part else
                        hover_comment_list[arg_expr_part["expr_id"]]["expr"]
                        for arg_expr_part in expr_description["description"]
                    ]
                    description_str = ''.join(description_part_list)
            else:
                str_to_show_list: list[str] = []

                for expr_part in expr_description["expr"]:
                    if "category" in expr_part:
                        str_to_show_list.append(self.get_reference_expr_comments(expr_part, hover_comment_list))
                    elif "text" in expr_part:
                        str_to_show_list.append(expr_part["text"])
                    elif "macro" in expr_part: # 今はスカラー値のみを考えるが、後々、関数やifdefも考えられると良いかも
                        str_to_show_list.append(expr_part["macro"])
                    elif "operator" in expr_part:
                        if "is_front_operator" in expr_part:
                            if expr_part["is_front_operator"]:
                                str_to_show_list.append(f"{expr_part['operator']}{hover_comment_list[expr_part['operand_id']]['expr']}")
                            else:
                                str_to_show_list.append(f"{hover_comment_list[expr_part['operand_id']]['expr']}{expr_part['operator']}")
                        else:
                            str_to_show_list.append(f"{hover_comment_list[expr_part['left_operand_id']]['expr']} {expr_part['operator']} {hover_comment_list[expr_part['right_operand_id']]['expr']}")
                    elif "addr_operator" in expr_part:
                        str_to_show_list.append(f"{expr_part['addr_operator']}{hover_comment_list[expr_part['operand_id']]['expr']}")
                    else: # expr_id
                        str_to_show_list.append(hover_comment_list[expr_part["expr_id"]]["expr"])

                expr_str = " ".join(str_to_show_list)

                '''
                ここで"||", "&&", "?"の演算子の処理を行う
                a || b の時はbが未処理なら"1"(aが真であるため), bが未処理でないならbool(b)で真偽(1, 0)を確かめ、その値をstr_for_evaluationリストに登録する
                a && b の時はbが未処理なら"0"(aが偽であるため), bが未処理でないならbool(b)で真偽(1, 0)を確かめ、その値をstr_for_evaluationリストに登録する
                c ? a : b の時はaが未処理ならbの値, bが未処理ならaの値をstr_for_evaluationリストに登録する
                未処理の計算式については、Noneをstr_for_evaluationに登録する
                '''
                description_to_show_list: list[str] = []

                for expr_part in expr_description["description"]:
                    if "category" in expr_part:
                        description_to_show_list.append(self.get_reference_expr_comments(expr_part, hover_comment_list))
                    elif "text" in expr_part:
                        description_to_show_list.append(expr_part["text"])
                    elif "macro" in expr_part: # 今はスカラー値のみを考えるが、後々、関数やifdefも考えられると良いかも
                        description_to_show_list.append(expr_part["macro"])
                    # 型定義でdescriptionの方だけ取り除くのは面倒なので、ここでエラーを出させる
                    elif "operator" in expr_part:
                        sys.exit("description parts cannot include unary or binary part")
                    elif "addr_operator" in expr_part:
                        sys.exit("description parts cannot include address part")
                    else: # expr_id
                        # 計算説明文ではなく計算式を取り入れる
                        description_to_show_list.append(hover_comment_list[expr_part["expr_id"]]["expr"])

                description_str = " ".join(description_to_show_list)

            expr = expr_str
            description_explanation_part = (
                f"if {', '.join(condition_description_list)}, this part is executed"
                if ISENGLISH else
                f"もし、{', '.join(condition_description_list)}ならこの部分は実行されます"
            ) if len(condition_description_list) else description_str

            if description_explanation_part == expr:
                description = f"get value of {expr}" if ISENGLISH else f"{expr}の値を取得"
            else:
                description = f"{expr} : {description_explanation_part}"

            hover_comment_list.append(HoverComment(description = description, expr = expr))

        if len(hover_comment_list) == 0:
            sys.exit("one or more hover comments have to be contained")

        return hover_comment_list

    def get_detail_text(self) -> str:
        """説明文の各行のボタン(「条件」など)の位置に、そのボタンで開く式を入れた文 (ヒントのメッセージに使う)"""
        # for文の初期化式の説明文は「次が…の初期化処理 (式) なら」と条件の形なので、ヒントでは実行する処理として示す
        if self.comment_type == "for_initializer":
            expr = self.hoverComment_list[0][-1]["expr"]
            line = self.location.line
            return (
                f"execute the initializer {expr} of the for statement of line {line}"
                if ISENGLISH else
                f"{line}行目のfor文の初期化式 {expr} を実行します"
            )

        # ボタンは説明文の行をまたいで通し番号でhoverComment_listと対応する (マップ生成部で個数を揃えている)
        link_index = 0
        rows: list[str] = []
        for comment_by_line in self.detail:
            texts: list[str] = []
            for j, text in enumerate(comment_by_line):
                texts.append(text)
                if j < len(comment_by_line) - 1:
                    texts.append(self.hoverComment_list[link_index][-1]["expr"])
                    link_index += 1
            rows.append(" ".join(texts))

        # if文の各行(else ifまでの条件)は全て満たす必要があるので「かつ」でつなぐ
        separator = (" AND " if ISENGLISH else " かつ ") if self.comment_type == "if" else " "
        return separator.join(rows)

    def draw_string(self, x: int, y: int, string: str, color: pygame.Color, size: int | None = None):
        """文字列出力"""
        if size:
            self.font.size = size
        surf, rect = self.font.render(string, color)
        self.surface.blit(surf, (x, y+(self.font_size)-rect[3]))
        if size:
            self.font.size = self.font_size

    def draw_arrow(self, surface: pygame.Surface, color: pygame.Color, start: tuple[int, int], end: tuple[int, int], width: int = 3, arrow_size: int = 10):
        # 直線を描画
        pygame.draw.line(surface, color, start, end, width)

        # ベクトル計算
        dx = end[0] - start[0]
        dy = end[1] - start[1]
        angle = math.atan2(dy, dx)

        # 矢印の先端（三角形の座標）
        x1 = end[0] - arrow_size * math.cos(angle - math.pi / 6)
        y1 = end[1] - arrow_size * math.sin(angle - math.pi / 6)
        x2 = end[0] - arrow_size * math.cos(angle + math.pi / 6)
        y2 = end[1] - arrow_size * math.sin(angle + math.pi / 6)

        pygame.draw.polygon(surface, color, [(end[0], end[1]), (x1, y1), (x2, y2)])

    @classmethod
    def check_state_color(cls, state: Literal["not_checked", "skipped", "checked"]) -> tuple[int, int, int]:
        if COLOR_SUPPORT:
            return {"not_checked": cls.SUPPORT_NOT_CHECKED_COLOR, "skipped": cls.SUPPORT_SKIPPED_CHECK_COLOR, "checked": cls.SUPPORT_CHECKED_COLOR}[state]
        return {"not_checked": cls.NOT_CHECKED_COLOR, "skipped": cls.SKIPPED_CHECK_COLOR, "checked": cls.CHECKED_COLOR}[state]

    def draw_check_mark(self, state: Literal["not_checked", "skipped", "checked"], area: pygame.Rect):
        """関数の状態の印 (未確認: 空の四角、スキップ: 右向きの三角2つ、確認済み: チェック) を描く"""
        x, y = area.center
        if state == "not_checked":
            pygame.draw.rect(self.surface, self.TEXT_COLOR, pygame.Rect(x - 5, y - 5, 10, 10), 2)
        elif state == "skipped":
            for left in (x - 6, x):
                pygame.draw.polygon(self.surface, self.TEXT_COLOR, [(left, y - 5), (left + 6, y), (left, y + 5)])
        else:
            pygame.draw.lines(self.surface, self.TEXT_COLOR, False, [(x - 6, y), (x - 2, y + 4), (x + 6, y - 5)], 3)

    def draw(self, screen: pygame.Surface):
        if not self.is_visible:
            return

        Window.draw(self)
        offset_x = self.offset_x
        offset_y = self.offset_y
        right_edge = self.offset_x
        bottom_edge = self.offset_y

        # 条件文や計算式の内容
        for baseComment_info in self.baseComment_info_list:
            self.surface.blit(baseComment_info[0], baseComment_info[1])
        for hoverLink_info in self.hoverLink_info_list:
            label_surf, button_rect = hoverLink_info
            face = draw_raised_button(self.surface, button_rect, SUPPORT_ORANGE if COLOR_SUPPORT else self.HOVER_BG_COLOR, is_button_held(button_rect.move(self.x, self.y)))
            self.surface.blit(label_surf, label_surf.get_rect(center=face.center))

        checked_funcs_group = PLAYER.checked_funcs.get(self.location, [])
        func_pos_list: list[tuple[int, int]] = []

        if any(func_group is not None and len(func_group) != 0 for func_group in self.func_groups):
            if self.separator_line_info is not None:
                start, end, width = self.separator_line_info
                pygame.draw.line(self.surface, pygame.Color(255, 255, 255, 255), start, end, width)
            self.draw_string(offset_x, offset_y, "LIST OF FUNCTIONS" if ISENGLISH else "関数一覧", self.CYAN, 20)
            offset_y += 24

        for i, func_groups in enumerate(self.func_groups):
            if func_groups is None:
                continue

            self.draw_string(offset_x, offset_y, func_groups["name"], self.CYAN)
            offset_y += (self.font_size + 4)

            checked_funcs = checked_funcs_group[i] if i < len(checked_funcs_group) else []
            len_checked_funcs = len(checked_funcs)

            for j, func in enumerate(func_groups["func_warps"]):
                text = f"{func['name']}: {checked_funcs[j].return_value} " if j < len_checked_funcs and checked_funcs[j].checked else func["name"]
                # ハイライトにはパディングをつける
                mark_width = self.CHECK_MARK_WIDTH if COLOR_SUPPORT else 0
                highlight_width = self.font.get_rect(text).width + 4 + mark_width
                # 引数に関数が含まれる場合は段落をつけて関係を描画する
                # 引数内の関数の描画位置に基づいて、現在描画しようとしている関数の描画位置を決める
                x_pos_list: list[int] = []
                y_pos_list: list[int] = []

                for _ in range(func["children"]):
                    func_pos = func_pos_list.pop(0)
                    x_pos_list.append(func_pos[0])
                    y_pos_list.append(func_pos[1])

                x_pos = max(x_pos_list) + 60 if len(x_pos_list) else offset_x
                y_pos = sum(y_pos_list) // len(y_pos_list) if len(y_pos_list) else offset_y

                # 関数と関数(関数とその引数に含まれる関数)を繋げる矢印を描画する
                for x_pos_index, x_pos_start in enumerate(x_pos_list):
                    self.draw_arrow(
                        self.surface,
                        self.LINE_COLOR,
                        (x_pos_start+10, y_pos_list[x_pos_index]+(self.font_size+2)//2),
                        (x_pos-10, y_pos+(self.font_size+2)//2)
                    )

                # 関数が遷移済みかどうかで背景色を変える
                if j >= len(checked_funcs):
                    check_state = "not_checked"
                else:
                    check_state = "checked" if checked_funcs[j].checked else "skipped"
                highlightColor = self.check_state_color(check_state)

                # 背景色をつける
                pygame.draw.rect(self.surface, highlightColor, pygame.Rect(x_pos, y_pos, highlight_width, self.font_size + 4))

                if COLOR_SUPPORT:
                    self.draw_check_mark(check_state, pygame.Rect(x_pos, y_pos, mark_width, self.font_size + 4))

                # 関数名を描画する
                self.draw_string(x_pos+2+mark_width, y_pos+2, text, self.TEXT_COLOR)
                # 現在の関数と次の関数に矢印を繋げるために先に登録しておく
                func_pos_list.append((x_pos+highlight_width, y_pos))
                right_edge = max(right_edge, x_pos+highlight_width)
                bottom_edge = max(bottom_edge, y_pos+self.font_size)

                # 引数に関数がない時は現在の関数の下に次の関数を描画する
                if len(y_pos_list) == 0:
                    offset_y += self.font_size + 10

            offset_x = self.offset_x
            offset_y = bottom_edge + 10

        # 現在有効な要素ウィンドウが2個以上なら切り替え用の矢印ボタンを表示させる
        if len(PLAYER.codeElementWindow_list) >= 2:
            self.surface.blit(self.left_arrow, self.left_rect)
            self.surface.blit(self.right_arrow, self.right_rect)

        if offset_y <= self.rect[3]:
            self.is_bottom_edge = True
        else:
            self.is_bottom_edge = False

        if right_edge <= self.rect[2]:
            self.is_right_edge = True
        else:
            self.is_right_edge = False

        Window.blit(self, screen)

    def is_cursor_in_window(self, pos: tuple[int, int]):
        if MSGWND.is_visible:
            return None

        local_pos = (pos[0] - self.x, pos[1] - self.y)
        if self.left_rect.collidepoint(local_pos):
            shift = -1
        elif self.right_rect.collidepoint(local_pos):
            shift = 1
        else:
            comments = PLAYER.analyzed_comments
            for i, hoverLink_info in enumerate(self.hoverLink_info_list):
                if not hoverLink_info[1].collidepoint(local_pos):
                    continue

                # log_commentの内容は、プレイヤーが間違えた回数によって変える必要がある。
                if comments and i < len(comments["comments"]) and (comments["type"], comments["line"]) == self.comment_key:
                    execution_and_result = comments["comments"][i]
                    log_comment = execution_and_result["execution"]
                    if (result_str := execution_and_result["result"]) is not None:
                        log_comment = f"{log_comment}\f{result_str}"
                else:
                    # 今は最終exprを表示するようにしているが、ng行動の回数に応じてdescriptionなども表示できるようにする?
                    log_comment = self.hoverComment_list[i][-1]["expr"]

                MSGWND.set(log_comment)
                return None

            if 10 <= local_pos[0] <= self.rect[2] and self.y <= local_pos[1] <= self.rect[3]:
                return 'scroll'

            return None

        window_count = len(PLAYER.codeElementWindow_list)

        PLAYER.codeElementWindow_index = ((PLAYER.codeElementWindow_index + shift) % window_count if window_count >= 2 else 0)

        return None

    def get_latest_function(self, index: int):
        if len(self.func_groups) <= index:
            sys.exit(f"there is no function in layer index {index}")

        if (func_warp_group := self.func_groups[index]) is None:
            sys.exit(f"no function is found in layer index {index}")

        latest_func_index = 0
        if len(checked_funcs := PLAYER.checked_funcs.get(self.location, [])) > index:
            latest_func_index = len(checked_funcs[index])

        if len(func_warp_group) <= latest_func_index:
            sys.exit(f"no {latest_func_index} function is not found in layer {index}")

        return func_warp_group["func_warps"][latest_func_index]

class HoverComment(TypedDict):
    description: str
    expr: str


class Treasure(Event):
    """宝箱"""
    FONT_SIZE = 16
    TEXT_MARGIN = 4
    # 名前の表示をずらすときの、表示どうしの間隔 (px)
    LABEL_GAP = 2
    # 名前の表示の大きさを、宝箱を作る前 (おとりの場所を選ぶとき) に測るためのフォント
    label_font: pygame.freetype.Font | None = None

    @classmethod
    def get_label_size(cls, name: str) -> tuple[int, int]:
        """名前の表示 (文字 + 余白) の幅と高さ"""
        if cls.label_font is None:
            cls.label_font = pygame.freetype.SysFont("monospace", cls.FONT_SIZE)
        text_rect = cls.label_font.get_rect(name)
        return text_rect.width + cls.TEXT_MARGIN * 2, text_rect.height + cls.TEXT_MARGIN * 2

    @staticmethod
    def get_default_label_rect(x: int, y: int, name: str) -> pygame.Rect:
        """マス (x, y) の宝箱の、名前の表示の通常の位置 (宝箱のすぐ上の中央。マップ上の座標)"""
        width, height = Treasure.get_label_size(name)
        rect = pygame.Rect(0, 0, width, height)
        rect.centerx = x * GS + GS // 2
        rect.bottom = y * GS
        return rect

    def __init__(self, pos: tuple[int, int], name: str, start: int, end: int, func: str, func_groups: list[FuncWarpGroup], mapname: str):
        super().__init__(pos, 138)

        self.font = pygame.freetype.SysFont("monospace", self.FONT_SIZE)
        self.image = Map.images[self.mapchip]
        self.rect = self.image.get_rect(topleft=(self.x * GS, self.y * GS))

        self.name = name
        self.start = start
        self.end = end
        self.func = func

        self.codeElementWindow = CodeElementWindow(
            comment_window_info = CommentWindowInfo(detail = [], hover = [], func_groups = func_groups),
            location = (mapname, self.func, start, name)
        ) if any(func_group is not None for func_group in func_groups) else None

        # アイテム名の文字画像
        self.text_surface, self.text_rect = self.font.render(self.name, fgcolor=pygame.Color(255,255,255,255), bgcolor=pygame.Color(0,0,0,255))

        # アイテム名表示枠の矩形（文字サイズ + パディング）
        self.bg_rect = self.text_rect.inflate(self.TEXT_MARGIN * 2, self.TEXT_MARGIN * 2)
        # 名前の表示のマップ上の位置 (ほかの表示や宝箱に重なるときは Map.layout_treasure_labels がずらす)
        self.label_rect = self.get_label_candidates()[0]

    def get_label_candidates(self) -> list[pygame.Rect]:
        """名前の表示を置く位置の候補 (通常の位置、宝箱の下、さらに上、さらに下… の順)"""
        candidates: list[pygame.Rect] = []
        step = self.bg_rect.height + self.LABEL_GAP
        for level in range(4):
            above = self.bg_rect.copy()
            above.centerx = self.rect.centerx
            above.bottom = self.rect.top - level * step
            candidates.append(above)
            if level < 3:
                below = self.bg_rect.copy()
                below.centerx = self.rect.centerx
                below.top = self.rect.bottom + level * step
                candidates.append(below)
        return candidates

    def open(self, data: DeclaredVariableInfo):
        """宝箱をあける (おとりの宝箱では呼ばない)"""
        SMANAGER.play_se("treasure_open")
        PLAYER.itembag.add(Item(self.name, data["line"], data["declared_value"]))

    def draw(self, screen: pygame.Surface, offset: tuple[int, int]):
        """オフセットを考慮してイベントを描画"""

        offset_x, offset_y = offset

        px, py = self.rect.topleft
        screen.blit(self.image, (px - offset_x, py - offset_y))

        # 表示枠を画面上の位置に合わせる
        self.bg_rect.topleft = (self.label_rect.left - offset_x, self.label_rect.top - offset_y)

        # 宝箱から離れた位置にずらした表示は、どの宝箱のものか分かるように線で結ぶ
        if self.label_rect.bottom < self.rect.top:
            pygame.draw.line(screen, (0, 0, 0), (self.rect.centerx - offset_x, self.rect.top - offset_y), (self.rect.centerx - offset_x, self.label_rect.bottom - offset_y), 2)
        elif self.label_rect.top > self.rect.bottom:
            pygame.draw.line(screen, (0, 0, 0), (self.rect.centerx - offset_x, self.rect.bottom - offset_y), (self.rect.centerx - offset_x, self.label_rect.top - offset_y), 2)

        # 文字を表示枠の中央に配置する
        self.text_rect.center = self.bg_rect.center

        # 背景を描画（半透明黒）
        pygame.draw.rect(screen, (0, 0, 0, 128), self.bg_rect)

        # テキストを描画
        screen.blit(self.text_surface, self.text_rect)



class DecoyTreasure(Treasure):
    """おとりの宝箱 (見た目は本物の宝箱と同じ。開けるとダメージを受ける)"""

    def __init__(self, pos: tuple[int, int], name: str, line: int, func: str, mapname: str):
        super().__init__(pos, name, line, line, func, [], mapname)

class SmallDoor(Event):
    """小さいドアクラス"""
    def __init__(self, pos: tuple[int, int], direction: Literal[0,1,2,3]):
        super().__init__(pos, 27)
        self.mapchip_list = [27,688]
        self.status = 0 # close
        self.direction: Literal[0,1,2,3] = direction

    def draw(self, screen: pygame.Surface, offset: tuple[int, int]):
        """オフセットを考慮してイベントを描画"""
        screen.blit(Map.images[self.mapchip_list[self.status]], (self.x*GS-offset[0], self.y*GS-offset[1]))

    def open(self):
        """ドアをあける"""
        SMANAGER.play_se("door_open")
        self.status = 1 # open

    def close(self):
        """ドアを閉める"""
        SMANAGER.play_se("door_close")
        self.status = 0 # close


class Item:
    """アイテム (配列や構造体、ポインタにも対応している)"""
    def __init__(self, name: str, line: int, data: VariableValueWComment | VariableValue):
        self.name = name
        self.line = line
        self.itemvalue = ItemValue.from_dict(data, [], None, name)

    def set_value(self, vals: dict):
        """値をセット"""
        path: list[str] = vals["path"].copy()
        temp_itemvalue = self.itemvalue
        while len(path) != 0:
            temp_itemvalue = temp_itemvalue.children[path.pop(0)]
        temp_itemvalue.value = vals["value"]

    def set_pointee_values(self, pointer: PointerWithValues):
        """ポインタの指す先の配列などの値をセット"""
        itemvalue = self.itemvalue
        for name in pointer["path"]:
            itemvalue = itemvalue.children[name]
        itemvalue.pointee_values = pointer["pointee_values"]

    def set_comments(self, path: list[str], comments: str):
        """計算コメントをセット"""
        temp_itemvalue = self.itemvalue
        while len(path) != 0:
            temp_itemvalue = temp_itemvalue.children[path.pop(0)]
        temp_itemvalue.expression_comment = (comments, False)

    def update_value(self, data: VariableValue):
        self.itemvalue.update(data)

    def remove_itemvalue_comments(self):
        self.itemvalue.remove_comments()


class ItemValue:
    def __init__(self, value: str | None, display_name: str, var_name: str, type: str, declared_comment: str | None, pointee_values: PointeeValues | None, children: dict[str, ItemValue]):
        '''
        value: この変数階層の値(int p = 5; の 5 など)
        display_name: アイテムウィンドウにて、現階層で表示する名前(配列の添字やメンバの名前 など)。var_nameと違って表示用に短くしておりフルネームではない
        var_name: 変数のフルネーム。ポインタのオフセット値 (p+2 など) の表示や、今後の構想ではあるが、変数宣言の最後のメッセージ作成のために用いるかもしれない
        type: 現階層の型名
        declared_comment: 変数宣言時のコメント
        pointee_values: ポインタの指す先の配列などの値の並び (ポインタでない場合や、NULL など読めない所を指す場合は None)
        children: 現階層の子要素 (int p[3] の場合、p → {[0], [1], [2]} となる)
        '''

        self.value = value
        self.display_name = display_name
        self.var_name = var_name
        self.type = type
        self.expression_comment: tuple[str, bool] | None = (declared_comment, True) if declared_comment is not None else None
        self.pointee_values = pointee_values
        self.children = children

    @classmethod
    def from_dict(cls, variable_info: VariableValueWComment, var_path: list[str], var_name: str | None, child_part_name: str) -> ItemValue:
        value = variable_info["value"]
        type = variable_info["type"]
        declared_comment = variable_info["comment"]

        '''
        var_path: 現在の階層までの「変数の部分」文字列リスト
        display_name: アイテムウィンドウで表示するための変数名
        name: 現在の階層の変数の全体式

        var_pathの履歴を見てnameやdisplay_nameを生成していく
        '''
        if var_name is None:
            var_name = child_part_name
            display_name = child_part_name
        elif child_part_name == '*':
            if var_name[-1] == ')' or not (len(var_path) >= 2 and (var_path[-2] == '.' or var_path[-1][0] == '[')):
                var_name = f"*{var_name}"
            else:
                var_name = f"*({var_name})"

            display_name = var_name
            var_path = [child_part_name, *var_path]
        elif child_part_name[0] == '[':
            if var_name[0] == '*':
                var_name = f"({var_name}){child_part_name}"
            else:
                var_name = f"{var_name}{child_part_name}"

            display_name = child_part_name
            var_path = [*var_path, child_part_name]
        else:
            if var_name[0] == '*':
                var_name = f"({var_name}).{child_part_name}"
            else:
                var_name = f"{var_name}.{child_part_name}"

            display_name = child_part_name
            var_path = [*var_path, ".", child_part_name]

        children = {
            child_part_name: cls.from_dict(value, var_path, var_name, child_part_name)
            for child_part_name, value in variable_info["children"].items()
        }

        return cls(value, display_name, var_name, type, declared_comment, variable_info["pointee_values"], children)

    def has_pointee(self) -> bool:
        """指す先の値の一覧を出せるポインタか (構造体へのポインタでは、'*' ではなくメンバを子要素に持つ)"""
        return self.type != "FILE *" and '*' in self.children

    # Debugger2GameEventの"items"キーの値による一括更新
    # typeは更新しない (Unionなどの場合はどうするかは後で考える)
    def update(self, variable_info: VariableValue):
        self.value = variable_info["value"]
        self.expression_comment = None

        self.pointee_values = variable_info["pointee_values"]

        for name, value in variable_info["children"].items():
            if name not in self.children:
                sys.exit(f"itemvalue of {name} is not found")
            self.children[name].update(value)

    def remove_comments(self):
        self.expression_comment = None
        for itemvalue in self.children.values():
            itemvalue.remove_comments()


class ItemBag:
    """アイテム袋(現在のマップによって中身を変える)"""
    def __init__(self):
        self.items: list[list[Item]] = [[]]

    def add(self, item: Item):
        """袋にアイテムを追加"""
        self.get_current_item_layer().append(item)

    def find(self, name: str, line: int) -> Item | None:
        """袋からアイテムを探す"""
        for item in self.get_current_item_layer():
            if item.name == name and item.line == line:
                return item
        return None

    def remove(self, name: str, line: int):
        """袋からアイテムを取り除く"""
        for i, n in enumerate(self.get_current_item_layer()):
            if n.name == name and n.line == line:
                return self.get_current_item_layer().pop(i)
        return None

    def remove_item_comments(self):
        for item in self.get_current_item_layer():
            item.remove_itemvalue_comments()

    def get_current_item_layer(self):
        if len(self.items) == 0:
            sys.exit("no items cannot be found in itembag")

        return self.items[-1]


class ErrorDialogWindow(ScrollableWindow):
    """マップ生成・デバッグシステムのエラーの全文をステージ選択画面の手前にスクロール可能な形で表示するダイアログ"""
    FONT_SIZE = 16
    CLOSE_BUTTON_FONT_SIZE = 12
    OVERLAY_COLOR = Color(0, 0, 0, 180)
    CLOSE_BUTTON_COLOR = (255, 255, 255)
    CLOSE_BUTTON_LABEL_COLOR = (0, 0, 0)
    WHEEL_SCROLL_LINES = 3
    SCROLL_X = False

    def __init__(self, rect: pygame.Rect, message_lines: list[str], is_debugger_error: bool):
        ScrollableWindow.__init__(self, rect, self.FONT_SIZE)
        self.is_debugger_error = is_debugger_error
        self.close_button_font = pygame.freetype.Font(resource_path(FONT_DIR + FONT_NAME), self.CLOSE_BUTTON_FONT_SIZE)
        # 縦スクロールバーの余白と重ならないようにタイトル行の右端に置く
        # (キーボード・マウスでは、押すキー (enter) も描けるように広くする)
        width, height = (112, 28) if INPUT_MODE == "keyboard" else (70, 22)
        self.close_button_rect = pygame.Rect(self.view_width - 10 - width, 19 - height // 2, width, height)
        self.overlay = pygame.Surface((SBW_WIDTH, SBW_HEIGHT), pygame.SRCALPHA)
        self.overlay.fill(self.OVERLAY_COLOR)
        # 左右とも offset_x 分の余白を空けて折り返す
        self.lines = self._wrap(message_lines, self.view_width - self.offset_x * 2)
        self.drag_pos: tuple[int, int] | None = None
        self.close_pressed = False

    def _wrap(self, message_lines: list[str], max_width: int) -> list[str]:
        """各行を表示幅に収まるように折り返す (パスや日本語には空白がないため単語単位ではなく文字単位で詰める)"""
        wrapped: list[str] = []
        for line in message_lines:
            line = line.replace('\t', '    ')
            current = ""
            for ch in line:
                if current and self.font.get_rect(current + ch).width > max_width:
                    wrapped.append(current)
                    current = ch
                else:
                    current += ch
            wrapped.append(current)
        return wrapped

    def draw(self, screen: pygame.Surface):
        if not self.is_visible:
            return

        screen.blit(self.overlay, (0, 0))
        Window.draw(self)

        y = self.TITLE_FONT_SIZE + 4
        for line in self.lines:
            self.draw_string(0, y, line)
            y += self.font_size + 4

        if self.is_debugger_error:
            title = "Debugging System Error" if ISENGLISH else "デバッグシステムのエラー"
        else:
            title = "Map Generation Error" if ISENGLISH else "マップ生成エラー"
        self.draw_base(title)

        face = draw_raised_button(self.surface, self.close_button_rect, self.CLOSE_BUTTON_COLOR, is_button_held(self.close_button_rect.move(self.x, self.y)), radius=4)
        face = draw_button_key(self.surface, face, "enter")
        label_surf, _ = self.close_button_font.render("Close" if ISENGLISH else "閉じる", self.CLOSE_BUTTON_LABEL_COLOR)
        self.surface.blit(label_surf, label_surf.get_rect(center=face.center))

        self.blit(screen)

    def _to_local(self, pos: tuple[int, int]) -> tuple[int, int]:
        return pos[0] - self.x, pos[1] - self.y

    def is_close_clicked(self, pos: tuple[int, int]) -> bool:
        return self.close_button_rect.collidepoint(self._to_local(pos))

    def is_cursor_in_window(self, pos: tuple[int, int]) -> bool:
        return self.rect.collidepoint(self._to_local(pos))

    def scroll(self, dy: int):
        self.offset_y = scroll_offset(self.offset_y, dy, self.view_height, self.local_bottom_edge_y)

    def close(self):
        SMANAGER.play_se("button_io")
        self.hide()
        self.drag_pos = None
        self.close_pressed = False

    def handle_event(self, event: pygame.event.Event):
        """ダイアログ表示中のイベント処理 (ドラッグ・ホイールでのスクロールと、閉じる操作)"""
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self.is_close_clicked(event.pos):
                self.close_pressed = True
            elif self.is_cursor_in_window(event.pos):
                self.drag_pos = event.pos
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            # 押した位置と離した位置の両方が閉じるボタン上の場合のみ閉じる
            if self.close_pressed and self.is_close_clicked(event.pos):
                self.close()
            self.drag_pos = None
            self.close_pressed = False
        elif event.type == pygame.MOUSEMOTION and self.drag_pos is not None:
            self.scroll(event.pos[1] - self.drag_pos[1])
            self.drag_pos = event.pos
        elif event.type == pygame.MOUSEWHEEL:
            self.scroll(event.y * (self.font_size + 4) * self.WHEEL_SCROLL_LINES)
        elif event.type == KEYDOWN and event.key == K_RETURN:
            self.close()


BUTTON_ICON_PADDING = 2  # ボタンの枠とアイコンの間の余白
INPUT_MODE_KEYS = {"keyboard": "K", "touch": "T"}  # 操作方法を選ぶキー
UNSELECTED_ICON_ALPHA = 110  # 選択していない操作方法のアイコンの不透明度


def load_button_icon(file: str, button_size: tuple[int, int]) -> pygame.Surface:
    """アイコンを、周りの透明な余白を除き、縦横比を保ってボタンの面に収まる大きさにして読み込む"""
    image = load_image(ICON_DIR, file)
    image = image.subsurface(image.get_bounding_rect())
    scale = min((button_length - BUTTON_ICON_PADDING * 2) / image_length
                for button_length, image_length in zip((button_size[0], button_size[1] - raised_button_depth(button_size[1])), image.get_size()))
    return pygame.transform.smoothscale(image, (round(image.get_width() * scale), round(image.get_height() * scale)))


def load_input_mode_icons(button_size: tuple[int, int]) -> dict[str, pygame.Surface]:
    """操作方法の選択ボタンのアイコン"""
    return {"keyboard": load_button_icon("keyboard.png", button_size), "touch": load_button_icon("touch_panel.png", button_size)}


def draw_input_mode_icon(surface: pygame.Surface, icon: pygame.Surface, button_rect: pygame.Rect, is_selected: bool):
    """操作方法のアイコンをボタンの中央に描く (選択していない方は薄くする)"""
    icon.set_alpha(255 if is_selected else UNSELECTED_ICON_ALPHA)
    surface.blit(icon, icon.get_rect(center=button_rect.center))


class FirstGuideWindow(Window):
    """初めて遊ぶ人をチュートリアルへ案内するウィンドウ (ステージ選択画面の手前に出す)

    言語と操作方法はステージ選択画面でしか選べないので、チュートリアルへ移る前にここで選んでもらう。
    """
    WIDTH = 560
    HEIGHT = 340
    FONT_SIZE = 16
    TITLE_FONT_SIZE = 24
    TITLE_COLOR = Color(100, 248, 248)
    TEXT_COLOR = Color(255, 255, 255)
    BG_COLOR = Color(20, 20, 20)
    OVERLAY_COLOR = Color(0, 0, 0, 180)
    START_BUTTON_COLOR = Color(0, 255, 0)
    START_LABEL_COLOR = Color(0, 0, 0)
    LABEL_LEFT = 30
    BUTTON_LEFT = 130
    BUTTON_SIZE = (190, 40)
    BUTTON_GAP = 15

    def __init__(self):
        Window.__init__(self, pygame.Rect((SBW_WIDTH - self.WIDTH) // 2, (SBW_HEIGHT - self.HEIGHT) // 2, self.WIDTH, self.HEIGHT), self.FONT_SIZE)
        self.title_font = CachedFont(resource_path(FONT_DIR + FONT_NAME), self.TITLE_FONT_SIZE)
        self.overlay = pygame.Surface((SBW_WIDTH, SBW_HEIGHT), pygame.SRCALPHA)
        self.overlay.fill(self.OVERLAY_COLOR)
        right_button_left = self.BUTTON_LEFT + self.BUTTON_SIZE[0] + self.BUTTON_GAP
        self.button_rects = {
            "japanese": pygame.Rect((self.BUTTON_LEFT, 140), self.BUTTON_SIZE),
            "english": pygame.Rect((right_button_left, 140), self.BUTTON_SIZE),
            "keyboard": pygame.Rect((self.BUTTON_LEFT, 195), self.BUTTON_SIZE),
            "touch": pygame.Rect((right_button_left, 195), self.BUTTON_SIZE),
            "start": pygame.Rect((self.WIDTH - 300) // 2, 265, 300, 50),
        }
        self.input_mode_icons = load_input_mode_icons(self.BUTTON_SIZE)
        self.pressed_button: str | None = None

    def draw(self, screen: pygame.Surface):
        if not self.is_visible:
            return

        screen.blit(self.overlay, (0, 0))
        self.surface.fill(self.BG_COLOR)
        pygame.draw.rect(self.surface, self.TEXT_COLOR, self.rect, self.EDGE_WIDTH)

        title_surf, _ = self.title_font.render("Welcome to AquaDungeon C!" if ISENGLISH else "AquaDungeon C へようこそ!", self.TITLE_COLOR)
        self.surface.blit(title_surf, title_surf.get_rect(centerx=self.WIDTH // 2, top=25))
        lines = (("Let's learn how to play in the tutorial first.", "Choose your language and controls, then start.") if ISENGLISH
                 else ("まずはチュートリアルで遊び方を覚えましょう。", "言語と操作方法を選んで、始めてください。"))
        for i, line in enumerate(lines):
            line_surf, _ = self.font.render(line, self.TEXT_COLOR)
            self.surface.blit(line_surf, line_surf.get_rect(centerx=self.WIDTH // 2, top=70 + i * 26))

        for row_label, button_name in (("Language" if ISENGLISH else "言語", "japanese"), ("Controls" if ISENGLISH else "操作方法", "keyboard")):
            label_surf, _ = self.font.render(row_label, self.TEXT_COLOR)
            self.surface.blit(label_surf, label_surf.get_rect(left=self.LABEL_LEFT, centery=self.button_rects[button_name].centery))

        labels = {"japanese": "日本語", "english": "English",
                  "start": "Start the tutorial" if ISENGLISH else "チュートリアルを始める"}
        selected_buttons = ("english" if ISENGLISH else "japanese", INPUT_MODE)
        for button_name, rect in self.button_rects.items():
            if button_name == "start":
                bg_color, label_color = self.START_BUTTON_COLOR, self.START_LABEL_COLOR
            elif button_name in selected_buttons:
                bg_color, label_color = StageButtonWindow.INPUT_MODE_SELECTED_COLORS
            else:
                bg_color, label_color = StageButtonWindow.INPUT_MODE_UNSELECTED_COLORS
            rect = draw_raised_button(self.surface, rect, bg_color, is_button_held(rect.move(self.x, self.y)))
            if button_name in self.input_mode_icons:
                rect = draw_button_key(self.surface, rect, INPUT_MODE_KEYS[button_name])
                draw_input_mode_icon(self.surface, self.input_mode_icons[button_name], rect, button_name == INPUT_MODE)
                continue
            if button_name == "start":
                rect = draw_button_key(self.surface, rect, "enter")
            label_surf, _ = self.font.render(labels[button_name], label_color)
            self.surface.blit(label_surf, label_surf.get_rect(center=rect.center))

        self.blit(screen)

    def _button_at(self, pos: tuple[int, int]) -> str | None:
        local_pos = (pos[0] - self.x, pos[1] - self.y)
        return next((name for name, rect in self.button_rects.items() if rect.collidepoint(local_pos)), None)

    def handle_event(self, event: pygame.event.Event) -> str | None:
        """選んだボタンの名前 (button_rects のキー) を返す。何も選んでいなければ None"""
        if event.type == KEYDOWN:
            return {K_k: "keyboard", K_t: "touch", K_RETURN: "start", K_SPACE: "start"}.get(event.key)
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self.pressed_button = self._button_at(event.pos)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            # 押した位置と離した位置が同じボタンの上の場合のみ選ぶ
            pressed_button, self.pressed_button = self.pressed_button, None
            if pressed_button is not None and pressed_button == self._button_at(event.pos):
                return pressed_button
        return None


class StageSelectGuide:
    """ステージ選択画面で、ゴールキャラが吹き出しで「ステージを選んでね!」と話しかける表示 (見出しの代わり)"""
    CHARA_NAME = "15161"  # main 関数のゴールキャラ (マップ生成部が置くキャラと同じ)
    CHARA_SIZE = GS * 2
    FONT_SIZE = 24
    TEXT_COLOR = (30, 30, 30)
    BUBBLE_COLOR = (255, 255, 255)
    BORDER_COLOR = (30, 30, 30)
    BORDER_WIDTH = 3
    BUBBLE_PADDING = (18, 13)  # 文字と吹き出しの縁の間の余白 (横、縦)
    BUBBLE_RADIUS = 14
    TAIL_SIZE = (16, 18)  # キャラに向けた三角の長さと幅
    CHARA_TO_TAIL_GAP = 4
    animcycle = Character.animcycle

    def __init__(self, bottom: int):
        """bottom: キャラの足元の高さ"""
        self.font = CachedFont(resource_path(FONT_DIR + FONT_NAME), self.FONT_SIZE)
        # ステージ選択画面ではまだ load_charachips() が呼ばれていないので、このキャラの画像だけを読み込む
        images = split_image(load_image("charachip", f"{self.CHARA_NAME}.png", TRANS_COLOR))
        # ドット絵なので、ぼかさずに2倍にする
        self.images = [pygame.transform.scale(image, (self.CHARA_SIZE, self.CHARA_SIZE)) for image in images[DOWN * 4:DOWN * 4 + 4]]
        self.chara_top = bottom - self.CHARA_SIZE
        self.frame = 0

    def update(self):
        self.frame += 1

    def draw(self, screen: pygame.Surface):
        text_surf, _ = self.font.render("Pick a stage !" if ISENGLISH else "ステージを選んでね！", self.TEXT_COLOR)
        # 吹き出しは文字の大きさに合わせて作るので、言語を変えても文字がはみ出さない。画面の左右中央に置き、キャラをその左に立たせる
        bubble = text_surf.get_rect().inflate(self.BUBBLE_PADDING[0] * 2, self.BUBBLE_PADDING[1] * 2)
        tail_length, tail_width = self.TAIL_SIZE
        bubble.center = (SBW_WIDTH // 2, self.chara_top + self.CHARA_SIZE // 2)
        chara_left = bubble.left - tail_length - self.CHARA_TO_TAIL_GAP - self.CHARA_SIZE
        screen.blit(self.images[self.frame // self.animcycle % 4], (chara_left, self.chara_top))
        pygame.draw.rect(screen, self.BUBBLE_COLOR, bubble, border_radius=self.BUBBLE_RADIUS)
        pygame.draw.rect(screen, self.BORDER_COLOR, bubble, self.BORDER_WIDTH, border_radius=self.BUBBLE_RADIUS)
        # 三角の付け根は縁の内側まで重ね、吹き出しとの境目の線を消す
        tail = [(bubble.left + self.BORDER_WIDTH, bubble.centery - tail_width // 2), (bubble.left - tail_length, bubble.centery),
                (bubble.left + self.BORDER_WIDTH, bubble.centery + tail_width // 2)]
        pygame.draw.polygon(screen, self.BUBBLE_COLOR, tail)
        pygame.draw.lines(screen, self.BORDER_COLOR, False, tail, self.BORDER_WIDTH)
        screen.blit(text_surf, text_surf.get_rect(center=bubble.center))


class StageButtonWindow:
    """ステージセレクトボタンウィンドウ"""
    # 全20ステージ版の一覧 (切り替え用に残している)
    # code_names = ["01_int_variables", "02_scalar_operations", "03_complex_operators", "04_conditional_branch", "05_loops_and_break", "06_function_definition", "07_function_in_condition", "08_array_1d", "09_array_2d", "10_string_and_char_array",
    #               "11_string_operations", "12_struct", "13_modifiers", "14_recursion", "15_pointer", "16_array_pointer", "17_function_pointer", "18_stdio_input_output", "19_file_io", "20_memory_management"]
    # code_explanations = ["スカラー変数の宣言", "スカラー変数の計算", "スカラー変数の計算(応用)", "if文とswitch文", "繰り返し文", "関数宣言と定義", "条件文の中に関数", "一次元配列", "二次元配列", "文字列と文字配列",
    #                      "文字列の操作", "構造体", "変数の型と修飾子", "再帰関数", "ポインタ", "配列とポインタの組合せ", "関数の引数にポインタ", "標準入出力", "ファイルの入出力", "メモリ管理"]
    # code_explanations_en = ["Variable Decl", "Variable Exp", "Variable Adv", "If, Switch", "Loop", "Function", "Func in Cond", "1D array", "2D array", "String",
    #                         "Use of String", "Struct", "Var type, modifier", "Recursive func", "Pointer", "Array, Pointer", "Pointer in Func", "Std output", "file IO", "Memory"]
    code_names = ["101_variables_expression", "102_functions_condition", "103_loops", "104_array_struct", "105_pointer"]
    code_explanations = ["変数の宣言と計算", "条件文と関数", "繰り返し文", "配列と構造体", "ポインタ"]
    code_explanations_en = ["Variable", "Cond, Func", "Loops", "Array, Struct", "Pointer"]

    LANGUAGE_FONT_SIZE = 16
    LANGUAGE_ICON_LEFT = 4  # 言語のボタンの左端と地球儀の間の余白
    STAGE_WINDOW_TOP = 210
    STAGE_WINDOW_TOP_GAP = 5  # ステージウィンドウの上端と、その上の操作類・ゴールキャラの足元との間隔
    # 右上の操作類 (色覚サポート・言語、操作方法・音量、レベル) は、各段の左右の端をそろえ、全体を1つの長方形に収める
    CONTROL_MARGIN = 10  # 画面の上端・右端との間隔
    CONTROL_GAP = 8  # 操作類どうしの間隔
    SMALL_BUTTON_HEIGHT = 30
    SOUND_WINDOW_SIZE = (160, 90)
    # 色覚サポートのボタンの色。暗い背景から浮き出し、1型・2型の色覚でも近くのボタン(緑、赤/青)と区別できる淡い水色にする
    # (3型の色覚ではチュートリアルのボタンにやや近い色に見えるが、強い色を避けて柔らかい色を優先した)
    COLOR_SUPPORT_BG_COLOR = (170, 205, 235)
    COLOR_SUPPORT_FG_COLOR = (40, 40, 40)
    CHECKBOX_SIZE = 14
    CHECKBOX_PADDING = 6  # ボタンの左端とチェックボックスの間の余白
    INPUT_MODE_BUTTON_HEIGHT = 41  # 2つと間隔で、音量調整ウィンドウの高さになる
    INPUT_MODE_BUTTON_PADDING = 6  # アイコン・キーと、ボタンの左右の端・互いの間の余白
    # 選択中の操作方法のボタンは明るく、選択していない方は暗く表示する
    INPUT_MODE_SELECTED_COLORS = ((255, 255, 255), (0, 0, 0))  # (背景色, 文字色)
    INPUT_MODE_UNSELECTED_COLORS = ((60, 60, 60), (150, 150, 150))

    def __init__(self, error_message_list: list[str], is_debugger_error: bool, color_support: bool, level: int):
        self.rect = pygame.Rect(0, 0, SBW_WIDTH , SBW_HEIGHT)
        self.surface = pygame.Surface((self.rect[2], self.rect[3]))
        self.surface.fill((185, 148, 39))
        self.is_visible = False  # ウィンドウを表示中か？
        self.bg_image = load_image("backgrounds", "c_background.png", -1)
        # 操作方法を選ぶボタンは、音量調整ウィンドウの左に上下に並べる。幅は、アイコンとキーが入る最小限にする
        self.input_mode_icons = load_input_mode_icons((SBW_WIDTH, self.INPUT_MODE_BUTTON_HEIGHT))
        self.input_mode_icon_width = max(icon.get_width() for icon in self.input_mode_icons.values())
        input_mode_button_width = (self.INPUT_MODE_BUTTON_PADDING * 3 + self.input_mode_icon_width
                                   + max(outlined_key_icon(key).get_width() for key in INPUT_MODE_KEYS.values()))
        sound_width, sound_height = self.SOUND_WINDOW_SIZE
        control_right = SBW_WIDTH - self.CONTROL_MARGIN
        control_left = control_right - sound_width - self.CONTROL_GAP - input_mode_button_width
        control_width = control_right - control_left
        small_button_width = (control_width - self.CONTROL_GAP) // 2
        self.color_support_button_rect = pygame.Rect(control_left, self.CONTROL_MARGIN, small_button_width, self.SMALL_BUTTON_HEIGHT)
        self.english_mode_button_rect = pygame.Rect(control_right - small_button_width, self.CONTROL_MARGIN, small_button_width, self.SMALL_BUTTON_HEIGHT)
        self.sm_window = SoundManageWindow(pygame.Rect((control_right - sound_width, self.color_support_button_rect.bottom + self.CONTROL_GAP), self.SOUND_WINDOW_SIZE))
        self.input_mode_button_rects = {
            input_mode: pygame.Rect(control_left, top, input_mode_button_width, self.INPUT_MODE_BUTTON_HEIGHT)
            for input_mode, top in (("keyboard", self.sm_window.y), ("touch", self.sm_window.y + sound_height - self.INPUT_MODE_BUTTON_HEIGHT))
        }
        self.color_support_icon = load_button_icon("color_support.png", self.color_support_button_rect.size)
        self.language_icon = load_button_icon("language.png", self.english_mode_button_rect.size)
        # 画面右端と操作類の間の余白を、ステージウィンドウの左右にも空ける
        self.stage_window = StageSelectWindow(self.CONTROL_MARGIN, self.STAGE_WINDOW_TOP, SBW_WIDTH - self.CONTROL_MARGIN * 2)
        self.stage_window.show()
        self.stage_select_guide = StageSelectGuide(self.stage_window.y - self.STAGE_WINDOW_TOP_GAP)
        # レベル選択は操作類の一番下に、全体の幅で置く
        level_window_top = self.sm_window.y + sound_height + self.CONTROL_GAP
        self.level_window = LevelSelectWindow(
            pygame.Rect(control_left, level_window_top, control_width, self.stage_window.y - self.STAGE_WINDOW_TOP_GAP - level_window_top),
            level)

        # achievement.json は git 管理対象外のため、clone 直後などファイルがない場合は記録なしとして扱う (クリア時に作成される)
        try:
            self.achievements = load_achievements()
        except (OSError, ValueError) as e:
            print(f"error in reading the achievement file: {e}")
            sys.exit(-1)

        self.load_sb()
        self.language_font = CachedFont(resource_path(FONT_DIR + FONT_NAME), self.LANGUAGE_FONT_SIZE)
        self.color_support = color_support

        self.error_dialog = ErrorDialogWindow(pygame.Rect(20, 40, SBW_WIDTH - 40, SBW_HEIGHT - 80), error_message_list, is_debugger_error)
        if error_message_list:
            self.error_dialog.show()
        self.first_guide = FirstGuideWindow()

    def show(self):
        """ウィンドウを表示"""
        self.is_visible = True

    def hide(self):
        self.is_visible = False

    def load_sb(self):
        explanations = self.code_explanations_en if ISENGLISH else self.code_explanations
        button_size = self.stage_window.button_size
        # 左端にチュートリアル、その右にステージを並べる (is_clicked の番号と合わせる)
        self.stage_window.set_buttons([
            StageButton("Tutorial" if ISENGLISH else "チュートリアル", "How to Play" if ISENGLISH else "遊び方", None, button_size),
            *(StageButton(f"Stage {i + 1}" if ISENGLISH else f"ステージ　{i + 1}", explanations[i],
                          get_achievement(self.achievements, code_name, self.level_window.level), button_size)
              for i, code_name in enumerate(self.code_names))
        ])

    def blit(self, screen):
        """blit"""
        screen.blit(self.surface, (self.rect[0], self.rect[1]))

    def draw(self, screen: pygame.Surface):
        if not self.is_visible:
            return

        self.blit(screen)

        screen.blit(self.bg_image, (0, 0))

        self.stage_window.draw(screen)
        self.stage_select_guide.draw(screen)

        # 色覚サポートのチェックボックス
        # アイコンは変えず、オン/オフはチェックの有無で示す (アイコンが状態なのか押した後の状態なのかで迷わせないため)
        self._draw_color_support_checkbox(screen)

        # ゲームモード/デバッグモードのボタン
        # mode_change_label_surf, _ = self.mini_button_font.render("モード変更", (255, 255, 255))

        if COLOR_SUPPORT:
            language_bg_color = SUPPORT_BLUE if ISENGLISH else SUPPORT_ORANGE
        else:
            language_bg_color = (0, 0, 255) if ISENGLISH else (255, 0, 0)
        face = draw_raised_button(screen, self.english_mode_button_rect, language_bg_color, self._is_held(self.english_mode_button_rect))
        # どちらの言語でも同じ地球儀を左端に描き、その右の空きの中央に今の言語を書く (押した後の言語ではない)
        icon_rect = self.language_icon.get_rect(left=face.left + self.LANGUAGE_ICON_LEFT, centery=face.centery)
        screen.blit(self.language_icon, icon_rect)
        language_label_surf, _ = self.language_font.render("English" if ISENGLISH else "日本語", (255, 255, 255))
        label_center_x = (icon_rect.right + face.right) // 2
        screen.blit(language_label_surf, language_label_surf.get_rect(center=(label_center_x, face.centery)))

        # 操作方法の選択ボタン
        for input_mode, rect in self.input_mode_button_rects.items():
            is_selected = input_mode == INPUT_MODE
            bg_color, _ = self.INPUT_MODE_SELECTED_COLORS if is_selected else self.INPUT_MODE_UNSELECTED_COLORS
            face = draw_raised_button(screen, rect, bg_color, self._is_held(rect))
            # この画面では、どちらの操作方法でもキーで切り替えられるので、キーは常に描く
            key = outlined_key_icon(INPUT_MODE_KEYS[input_mode])
            screen.blit(key, key.get_rect(midright=(face.right - self.INPUT_MODE_BUTTON_PADDING, face.centery)))
            icon_area = pygame.Rect(face.left + self.INPUT_MODE_BUTTON_PADDING, face.top, self.input_mode_icon_width, face.height)
            draw_input_mode_icon(screen, self.input_mode_icons[input_mode], icon_area, is_selected)

        self.sm_window.draw(screen)
        self.level_window.draw(screen)

        self.first_guide.draw(screen)
        # エラーダイアログは最前面に描画する
        self.error_dialog.draw(screen)

    def _is_held(self, rect: pygame.Rect) -> bool:
        """ボタンを押しているか (手前の案内やエラーを操作しているときは、後ろのボタンを沈めない)"""
        return not self.first_guide.is_visible and not self.error_dialog.is_visible and is_button_held(rect)

    def _draw_color_support_checkbox(self, screen: pygame.Surface):
        rect = draw_raised_button(screen, self.color_support_button_rect, self.COLOR_SUPPORT_BG_COLOR, self._is_held(self.color_support_button_rect))

        box = pygame.Rect(0, 0, self.CHECKBOX_SIZE, self.CHECKBOX_SIZE)
        box.midleft = (rect.left + self.CHECKBOX_PADDING, rect.centery)
        pygame.draw.rect(screen, self.COLOR_SUPPORT_FG_COLOR, box, 2)
        if self.color_support:
            # チェックマークはフォントの文字に頼らず線で描く
            pygame.draw.lines(screen, self.COLOR_SUPPORT_FG_COLOR, False, [
                (box.left + 3, box.centery),
                (box.left + box.width * 2 // 5, box.bottom - 4),
                (box.right - 3, box.top + 3),
            ], 3)

        # アイコンはチェックボックスの右の空きの中央に置く
        icon_area = pygame.Rect(box.right, rect.top, rect.right - box.right, rect.height)
        screen.blit(self.color_support_icon, self.color_support_icon.get_rect(center=icon_area.center))

    def is_clicked(self, pos):
        # ステージの内容と説明を両方code_namesリストに格納したいので、ステージボタンはインデックスで取得する
        if (button_index := self.stage_window.clicked_index(pos)) is not None:
            return "tutorial" if button_index == 0 else button_index - 1
        if self.color_support_button_rect.collidepoint(pos):
            return "color_support"
        if self.english_mode_button_rect.collidepoint(pos):
            return "switch_language"
        for input_mode, rect in self.input_mode_button_rects.items():
            if rect.collidepoint(pos):
                return f"{input_mode} mode"
        if (level_button_name := self.level_window.clicked_button_name(pos)) is not None:
            return level_button_name

        return self.sm_window.scroll_knob(pos)


class LevelSelectWindow(Window):
    """ゲームのレベルを選ぶウィンドウ

    レベルの範囲は level_settings の MIN_LEVEL 〜 MAX_LEVEL。直線の下にレベルの数値を等間隔に並べ、選択中のレベルの上にキャラを立たせる。
    左右の矢印でレベルを変えると、キャラがゲーム内と同じアニメーションで次のレベルの上まで歩く。
    """
    DRAW_BORDER = False
    CHARA_NAME = "15070"
    LEVEL_SPACING = 32  # 隣り合うレベルの間隔 (キャラの移動速度で割り切れる値にする)
    ARROW_SIZE = 20
    ARROW_TO_LINE_GAP = 6
    CHARA_TOP = 2
    LINE_WIDTH = 2
    LINE_TO_NUMBER_GAP = 4
    NUMBER_FONT_SIZE = 14
    LINE_COLOR = Color(255, 255, 255, 255)
    NUMBER_COLOR = Color(255, 255, 255, 255)
    SELECTED_NUMBER_COLOR = Color(255, 255, 0, 255)
    # 左上の「レベル」(Lv.) のラベル。レベル1の上に立つキャラの左、左の矢印の上の空き (約70×25px) に収まる大きさにする
    LABEL_FONT_SIZE = 16
    LABEL_MARGIN = 6
    speed = Character.speed
    animcycle = Character.animcycle

    def __init__(self, rect: pygame.Rect, level: int):
        Window.__init__(self, rect, self.NUMBER_FONT_SIZE)
        self.level = min(max(level, MIN_LEVEL), MAX_LEVEL)
        # ステージ選択画面ではまだ load_charachips() が呼ばれていないので、このキャラの画像だけを読み込む
        self.images = split_image(load_image("charachip", f"{self.CHARA_NAME}.png", TRANS_COLOR))

        level_count = MAX_LEVEL - MIN_LEVEL + 1
        line_length = self.LEVEL_SPACING * level_count
        self.line_left = (self.width - line_length) // 2
        self.line_right = self.line_left + line_length
        self.line_y = self.CHARA_TOP + GS + self.LINE_WIDTH
        self.number_top = self.line_y + self.LINE_WIDTH + self.LINE_TO_NUMBER_GAP

        arrow_top = self.y + self.line_y - self.ARROW_SIZE // 2
        self.arrow_buttons = {
            "left": Button("arrow.png", self.x + self.line_left - self.ARROW_TO_LINE_GAP - self.ARROW_SIZE, arrow_top, 180, "level left", self.ARROW_SIZE),
            "right": Button("arrow.png", self.x + self.line_right + self.ARROW_TO_LINE_GAP, arrow_top, 0, "level right", self.ARROW_SIZE),
        }

        self.direction: Literal[0, 1, 2, 3] = DOWN
        self.frame = 0
        self.chara_x = self._chara_x_of(self.level)
        self.image = self.images[0]
        self.is_visible = True
        self.label_font = pygame.freetype.Font(resource_path(FONT_DIR + FONT_NAME), self.LABEL_FONT_SIZE)

    def _number_center_x(self, level: int) -> int:
        return self.line_left + self.LEVEL_SPACING * (level - MIN_LEVEL) + self.LEVEL_SPACING // 2

    def _chara_x_of(self, level: int) -> int:
        return self._number_center_x(level) - GS // 2

    @property
    def is_moving(self) -> bool:
        return self.chara_x != self._chara_x_of(self.level)

    def change_level(self, step: Literal[-1, 1]) -> bool:
        """レベルを1つ変えてキャラを歩かせ、変えられたかを返す (歩いている間と端では変えない)"""
        new_level = self.level + step
        if self.is_moving or not MIN_LEVEL <= new_level <= MAX_LEVEL:
            return False
        self.level = new_level
        self.direction = RIGHT if step > 0 else LEFT
        return True

    def update(self):
        """キャラを目標の位置へ近づけ、ゲーム内の Character.update と同じ規則で絵を切り替える"""
        target_x = self._chara_x_of(self.level)
        if self.chara_x < target_x:
            self.chara_x = min(self.chara_x + self.speed, target_x)
        elif self.chara_x > target_x:
            self.chara_x = max(self.chara_x - self.speed, target_x)
        self.frame += 1
        self.image = self.images[self.direction * 4 + (self.frame // self.animcycle % 4)]

    def draw(self, screen: pygame.Surface):
        if not self.is_visible:
            return

        Window.draw(self)
        # ステージ選択画面で言語を切り替えられるので、描くたびに今の言語で作る
        label_surf, _ = self.label_font.render("Lv." if ISENGLISH else "レベル", self.NUMBER_COLOR)
        self.surface.blit(label_surf, (self.LABEL_MARGIN, self.LABEL_MARGIN))
        self.surface.blit(self.image, (self.chara_x, self.CHARA_TOP))
        pygame.draw.line(self.surface, self.LINE_COLOR, (self.line_left, self.line_y), (self.line_right, self.line_y), self.LINE_WIDTH)
        for level in range(MIN_LEVEL, MAX_LEVEL + 1):
            color = self.SELECTED_NUMBER_COLOR if level == self.level else self.NUMBER_COLOR
            number_surf, _ = self.font.render(str(level), color)
            self.surface.blit(number_surf, number_surf.get_rect(centerx=self._number_center_x(level), top=self.number_top))
        Window.blit(self, screen)

        for direction, button in self.arrow_buttons.items():
            # これ以上進めない向きの矢印は、使えないボタンとして描く
            button.is_enabled = self.level > MIN_LEVEL if direction == "left" else self.level < MAX_LEVEL
            button.draw(screen)

    def clicked_button_name(self, pos: tuple[int, int]) -> str | None:
        if not self.is_visible:
            return None
        return next((name for button in self.arrow_buttons.values() if (name := button.get_clicked_button_name(pos))), None)


class StageSelectWindow(ScrollableWindow):
    """ステージボタンを横に並べ、横スクロールで選べるウィンドウ"""
    SCROLL_Y = False
    DRAW_BORDER = False
    VISIBLE_BUTTONS = 6  # スクロールせずに表示できるボタン数 (チュートリアルを含む。これを超えるとスクロールバーが出る)
    BUTTON_HEIGHT = 250
    BUTTON_GAP = 12
    PADDING = 10  # offset_x/offset_y の初期値と同じ、内容の周囲の余白

    def __init__(self, left: int, top: int, width: int):
        height = self.PADDING * 2 + self.BUTTON_HEIGHT + self.EDGE_WIDTH + self.SCROLLBAR_GUTTER
        ScrollableWindow.__init__(self, pygame.Rect(left, top, width, height), 12)
        # ウィンドウ幅に VISIBLE_BUTTONS 個がちょうど収まるようにボタン幅を決める
        self.button_width = (width - self.PADDING * 2 - (self.VISIBLE_BUTTONS - 1) * self.BUTTON_GAP) // self.VISIBLE_BUTTONS
        self.button_size = (self.button_width, self.BUTTON_HEIGHT)
        self.buttons: list[StageButton] = []

    def set_buttons(self, buttons: list["StageButton"]):
        self.buttons = buttons
        for i, button in enumerate(self.buttons):
            button.rect.topleft = (i * (self.button_width + self.BUTTON_GAP), 0)
        # 末尾のボタンの右にも PADDING 分の余白を残してスクロールが止まるようにする
        self.local_right_edge_x = (len(self.buttons) * (self.button_width + self.BUTTON_GAP) - self.BUTTON_GAP + self.PADDING
                                   if self.buttons else 0)
        # ボタン数が減った場合でも内容の端より先へスクロールしたままにならないようにする
        self.offset_x = max(min(self.offset_x, self.PADDING), min(self.view_width - self.local_right_edge_x, self.PADDING))

    def scroll(self, dx: int):
        self.offset_x = scroll_offset(self.offset_x, dx, self.view_width, self.local_right_edge_x)

    def _content_area(self) -> pygame.Rect:
        """ボタンを描画・クリックできる範囲 (枠とスクロールバーの余白を除く)"""
        edge = self.EDGE_WIDTH
        return pygame.Rect(edge, edge, self.view_width - edge * 2, self.view_height - edge)

    def draw(self, screen: pygame.Surface):
        if not self.is_visible:
            return

        Window.draw(self)
        # スクロールで枠の外にはみ出たボタンが枠線に重ならないよう、描画範囲を枠の内側に限定する
        self.surface.set_clip(self._content_area())
        for button in self.buttons:
            button_rect = button.rect.move(self.offset_x, self.offset_y)
            button.draw(self.surface, button_rect, is_button_held(button_rect.move(self.x, self.y)))
        self.surface.set_clip(None)

        self.draw_base("")
        self.blit(screen)

    def clicked_index(self, pos: tuple[int, int]) -> int | None:
        local_pos = (pos[0] - self.x, pos[1] - self.y)
        if not self.is_visible or not self._content_area().collidepoint(local_pos):
            return None
        for i, button in enumerate(self.buttons):
            if button.rect.move(self.offset_x, self.offset_y).collidepoint(local_pos):
                return i
        return None


class StageButton:
    """ステージ・チュートリアルのボタン"""
    BG_COLOR = (0, 255, 255)
    TUTORIAL_BG_COLOR = (0, 255, 0)
    STAGE_NAME_COLOR = (0, 0, 0)
    STAGE_EXPLANTION_COLOR = (0, 31, 63)
    # 満点の印 (金色のメダル)。満点を色だけで伝えないよう、点数の文字の色は変えずに印の有無で示す
    MEDAL_COLOR = (230, 180, 30)
    MEDAL_EDGE_COLOR = (90, 60, 0)  # 水色の背景から印が浮き出るよう、濃い色で縁取る
    MEDAL_RADIUS = 16
    MEDAL_MARGIN = 8  # ボタンの右上の角からの余白
    # MPを使わずにクリアした印 (左上の青い盾に、MPの巻貝と斜線)。メダルと色だけでなく形でも見分けられるようにする
    NO_MP_BADGE_COLOR = (74, 144, 217)
    NO_MP_BADGE_EDGE_COLOR = (12, 42, 80)
    NO_MP_BADGE_SLASH_COLOR = (255, 255, 255)
    NO_MP_BADGE_WIDTH = 36
    NO_MP_BADGE_HEIGHT = 40
    NO_MP_BADGE_ICON_HEIGHT = 24
    STAGE_NAME_FONT_SIZE = 24
    EXPLANATION_FONT_SIZE = 15
    SCORE_FONT_SIZE = 18
    STAR_SIZE = 34
    LABEL_SIDE_PADDING = 8  # ラベルとボタンの左右の端の間に最低限空ける幅

    def __init__(self, stage_name: str, code_explanation: str, achievement: StageAchievement | None, size: tuple[int, int]):
        """achievement が None ならチュートリアルのボタンとして、背景を緑にし、点数や記録の印を描かない"""
        # 位置は StageSelectWindow 内のローカル座標で、set_buttons で設定する
        self.rect = pygame.Rect((0, 0), size)
        self.surface = pygame.Surface((self.rect[2], self.rect[3]), pygame.SRCALPHA)
        self.stage_name = stage_name
        self.code_explanation: str = code_explanation
        self.font = pygame.freetype.Font(resource_path(FONT_DIR + FONT_NAME), self.STAGE_NAME_FONT_SIZE)
        self.star_image = pygame.transform.smoothscale(load_image(ICON_DIR, "star.png"), (self.STAR_SIZE, self.STAR_SIZE))
        self.achievement = achievement
        if achievement is not None and achievement["no_mp_clear"]:
            self.no_mp_badge_icon = load_status_icon("MP", self.NO_MP_BADGE_ICON_HEIGHT)

    def draw(self, surface: pygame.Surface, rect: pygame.Rect, is_held: bool):
        self.surface.fill((0, 0, 0, 0))
        bg_color = (SUPPORT_YELLOW if COLOR_SUPPORT else self.TUTORIAL_BG_COLOR) if self.achievement is None else (SUPPORT_SKY_BLUE if COLOR_SUPPORT else self.BG_COLOR)
        # 文字や印は、押したときに一緒に下がるよう、ボタンの面を基準に描く
        content = self.surface.subsurface(draw_raised_button(self.surface, self.surface.get_rect(), bg_color, is_held, radius=12))
        text_surf = self._render_fitting(self.stage_name, self.STAGE_NAME_FONT_SIZE, self.STAGE_NAME_COLOR)
        text_rect = text_surf.get_rect(center=(self.rect.width // 2, self.rect.height // 3))
        content.blit(text_surf, text_rect)

        explanation_surf = self._render_fitting(self.code_explanation, self.EXPLANATION_FONT_SIZE, self.STAGE_EXPLANTION_COLOR)
        explanation_rect = explanation_surf.get_rect(center=(self.rect.width // 2, self.rect.height // 3 + 30))
        content.blit(explanation_surf, explanation_rect)

        if self.achievement is not None:
            self._draw_achievement(content, self.achievement)

        surface.blit(self.surface, rect)

    def _draw_achievement(self, content: pygame.Surface, achievement: StageAchievement):
        self.font.size = self.SCORE_FONT_SIZE
        content.blit(self.star_image, self.star_image.get_rect(center=(self.rect.width // 4, self.rect.height * 3 // 4)))
        score_surf, _ = self.font.render(f"× {achievement['score']}/5", self.STAGE_EXPLANTION_COLOR)
        score_rect = score_surf.get_rect(center=(self.rect.width * 2 // 3, self.rect.height * 3 // 4))
        content.blit(score_surf, score_rect)

        if achievement["score"] == 5:
            self._draw_medal(content)
        if achievement["no_mp_clear"]:
            self._draw_no_mp_badge(content)

    def _draw_medal(self, content: pygame.Surface):
        """満点のステージのボタンの右上に、星の入った金色のメダルを描く"""
        center_x = self.rect.width - self.MEDAL_MARGIN - self.MEDAL_RADIUS
        center_y = self.MEDAL_MARGIN + self.MEDAL_RADIUS
        pygame.draw.circle(content, self.MEDAL_COLOR, (center_x, center_y), self.MEDAL_RADIUS)
        pygame.draw.circle(content, self.MEDAL_EDGE_COLOR, (center_x, center_y), self.MEDAL_RADIUS, 2)
        # 五芒星 (外側と内側の頂点を交互に結ぶ)
        outer, inner = self.MEDAL_RADIUS * 0.7, self.MEDAL_RADIUS * 0.28
        points = [(center_x + (outer if i % 2 == 0 else inner) * math.sin(math.pi * i / 5),
                   center_y - (outer if i % 2 == 0 else inner) * math.cos(math.pi * i / 5)) for i in range(10)]
        pygame.draw.polygon(content, self.MEDAL_EDGE_COLOR, points)

    def _draw_no_mp_badge(self, content: pygame.Surface):
        """MPを使わずにクリアしたステージのボタンの左上に、MPの巻貝に斜線を引いた盾を描く"""
        left, top = self.MEDAL_MARGIN, self.MEDAL_MARGIN
        width, height = self.NO_MP_BADGE_WIDTH, self.NO_MP_BADGE_HEIGHT
        # 上が平らで下がとがった盾 (丸いメダルと形で区別する)
        shield = [(left, top), (left + width, top), (left + width, top + height * 0.55),
                  (left + width / 2, top + height), (left, top + height * 0.55)]
        pygame.draw.polygon(content, self.NO_MP_BADGE_COLOR, shield)
        pygame.draw.polygon(content, self.NO_MP_BADGE_EDGE_COLOR, shield, 2)

        center = (left + width // 2, top + height * 2 // 5)
        content.blit(self.no_mp_badge_icon, self.no_mp_badge_icon.get_rect(center=center))
        # 左上から右下への斜線。巻貝に重なっても見えるよう、濃い縁を付ける
        offset = width * 0.32
        start, end = (center[0] - offset, center[1] - offset), (center[0] + offset, center[1] + offset)
        pygame.draw.line(content, self.NO_MP_BADGE_EDGE_COLOR, start, end, 6)
        pygame.draw.line(content, self.NO_MP_BADGE_SLASH_COLOR, start, end, 3)

    def _render_fitting(self, text: str, font_size: int, color) -> pygame.Surface:
        """ボタン幅に収まらない場合 (ステージ番号が2桁、説明が長いなど) は、収まるまでフォントを小さくして描画する"""
        max_width = self.rect.width - self.LABEL_SIDE_PADDING * 2
        self.font.size = font_size
        while self.font.size > 8 and self.font.get_rect(text).width > max_width:
            self.font.size -= 1
        surf, _ = self.font.render(text, color)
        return surf


class ArrowButtonWindow:
    """矢印ボタンウィンドウ"""
    FORWARD_LABELS = {"talk": "Talk", "open": "Open"}

    def __init__(self, cmndwnd: CommandWindow, cmdselwnd: CommandSelectWindow):
        # ボタンのラベルと使えるかを決めるのに使う (どちらも main の中で作られるので、グローバル変数ではなく受け取る)
        self.cmndwnd = cmndwnd
        self.cmdselwnd = cmdselwnd
        self.rect = pygame.Rect(10, SCR_HEIGHT - BUTTON_WIDTH * 2 - 10, BUTTON_WIDTH, BUTTON_WIDTH)
        self.surface = pygame.Surface((self.rect[2], self.rect[3]), pygame.SRCALPHA)
        self.is_visible = False
        arrow_buttons = [
            Button("arrow.png", self.rect[0] + BUTTON_WIDTH*2, self.rect[1] + BUTTON_WIDTH, 0, "right"),
            Button("arrow.png", self.rect[0] + 0, self.rect[1] + BUTTON_WIDTH, 180, "left"),
            Button("arrow.png", self.rect[0] + BUTTON_WIDTH, self.rect[1] + 0, 90, "up"),
            Button("arrow.png", self.rect[0] + BUTTON_WIDTH, self.rect[1] + BUTTON_WIDTH, -90, "down"),
        ]
        self.pause_button = CircleButton(self.rect[0] + 0, self.rect[1] + 0, "pause", "Pause", *CircleButton.colors("pause"))
        self.forward_button = CircleButton(self.rect[0] + BUTTON_WIDTH*2, self.rect[1] + 0, "action", "Forward", *CircleButton.colors("action"))
        self.foot_button = CircleButton(self.rect[0] + BUTTON_WIDTH*3, self.rect[1], "foot", "Foot", *CircleButton.colors("foot"))
        self.command_button = CircleButton(self.rect[0] + BUTTON_WIDTH*3, self.rect[1] + BUTTON_WIDTH, "command", "Command", *CircleButton.colors("command"))
        self.button_list: list[Button | CircleButton] = [*arrow_buttons, self.pause_button, self.forward_button, self.foot_button, self.command_button]

    def update_circle_buttons(self):
        """押したときの動作に合わせて、ボタンのラベルと使えるかを決める (押しても何も起きないボタンは灰色にする)"""
        # コマンドウィンドウ (stdin の入力) と候補ウィンドウの表示中は、矢印と Command 以外のボタンを使わない
        is_blocked = self.cmndwnd.is_visible or self.cmdselwnd.is_visible
        self.pause_button.is_enabled = not is_blocked
        # 足元・前方に調べる対象がなければ、押しても何もしないので灰色にする (ラベルは操作説明と同じ Foot / Forward のまま)
        self.foot_button.is_enabled = not is_blocked and not MSGWND.is_visible and PLAYER.is_foot_action_valid

        if MSGWND.is_visible:
            # 選択肢があれば選んでいるものに決め、なければ次のページへ進む (最後のページなら閉じる)
            if MSGWND.is_waiting_for_choice():
                self.forward_button.label = "OK"
            else:
                self.forward_button.label = "Close" if MSGWND.hide_flag else "Next"
            # タッチパネルでは選択肢をボタンでしか選ばないので、Forward で決めない
            self.forward_button.is_enabled = not is_blocked and not MSGWND.is_choice_by_button_only()
        else:
            self.forward_button.label = self.FORWARD_LABELS.get(PLAYER.forward_action or "", "Forward")
            self.forward_button.is_enabled = not is_blocked and PLAYER.forward_action is not None

        if self.cmdselwnd.is_visible:
            self.command_button.label = "Close"
            self.command_button.is_enabled = True
        else:
            self.command_button.label = "Command"
            self.command_button.is_enabled = not self.cmndwnd.is_visible and not MSGWND.is_visible

    def blit(self, screen: pygame.Surface):
        """blit"""
        screen.blit(self.surface, (self.rect[0], self.rect[1]))

    def show(self):
        """ウィンドウを表示"""
        self.is_visible = True

    def hide(self):
        self.is_visible = False

    def draw(self, screen: pygame.Surface):
        if not self.is_visible:
            return
        self.update_circle_buttons()
        for button in self.button_list:
            button.draw(screen)
        self.blit(screen)

    def is_clicked(self, pos: tuple[int, int]):
        # 表示していないボタンは押せない
        if not self.is_visible:
            return None
        for button in self.button_list:
            if (button_name := button.get_clicked_button_name(pos)) is not None:
                return button_name
        return None


class Button:
    """矢印の画像を描いた丸いボタン"""
    FACE_COLOR = pygame.Color(215, 220, 230)  # 使えないボタンの暗い色と見分けられるよう、明るい色にする
    DISABLED_IMAGE_ALPHA = 90

    def __init__(self, file_plase: str, pos_x: int, pos_y: int, angle: float, name: str, size: int = BUTTON_WIDTH):
        # 画像の半透明の丸は使わず、不透明な矢印だけを取り出す (丸は厚みを付けて描く)
        image = pygame.mask.from_surface(load_image(ICON_DIR, file_plase), 200).to_surface(setcolor=(20, 20, 30, 255), unsetcolor=(20, 20, 30, 0))
        # 大きな画像を縮めるので、縁がギザギザにならないように滑らかに縮める
        self.arrow_image = pygame.transform.rotate(pygame.transform.smoothscale(image, (size, size)), angle)
        self.rect = pygame.Rect(pos_x, pos_y, size, size)
        self.name = name
        self.is_enabled = True

    def draw(self, surface: pygame.Surface):
        center = draw_raised_circle(surface, self.rect, self.FACE_COLOR if self.is_enabled else CircleButton.DISABLED_COLOR, is_button_held(self.rect), self.is_enabled)
        self.arrow_image.set_alpha(255 if self.is_enabled else self.DISABLED_IMAGE_ALPHA)
        surface.blit(self.arrow_image, self.arrow_image.get_rect(center=center))

    def icon(self) -> pygame.Surface:
        """操作ガイドに並べる、押していないときのボタンの絵"""
        surface = pygame.Surface(self.rect.size, pygame.SRCALPHA)
        center = draw_raised_circle(surface, surface.get_rect(), self.FACE_COLOR)
        surface.blit(self.arrow_image, self.arrow_image.get_rect(center=center))
        return surface

    def get_clicked_button_name(self, pos: tuple[int, int]):
        return self.name if self.rect.collidepoint(pos) else None


class CircleButton:
    """円の中にラベルを書いたボタン (画像を縮めると文字が潰れるので、実際の大きさで描く)

    ラベルと使えるかは場面で変わるので、描く前に label と is_enabled を設定する
    """
    FONT_SIZE = 12
    # 各ボタンの (円の色, 文字の色)。操作ガイドウィンドウのアイコンも同じ色にする
    COLORS = {
        "pause": (pygame.Color(5, 51, 254), pygame.Color(255, 255, 255)),
        "action": (pygame.Color(255, 100, 0), pygame.Color(0, 0, 0)),
        "foot": (pygame.Color(0, 128, 0), pygame.Color(255, 255, 255)),
        "command": (pygame.Color(255, 241, 0), pygame.Color(0, 0, 0)),
    }
    # 1型の色覚では Forward の橙と Foot の緑が同じ色に見えるので、色覚サポートでは Foot を空色にする
    SUPPORT_FOOT_COLORS = (pygame.Color(SUPPORT_SKY_BLUE), pygame.Color(0, 0, 0))
    DISABLED_COLOR = pygame.Color(110, 110, 110)
    DISABLED_TEXT_COLOR = pygame.Color(190, 190, 190)

    def __init__(self, pos_x: int, pos_y: int, name: str, label: str, color: pygame.Color, text_color: pygame.Color, size: int = BUTTON_WIDTH):
        self.rect = pygame.Rect(pos_x, pos_y, size, size)
        self.name = name
        self.label = label
        self.color = color
        self.text_color = text_color
        self.is_enabled = True
        self.font = pygame.freetype.Font(resource_path(FONT_DIR + FONT_NAME), self.FONT_SIZE)

    @classmethod
    def colors(cls, name: str) -> tuple[pygame.Color, pygame.Color]:
        """ボタンの (円の色, 文字の色)"""
        return cls.SUPPORT_FOOT_COLORS if COLOR_SUPPORT and name == "foot" else cls.COLORS[name]

    def draw(self, surface: pygame.Surface):
        color, text_color = (self.color, self.text_color) if self.is_enabled else (self.DISABLED_COLOR, self.DISABLED_TEXT_COLOR)
        center = draw_raised_circle(surface, self.rect, color, is_button_held(self.rect), self.is_enabled)
        text_surf, _ = self.font.render(self.label, text_color)
        surface.blit(text_surf, text_surf.get_rect(center=center))

    def get_clicked_button_name(self, pos: tuple[int, int]):
        return self.name if self.rect.collidepoint(pos) else None


class CommandWindow(Window):
    """コマンドボックス"""
    WHITE = pygame.Color(255, 255, 255, 255)
    GRAY = pygame.Color(160, 160, 160, 255)
    MAX_LEN = 20
    CLOSE_BUTTON_FONT_SIZE = 16
    CLOSE_BUTTON_COLOR = pygame.Color(255, 255, 255, 255)
    CLOSE_BUTTON_LABEL_COLOR = pygame.Color(0, 0, 0, 255)

    def __init__(self, rect: pygame.Rect):
        Window.__init__(self, rect, 28)
        self.color = self.WHITE
        self.font = pygame.font.Font(None, 36)
        self.font_size = 36
        self.key_char_map = {
            K_PERIOD: (".", ">"),
            K_COMMA: (",", "<"),
            K_MINUS: ("-", "_"),
            K_EQUALS: ("=",  "+"),
            K_LEFTBRACKET: ("[", "{"),
            K_RIGHTBRACKET: ("]", "}"),
            K_1: ("1", "!"),
            K_2: ("2", "@"),
            K_3: ("3", "#"),
            K_4: ("4", "$"),
            K_5: ("5", "%"),
            K_6: ("6", "^"),
            K_7: ("7", "&"),
            K_8: ("8", "*"),
            K_9: ("9", "("),
            K_0: ("0", ")"),
        }

        self.text = ""
        self.label_info: tuple[str, str] | None = None
        # 文字を打つ欄なので、閉じる操作はキーではなく右端のボタンにする (押し間違いを防ぐため、Esc キーでは閉じない)
        self.close_button_font = CachedFont(resource_path(FONT_DIR + FONT_NAME), self.CLOSE_BUTTON_FONT_SIZE)
        self.close_button_rect = pygame.Rect(self.width - 110, 5, 100, self.height - 10)
        self.is_close_pressed = False

    def is_close_button_at(self, pos: tuple[int, int]) -> bool:
        """画面上の座標 pos に「閉じる」ボタンがあるか"""
        return self.is_visible and self.close_button_rect.move(self.x, self.y).collidepoint(pos)

    '''
    label_infoは、name: John の name: のような、何を入力するかを説明するラベルの情報
    tuple[ラベル名, コマンド名] となる
    '''
    def read_input(self, screen: pygame.Surface, event: pygame.event.Event) -> str | None:
        # あり得ないが念のため
        if not self.is_visible:
            return None

        if event.type != KEYDOWN:
            return None

        if event.key == K_RETURN:
            result = f"{self.label_info[1]} {self.text}" if self.label_info is not None else self.text
            self.hide()
            return result
        elif event.key in (K_LEFT, K_BACKSPACE):
            self.text = self.text[:-1]
        elif event.key == K_SPACE and len(self.text) < self.MAX_LEN:
            self.text += " "
        elif event.key == K_TAB and len(self.text) < self.MAX_LEN - 4:
            self.text += "    "
        elif len(self.text) < self.MAX_LEN:
            # 画面キーボードは Shift をイベントの mod で伝えるので、そのときは実物のキーの状態を見ない
            mods = event.mod if getattr(event, "is_on_screen_key", False) else pygame.key.get_mods()
            shift_held = bool(mods & (KMOD_LSHIFT | KMOD_RSHIFT))
            capslock_on = bool(event.mod & KMOD_CAPS)
            is_upper = shift_held | capslock_on

            # 数字・記号キーの入力処理
            if event.key in self.key_char_map:
                self.text += self.key_char_map[event.key][is_upper]
            # アルファベットキー（大文字・小文字対応）
            elif K_a <= event.key <= K_z:
                char = chr(event.key)
                self.text += char.upper() if is_upper else char

    def show(self, label_info: tuple[str, str] | None = None):
        self.text = ""
        self.label_info = label_info
        SMANAGER.play_se("command_open")
        super().show()

    def hide(self):
        self.label_info = None
        SMANAGER.play_se("command_close")
        super().hide()

    def draw(self, screen: pygame.Surface):
        if not self.is_visible:
            return

        Window.draw(self)
        face = draw_raised_button(self.surface, self.close_button_rect, self.CLOSE_BUTTON_COLOR, is_button_held(self.close_button_rect.move(self.x, self.y)), radius=4)
        close_label_surf, _ = self.close_button_font.render("Close" if ISENGLISH else "閉じる", self.CLOSE_BUTTON_LABEL_COLOR)
        self.surface.blit(close_label_surf, close_label_surf.get_rect(center=face.center))
        Window.blit(self, screen)

        label_width: int = 0
        if self.label_info is not None:
            label = f"{self.label_info[0]} : "
            label_surface = self.font.render(label, True, self.GRAY)
            screen.blit(label_surface, (5, SCR_HEIGHT-TXTBOX_HEIGHT+label_surface.get_height()//2))
            label_width = label_surface.get_width()

        text_surface = self.font.render(self.text, True, self.WHITE)
        screen.blit(text_surface, [label_width+5, SCR_HEIGHT-TXTBOX_HEIGHT+text_surface.get_height()//2])


class CommandSelectWindow(Window):
    """Commandボタン (cキー) で開く、コマンドの候補ウィンドウ

    キーボード・マウスでは ↑/↓ (w/s) で選んで space/Enter で決めるか、候補をクリックする。
    タッチパネルでは、ハイライトのない候補のボタンを押して決める。どちらも「閉じる」の候補で閉じられる (選択中の印のない候補がキーで決まらないよう、メッセージの選択肢と同じ形にする)
    """
    WHITE = pygame.Color(255, 255, 255, 255)
    TITLE_COLOR = pygame.Color(100, 248, 248, 255)
    HIGHLIGHT_COLOR = MessageWindow.HIGHLIGHT_COLOR
    BUTTON_COLOR = MessageWindow.CHOICE_BUTTON_COLOR
    FONT_SIZE = 18
    WIDTH = 300
    PADDING = 12
    TITLE_TO_ITEMS_GAP = 10
    ITEM_HEIGHT = 34
    ITEM_GAP = 6
    # (コマンド名, 日本語の表示, 英語の表示)
    COMMANDS = [
        ("rollback", "rollback: 過去に戻る", "rollback: back to the past"),
        ("stdin", "stdin: scanfに入力", "stdin: input to scanf"),
        # 隠しコマンドのおまけ (コナミコマンドのオマージュ)。そのレベルで満点とMPを使わないクリアを達成したステージでだけ出す
        (SECRET_COMMAND, f"{SECRET_COMMAND}: ???", f"{SECRET_COMMAND}: ???"),
        # キーボード・マウスでもマウスだけで閉じられるよう、どちらの操作方法でも出す
        ("close", "閉じる", "close"),
    ]

    def __init__(self, left: int, bottom: int, is_secret_command_unlocked: bool):
        self.items = [item for item in self.COMMANDS if item[0] != SECRET_COMMAND or is_secret_command_unlocked]
        height = self.PADDING * 2 + self.FONT_SIZE + self.TITLE_TO_ITEMS_GAP + len(self.items) * self.ITEM_HEIGHT + (len(self.items) - 1) * self.ITEM_GAP
        Window.__init__(self, pygame.Rect(left, bottom - height, self.WIDTH, height), self.FONT_SIZE)
        self.selecting_index = 0
        # クリックし始めた候補 (同じ候補の上で離したときに決める)
        self.pressed_index: int | None = None

    def item_rect(self, index: int) -> pygame.Rect:
        """候補の範囲 (ウィンドウ内の座標)"""
        top = self.PADDING + self.FONT_SIZE + self.TITLE_TO_ITEMS_GAP + index * (self.ITEM_HEIGHT + self.ITEM_GAP)
        return pygame.Rect(self.PADDING, top, self.width - self.PADDING * 2, self.ITEM_HEIGHT)

    def item_at(self, pos: tuple[int, int]) -> int | None:
        """画面上の座標 pos にある候補の番号 (表示していない、または候補の上でなければ None)"""
        if not self.is_visible:
            return None
        return next((i for i in range(len(self.items)) if self.item_rect(i).move(self.x, self.y).collidepoint(pos)), None)

    def change_selection(self, dir: int):
        self.selecting_index = (self.selecting_index + dir) % len(self.items)
        SMANAGER.play_se("select_menu_cursor")

    def decide(self, index: int) -> str:
        """候補に決めてウィンドウを閉じ、そのコマンド名を返す (閉じる音は、決めた後の処理の音と重なるので鳴らさない)"""
        super().hide()
        self.pressed_index = None
        return self.items[index][0]

    def show(self):
        self.selecting_index = 0
        self.pressed_index = None
        SMANAGER.play_se("command_open")
        super().show()

    def hide(self):
        self.pressed_index = None
        SMANAGER.play_se("command_close")
        super().hide()

    def draw(self, screen: pygame.Surface):
        if not self.is_visible:
            return

        Window.draw(self)
        title_surf, _ = self.font.render("Commands" if ISENGLISH else "コマンドを選ぶ", self.TITLE_COLOR)
        self.surface.blit(title_surf, (self.PADDING, self.PADDING))

        for i, item in enumerate(self.items):
            rect = self.item_rect(i)
            if INPUT_MODE == "touch":
                is_pressed = i == self.pressed_index and rect.move(self.x, self.y).collidepoint(pygame.mouse.get_pos())
                rect = draw_raised_button(self.surface, rect, self.BUTTON_COLOR, is_pressed)
            elif i == self.selecting_index:
                pygame.draw.rect(self.surface, self.HIGHLIGHT_COLOR, rect)
            text_surf, text_rect = self.font.render(item[2] if ISENGLISH else item[1], self.WHITE)
            self.surface.blit(text_surf, (rect.x + 10, rect.y + (rect.height - text_rect.height) // 2))
            if i == len(self.items) - 1:
                draw_button_key(self.surface, rect, "C")

        Window.blit(self, screen)


class OnScreenKeyboard:
    """タッチパネル用の画面上のキーボード (コマンドウィンドウとアイテムの検索への入力用)

    押したキーは KEYDOWN イベントとして送り、実物のキーボードと同じ処理 (CommandWindow.read_input と ItemWindow.read_search_key) で受け取らせる
    """
    KEY_SIZE = 36
    KEY_GAP = 4
    PADDING = 6
    BG_COLOR = (0, 0, 0, 180)
    KEY_COLOR = (70, 70, 70)
    KEY_ACTIVE_COLOR = (230, 230, 230)  # 押した直後のキーと、オンの Shift
    LABEL_COLOR = (255, 255, 255)
    LABEL_ACTIVE_COLOR = (0, 0, 0)
    PRESSED_MS = 120  # 押したキーを明るく表示する時間
    FONT_SIZE = 16
    # 各行のキー。1文字のキーは文字そのもの、それ以外は (表示名, キーコード, 幅(キー何個分))
    ROWS = (
        "1234567890-=",
        tuple("qwertyuiop") + (("Back", K_BACKSPACE, 2),),
        tuple("asdfghjkl") + (("Enter", K_RETURN, 3),),
        (("Shift", None, 3),) + tuple("zxcvbnm,."),
        ("[", "]", ("Space", K_SPACE, 10)),
    )
    CHAR_KEYCODES = {"-": K_MINUS, "=": K_EQUALS, ",": K_COMMA, ".": K_PERIOD, "[": K_LEFTBRACKET, "]": K_RIGHTBRACKET}

    def __init__(self, area_left: int, area_right: int, bottom: int, cmndwnd: CommandWindow):
        self.cmndwnd = cmndwnd
        self.font = pygame.freetype.Font(resource_path(FONT_DIR + FONT_NAME), self.FONT_SIZE)
        # render_to の座標を文字の基準線(ベースライン)の位置として扱う
        self.font.origin = True
        pitch = self.KEY_SIZE + self.KEY_GAP
        columns = max(sum(1 if isinstance(key, str) else key[2] for key in row) for row in self.ROWS)
        width = columns * pitch - self.KEY_GAP + self.PADDING * 2
        height = len(self.ROWS) * pitch - self.KEY_GAP + self.PADDING * 2
        # 指定された左右の範囲の中央に置く
        self.rect = pygame.Rect((area_left + area_right - width) // 2, bottom - height, width, height)

        # (画面上の範囲, 表示名, キーコード, 文字キーか)
        self.keys: list[tuple[pygame.Rect, str, int | None, bool]] = []
        for row_index, row in enumerate(self.ROWS):
            x = self.rect.x + self.PADDING
            y = self.rect.y + self.PADDING + row_index * pitch
            for key in row:
                if isinstance(key, str):
                    label, keycode, units, is_char = key, self._char_keycode(key), 1, True
                else:
                    (label, keycode, units), is_char = key, False
                self.keys.append((pygame.Rect(x, y, units * pitch - self.KEY_GAP, self.KEY_SIZE), label, keycode, is_char))
                x += units * pitch

        self.is_shift_on = False
        self.pressed_label: str | None = None
        self.pressed_at = 0

    def _char_keycode(self, ch: str) -> int:
        if ch.isalpha():
            return K_a + ord(ch) - ord("a")
        if ch.isdigit():
            return K_0 + int(ch)
        return self.CHAR_KEYCODES[ch]

    def _shifted_label(self, label: str, keycode: int) -> str:
        """Shift がオンのときに入力される文字 (CommandWindow の対応表と同じ)"""
        if label.isalpha():
            return label.upper()
        return self.cmndwnd.key_char_map[keycode][1]

    def press(self, pos: tuple[int, int]) -> bool:
        """pos のキーを押す。キーボードの範囲内なら (キーの間の隙間でも) True を返し、ほかの操作に使わせない"""
        if not self.rect.collidepoint(pos):
            return False
        for rect, label, keycode, is_char in self.keys:
            if not rect.collidepoint(pos):
                continue
            self.pressed_label, self.pressed_at = label, pygame.time.get_ticks()
            if label == "Shift":
                self.is_shift_on = not self.is_shift_on
            else:
                char = (self._shifted_label(label, keycode) if self.is_shift_on else label) if is_char else ""
                pygame.event.post(pygame.event.Event(KEYDOWN, key=keycode, mod=KMOD_LSHIFT if self.is_shift_on else KMOD_NONE, unicode=char, is_on_screen_key=True))
                # Shift は次の1文字だけに効かせる
                self.is_shift_on = False
            break
        return True

    def draw(self, screen: pygame.Surface):
        surface = pygame.Surface(self.rect.size, pygame.SRCALPHA)
        surface.fill(self.BG_COLOR)
        screen.blit(surface, self.rect)

        is_recently_pressed = pygame.time.get_ticks() - self.pressed_at < self.PRESSED_MS
        for rect, label, keycode, is_char in self.keys:
            is_active = (label == "Shift" and self.is_shift_on) or (is_recently_pressed and label == self.pressed_label)
            face = draw_raised_button(screen, rect, self.KEY_ACTIVE_COLOR if is_active else self.KEY_COLOR, is_active, radius=4)
            shown_label = self._shifted_label(label, keycode) if is_char and self.is_shift_on and keycode is not None else label
            # 「_」が「-」に見えないよう、文字ごとに中央に寄せず、全キー共通の基準線にそろえて描く
            label_rect = self.font.get_rect(shown_label)
            self.font.render_to(screen, (face.centerx - label_rect.width // 2, face.centery + self.FONT_SIZE * 2 // 5),
                                shown_label, self.LABEL_ACTIVE_COLOR if is_active else self.LABEL_COLOR)


class ControllerGuideWindow(ScrollableWindow):
    """操作ガイドウィンドウ。キー・ボタン・マウス・指のアイコンの右に、その操作でできることを書く

    横にはスクロールしないので、アイコンと説明が view_width に収まる長さにすること
    """
    SCROLL_X = False
    TITLE_HEIGHT = ScrollableWindow.ICON_TITLE_HEIGHT
    HEADING_COLOR = Color(100, 248, 248, 255)
    STDIN_HEADING_COLOR = Color(255, 90, 90, 255)
    ROW_GAP = 4
    ICON_GAP = 3
    ICON_TO_TEXT_GAP = 6
    BOTTOM_MARGIN = 2  # 一番下までスクロールしたときに、BOTTOM_PADDING に加えて内容の下に空ける余白
    # 説明の左端をそろえる位置 (アイコンがこれより広い行では、アイコンのすぐ右に書く)
    KEY_TEXT_X = 48
    BUTTON_TEXT_X = 66
    COMMAND_TEXT_X = 54
    # 移動のキーは、2組を説明と同じ行に収めるため、少し細くして隙間なく並べる
    MOVE_KEY_WIDTH = 17
    # マウスと指のアイコン。画像 (160×200) は1ドットが10pxなので、1ドットがちょうど2pxになる大きさで描く
    POINTER_ICON_SIZE = (32, 40)
    ARROW_BUTTON_SIZE = 22
    BUTTON_ICON_HEIGHT = 18
    STATUS_ICON_HEIGHT = 18

    def __init__(self, rect: pygame.Rect, cmndwnd: CommandWindow, cmdselwnd: CommandSelectWindow):
        ScrollableWindow.__init__(self, rect, 12)

        self.cmndwnd = cmndwnd
        self.cmdselwnd = cmdselwnd
        self.content_y = 0  # 次の行を描く位置
        self.shown_scene: str | None = None

        # 操作方法はステージ中に変わらないので、アイコンは一度だけ作る
        self.load_title_icon("keyboard.png" if INPUT_MODE == "keyboard" else "touch_panel.png")
        pointer_files = ("mouse_click.png", "mouse_scroll.png") if INPUT_MODE == "keyboard" else ("touch_click_guide.png", "touch_scroll_guide.png")
        self.click_icon, self.scroll_icon = (pygame.transform.scale(load_image(ICON_DIR, file), self.POINTER_ICON_SIZE) for file in pointer_files)
        # 小さい丸は縁がギザギザになるので、4倍の大きさで描いて滑らかに縮める
        self.arrow_button_icons = {button.name: pygame.transform.smoothscale(button.icon(), (self.ARROW_BUTTON_SIZE, self.ARROW_BUTTON_SIZE))
                                   for button in (Button("arrow.png", 0, 0, angle, name, self.ARROW_BUTTON_SIZE * 4)
                                                  for name, angle in (("right", 0), ("up", 90), ("down", -90)))}
        self.button_icons: dict[tuple, pygame.Surface] = {}
        self.move_keys_icon = self.make_move_keys_icon()
        self.close_button_icon = self.make_close_button_icon()
        self.status_icons = {label: load_status_icon(label, self.STATUS_ICON_HEIGHT) for label in ("MP", "RP")}

    def make_move_keys_icon(self) -> pygame.Surface:
        """矢印キーと WASD キーを、実際のキーボードと同じ並びで左右に置いたアイコン"""
        pitch_x, pitch_y = self.MOVE_KEY_WIDTH + 1, KEY_ICON_SIZE + 1
        group_width = pitch_x * 3 - 1
        group_gap = 8
        icon = pygame.Surface((group_width * 2 + group_gap, pitch_y * 2 - 1), pygame.SRCALPHA)
        for group_x, labels in ((0, "↑←↓→"), (group_width + group_gap, "WASD")):
            for label, (column, row) in zip(labels, ((1, 0), (0, 1), (1, 1), (2, 1))):
                icon.blit(key_icon(label, self.MOVE_KEY_WIDTH), (group_x + column * pitch_x, row * pitch_y))
        return icon

    def button_icon(self, label: str, color, text_color) -> pygame.Surface:
        """画面上のボタンと同じ色のラベル"""
        # 同じラベルで色の違うボタンがある (候補と入力欄の「Close」)
        key = (label, tuple(color))
        if (icon := self.button_icons.get(key)) is None:
            label_surf, _ = self.font.render(label, text_color)
            icon = pygame.Surface((label_surf.get_width() + 12, self.BUTTON_ICON_HEIGHT), pygame.SRCALPHA)
            face = draw_raised_button(icon, icon.get_rect(), color)
            icon.blit(label_surf, label_surf.get_rect(center=face.center))
            self.button_icons[key] = icon
        return icon

    def make_close_button_icon(self) -> pygame.Surface:
        """ウィンドウの×ボタンのアイコン (macOS は赤い丸、ほかは灰色の四角)"""
        # 小さい丸と斜めの線はギザギザになるので、4倍の大きさで描いて滑らかに縮める
        size = KEY_ICON_SIZE * 4
        icon = pygame.Surface((size, size), pygame.SRCALPHA)
        if sys.platform == "darwin":
            pygame.draw.circle(icon, (255, 95, 87), (size // 2, size // 2), size // 2 - 4)
            mark_color = (90, 10, 5)
        else:
            pygame.draw.rect(icon, (90, 90, 90), icon.get_rect(), border_radius=12)
            mark_color = (255, 255, 255)
        near, far = size * 5 // 16, size * 11 // 16
        for start, end in (((near, near), (far, far)), ((near, far), (far, near))):
            pygame.draw.line(icon, mark_color, start, end, 9)
        return pygame.transform.smoothscale(icon, (KEY_ICON_SIZE, KEY_ICON_SIZE))

    def status_button_icon(self, label: Literal["MP", "RP"]) -> pygame.Surface:
        """ステータスウィンドウの MP・RP のボタンと同じ見た目のアイコン"""
        key = (label, tuple(StatusWindow.BUTTON_COLOR))
        if (icon := self.button_icons.get(key)) is None:
            icon = pygame.Surface((40, self.STATUS_ICON_HEIGHT + 7), pygame.SRCALPHA)
            face = draw_raised_button(icon, icon.get_rect(), StatusWindow.BUTTON_COLOR)
            icon.blit(self.status_icons[label], self.status_icons[label].get_rect(center=face.center))
            self.button_icons[key] = icon
        return icon

    def blit_content(self, surf: pygame.Surface, x: int, y: int):
        self.surface.blit(surf, (self.offset_x + x, self.offset_y + y))
        self.local_bottom_edge_y = max(self.local_bottom_edge_y, y + surf.get_height() + self.BOTTOM_MARGIN)

    def draw_heading(self, text: tuple[str, str], color: Color | None = None):
        surf, _ = self.font.render(text[ISENGLISH], color or self.HEADING_COLOR)
        self.blit_content(surf, 0, self.content_y + 2)
        self.content_y += self.font_size + 5

    def draw_operation(self, icons: list[pygame.Surface | str], description: tuple[str, str], text_x: int = 0):
        """アイコン (文字列なら、キーの名前か、キーの間の「+」「/」) を並べ、その右に説明を縦の中央をそろえて書く"""
        icon_surfs = [icon if isinstance(icon, pygame.Surface)
                      else self.font.render(icon, self.STRING_COLOR)[0] if icon in ("+", "/")
                      else key_icon(icon) for icon in icons]
        line_surfs = [self.font.render(line, self.STRING_COLOR)[0] for line in description[ISENGLISH].split("\n")]
        line_height = self.font_size + 3
        text_height = line_height * len(line_surfs) - 3
        row_height = max(text_height, *(surf.get_height() for surf in icon_surfs))

        x = 0
        for surf in icon_surfs:
            self.blit_content(surf, x, self.content_y + (row_height - surf.get_height()) // 2)
            x += surf.get_width() + self.ICON_GAP
        text_x = max(text_x, x - self.ICON_GAP + self.ICON_TO_TEXT_GAP)
        text_y = self.content_y + (row_height - text_height) // 2
        for i, surf in enumerate(line_surfs):
            # 文字によって高さが違うので、行の中央にそろえる
            self.blit_content(surf, text_x, text_y + i * line_height + (self.font_size - surf.get_height()) // 2)
        self.content_y += row_height + self.ROW_GAP

    def draw(self, screen: pygame.Surface, is_choice_messages: bool):
        if not self.is_visible:
            return

        scene = ("search" if ITEMWND.is_search_focused else "command" if self.cmndwnd.is_visible else "command_select" if self.cmdselwnd.is_visible
                 else "choice" if is_choice_messages else "field")
        if scene != self.shown_scene:
            # 場面ごとに内容の長さが違うので、前の場面のスクロール位置のままだと何も見えないことがある
            self.shown_scene = scene
            self.offset_y = 10
            self.local_bottom_edge_y = 0

        ScrollableWindow.draw(self)
        # スクロールした内容を、タイトルと枠に重ならないところまで描く
        content_top = 10 + self.TITLE_HEIGHT
        self.surface.set_clip(pygame.Rect(self.EDGE_WIDTH, content_top, self.view_width - self.EDGE_WIDTH, self.view_height - content_top))
        self.content_y = self.content_y_start
        if scene == "command":
            self.draw_command_guide()
        elif scene == "search":
            self.draw_search_guide()
        elif scene == "command_select":
            self.draw_command_select_guide()
        elif scene == "choice":
            self.draw_choice_guide()
        else:
            self.draw_field_guide()
        self.surface.set_clip(None)

        self.draw_base("INSTRUCTION" if ISENGLISH else "操作")
        ScrollableWindow.blit(self, screen)

    def draw_command_guide(self):
        # タッチパネルでも画面キーボードと「閉じる」ボタンで操作するので、どちらの操作方法でも同じ
        self.draw_heading(("コマンドウィンドウ", "Command Window"))
        self.draw_operation([self.button_icon("Close" if ISENGLISH else "閉じる", CommandWindow.CLOSE_BUTTON_COLOR, CommandWindow.CLOSE_BUTTON_LABEL_COLOR)],
                            ("入力をやめる", "stop typing"), self.COMMAND_TEXT_X)
        self.draw_operation(["enter"], ("コマンドを実行", "execute command"), self.COMMAND_TEXT_X)
        self.draw_heading(("scanfへの値を打つ", "type values for scanf"), self.STDIN_HEADING_COLOR)
        self.draw_heading(("\"3 2\" のように空白で区切る", "split with spaces like \"3 2\""), self.STRING_COLOR)

    def draw_command_select_guide(self):
        self.draw_heading(("コマンドの候補", "Commands"))
        if INPUT_MODE == "keyboard":
            self.draw_operation(["↑", "↓", "/", "W", "S"], ("選択", "select"))
            self.draw_operation(["space"], ("決定", "decide"), self.KEY_TEXT_X)
            self.draw_operation(["C"], ("閉じる", "close"), self.KEY_TEXT_X)
        else:
            self.draw_operation([self.click_icon], ("候補をタップして決定", "tap a command"))
            self.draw_operation([self.button_icon("Close", *CircleButton.colors("command"))], ("閉じる", "close"))

    def draw_choice_guide(self):
        is_choosing_rollback_line = PLAYER.sender.programCodeWindow.rollback_index is not None
        if INPUT_MODE == "keyboard":
            self.draw_operation(["←", "→", "/", "A", "D"], ("選択", "select"))
            self.draw_operation(["space"], ("決定", "decide"), self.KEY_TEXT_X)
            if is_choosing_rollback_line:
                self.draw_operation(["↑", "↓", "/", "W", "S"], ("行を選ぶ", "choose line"))
        else:
            self.draw_operation([self.click_icon], ("選択肢をタップして決定", "tap a choice"))
            if is_choosing_rollback_line:
                self.draw_operation([self.arrow_button_icons["up"], self.arrow_button_icons["down"]], ("行を選ぶ", "choose line"))

    def draw_search_guide(self):
        self.draw_heading(("アイテムの検索", "Search items"))
        if INPUT_MODE == "keyboard":
            self.draw_operation(["enter"], ("入力を終える", "finish typing"), self.COMMAND_TEXT_X)
        else:
            self.draw_operation([self.button_icon("Enter", OnScreenKeyboard.KEY_COLOR, OnScreenKeyboard.LABEL_COLOR)],
                                ("入力を終える", "finish typing"), self.COMMAND_TEXT_X)
        self.draw_operation([self.click_icon], ("×で検索をやめる", "x to clear"), self.KEY_TEXT_X)

    def draw_field_guide(self):
        foot_text = ("足元を調べる", "check your feet")
        forward_text = ("話す・開ける", "talk / open")
        command_text = ("コマンドの候補", "commands")
        # 使えないとき (ステータスのアイコンが半透明のとき) は、足元・前方の操作と同じく案内しない
        hint_text = ("ヒント", "hint")
        rollback_text = ("巻き戻し", "rollback")
        if INPUT_MODE == "keyboard":
            self.draw_operation([self.move_keys_icon], ("長押しで\nダッシュ", "hold to\ndash"))
            self.draw_operation(["P"], ("ポーズ", "pause"), self.KEY_TEXT_X)
            if PLAYER.can_use_hint():
                self.draw_operation(["M", self.status_icons["MP"]], hint_text, self.KEY_TEXT_X)
            if PLAYER.can_use_rollback():
                self.draw_operation(["R", self.status_icons["RP"]], rollback_text, self.KEY_TEXT_X)
            if PLAYER.is_foot_action_valid:
                self.draw_operation(["F"], foot_text, self.KEY_TEXT_X)
            if PLAYER.forward_action is not None:
                self.draw_operation(["space"], forward_text, self.KEY_TEXT_X)
            self.draw_operation(["C"], command_text, self.KEY_TEXT_X)
        else:
            self.draw_operation([self.arrow_button_icons["right"]], ("押し続けてダッシュ", "hold an arrow to dash"))
            self.draw_operation([self.button_icon("Pause", *CircleButton.colors("pause"))], ("ポーズ", "pause"), self.BUTTON_TEXT_X)
            if PLAYER.can_use_hint():
                self.draw_operation([self.status_button_icon("MP")], hint_text, self.BUTTON_TEXT_X)
            if PLAYER.can_use_rollback():
                self.draw_operation([self.status_button_icon("RP")], rollback_text, self.BUTTON_TEXT_X)
            if PLAYER.is_foot_action_valid:
                self.draw_operation([self.button_icon("Foot", *CircleButton.colors("foot"))], foot_text, self.BUTTON_TEXT_X)
            if PLAYER.forward_action is not None:
                self.draw_operation([self.button_icon(ArrowButtonWindow.FORWARD_LABELS[PLAYER.forward_action], *CircleButton.colors("action"))],
                                    forward_text, self.BUTTON_TEXT_X)
            self.draw_operation([self.button_icon("Command", *CircleButton.colors("command"))], command_text, self.BUTTON_TEXT_X)
        if HAS_CLOSE_BUTTON:
            self.draw_operation([self.close_button_icon], ("ゲームを終了", "quit game"), self.KEY_TEXT_X if INPUT_MODE == "keyboard" else self.BUTTON_TEXT_X)
        self.draw_heading(("アイテム", "Items"))
        if INPUT_MODE == "keyboard":
            self.draw_operation([self.click_icon], ("当てて情報\nクリックで中へ", "hover for info\nclick to open"), self.KEY_TEXT_X)
        else:
            self.draw_operation([self.click_icon], ("タップで情報\nもう一度で中へ", "tap for info\ntap again to open"), self.KEY_TEXT_X)
        self.draw_heading(("ウィンドウ内", "In Windows"))
        self.draw_operation([self.click_icon], ("ボタンを押す", "push a button"), self.KEY_TEXT_X)
        self.draw_operation([self.scroll_icon], ("スクロール", "scroll"), self.KEY_TEXT_X)

    def is_cursor_in_window(self, pos : tuple[int, int]):
        return self.x <= pos[0] <= self.x + self.rect.width and self.y <= pos[1] <= self.y + self.rect.height


class LogWindow(ScrollableWindow):
    TITLE_HEIGHT = ScrollableWindow.ICON_TITLE_HEIGHT
    TEXT_COLOR = Color(255, 255, 255, 255)
    MISSION_LABEL_COLOR = Color(255, 0, 0, 255)
    MISSION_COLOR = Color(100, 248, 248, 255)
    # 巻き戻した後に残る一番新しいログ (コードのウィンドウの巻き戻し先の行と同じ色) と、巻き戻すと消えるログ
    ROLLBACK_COLOR = Color(100, 248, 248, 255)
    UNDONE_TEXT_COLOR = Color(130, 130, 130, 255)
    ROLLBACK_TEXT_COLOR = Color(0, 0, 0, 255)  # 巻き戻し先の色の上に描く文字
    LINE_NUMBER_COLOR = Color(255, 220, 90, 255)
    SEPARATOR_COLOR = Color(110, 110, 130, 255)
    ENTRY_PADDING = 5  # 仕切りの横線と、ログの文字の間
    ICON_WIDTH = 32
    ICON_GAP = 4  # アイコンと内容の間
    BONUS_ICON_HEIGHT = 26
    NOT_LINE_START = "」、。!?)…"  # 行の先頭に来ないようにする文字 (幅を超えても前の行に続ける)

    def __init__(self, rect: pygame.Rect):
        ScrollableWindow.__init__(self, rect, 12)
        self.load_title_icon("title_log.png")
        self.wrapped_texts: dict[str, list[str]] = {}  # 折り返しの計算は重いので、毎フレーム行わずに結果を使い回す
        self.shown_latest_log: LogEntry | None = None  # 新しいログが増えたことを調べるため、前に描いた一番新しいログを覚えておく
        # 巻き戻し先を選び直したときだけ、そのログが見えるようにスクロールするため、前に描いた巻き戻し先を覚えておく
        self.shown_rollback_index: int | None = None

    def draw(self, screen: pygame.Surface, is_tutorial: bool):
        if not self.is_visible:
            return

        Window.draw(self)

        # 新しいログは文の先頭から見えるように、横のスクロールを左端に戻す
        latest_log = PLAYER.log_lists[0] if PLAYER.log_lists else None
        if latest_log is not self.shown_latest_log:
            self.shown_latest_log = latest_log
            self.offset_x = 10
        self.local_right_edge_x = 0

        x = 0
        y = self.content_y_start

        if is_tutorial and PLAYER.sender.programCodeWindow.linenum in PLAYER.help_dict:
            self.draw_string(x, y, "MISSION" if ISENGLISH else "ミッション", SUPPORT_WARNING_COLOR if COLOR_SUPPORT else self.MISSION_LABEL_COLOR)
            y += self.font_size + 4

            for help_message_part in (PLAYER.help_dict_en if ISENGLISH else PLAYER.help_dict)[PLAYER.sender.programCodeWindow.linenum][1]:
                self.draw_string(x, y, help_message_part, self.MISSION_COLOR)
                y += self.font_size + 4

            y += self.font_size + 4

        program_code_window = PLAYER.sender.programCodeWindow
        # 巻き戻すと消えるログの件数 (新しい順に並べた一覧で、この番号のログが巻き戻した後に残る一番新しいログ)
        undone_log_count = program_code_window.rollback_undone_log_count(len(PLAYER.log_lists))
        line_height = self.font_size + 4
        text_x = x + self.ICON_WIDTH + self.ICON_GAP
        # 巻き戻した後に残る一番新しいログの、内容の中での上端と下端
        target_top: int | None = None
        target_bottom = 0
        for i, log in enumerate(PLAYER.log_lists):
            is_target = undone_log_count is not None and i == undone_log_count
            is_undone = undone_log_count is not None and i < undone_log_count
            text_lines = self.wrap_log(log, self.view_width - 20 - text_x)
            text_height = line_height * len(text_lines)
            entry_height = max(text_height, log.icon.get_height() if log.icon else 0)
            bottom = y + entry_height + self.ENTRY_PADDING * 2
            if is_target:
                target_top = y
                target_bottom = bottom
                self.fill_content_rect(y, bottom - y, self.ROLLBACK_COLOR)
            if i > 0:
                self.fill_content_rect(y, 1, self.SEPARATOR_COLOR)
            y += self.ENTRY_PADDING
            if log.icon is not None:
                self.draw_icon(log.icon, log.line, x, y + (entry_height - log.icon.get_height()) // 2, is_undone)
            y += (entry_height - text_height) // 2
            text_color = self.ROLLBACK_TEXT_COLOR if is_target else self.UNDONE_TEXT_COLOR if is_undone else self.TEXT_COLOR
            # アイコンは横にスクロールしないので、スクロールした文が重ならないようにする
            self.surface.set_clip(pygame.Rect(10 + text_x, 0, self.view_width - 10 - text_x, self.height))
            for text in text_lines:
                self.draw_string(text_x, y, text, text_color)
                y += line_height
            self.surface.set_clip(None)
            y = bottom

        # 最後のログのアイコンの下端まで見えるようにする。巻き戻しでログが減ったときに、何もない所までスクロールしたままにしない
        self.local_bottom_edge_y = y
        self.offset_y = min(10, max(self.offset_y, self.view_height - self.local_bottom_edge_y))
        self.offset_x = min(10, max(self.offset_x, self.view_width - self.local_right_edge_x))

        if program_code_window.rollback_index != self.shown_rollback_index:
            self.shown_rollback_index = program_code_window.rollback_index
            if target_top is not None:
                self.scroll_into_view(target_top, target_bottom)

        self.draw_base("LOG" if ISENGLISH else "ログ")
        ScrollableWindow.blit(self, screen)

    def draw_icon(self, icon: pygame.Surface, line: int | None, x: int, y: int, is_undone: bool):
        """ログの相手の画像と、その左上に重ねる行番を、タイトルの行に重ならないように描く。巻き戻すと消えるログでは薄くする"""
        content_top = 10 + self.TITLE_HEIGHT
        if is_undone:
            icon = icon.copy()
            icon.set_alpha(90)
        # 文字 (draw_string) と同じ左端の余白を空ける。横にはスクロールせず、どのログの相手かがいつも見えるようにする
        left = 10 + x + (self.ICON_WIDTH - icon.get_width()) // 2
        clip = self.surface.get_clip()
        self.surface.set_clip(pygame.Rect(0, content_top, self.view_width, self.view_height - content_top))
        self.surface.blit(icon, (left, self.offset_y + y))
        if line is not None:
            color = self.UNDONE_TEXT_COLOR if is_undone else self.LINE_NUMBER_COLOR
            number, rect = self.font.render(str(line), color)
            outline, _ = self.font.render(str(line), (0, 0, 0))
            number_x, number_y = 10 + x - 3, self.offset_y + y - 1
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    self.surface.blit(outline, (number_x + dx, number_y + dy))
            self.surface.blit(number, (number_x, number_y))
        self.surface.set_clip(clip)

    def wrap_log(self, log: LogEntry, max_width: int) -> list[str]:
        """ログの文を折り返す。名前や数値の途中では折り返さず、はみ出す分は横のスクロールで見せる

        計算式と「」の中は、幅を超えた後の空白でだけ折り返す (「 の直後でも折り返さない)
        """
        if log.is_one_line:
            return [log.text]
        if (lines := self.wrapped_texts.get(log.text)) is not None:
            return lines

        # (折り返してよい単位の文字, 幅を超えるまでは前の文字と同じ行に続けるか) に分ける
        units: list[tuple[str, bool]] = []
        before, expr, after = log.text.partition(log.expr) if log.expr else (log.text, "", "")
        for text in (before, after):
            for quoted, word in re.findall(r"(「[^」]*」?)|([!-~]+|[^!-~])", text):
                if quoted:
                    units += [(part, True) for part in re.findall(r" *[^ ]+", quoted)]
                else:
                    units.append((word, word in self.NOT_LINE_START))
            if text is before and expr:
                units += [(part, True) for part in re.findall(r" *[^ ]+", expr)]

        lines = []
        current = ""
        for unit, is_kept in units:
            # 「 と 」 は、計算式や名前から離さない
            is_attached = current.endswith("「") or unit[0] in self.NOT_LINE_START
            width = self.font.get_rect(current if is_kept else current + unit).width
            if current and not is_attached and width > max_width:
                lines.append(current.rstrip())
                current = ""
            current += unit if current else unit.lstrip()
        lines.append(current)
        self.wrapped_texts[log.text] = lines
        return lines

    def fill_content_rect(self, y: int, height: int, color: Color):
        """内容の y から height の範囲を、タイトルの行に重ならないように塗る"""
        content_top = 10 + self.TITLE_HEIGHT
        rect = pygame.Rect(5, self.offset_y + y, self.view_width - 10, height)
        rect = rect.clip(pygame.Rect(0, content_top, self.view_width, self.view_height - content_top))
        if rect.height > 0:
            pygame.draw.rect(self.surface, color, rect)

    def scroll_into_view(self, top: int, bottom: int):
        """内容の top から bottom の範囲が表示範囲の外にあれば、見えるようにスクロールする (ウィンドウの端に接しないよう1行分空ける)"""
        content_top = 10 + self.TITLE_HEIGHT
        margin = self.font_size + 4
        if self.offset_y + top < content_top:
            self.offset_y = content_top + margin - top
        elif self.offset_y + bottom > self.view_height:
            self.offset_y = self.view_height - margin - bottom
        # 内容の先頭より上と末尾より下まではスクロールしない (scroll_offset と同じ範囲)
        self.offset_y = min(10, max(self.offset_y, self.view_height - self.local_bottom_edge_y))

    def is_cursor_in_window(self, pos : tuple[int, int]):
        return self.x <= pos[0] <= self.x + self.rect.width and self.y + self.offset_y <= pos[1] <= self.y + self.rect.height


class MiniMapWindow(Window, Map):
    """"ミニマップウィンドウ"""
    RED = (255, 0, 0)
    BLUE = (0, 0, 255)
    BLACK = (0, 0, 0)
    GREEN = (0, 255, 0)
    YELLOW = (255, 255, 0)
    # 色覚サポートでの点の色と形。色だけに頼らないよう、宝箱は四角、ワープゾーンはひし形、プレイヤーは白い縁の丸にする
    SUPPORT_PLAYER_COLOR = (213, 94, 0)
    SUPPORT_TREASURE_COLOR = (0, 90, 200)
    SUPPORT_WARP_COLOR = (0, 200, 160)
    HINT_ARROW_COLOR = (255, 140, 0)
    HINT_ARROW_WIDTH = 3
    HINT_ARROW_HEAD_SIZE = 10
    # 対象が近いときに縮めてよい矢じりの最小の大きさ (これも描けないほど近いときは輪だけで示す)
    HINT_ARROW_MIN_HEAD_SIZE = 6
    # 床のタイルの上でも目立つように、矢印と輪に付ける縁取り
    HINT_OUTLINE_COLOR = (0, 0, 0)
    # 目標の輪の半径は、点の半径にこの幅を足して点を隠さないようにする
    HINT_RING_GAP = 3
    HINT_RING_WIDTH = 2

    def __init__(self, rect, name):
        Window.__init__(self, rect, 12)
        Map.__init__(self, name)

        self.tile_num = max(self.row, self.col) if self.row <= 60 and self.col <= 60 else 60
        self.tile_size = MIN_MAP_SIZE / self.tile_num
        # 床の1マスの画像。毎フレーム、マスごとに縮小すると重いので、先に1度だけ作る
        scaled_size = int(self.tile_size) + 1  # 1px拡大
        self.floor_image = pygame.transform.smoothscale(self.images[426], (scaled_size, scaled_size))
        self.floor_image.set_alpha(128)
        self.offset_x = min(self.x - PLAYER.x * MIN_MAP_SIZE // self.tile_num + MIN_MAP_SIZE // 2, self.x)
        self.offset_y = min(self.y - PLAYER.y * MIN_MAP_SIZE // self.tile_num + MIN_MAP_SIZE // 2, self.y)
        self.radius = MIN_MAP_SIZE // (self.tile_num+1)
        self.is_auto_scroll = True
        self.auto_scroll_button_rect = pygame.Rect(self.x + self.rect[2] - 110, self.y + self.rect[3] - 40, 100, 30)
        self.auto_scroll_label, _ = self.font.render("auto scroll" if ISENGLISH else "自動スクロール", (255, 255, 255))
        self.hide()

    def draw(self, screen, map : Map):
        if not self.is_visible:
            return

        Window.draw(self, False)
        Window.blit(self, screen)

        if self.is_auto_scroll:
            self.offset_x = min(self.x - PLAYER.x * MIN_MAP_SIZE // self.tile_num + MIN_MAP_SIZE // 3 * 2, self.x)
            self.offset_y = min(self.y - PLAYER.y * MIN_MAP_SIZE // self.tile_num + MIN_MAP_SIZE // 3 * 2, self.y)

        for y in range(self.row):
            if int(y * self.tile_size + self.offset_y) < self.y:
                continue
            elif int(y * self.tile_size + self.offset_y) > self.y + self.rect[3]:
                break
            for x in range(0, self.col):
                if int(x * self.tile_size + self.offset_x) < self.x:
                    continue
                elif int(x * self.tile_size + self.offset_x) > self.x + self.rect[2]:
                    break
                tile = self.map[y][x]
                if tile not in [390, 43, 402, 31]:
                    continue
                screen.blit(self.floor_image, (int(x * self.tile_size + self.offset_x), int(y * self.tile_size + self.offset_y)))

        # ヒントの輪と矢印は、隣接したときにプレイヤーなどの点を隠さないように点より先に描く
        if (hint_target := PLAYER.nearest_hint_target()) is not None:
            self.draw_hint_arrow(screen, hint_target)

        # Treasureの場所を青丸、ワープゾーンの場所を緑丸で表示 (まだ置いていないおとりの宝箱も、本物と同じ青丸で表示する)
        dots = [((event.x, event.y), "treasure" if isinstance(event, Treasure) else "warp") for event in map.events if isinstance(event, (Treasure, MoveEvent))]
        dots += [(pos, "treasure") for pos in map.get_minimap_decoy_positions()]
        for (x, y), kind in dots:
            ex, ey = self.tile_center(x, y)
            if self.y <= ey <= self.y + self.rect[3] and self.x <= ex <= self.x + self.rect[2]:
                self.draw_dot(screen, kind, (ex, ey))

        for chara in map.charas:
            cx, cy = self.tile_center(chara.x, chara.y)
            if not (self.y <= cy <= self.y + self.rect[3] and self.x <= cx <= self.x + self.rect[2]):
                continue

            # Playerの場所を表示　赤丸
            if isinstance(chara, Player):
                self.draw_dot(screen, "player", (cx, cy))
            # Player以外のCharacterの場所を表示　黒丸
            else:
                pygame.draw.circle(screen, self.YELLOW if chara.name == "15161" else self.BLACK, (cx, cy), self.radius)

        if self.is_auto_scroll:
            return

        face = draw_raised_button(screen, self.auto_scroll_button_rect, (100, 100, 100), is_button_held(self.auto_scroll_button_rect))
        screen.blit(self.auto_scroll_label, self.auto_scroll_label.get_rect(center=face.center))

    def draw_dot(self, screen: pygame.Surface, kind: Literal["player", "treasure", "warp"], center: tuple[int, int]):
        """プレイヤー・宝箱・ワープゾーンの点を描く"""
        if not COLOR_SUPPORT:
            color = {"player": self.RED, "treasure": self.BLUE, "warp": self.GREEN}[kind]
            pygame.draw.circle(screen, color, center, self.radius)
            return

        x, y = center
        if kind == "treasure":
            pygame.draw.rect(screen, self.SUPPORT_TREASURE_COLOR, pygame.Rect(x - self.radius, y - self.radius, self.radius * 2, self.radius * 2))
        elif kind == "warp":
            size = self.radius + 1  # ひし形は丸より小さく見えるので、少し広げる
            pygame.draw.polygon(screen, self.SUPPORT_WARP_COLOR, [(x, y - size), (x + size, y), (x, y + size), (x - size, y)])
        else:
            pygame.draw.circle(screen, (255, 255, 255), center, self.radius + 1)
            pygame.draw.circle(screen, self.SUPPORT_PLAYER_COLOR, center, self.radius - 1)

    def tile_center(self, x: int, y: int) -> tuple[int, int]:
        """マップの座標(x, y)のマスの、画面上の中心 (点・矢印の位置に共通して使う)"""
        # 1マスの幅(MIN_MAP_SIZE / tile_num)は整数にならないことが多いので、幅を先に切り捨てずに掛けてから割る
        # (先に切り捨てると、座標が大きいほど左上にずれる)
        return (
            x * MIN_MAP_SIZE // self.tile_num + self.offset_x + MIN_MAP_SIZE // self.tile_num // 2,
            y * MIN_MAP_SIZE // self.tile_num + self.offset_y + MIN_MAP_SIZE // self.tile_num // 2,
        )

    def draw_hint_arrow(self, screen: pygame.Surface, target: Character | Event):
        """ヒントの対象に輪を付け、プレイヤーからその輪への直線の矢印を描く
        (通路に沿った経路を毎フレーム求めると重いので、向きだけを示す)"""
        window_rect = pygame.Rect(self.x, self.y, self.rect[2], self.rect[3])
        player_x, player_y = self.tile_center(PLAYER.x, PLAYER.y)
        target_x, target_y = self.tile_center(target.x, target.y)
        ring_radius = self.radius + self.HINT_RING_GAP

        # 対象が近くて矢印が短くなっても場所が分かるように、対象の点を隠さない輪で囲む
        if window_rect.collidepoint(target_x, target_y):
            pygame.draw.circle(screen, self.HINT_OUTLINE_COLOR, (target_x, target_y), ring_radius + 1, self.HINT_RING_WIDTH + 2)
            pygame.draw.circle(screen, self.HINT_ARROW_COLOR, (target_x, target_y), ring_radius, self.HINT_RING_WIDTH)

        if (distance := math.hypot(target_x - player_x, target_y - player_y)) < 1:
            return

        # 点と輪に重ならないように、プレイヤーの点の縁から対象の輪の縁までを結ぶ
        unit_x, unit_y = (target_x - player_x) / distance, (target_y - player_y) / distance
        # 矢じりの先は輪に触れる位置にする
        start_gap, end_gap = self.radius + 1, ring_radius + 1
        # 最小の矢じりも描けないほど近いときは、輪だけで示す (1マスが4px程度のミニマップでは、4マス以内が該当する)
        if distance - start_gap - end_gap < self.HINT_ARROW_MIN_HEAD_SIZE:
            return

        start = (player_x + unit_x * start_gap, player_y + unit_y * start_gap)
        end = (target_x - unit_x * end_gap, target_y - unit_y * end_gap)
        # 対象がミニマップの表示範囲の外にあるときは、矢印をウィンドウの縁で切って向きだけを示す
        if not (clipped := window_rect.clipline(start, end)):
            return

        (start_x, start_y), (end_x, end_y) = clipped
        if (length := math.hypot(end_x - start_x, end_y - start_y)) < 1:
            return

        head_size = min(self.HINT_ARROW_HEAD_SIZE, length)
        base_x, base_y = end_x - unit_x * head_size, end_y - unit_y * head_size
        head = [
            (end_x, end_y),
            (base_x - unit_y * head_size / 2, base_y + unit_x * head_size / 2),
            (base_x + unit_y * head_size / 2, base_y - unit_x * head_size / 2),
        ]
        pygame.draw.line(screen, self.HINT_OUTLINE_COLOR, (start_x, start_y), (base_x, base_y), self.HINT_ARROW_WIDTH + 2)
        pygame.draw.line(screen, self.HINT_ARROW_COLOR, (start_x, start_y), (base_x, base_y), self.HINT_ARROW_WIDTH)
        pygame.draw.polygon(screen, self.HINT_ARROW_COLOR, head)
        pygame.draw.polygon(screen, self.HINT_OUTLINE_COLOR, head, 1)

    def is_cursor_in_window(self, pos: tuple[int, int]):
        # アイテムウィンドウの拡大
        local_pos = (pos[0] - self.x, pos[1] - self.y)

        if 0 <= local_pos[0] <= self.rect[2] and 0 <= local_pos[1] <= self.rect[3]:
            self.is_auto_scroll = False
            return True

        return False


class ProgramHistory(TypedDict):
    message: str
    line: int
    x: int
    y: int
    door: OpenedDoor | None
    ccchara: MovingCharaCheckCondition | None
    checked_funcs: dict[CheckedFuncLocation, list[list[CheckedFuncState]]]
    # 確認中 (スキップせずに遷移した) の関数。move_history と対応させて巻き戻す
    checking_func: list[tuple[CheckedFuncLocation, FuncWarp, int]]
    func: str | None
    log_lists: list[LogEntry]
    move_history: list[PlayerFuncHistory]
    # その時点までにミスで受けたダメージの累計 (巻き戻しで回復する量を求めるため)
    mistake_damage: int


class ProgramCodeWindow(ScrollableWindow):
    """プログラムコードウィンドウ"""
    TITLE_HEIGHT = ScrollableWindow.ICON_TITLE_HEIGHT
    HIGHLIGHT_COLOR = (0, 0, 255)
    ROLLBACK_COLOR = Color(100, 248, 248, 255)
    TEXT_COLOR = (255, 255, 255, 255)
    CYAN = Color(100, 248, 248, 255)

    def __init__(self, rect, name):
        ScrollableWindow.__init__(self, rect, 12)

        self.load_title_icon("title_code.png")
        self.c_file_path = os.path.join(DATA_DIR, name.lower(), name.lower() + ".c")
        self.lines = self.load_code_lines()
        self.maxY = len(self.lines) * (self.font_size + 4) + self.content_y_start
        self.linenum: int = 1
        self.is_auto_scroll = True
        self.history: list[ProgramHistory] = []
        self.history_index_not_allowed_chosen_list = []
        self.rollback_index: int | None = None
        # スクロールバーの余白に重ならないよう、表示領域の右下に置く
        self.auto_scroll_button_rect = pygame.Rect(self.view_width - 110, self.view_height - 40, 100, 30)
        self.auto_scroll_label, _ = self.font.render("auto scroll" if ISENGLISH else "自動スクロール", (255, 255, 255))

    def load_code_lines(self):
        """Cファイルからコードを読み込む"""
        if not os.path.exists(self.c_file_path):
            return ["// File not found"]
        with open(self.c_file_path, 'r', encoding="utf-8") as f:
            return f.readlines()

    def update_code_line(self, linenum: int):
        self.linenum = linenum
        # 行数が更新されたら、scrollYを更新する
        if self.is_auto_scroll:
            self.update_displayed_area(self.linenum)

    def draw(self, screen: pygame.Surface, fieldmap: Map):
        if not self.is_visible:
            return

        ScrollableWindow.draw(self)
        x = 0
        y = self.content_y_start

        # コード表示の左端の行数の桁揃えのために、最終行の桁数を取得する
        # 最終行が120の場合、一度'120'に変換して、その文字数をカウントすることで桁数である3を取得できる
        digit_line = len(str(len(self.lines)))

        for i, line in enumerate(self.lines):
            if self.offset_y + y < 10 + self.content_y_start:
                y += self.font_size + 4
                continue

            if self.offset_y + y > self.rect.height:
                break

            text = f"{str(i+1):>{digit_line}}  {line.rstrip()}"
            # 実行中の行と巻き戻し先の行を、複数行にまたがる文の最終行まで塗る
            bg_rect = pygame.Rect(5, self.offset_y + y, self.rect.width - 10, (self.font_size + 4) * (fieldmap.execution_lines.get(i+1, i+1) - i))
            if (i + 1) == self.linenum:
                pygame.draw.rect(self.surface, self.HIGHLIGHT_COLOR, bg_rect)
            if self.rollback_index is not None and (i + 1) == self.history[self.rollback_index]["line"]:
                pygame.draw.rect(self.surface, self.ROLLBACK_COLOR, bg_rect)

            self.draw_string(x, y, text, self.TEXT_COLOR)
            y += self.font_size + 4

        if not self.is_auto_scroll:
            face = draw_raised_button(self.surface, self.auto_scroll_button_rect, (100, 100, 100), is_button_held(self.auto_scroll_button_rect.move(self.x, self.y)))
            self.surface.blit(self.auto_scroll_label, self.auto_scroll_label.get_rect(center=face.center))

        self.draw_base("CODE" if ISENGLISH else "ソースコード", max_height=self.maxY)

        ScrollableWindow.blit(self, screen)

    def is_cursor_in_window(self, pos : tuple[int, int]):
        local_pos = (pos[0] - self.x, pos[1] - self.y)

        if self.auto_scroll_button_rect.collidepoint(local_pos):
            self.is_auto_scroll = True
            self.update_displayed_area(self.linenum)
            return "auto scroll"

        if 0 <= local_pos[0] <= self.rect.width and 0 <= local_pos[1] <= self.height:
            self.is_auto_scroll = False
            return "scroll"
        else:
            return None

    def rollback_undone_log_count(self, log_count: int) -> int | None:
        """今のログ (log_count 件) のうち、巻き戻すと消えるログの件数。巻き戻し先を選んでいなければ None

        履歴の各時点はその処理の直前の状態で、巻き戻すとその時点のログに戻るので、件数の差が消えるログになる
        """
        if self.rollback_index is None:
            return None
        return log_count - len(self.history[self.rollback_index]["log_lists"])

    def truncate_history(self, length: int):
        """履歴を length 件にする (巻き戻し先に選べない番号も、消した範囲のものを取り除く)"""
        del self.history[length:]
        self.history_index_not_allowed_chosen_list = [index for index in self.history_index_not_allowed_chosen_list if index < length]

    def set_rollback_mode(self):
        self.rollback_index = len(self.history) - 1
        # 番号 1 (ゲーム開始時点の直後) は選べない番号に入らないが、0 (サーバに -1 を送る) まで下がらないように止める
        while self.rollback_index > 1 and self.rollback_index in self.history_index_not_allowed_chosen_list:
            self.rollback_index -= 1
        self.is_auto_scroll = True

        self.update_displayed_area(self.history[self.rollback_index]["line"])

    def select_rollback_line(self, dir: int):
        if self.rollback_index is None or (self.rollback_index == 1 and dir == -1) or (self.rollback_index == len(self.history) - 1 and dir == 1):
            return

        if dir == -1:
            self.rollback_index -= 1
            while self.rollback_index in self.history_index_not_allowed_chosen_list:
                self.rollback_index -= 1
        else:
            crnt_rollback_index = self.rollback_index
            self.rollback_index += 1
            while self.rollback_index in self.history_index_not_allowed_chosen_list:
                self.rollback_index += 1
            if self.rollback_index >= len(self.history):
                self.rollback_index = crnt_rollback_index

        SMANAGER.play_se("rollback_cursor")

        if self.is_auto_scroll:
            self.update_displayed_area(self.history[self.rollback_index]["line"])

    # 自動更新の場合のコードの表示領域の調整
    def update_displayed_area(self, linenum: int):
        # もし、現在ロールバックしようとしている行数が13未満の場合、offset_yを10にして、ソースコードの表示を第1行から開始する
        if linenum <= 13:
            self.offset_y = 10
        # もし、現在ロールバックしようとしている行数が後から12行以内の場合、表示領域の下端にプログラムの最終行が表示されるようにoffset_yを調整する
        elif len(self.lines) - linenum < 12:
            self.offset_y = min(10, self.view_height - self.maxY)
        # それ以外なら、現在ロールバックしようとしている行がウィンドウの真ん中に来るように調整する
        else:
            self.offset_y = 10 - (linenum - 12) * (self.font_size + 4)
        self.offset_x = 10


class RollbackWaitingScreen:
    """巻き戻しの再実行を待つ間、待つ前の画面を暗くして経過時間を出す

    受信を待つ間はメインループが止まるので、OSのイベントも処理し、応答しないアプリとみなされないようにする
    """
    FONT_SIZE = 24
    DIM_ALPHA = 160

    def __init__(self):
        self.screen = pygame.display.get_surface()
        self.background = self.screen.copy()
        self.dim_surface = pygame.Surface(self.screen.get_size(), pygame.SRCALPHA)
        self.dim_surface.fill(Color(0, 0, 0, self.DIM_ALPHA))
        self.font = pygame.freetype.Font(resource_path(FONT_DIR + FONT_NAME), self.FONT_SIZE)
        self.start_time = time.time()

    def elapsed(self) -> float:
        return time.time() - self.start_time

    def update(self):
        pygame.event.pump()
        if self.elapsed() < ROLLBACK_WAITING_SHOW_SEC:
            return
        seconds = int(self.elapsed())
        text = f"Rolling back... {seconds}s" if ISENGLISH else f"巻き戻し中... {seconds}秒"
        text_surface, text_rect = self.font.render(text, Color(255, 255, 255, 255))
        text_rect.center = self.screen.get_rect().center
        self.screen.blit(self.background, (0, 0))
        self.screen.blit(self.dim_surface, (0, 0))
        self.screen.blit(text_surface, text_rect)
        pygame.display.update()


class EventSender:
    def __init__(self, programCodeWindow: ProgramCodeWindow, host='localhost', port=9999, timeout=20.0, wait_timeout=10.0):
        self.programCodeWindow = programCodeWindow
        self.timeout = timeout
        # スコープから外れて取り除かれたアイテム (メインループでその宝箱をマップに戻す)
        self.removed_items: list[tuple[str, int]] = []
        start = time.time()
        last_error = None
        while time.time() - start < wait_timeout:
            try:
                self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self.sock.settimeout(timeout)
                self.sock.connect((host, port))
                print("[Client] connection succeeded" if ISENGLISH else "[Client]　接続成功")
                break
            except (ConnectionRefusedError, OSError) as e:
                last_error = e
                time.sleep(0.1)
        else:
            print(f"[Client] 接続失敗: {last_error}")
            raise TimeoutError(f"{host}:{port} に {wait_timeout:.1f} 秒以内に接続できませんでした。")

    def send_event(self, event: Game2DebuggerEvent):
        self.sock.sendall(json.dumps(event).encode() + b'\n')  # 改行区切りで複数送信可能

    def receive_json(self, is_rollback: bool = False):
        """サーバの応答を1つ受け取って反映する

        is_rollback: 巻き戻しの再実行の応答を待つ。時間がかかるので、短い間隔で受信を区切って画面とOSのイベントを更新し、
        ROLLBACK_TIMEOUT_SEC を超えたらステージを終了する
        """
        waiting_screen = RollbackWaitingScreen() if is_rollback else None
        if waiting_screen is not None:
            self.sock.settimeout(ROLLBACK_POLL_SEC)
        # 受信の区切りで途中まで届いたJSONを捨てないように、ループの外で持つ
        buffer = ""
        while True:
            try:
                while True:
                    if not (data := self.sock.recv(65536)):
                        raise DebuggerError("The connection to the debugging system was lost." if ISENGLISH else "デバッグシステムとの接続が切れました。")
                    buffer += data.decode()
                    try:
                        msg: Debugger2GameEvent = json.loads(buffer)
                        break  # 成功したら抜ける
                    except json.JSONDecodeError:
                        continue  # JSONがまだ途中なら続けて読む

                if waiting_screen is not None:
                    self.sock.settimeout(self.timeout)

                if msg["status"] == "error":
                    raise DebuggerError(msg["message"])

                # ヒントの応答はプログラムの状態を進めないので、履歴などは変えない
                if msg["status"] == "hint":
                    return msg

                # プログラムの状態が進んだ(または巻き戻った)ら、ヒントの対象は次の行動の対象ではなくなる
                if msg["status"] in ("ok", "stdin_request", "rollback_success"):
                    PLAYER.hint_targets = []

                if msg["status"] == "ng" and PLAYER.status["HP"] > 0:
                    PLAYER.damage()
                    msg["message"] += "\fPLAYER took 10 damage !!" if ISENGLISH else "\fプレイヤーに10ダメージ !!"
                    PLAYER.toggle_analyzed_comments(True, msg.get("analyzed_comments"))
                    return msg

                if msg["status"] == "rollback_accept":
                    self.programCodeWindow.set_rollback_mode()
                    MSGWND.set(
                        f"Use {ROLLBACK_RP_COST} RP to go back to right before the light blue line ?" if ISENGLISH else f"RPを{ROLLBACK_RP_COST}消費して、水色の行の処理直前まで巻き戻しますか?",
                        (["Yes", "No"] if ISENGLISH else ["はい", "いいえ"], 'rollback')
                    )
                    return msg

                if msg["status"] == "rollback_fail":
                    return msg

                # stdin_requestもゲーム側の履歴に加え、サーバ側のevents_historyとの対応を保つ (スキップ中のstdinイベントも記録されるため)
                if msg["status"] in ("ok", "stdin_request") and not "first_func" in msg:
                    self.programCodeWindow.history.append(
                        ProgramHistory(
                            message = msg["message"],
                            line = self.programCodeWindow.linenum,
                            x = PLAYER.x,
                            y = PLAYER.y,
                            door = PLAYER.opened_door,
                            ccchara = PLAYER.ccchara,
                            checked_funcs = copy_checked_funcs(PLAYER.checked_funcs),
                            checking_func = PLAYER.checking_func.copy(),
                            func = PLAYER.func,
                            log_lists = PLAYER.log_lists.copy(),
                            move_history = PLAYER.move_history.copy(),
                            mistake_damage = PLAYER.mistake_damage
                        )
                    )

                    # スキップ中の状態には巻き戻せないようにする
                    if "loop_skip" in msg or "func_skip_index" in msg or "func_skip_refused" in msg or msg["status"] == "stdin_request":
                        self.programCodeWindow.history_index_not_allowed_chosen_list.append(len(self.programCodeWindow.history))

                    PLAYER.toggle_analyzed_comments(False, msg.get("analyzed_comments"))

                    if (manual_clears := msg.get("manual_clears")):
                        PLAYER.apply_manual_clear_bonuses(manual_clears)
                    if msg.get("warp_device_fixed"):
                        MSGWND.bonus_messages.append(("The warp device is fixed !!" if ISENGLISH else "ワープ装置が直りました!!", "message_window", 0))

                if "line" in msg:
                    self.programCodeWindow.update_code_line(msg["line"])

                for item in msg.get("removed", []):
                    if PLAYER.itembag.remove(item["name"], item["line"]) is not None:
                        self.removed_items.append((item["name"], item["line"]))

                if "vars_w_value_changed" in msg:
                    PLAYER.remove_all_itemvalue_comment()
                    for itemvalues in msg["vars_w_value_changed"]:
                        if (item := PLAYER.find_item_belong_to_player(itemvalues["item"]["name"], itemvalues["item"]["line"])) is not None:
                            item.set_value(itemvalues)
                    PLAYER.set_itemvalue_comments(msg["vars_w_value_changed"])
                for pointer in msg.get("pointers", []):
                    if (item := PLAYER.find_item_belong_to_player(pointer["item"]["name"], pointer["item"]["line"])) is not None:
                        item.set_pointee_values(pointer)

                for str_info in msg.get("str", []):
                    value = "" if str_info['value'] is None else f"({str_info['value'][1:-1]})"
                    MSGWND.str_messages.append(f"{str_info['original']}{value}を{str_info['destination']}に代入しました!!")

                if "std" in msg and MSGWND is not None:
                    MSGWND.new_std_messages = msg["std"][len(PLAYER.std_messages):]
                    PLAYER.std_messages = msg["std"]

                for file_info in msg.get("files", []):
                    if file_info["type"] == "fopen":
                        PLAYER.address_to_fname[file_info["address"]] = file_info["filename"]
                        MSGWND.file_message = f"{file_info['filename'][1:-1]}　を変数　{file_info['varname']}　で開きました!!"
                    else:
                        MSGWND.file_message = f"{PLAYER.address_to_fname[file_info['address']][1:-1]}　を閉じました!!"
                        PLAYER.address_to_fname.pop(file_info["address"], None)

                for memory_info in msg.get("memory", []):
                    if memory_info["type"] == "malloc":
                        MSGWND.memory_message = f"stored {memory_info['size']} {memory_info['vartype']} type memory by malloc" if ISENGLISH else f"mallocにより、{memory_info['vartype']}型の要素のメモリを{memory_info['size']}個分確保しました"
                    elif memory_info["type"] == "realloc":
                        MSGWND.memory_message = f"stored {memory_info['size']} {memory_info['vartype']} type memory used {memory_info['source_address']} memory by realloc" if ISENGLISH else f"reallocにより、{memory_info['source_address']}のメモリを使って{memory_info['vartype']}型の要素のメモリを{memory_info['size']}個分確保しました"
                    else:
                        MSGWND.memory_message = f"liberate {memory_info['address']} memory" if ISENGLISH else f"freeにより、アドレス{memory_info['address']}のメモリを解放しました"

                return msg
            except json.JSONDecodeError:
                continue  # JSONがまだ完全でないので続けて待つ
            except socket.timeout:
                if waiting_screen is None:
                    raise TimeoutError("timeout in socket connection. endless loop or length of exection may result in this problem." if ISENGLISH else "ソケットの受信がタイムアウトしました。プログラム内の無限ループ、または処理の長さが問題だと考えられます。")
                if waiting_screen.elapsed() > ROLLBACK_TIMEOUT_SEC:
                    raise DebuggerError(
                        f"The rollback did not finish within {ROLLBACK_TIMEOUT_SEC} seconds. Running the program again may take too long." if ISENGLISH else
                        f"巻き戻しが{ROLLBACK_TIMEOUT_SEC}秒以内に終わりませんでした。プログラムの実行し直しに時間がかかりすぎている可能性があります。"
                    )
                waiting_screen.update()
            except Exception as e:
                print(f"受信エラー: {e}")
                raise


class SoundManager:
    def __init__(self):
        self.sounds: dict[str, pygame.mixer.Sound] = {}
        self.load_initial()
        self.bgm_volume: float = 1.0
        self.crnt_bgm_volume: float = 0
        self.se_volume: float = 1.0

    def load_initial(self):
        for name in ("button_io", "scroll", "stage_entry", "pause_open", "pause_close", "game_over", "walk", "grass_walk", "sand_walk", "iron_walk", "steel_walk", "goal", "warp", "skip", "rollback",
            "message_window", "select_menu_cursor", "treasure_open", "door_open", "door_close", "command_open", "command_close", "rollback_cursor", "incorrect_action", "hp_warning", "decoy", "quiz", "quiz_correct", "level_up", "level_down", "hint", "broken_warp", "heal", "open_pointer_window", "close_pointer_window", "file_open", "file_close",):
            self.load(name)

    def load(self, name: str):
        self.sounds[name] = pygame.mixer.Sound(resource_path(os.path.join("sound_effect", f"{name}.wav")))

    def set_all_se_volume(self, vol: float):
        for s in self.sounds.values():
            s.set_volume(vol)
        self.se_volume = vol

    def play_se(self, name: str):
        if name in self.sounds:
            self.sounds[name].play()

    def play_se_loop(self, name: str):
        if name in self.sounds:
            self.sounds[name].play(loops=-1)

    def stop_se(self, name: str):
        if name in self.sounds:
            self.sounds[name].stop()

    def play_bgm(self, name: str, vol: float = 1.0):
        pygame.mixer.music.load(resource_path(os.path.join("sound_effect", f"{name}.wav")))
        self.crnt_bgm_volume = vol
        pygame.mixer.music.set_volume(vol * self.bgm_volume)
        pygame.mixer.music.play(-1)

    def set_bgm_volume(self):
        pygame.mixer.music.set_volume(self.crnt_bgm_volume * self.bgm_volume)

    def pause_bgm(self):
        pygame.mixer.music.pause()

    def unpause_bgm(self):
        pygame.mixer.music.unpause()

    def stop_bgm(self):
        pygame.mixer.music.stop()


class SoundManageWindow(Window):
    DRAW_BORDER = False
    KNOB_SIZE = 8
    SLIDER_RECT_SIZE = 2
    FONT_SIZE = 20  # "BGM" が、左端まで動かしたノブに重ならない大きさ
    FONT_COLOR = Color(255, 255, 255, 255)  # 黒い背景の赤は1型の色覚では暗く見えるので使わない
    LABEL_LEFT = 8
    SLIDER_COVERED_COLOR = Color(255, 255, 0, 255)

    def __init__(self, rect: pygame.Rect):
        Window.__init__(self, rect, self.FONT_SIZE)

        # 1/3 ~ 8/9の範囲で音量調整ノブを調整する
        self.knob_min_x = self.x + self.width * 1/3
        self.knob_max_x = self.x + self.width * 8/9
        self.bgm_knob_x = float(self.knob_min_x + self.width * 5/9 * SMANAGER.bgm_volume)
        self.se_knob_x = float(self.knob_min_x + self.width * 5/9 * SMANAGER.se_volume)
        self.bgm_knob_y = float(self.y + self.height * 1/3)
        self.se_knob_y = float(self.y + self.height * 2/3)
        self.is_visible = True

    def draw(self, screen: pygame.Surface):
        if not self.is_visible:
            return

        Window.draw(self)
        for knob_x, knob_y, label in ((self.bgm_knob_x, self.bgm_knob_y, "BGM"), (self.se_knob_x, self.se_knob_y, "SE")):
            label_surf, _ = self.font.render(label, self.FONT_COLOR)
            self.surface.blit(label_surf, label_surf.get_rect(midleft=(self.LABEL_LEFT, round(knob_y - self.y))))
            pygame.draw.rect(self.surface, self.SLIDER_COVERED_COLOR, pygame.Rect(self.knob_min_x - self.x, knob_y - self.y - self.SLIDER_RECT_SIZE, knob_x - self.knob_min_x, self.SLIDER_RECT_SIZE * 2))
            pygame.draw.circle(self.surface, self.SLIDER_COVERED_COLOR, (knob_x - self.x, knob_y - self.y), self.KNOB_SIZE)
        Window.blit(self, screen)

    def drag_knob(self, slider_name: str, x: float):
        """ドラッグに合わせて音量調整ノブを動かす (範囲外は端に止める)"""
        knob_x = min(max(x, self.knob_min_x), self.knob_max_x)
        if slider_name == "bgm slider":
            self.bgm_knob_x = knob_x
        else:
            self.se_knob_x = knob_x

    def apply_volume(self, slider_name: str | None):
        """ノブの位置に応じた音量を反映する"""
        def ratio(knob_x: float) -> float:
            return (knob_x - self.knob_min_x) / (self.knob_max_x - self.knob_min_x)
        if slider_name == "bgm slider":
            SMANAGER.bgm_volume = ratio(self.bgm_knob_x)
            SMANAGER.set_bgm_volume()
        elif slider_name == "se slider":
            SMANAGER.set_all_se_volume(ratio(self.se_knob_x))

    def scroll_knob(self, pos: tuple[int, int]):
        if (self.bgm_knob_x - self.KNOB_SIZE <= pos[0] <= self.bgm_knob_x + self.KNOB_SIZE
            and self.bgm_knob_y - self.KNOB_SIZE <= pos[1] <= self.bgm_knob_y + self.KNOB_SIZE):
            return "bgm slider"
        elif (self.se_knob_x - self.KNOB_SIZE <= pos[0] <= self.se_knob_x + self.KNOB_SIZE
              and self.se_knob_y - self.KNOB_SIZE <= pos[1] <= self.se_knob_y + self.KNOB_SIZE):
            return "se slider"
        return None

def parse_command_line() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AquaDungeon C")
    parser.add_argument("--docker", action="store_true",
                        help="run the game in the Linux container of docker/compose.yaml (the same setup as Windows) "
                             "and show it in the browser (noVNC)")
    # 配布版のアプリは macOS から認識できない引数を渡されることがあるので、知らない引数は無視する
    args, _ = parser.parse_known_args()
    return args


if __name__ == "__main__":
    if parse_command_line().docker and not app_paths.IS_FROZEN:
        # Windows の実機がなくても Linux 版の動作を確かめられるよう、Docker のコンテナで起動する (このプロセスでは pygame を初期化しない)
        import docker_launcher
        sys.exit(docker_launcher.run_in_docker())
    main()
