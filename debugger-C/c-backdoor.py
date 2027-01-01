from __future__ import annotations
import faulthandler
faulthandler.enable()
import sys
import os
# スクリプトのディレクトリ (同梱の debugger-C/lldb) は PYTHONPATH より先に探されるため、
# setup_mac.sh で検出した LLDB はここで先頭に追加して優先させる
if os.environ.get("LLDB_PYTHONPATH"):
    sys.path.insert(0, os.environ["LLDB_PYTHONPATH"])
import lldb
import argparse
import struct
import threading
import socket
import json
import tempfile
import re
import random
from typing import TypedDict, Protocol
from collections.abc import Sequence, Callable, Iterable

sys.path.append(os.path.dirname(os.path.dirname(__file__)))
from rpg_aquatan_utils.types.expr_descriptions import *
from rpg_aquatan_utils.types.execution_info import *
from rpg_aquatan_utils.types.json_data_type import *
from rpg_aquatan_utils.types.level_settings import LEVEL_SETTINGS, MAX_LEVEL, MIN_LEVEL, loop_jump_stop_rate, loop_skip_stop_rate, skip_stop_rate
from rpg_aquatan_utils.types.map_data_generator import ErrorMsgExit, format_error_msg, set_error_msg_language

# break pointを打ってスキップすることも考えられる
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 配布版のアプリではマップデータを書き込み可能な場所に置くため、ゲームが RPG_DATA_DIR で場所を指定する
DATA_DIR = os.environ.get("RPG_DATA_DIR") or BASE_DIR + "/mapdata"
CONTINUE = 1
PROGRESS = 0

# 間違った行動をしたときのメッセージ。答えを漏らさないよう、場面によらず同じ文にする (場面によっては3回目からヒントを出す)
def wrong_action_message(is_english: bool) -> str:
    return "That's not the right move now !!" if is_english else "今はその行動をするときではありません!!"

# ループ処理の開始地点から終了地点を登録するクラス
# ループスキップ処理の判断の際に用いる
class LoopLineInfo(TypedDict):
    type: Literal["while", "do_while", "for"]
    top_edge: int
    bottom_edge: int
    func: str
    iteration: int  # 今が何回目の繰り返しか (条件が真になるたびに数える)
    skip_stop_count: int  # このループ文の実行で、レベルによりスキップを止めた(失敗させた)回数
    # スキップが止まった後の、プレイヤーが自力で進める1回分の状態
    # "": なし、"waiting_check": 止まった直後で、プレイヤーが条件を確認するのを待っている、"iterating": 1回分を進めている
    manual_phase: Literal["", "waiting_check", "iterating"]
    # 進めている1回分が、スキップの失敗 (ワープ装置が壊れた) によるものか
    is_warp_broken_here: bool

# region LLDBのラッパーメソッド
# region 計算式の文字列から値を取得するメソッド
# EvaluateExpressionのラッパーメソッド
def evaluate_expression_wrapper(frame: lldb.SBFrame, expression: str):
    if not isinstance((sb_value := frame.EvaluateExpression(expression)), lldb.SBValue):
        sys.exit("error in evaluate expression")
    return sb_value

# 計算式文字列からその計算結果を取得する
def evaluate_expression(frame: lldb.SBFrame, expression: str) -> str | None:
    return get_value_wrapper(evaluate_expression_wrapper(frame, expression))

def evaluate_expression_address(frame: lldb.SBFrame, expression: str) -> str:
    result = evaluate_expression_wrapper(frame, expression).GetValueAsUnsigned()
    if not isinstance(result, int):
        return ""
    return str(hex(result))
# endregion

# 対象プログラムの標準出力のFILE* (macOSのlibcでは __stdoutp、Linuxのglibcでは stdout という名前の変数)
STDOUT_STREAM_EXPRESSION = "(void*)__stdoutp" if sys.platform == "darwin" else "(void*)stdout"

def disable_buffering(frame: lldb.SBFrame, stream: str) -> bool:
    """
    対象プログラムのストリーム (FILE*) をsetvbufでバッファリングなしにし、出力が即座にファイルへ書かれるようにする
    失敗した場合はFalseを返す (呼び出し側は毎ステップfflush(0)する方式に切り替える)
    """
    result = evaluate_expression_wrapper(frame, f"(int)setvbuf({stream}, (char*)0, 2, 0)")  # 2 = _IONBF
    if not result.GetError().Success() or result.GetValueAsSigned() != 0:
        print(f"[warning] failed to disable buffering of {stream}, so fflush(0) is called every step instead: {result.GetError().GetCString()}")
        return False
    return True

def get_value_wrapper(value: lldb.SBValue):
    value_str = value.GetValue()
    if not isinstance(value_str, str) and value_str is not None:
        sys.exit("value string of SBValue is not found")
    return value_str

def get_thread(frame: lldb.SBFrame):
    sb_thread = frame.GetThread()
    if not isinstance(sb_thread, lldb.SBThread):
        sys.exit("error in GetThread")
    if not sb_thread.IsValid():
        sys.exit("invalid SBThread is found")
    return sb_thread

def get_process_from_thread(thread: lldb.SBThread):
    sb_process = thread.GetProcess()
    if not isinstance(sb_process, lldb.SBProcess):
        sys.exit("error in GetProcess")
    if not sb_process.IsValid():
        sys.exit("invalid SBProcess is found")
    return sb_process

def get_process_from_target(target: lldb.SBTarget):
    sb_process = target.GetProcess()
    if not isinstance(sb_process, lldb.SBProcess):
        sys.exit("error in GetProcess")
    if not sb_process.IsValid():
        sys.exit("invalid SBProcess is found")
    return sb_process

def get_target(process: lldb.SBProcess):
    sb_target = process.GetTarget()
    if not isinstance(sb_target, lldb.SBTarget):
        sys.exit("error in GetTarget")
    if not sb_target.IsValid():
        sys.exit("invalid SBTarget is found")
    return sb_target

def get_sb_value_name(value: lldb.SBValue):
    name = value.GetName()
    if not isinstance(name, str):
        sys.exit("SBValue name is not found")
    return name

def get_sb_type_name(type: lldb.SBType):
    name = type.GetName()
    if not isinstance(name, str):
        sys.exit("SBType name is not found")
    return name

def get_sb_value_type(value: lldb.SBValue):
    sb_type = value.GetType()
    if not (isinstance(sb_type, lldb.SBType) and sb_type.IsValid()):
        sys.exit("invalid SBType is found")
    return sb_type

def get_var_address(value: lldb.SBValue):
    address = value.GetLoadAddress()

    if address == lldb.LLDB_INVALID_ADDRESS:
        return None

    if not isinstance(address, int):
        return None

    return address

def read_char_value_from_var_address(process: lldb.SBProcess, addr: int, full_name: str, indent: str | None = None):
    error = lldb.SBError()
    value = process.ReadCStringFromMemory(addr, 100, error)

    if indent is None:
        indent = ""

    if not error.Success() or value is None:
        print(f"{indent}→ {full_name} points to unreadable char*")
        return None

    if not isinstance(value, str):
        print(f"{indent}→ value pointed by {full_name} char* was unreadable")
        return None

    print(f'{indent}→ {full_name} points to string: "{value}"')
    return value

type_info = {"int": ("i", 4), "float": ("f", 4), "double": ("d", 8)}

def read_value_from_var_address(process: lldb.SBProcess, type_name: Literal["int", "float", "double"], addr: int, full_name: str, indent: str | None = None) -> int | float | None:
    '''
    C言語のint, float, double型の値を読み取る
    addr: 値を格納しているアドレスで、10進数 (16進数にはしない)
    error: ReadMemoryに渡すエラーハンドラ。このハンドラ上にエラーが見つかったら値を取得できなかったことを示すメッセージを出力し、Noneを返す
    '''
    format_code, size = type_info[type_name]
    error = lldb.SBError()
    data = process.ReadMemory(addr, size, error)

    if indent is None:
        indent = ""

    if not error.Success() or data is None:
        print(f"{indent}→ {full_name} points to unreadable {type_name}*")
        return None

    if not isinstance(data, bytes):
        print(f"{indent}→ value pointed by {full_name} {type_name}* was unreadable")
        return None

    if len(data) != size:
        print(f"{indent}→ size of value pointed by {full_name} {type_name}* unmatched to {size}")
        return None

    value = struct.unpack(format_code, data)[0]

    if not isinstance(value, (int, float)):
        sys.exit(f"value at pointer {hex(addr)} is not found")

    print(f"{indent}→ {full_name} points to {type_name}: {value}")
    return value

# ポインタの指す先として1つのポインタで送る要素の数の上限 (超える配列では、今の位置の前後を優先する)
MAX_POINTEE_VALUES = 1000
# 1行進むごとに読む要素の数の目安。ポインタが多くて超えたら、残りのポインタは UNKNOWN_POINTEE_OFFSET 個ずつにする
MAX_POINTEE_VALUES_PER_STEP = 20000
# 指す先の配列やメモリの範囲が分からないときに、前後に読む要素の数
UNKNOWN_POINTEE_OFFSET = 20
# 指す先の一覧に出す文字列の長さの上限
MAX_POINTEE_STR_LEN = 30

def read_values_from_memory(process: lldb.SBProcess, type_name: str, addr: int, element_size: int, count: int) -> list[int | float | str | None]:
    """addr から並ぶ count 個の値をまとめて読む (1個ずつ読むより速い)。読めない要素は None にする

    char では、ほかの値と同じく、その要素から始まる文字列にする
    """
    error = lldb.SBError()
    data = process.ReadMemory(addr, count * element_size, error)
    if not error.Success() or not isinstance(data, bytes) or len(data) != count * element_size:
        if count == 1:
            return [None]
        # 読めない領域にかかっているので、半分に分けて読める要素だけを読む
        half = count // 2
        return [
            *read_values_from_memory(process, type_name, addr, element_size, half),
            *read_values_from_memory(process, type_name, addr + half * element_size, element_size, count - half)
        ]

    if type_name == "char":
        return [data[i:i + MAX_POINTEE_STR_LEN].split(b"\0", 1)[0].decode("utf-8", errors="replace") for i in range(count)]
    return list(struct.unpack(f"{count}{type_info[type_name][0]}", data))

def find_scalars_range(sb_type: lldb.SBType, start: int, size: int, address: int) -> tuple[int, int]:
    """start から size バイトのオブジェクトの中で、address を含む配列 (配列の中でなければ変数1つ) の範囲 (先頭のアドレスとバイト数) を求める

    多次元の配列は値が続けて並んでいるので、全体を1つの範囲とする。構造体では、address を含むメンバの中を調べる
    """
    while True:
        sb_type = sb_type.GetCanonicalType()
        if sb_type.IsArrayType():
            while sb_type.IsArrayType():
                sb_type = sb_type.GetArrayElementType().GetCanonicalType()
            if sb_type.GetNumberOfFields() == 0 or (element_size := sb_type.GetByteSize()) == 0:
                return start, size
            start += (address - start) // element_size * element_size
            size = element_size

        for i in range(sb_type.GetNumberOfFields()):
            field = sb_type.GetFieldAtIndex(i)
            field_start = start + field.GetOffsetInBytes()
            field_size = field.GetType().GetByteSize()
            if field_start <= address < field_start + field_size:
                sb_type, start, size = field.GetType(), field_start, field_size
                break
        else:
            return start, size

def get_sb_pointer_type(type: lldb.SBType):
    sb_type = type.GetPointeeType()
    if not isinstance(sb_type, lldb.SBType):
        sys.exit("SBType is not found")
    return sb_type

def dereference_sb_value(value: lldb.SBValue):
    dereferenced_value = value.Dereference()
    if not isinstance(dereferenced_value, lldb.SBValue):
        sys.exit("invalid dereferenced SBValue is found")
    return dereferenced_value

# 値を持つ有効なSBValueであるかを確かめる (無効なポインタの参照先などはエラーを持つSBValueになる)
def is_available_sb_value(value: lldb.SBValue | None) -> bool:
    return isinstance(value, lldb.SBValue) and value.IsValid() and value.GetError().Success()
# endregion

# 構造体のメンバにアクセスする演算子のリストを取得する
# member_operatorsを持たない生成済みのマップデータでは、従来どおり全て "." として扱う
def get_member_operators(expr_part: StructVariablePart) -> list[str]:
    member_operators: list[str] = expr_part.get("member_operators", ["."] * len(expr_part["members"]))
    if len(member_operators) != len(expr_part["members"]):
        sys.exit("number of member operators has to be the same as number of members")
    return member_operators

# 構造体の親の文字列とメンバを演算子でつなげる (例: person.name, p->name)
def join_struct_members(struct_base: str, expr_part: StructVariablePart) -> str:
    return struct_base + ''.join(
        f"{member_operator}{member}"
        for member_operator, member in zip(get_member_operators(expr_part), expr_part["members"])
    )

# 被演算子が表す値を格納しているオブジェクトの情報
# addressはオブジェクトのアドレス(16進数文字列)、nameは計算済みの添字を使った変数名(例: a[1], person.name, count)
class ObjectReference(TypedDict):
    address: str | None
    name: str

# side_effect_valuesのキーを取得する (アドレスを取得できる場合はアドレス、取得できない場合は変数名)
def get_side_effect_key(object_reference: ObjectReference) -> str:
    return object_reference["address"] if object_reference["address"] is not None else object_reference["name"]

# アドレスの文字列を "0x" + 小文字16進数(ゼロ埋めなし)の形にそろえる (取得元によって表記が異なってもキーが一致するようにする)
def normalize_address(address_str: str) -> str:
    try:
        return hex(int(address_str, 16))
    except ValueError:
        sys.exit(f"invalid address string: {address_str}")

# region 標準ライブラリ関数の呼び出しに関するメソッド
# 関数呼び出し命令のニーモニック (arm64, x86_64)
CALL_MNEMONICS = ("bl", "call", "callq")
# 標準ライブラリ関数の呼び出し命令に到達するまでにステップ実行する命令数の上限
MAX_INSTRUCTION_STEPS_TO_STD_FUNCTION_CALL = 10000

BASIC_TYPE_BY_NAME = {
    "void": lldb.eBasicTypeVoid,
    "_Bool": lldb.eBasicTypeBool,
    "bool": lldb.eBasicTypeBool,
    "char": lldb.eBasicTypeChar,
    "signed char": lldb.eBasicTypeSignedChar,
    "unsigned char": lldb.eBasicTypeUnsignedChar,
    "short": lldb.eBasicTypeShort,
    "unsigned short": lldb.eBasicTypeUnsignedShort,
    "int": lldb.eBasicTypeInt,
    "unsigned int": lldb.eBasicTypeUnsignedInt,
    "long": lldb.eBasicTypeLong,
    "unsigned long": lldb.eBasicTypeUnsignedLong,
    "long long": lldb.eBasicTypeLongLong,
    "unsigned long long": lldb.eBasicTypeUnsignedLongLong,
    "float": lldb.eBasicTypeFloat,
    "double": lldb.eBasicTypeDouble,
    "long double": lldb.eBasicTypeLongDouble,
}

# シンボル名を、ソースコード上の関数名と比較できる形にそろえる
# (macOSでは "_fopen$DARWIN_EXTSN" や、FORTIFY_SOURCEによる "__strcpy_chk" のような名前で呼ばれることがある。
#  Linux (glibc) では "scanf@plt" のようなPLTのスタブや、"__isoc99_scanf" のような名前で呼ばれることがある)
def normalize_function_symbol_name(symbol_name: str) -> str:
    name = symbol_name.split("$")[0].split("@")[0].lstrip("_")
    name = re.sub(r"^isoc\d+_", "", name)
    return name.removesuffix("_chk")

# 命令が、指定した関数の呼び出し命令かどうかを判定する
def is_call_instruction_to(target: lldb.SBTarget, instruction: lldb.SBInstruction, func_name: str) -> bool:
    if instruction.GetMnemonic(target) not in CALL_MNEMONICS:
        return False

    if (address_match := re.search(r"0x[0-9a-fA-F]+", instruction.GetOperands(target) or "")) is not None:
        symbol = target.ResolveLoadAddress(int(address_match.group(0), 16)).GetSymbol()
        if symbol.IsValid() and normalize_function_symbol_name(symbol.GetName() or "") == func_name:
            return True

    # アドレスからシンボルを解決できない場合は、逆アセンブラのコメント ("symbol stub for: scanf" など) から判定する
    return any(normalize_function_symbol_name(token) == func_name for token in re.findall(r"[A-Za-z_][\w$]*", instruction.GetComment(target) or ""))

# 型名の文字列 ("int", "FILE *" など) からSBTypeを取得する
def resolve_sb_type(target: lldb.SBTarget, type_name: str) -> lldb.SBType | None:
    name = re.sub(r"\b(const|volatile|restrict)\b", "", type_name)
    pointer_depth = name.count("*")
    base_name = " ".join(name.replace("*", " ").split())

    sb_type = target.FindFirstType(base_name)
    if not sb_type.IsValid():
        if (basic_type := BASIC_TYPE_BY_NAME.get(base_name)) is not None:
            sb_type = target.GetBasicType(basic_type)
        elif pointer_depth:
            # 指す先の型が見つからなくても、ポインタの値自体は読み取れるのでvoid *として扱う
            sb_type = target.GetBasicType(lldb.eBasicTypeVoid)
        else:
            return None

    for _ in range(pointer_depth):
        sb_type = sb_type.GetPointerType()

    return sb_type

# 関数呼び出し直後のフレームの戻り値レジスタから、指定した型の戻り値の文字列を取得する
# (ポインタの場合は、他の途中式の結果と同様に "0x" + 16進数の形にする)
def read_return_value_from_register(frame: lldb.SBFrame, type_name: str) -> str | None:
    target = get_target(get_process_from_thread(get_thread(frame)))

    if (sb_type := resolve_sb_type(target, type_name)) is None:
        print(f"[warning] type \"{type_name}\" of return value is not found")
        return None

    canonical_type = sb_type.GetCanonicalType()
    if not canonical_type.IsPointerType() and canonical_type.GetBasicType() == lldb.eBasicTypeVoid:
        return None

    is_floating = canonical_type.GetBasicType() in (lldb.eBasicTypeFloat, lldb.eBasicTypeDouble, lldb.eBasicTypeLongDouble)
    is_arm64 = (target.GetTriple() or "").startswith(("arm64", "aarch64"))
    if is_arm64:
        register_name = ("s0" if canonical_type.GetBasicType() == lldb.eBasicTypeFloat else "d0") if is_floating else "x0"
    else:
        register_name = "xmm0" if is_floating else "rax"

    register_value = frame.FindRegister(register_name)
    if not register_value.IsValid():
        print(f"[warning] register \"{register_name}\" for return value is not found")
        return None

    if canonical_type.IsPointerType():
        return hex(register_value.GetValueAsUnsigned())

    return get_value_wrapper(target.CreateValueFromData("return_value", register_value.GetData(), sb_type))
# endregion

# 標準ライブラリ関数の解析で必要になる、ゲームとのやり取りや送信情報の登録の窓口 (DebugManagerが実装する)
class StandardFunctionIO(Protocol):
    is_english: bool
    # scanfで読み取られずに標準入力に残っている文字列
    stdin_buffer: str
    # ループ・関数のスキップを実行中か (ゲームはスキップの完了を待っているので、通常の応答を個別に送れない)
    is_skipping: bool
    # 入力を待っている間にヒントを求められたときに、次に取るべき行動を返す (Noneなら今はヒントを出せない)
    hint_provider: Callable[[], tuple[NextActionHint, AnalyzedComments | None]] | None

    def event_receiver(self) -> Game2DebuggerEvent | None: ...
    def event_sender(self, send_event: Debugger2GameEvent, get_line: bool = True) -> None: ...
    def add_file_info(self, file_info: FileInfo) -> None: ...
    # バッファリングを無効にできなかったストリームがあるとき、毎ステップfflush(0)で出力を書き出す方式に切り替える
    def use_fflush_every_step(self) -> None: ...
    def add_memory_info(self, memory_info: MemoryAllocation | MemoryFree) -> None: ...
    # 確保・解放したメモリの範囲を記録する (ポインタの指す先の範囲を調べるのに使う)
    def record_allocation(self, address: str | None, size: str | None) -> None: ...
    def record_free(self, address: str | None) -> None: ...
    def add_str_info(self, str_info: StrcpyInfo) -> None: ...
    # 行の実行後に(変数の値とともに)ゲームへ送信するメッセージを登録する
    def add_std_function_notification(self, message: str) -> None: ...
    def flush_std_function_notifications(self) -> None: ...
    # スキップ中にscanfへ到達したとき、入力を求めるメッセージをゲームへ送信する
    def send_stdin_request_in_skip(self, scanf_format: str) -> None: ...
    # 関数呼び出しが行の最後の命令で、呼び出し後に次の行へ到達したことを通知する
    def mark_line_completed_by_std_function_call(self) -> None: ...

# region 計算式解析に関するクラス
# 計算式解析ハンドラクラス
class DynamicCommentHandler:
    # 標準ライブラリ関数の解析で用いるゲームとの窓口 (ハンドラは多くの箇所で生成されるため、DebugManagerの生成時にクラス全体に設定する)
    std_function_io: StandardFunctionIO | None = None

    def __init__(self, comments: list[Comment], side_effect_values: dict[str, SideEffectValue] | None = None):
        # 標準ライブラリ関数ごとの解析メソッド (登録されていない関数はanalyze_generic_std_functionで解析する)
        # 各メソッドは関数呼び出しを実行し、その戻り値の文字列(void関数などで取得できない場合はNone)を返す
        self.std_function_analyzers: dict[str, Callable[[Comment, lldb.SBFrame], str | None]] = {
            "scanf": self.analyze_scanf,
            "fopen": self.analyze_fopen,
            "fclose": self.analyze_fclose,
            "malloc": self.analyze_malloc,
            "realloc": self.analyze_realloc,
            "free": self.analyze_free,
            "strcpy": self.analyze_strcpy,
        }
        # a (=5) + b (=4) のような、変数(計算式)とその値を表示する文字列を、途中式のidごとに記録する
        # 計算式の評価がどうなろうと、このリストの内容は一定(計算式の生文字列)なので初期化時に全て取得しておく
        self.raw_operand_by_id = self.get_raw_operand(comments)
        # 分析初期化メソッドでリセットする
        self.initialize_analysis(comments)
        # 演算子による副作用後の値を登録する (計算中に使われる値と、計算後の値)
        self.side_effect_values = side_effect_values if side_effect_values is not None else {}

    # while, do_while, for文がもう一度来たときのために分析部分の所だけリセットできるメソッドを設けておく
    def initialize_analysis(self, comments: list[Comment]):
        self.index_scanned_currently = 0

        # 解析前のコメント (副作用演算子の部分計算のコメントを取得する際に、途中式の親子関係をたどるのに用いる)
        self.original_comments = comments

        # a + b (=9) のような、途中式(comment)の結果を記録する
        self.result_by_id: list[str | None] = [None] * len(comments)
        # 「aとbをかけます」のような、説明文をidごとに記録する
        self.comment_by_id: list[str | Comment] = comments.copy()
        # a[i] = a[1] のような、計算用の文字列を取得する (side_effect_valuesへの登録に用いる)
        self.operand_by_id: list[str | None] = [None] * len(comments)
        # 変数, *p, (変数) のような、オブジェクトを表す途中式について、そのオブジェクトの情報をidごとに記録する (side_effect_valuesのキーの取得に用いる)
        self.object_reference_by_id: list[ObjectReference | None] = [None] * len(comments)

        # 計算されずに飛ばされた自作関数を登録するリスト
        self.skipped_function_list: list[str] = []

        self.current_function_comment: FunctionComment | None = None

    # 計算式そのものの文字列を取得する。その結果は解析中に動的に取得し、str_base (= 結果) のようにして表示メッセージを生成する
    def get_raw_operand(self, comments: list[Comment]):
        raw_operand_list: list[str] = []

        # get_str_of_analyzed_commentsにて、変数単体コメントやmacro単体コメントを""にして表示させないようにするために、その該当expr_idを取得する
        self.expr_id_w_one_category_or_macro: set[int] = set()

        for comment in comments:
            expr_description = comment["comment"]

            if "func_name" in expr_description:
                arg_list = [
                    arg_expr_part["text"]
                    if "text" in arg_expr_part else
                    raw_operand_list[arg_expr_part["expr_id"]]
                    for arg_expr_part in expr_description["expr"]
                ]

                raw_operand_list.append(f"{expr_description['func_name']}({','.join(arg_list)})")
            else:
                raw_operand_parts_list: list[str] = []

                for expr_part in expr_description["expr"]:
                    if "category" in expr_part:
                        raw_operand_parts_list.append(self.get_raw_reference_operand(expr_part, raw_operand_list))
                    elif "text" in expr_part:
                        raw_operand_parts_list.append(expr_part["text"])
                    elif "macro" in expr_part: # 今はスカラー値のみを考えるが、後々、関数やifdefも考えられると良いかも
                        raw_operand_parts_list.append(expr_part["macro"])
                    elif "operator" in expr_part:
                        if "is_front_operator" in expr_part:
                            expr_str_base = (
                                f"{expr_part['operator']}{raw_operand_list[expr_part['operand_id']]}" # 前置
                                if expr_part["is_front_operator"] else
                                f"{raw_operand_list[expr_part['operand_id']]}{expr_part['operator']}" # 後置
                            )
                        else:
                            expr_str_base = f"{raw_operand_list[expr_part['left_operand_id']]} {expr_part['operator']} {raw_operand_list[expr_part['right_operand_id']]}"
                        raw_operand_parts_list.append(expr_str_base)
                    elif "addr_operator" in expr_part:
                        raw_operand_parts_list.append(f"{expr_part['addr_operator']}{raw_operand_list[expr_part['operand_id']]}")
                    else: # expr_id
                        raw_operand_parts_list.append(raw_operand_list[expr_part["expr_id"]])

                if len(expr_description["expr"]) == 1:
                    expr_part = expr_description["expr"][0]
                    if "category" in expr_part or "macro" in expr_part:
                        self.expr_id_w_one_category_or_macro.add(comment["id"])

                raw_operand_list.append(" ".join(raw_operand_parts_list))

        return raw_operand_list

    # 変数そのものの文字列を取得する (self.get_raw_operand内にて)
    def get_raw_reference_operand(self, expr_part: ScalarVariablePart | StructVariablePart | ArrayVariablePart, raw_operand_by_id: list[str]):
        if expr_part["category"] == "scalar":
            # scalar variableの結果自体は取得する必要がない
            reference = expr_part["name"]
        elif expr_part["category"] == "struct":
            # struct variableの結果自体は取得する必要がない。
            struct_base = self.get_raw_reference_operand(expr_part["parent"], raw_operand_by_id)
            reference = join_struct_members(struct_base, expr_part)
        else: # array
            # 計算結果を含めていない、計算式の文字列
            reference_index_base_list: list[str] = [
                f"[{raw_operand_by_id[index_part['expr_id']]}]"
                if "expr_id" in index_part else
                f"[{index_part['text']}]"
                for index_part in expr_part["indexes"]
            ]
            array_base = self.get_raw_reference_operand(expr_part["parent"], raw_operand_by_id)
            reference = ''.join([array_base, *reference_index_base_list])
        return reference

    def set_expr_comments(self, frame: lldb.SBFrame):
        self.current_function_comment = None

        while self.index_scanned_currently < len(self.comment_by_id):
            comment = self.comment_by_id[self.index_scanned_currently]

            if isinstance(comment, str):
                sys.exit("error in type of unscanned comment(should not \"str\")")
            '''
            現在の計算式を解析するかどうかを判別する 
            (ただし、該当する計算式が評価されていない場合、本計算式も評価されないものだとして、
            None is True or Falseになってis_not_to_evaluateがTrueになる)
            '''
            expr_description = comment["comment"]

            is_not_to_evaluate = False
            for line, condition in comment["execution_condition"].items():
                if self.check_value_bool(self.get_result_by_id(int(line)), frame) is not condition:
                    is_not_to_evaluate = True
                    break

            # もし、評価されないと判断された場合、計算式の評価をスキップする
            if is_not_to_evaluate:
                if "func_name" in expr_description and expr_description["is_custom"]:
                    self.skipped_function_list.append(expr_description["func_name"])

                self.comment_by_id[self.index_scanned_currently] = ""
                self.index_scanned_currently += 1
                continue

            # 本途中式で副作用演算子によって値が変わったオブジェクトのside_effect_valuesのキー
            side_effect_key_in_expr: str | None = None
            # 本途中式が標準ライブラリ関数の場合の戻り値
            std_function_result: str | None = None

            str_to_show_list: list[str] = []
            if "func_name" in expr_description:
                # exprリストにおけるFuncPartなので、'func_name', '(', ')' を追加してexpr_str_dataに登録する
                # ただし、自作関数の場合、not_to_evaluateがTrue ( = スキップされる関数 ) でない場合は登録しない
                if expr_description["is_custom"]:
                    self.current_function_comment = expr_description
                    return self

                description_part_list = [
                    arg_expr_part["text"]
                    if "text" in arg_expr_part else
                    self.get_raw_operand_by_id(arg_expr_part["expr_id"])
                    for arg_expr_part in expr_description["description"]
                ]

                description = ''.join(description_part_list)

                # 標準ライブラリ関数は、プログラム上での呼び出しを実行してその戻り値を取得する (EvaluateExpressionで再実行はしない)
                std_function_result = self.analyze_std_function(comment, frame)
                # 親の計算式で評価できるように、ポインタの戻り値は型を明示する (例: fgets(...) != NULL)
                operand = (
                    f"({comment['expr_type']}){std_function_result}"
                    if std_function_result is not None and comment["expr_type"].count('*') + comment["expr_type"].count('[') else
                    std_function_result
                )
            else:
                '''
                ここで"||", "&&", "?"の演算子の処理を行う
                a || b の時はbが未処理なら"1"(aが真であるため), bが未処理でないならbool(b)で真偽(1, 0)を確かめ、その値をoperandリストに登録する
                a && b の時はbが未処理なら"0"(aが偽であるため), bが未処理でないならbool(b)で真偽(1, 0)を確かめ、その値をoperandリストに登録する
                c ? a : b の時はaが未処理ならbの値, bが未処理ならaの値をoperandリストに登録する
                未処理の計算式については、Noneをoperandに登録する
                '''
                description_parts_list: list[str] = []
                for expr_part in expr_description["description"]:
                    if "category" in expr_part:
                        reference_description_base, reference_description = self.get_reference_expr_comments(expr_part, frame)
                        # exprの解析と同様に、副作用演算子によって値が変わっている場合は登録されている値を表示する
                        if (side_effect_value := self.side_effect_values.get(get_side_effect_key(self.get_variable_object_reference(frame, expr_part)))) is not None:
                            value = side_effect_value["current_value_str"]
                        else:
                            value = evaluate_expression(frame, reference_description_base)
                        description_parts_list.append(f"{reference_description}(={value})" if value is not None else reference_description)
                    elif "text" in expr_part:
                        description_parts_list.append(expr_part["text"])
                    elif "macro" in expr_part: # 今はスカラー値のみを考えるが、後々、関数やifdefも考えられると良いかも
                        description_parts_list.append(f"{expr_part['macro']}(={evaluate_expression(frame, expr_part['macro'])})")
                    # 型定義でdescriptionの方だけ取り除くのは面倒なので、ここでエラーを出させる
                    elif "operator" in expr_part:
                        sys.exit("description parts cannot include unary or binary part")
                    elif "addr_operator" in expr_part:
                        sys.exit("description parts cannot include address part")
                    else: # expr_id
                        description_parts_list.append(self.get_raw_operand_by_id(expr_part["expr_id"]))

                description = " ".join(description_parts_list)

                # exprの解析
                operand_parts_list: list[str | None] = []
                special_operator: Literal["||", "&&", "?"] | None = None
                # 変数, *p の解析時に取得したオブジェクトの情報 (本途中式がオブジェクトを表すかどうかは解析後に判断する)
                object_reference_in_expr: ObjectReference | None = None

                for expr_part in expr_description["expr"]:
                    if "category" in expr_part:
                        reference_str_base, reference_str_to_show = self.get_reference_expr_comments(expr_part, frame)
                        object_reference = self.get_variable_object_reference(frame, expr_part)
                        object_reference_in_expr = object_reference

                        # 本計算式内(または同じside_effect_valuesを共有する計算式内)で既に副作用演算子によって値が変わっている場合、
                        # LLDB上ではまだその処理が実行されていないため、LLDBから取得した値ではなく、登録されている値を参照する
                        if (side_effect_value := self.side_effect_values.get(get_side_effect_key(object_reference))) is not None:
                            result_str_to_show = side_effect_value["current_value_str"]
                            operand_parts_list.append(f"({result_str_to_show})")
                        else:
                            result_str_to_show, is_pointer = self.get_variable_value(frame, reference_str_base, expr_part["value_type"])
                            if is_pointer:
                                operand_parts_list.append(result_str_to_show)
                            else:
                                operand_parts_list.append(reference_str_base)
                        str_to_show_list.append(f"{reference_str_to_show}(={result_str_to_show})")
                    elif "text" in expr_part:
                        if expr_part["text"] in ("||", "&&", "?"):
                            if special_operator is not None:
                                sys.exit("condition operator cannot be overlapped")
                            special_operator = expr_part["text"]

                        operand_parts_list.append(expr_part["text"])
                        str_to_show_list.append(expr_part["text"])
                    elif "macro" in expr_part: # 今はスカラー値のみを考えるが、後々、関数やifdefも考えられると良いかも
                        operand_parts_list.append(expr_part["macro"])
                        str_to_show_list.append(f"{expr_part['macro']}(={evaluate_expression(frame, expr_part['macro'])})")
                    elif "operator" in expr_part:
                        if "is_front_operator" in expr_part:
                            str_to_show_base = self.get_raw_operand_by_id(expr_part["operand_id"] + 1)

                            if (operand_result := self.get_result_by_id(expr_part["operand_id"])) is None:
                                sys.exit("result of operand of unary expression is not found")

                            if (operator := expr_part["operator"]) in ("++", "--"):
                                unary_operand = self.get_side_effect_key_by_id(expr_part["operand_id"])

                                # 未定義動作を弾く
                                if ((variable_value_w_side_effect := self.side_effect_values.get(unary_operand)) is not None and
                                    variable_value_w_side_effect["result_value_str"] is not None):
                                    sys.exit("undefined expression is found")

                                if expr_part["is_front_operator"]:
                                    current_value_str = f"{variable_value_w_side_effect['current_value_str'] if variable_value_w_side_effect is not None else operand_result} {'+' if operator == '++' else '-'} 1"
                                    result_value_str = current_value_str
                                else:
                                    current_value_str = variable_value_w_side_effect["current_value_str"] if variable_value_w_side_effect is not None else operand_result
                                    result_value_str = f"{current_value_str} {'+' if operator == '++' else '-'} 1"

                                if variable_value_w_side_effect:
                                    variable_value_w_side_effect["current_value_str"] = current_value_str
                                    variable_value_w_side_effect["result_value_str"] = result_value_str
                                else:
                                    self.side_effect_values[unary_operand] = SideEffectValue(
                                        current_value_str = current_value_str,
                                        result_value_str = result_value_str,
                                        comment = None
                                    )
                                side_effect_key_in_expr = unary_operand
                            else:
                                current_value_str = f"{operator}{operand_result}" if expr_part["is_front_operator"] else f"{operand_result}{operator}"
                        else:
                            str_to_show_base = self.get_raw_operand_by_id(expr_part["right_operand_id"] + 1)
                            left_operand = self.get_side_effect_key_by_id(expr_part["left_operand_id"])

                            # 未定義動作を弾く
                            if ((variable_value_w_side_effect := self.side_effect_values.get(left_operand)) is not None and
                                variable_value_w_side_effect["result_value_str"] is not None):
                                sys.exit("undefined expression is found")

                            if expr_part["operator"] == "=":
                                if (right_operand_result := self.get_result_by_id(expr_part["right_operand_id"])) is None:
                                    sys.exit("result of right operand of \"=\" operator is not found")
                                current_value_str = right_operand_result
                            else:
                                if (left_operand_result := self.get_result_by_id(expr_part["left_operand_id"])) is None:
                                    sys.exit(f"result of right operand of \"{expr_part['operator']}\" operator is not found")
                                if (right_operand_result := self.get_result_by_id(expr_part["right_operand_id"])) is None:
                                    sys.exit(f"result of right operand of \"{expr_part['operator']}\" operator is not found")
                                current_value_str = f"{left_operand_result} {expr_part['operator'][:-1]} {right_operand_result}"

                            if variable_value_w_side_effect:
                                variable_value_w_side_effect["current_value_str"] = current_value_str
                                variable_value_w_side_effect["result_value_str"] = current_value_str
                            else:
                                self.side_effect_values[left_operand] = SideEffectValue(
                                    current_value_str = current_value_str,
                                    result_value_str = current_value_str,
                                    comment = None
                                )
                            side_effect_key_in_expr = left_operand
                        operand_parts_list.append(current_value_str)
                        str_to_show_list.append(f"{str_to_show_base}(={current_value_str})")
                    elif "addr_operator" in expr_part:
                        str_to_show_base = self.get_raw_operand_by_id(expr_part["operand_id"] + 1)

                        if expr_part["addr_operator"] == "*":
                            # *p が表すオブジェクトのアドレスは、p の値(ポインタ値)である
                            if (pointer_value := self.get_result_by_id(expr_part["operand_id"])) is None:
                                sys.exit("result of operand of unary expression is not found")
                            object_reference = ObjectReference(
                                address = normalize_address(pointer_value),
                                name = f"*{self.get_object_name_by_id(expr_part['operand_id'])}"
                            )
                            object_reference_in_expr = object_reference

                            # 参照先のオブジェクトの値が副作用演算子によって変わっている場合は、登録されている値を参照する
                            if (side_effect_value := self.side_effect_values.get(get_side_effect_key(object_reference))) is not None:
                                value = f"({side_effect_value['current_value_str']})"
                            else:
                                value = self.get_value_at_address(frame, expr_part)
                        elif (operand_reference := self.object_reference_by_id[expr_part["operand_id"]]) is not None and operand_reference["address"] is not None:
                            # &a はオブジェクトaのアドレスそのものなので、取得済みのアドレスを用いる
                            # (aの値が副作用値に置き換えられている場合でも、式 "&(値)" を評価せずに済む)
                            value = operand_reference["address"]
                        else:
                            value = evaluate_expression(frame, f"{expr_part['addr_operator']}{self.get_operand_by_id(expr_part['operand_id'])}")

                        operand_parts_list.append(value)
                        str_to_show_list.append(f"{str_to_show_base}(={value})")
                    else: # expr_id
                        str_to_show_base = self.get_raw_operand_by_id(expr_part["expr_id"])

                        result = self.get_result_by_id(expr_part["expr_id"])

                        # 標準ライブラリ関数の戻り値は、型を明示した評価用の文字列を用いる (ポインタと整数の比較を避けるため)
                        if self.is_std_function_comment(expr_part["expr_id"]) and result is not None:
                            operand_parts_list.append(self.get_operand_by_id(expr_part["expr_id"]))
                        else:
                            operand_parts_list.append(result)
                        str_to_show_list.append(f"{str_to_show_base}(={result})")

                if special_operator == "||":
                    if operand_parts_list[-1] is None:
                        operand = "1"
                    else:
                        operand = "1" if self.check_value_bool(operand_parts_list[-1], frame) else "0"
                elif special_operator == "&&":
                    if operand_parts_list[-1] is None:
                        operand = "0"
                    else:
                        operand = "1" if self.check_value_bool(operand_parts_list[-1], frame) else "0"
                elif special_operator == "?":
                    if operand_parts_list[-1] is None:
                        operand = operand_parts_list[-3]
                    elif operand_parts_list[-3] is None:
                        operand = operand_parts_list[-1]
                    else:
                        sys.exit("error in ? condition")
                else:
                    # 副作用値への置き換えは、変数・*p の解析時に既に行っている
                    operand_parts_list_wo_None: list[str] = []
                    for operand_part in operand_parts_list:
                        if operand_part is None:
                            sys.exit("all expression parts have to be calculated")

                        operand_parts_list_wo_None.append(operand_part)
                    operand = " ".join(operand_parts_list_wo_None)

                self.object_reference_by_id[self.index_scanned_currently] = self.get_object_reference_of_expr(expr_description["expr"], object_reference_in_expr)

            if "func_name" in expr_description:
                # 標準ライブラリ関数の戻り値は取得済みなので、評価し直さない
                self.result_by_id[self.index_scanned_currently] = std_function_result
            elif operand:
                if comment["expr_type"].count('*') + comment["expr_type"].count('['):
                    self.result_by_id[self.index_scanned_currently] = evaluate_expression_address(frame, operand)
                else:
                    self.result_by_id[self.index_scanned_currently] = evaluate_expression(frame, operand)
            else:
                self.result_by_id[self.index_scanned_currently] = operand

            if len(expr_description["expr"]) == 1 and "category" in expr_description["expr"][0]:
                address_in_hex = evaluate_expression_address(frame, f"(unsigned long long)&({operand})")
                print(f"address pointed to {operand} is {address_in_hex}, {self.result_by_id[self.index_scanned_currently]}")

            if description == "":
                self.comment_by_id[self.index_scanned_currently] = ' '.join(str_to_show_list)
            else:
                if len(expr_description["expr"]) == 1 and ("category" in expr_description["expr"][0] or "text" in expr_description["expr"][0]) :
                    expr_to_show = ""
                else:
                    expr_to_show = self.get_raw_operand_by_id(self.index_scanned_currently)

                # 標準ライブラリ関数の戻り値が取得できた場合は、その値も表示する
                if "func_name" in expr_description and std_function_result is not None:
                    expr_to_show = f"{self.get_raw_operand_by_id(self.index_scanned_currently)}(={std_function_result})"

                # サイズは環境によって違うので、実際の値を表示する
                if "func_name" not in expr_description and expr_description["expr"] and expr_description["expr"][0].get("text") == "sizeof":
                    expr_to_show = f"{expr_to_show}(={self.result_by_id[self.index_scanned_currently]})"

                if expr_to_show == "":
                    self.comment_by_id[self.index_scanned_currently] = description
                else:
                    self.comment_by_id[self.index_scanned_currently] = f'{expr_to_show}: {description}'

            self.operand_by_id[self.index_scanned_currently] = operand

            # 副作用演算子の途中式の子孫は全て解析済みなので、ここでその部分計算のコメントを登録する
            if side_effect_key_in_expr is not None:
                self.side_effect_values[side_effect_key_in_expr]["comment"] = self.get_str_of_analyzed_sub_comments(self.index_scanned_currently)

            self.index_scanned_currently += 1

        return None

    def set_function_comment(self, return_value: str):
        if self.current_function_comment is None:
            sys.exit("current function comment is not found")

        func_name = self.current_function_comment["func_name"]
        self.result_by_id[self.index_scanned_currently] = return_value

        arg_str_list: list[str] = []
        for i, arg_expr_part in enumerate(self.current_function_comment["expr"]):
            if "text" in arg_expr_part:
                arg_str_list.append(arg_expr_part["text"])
            else:
                # 引数の解説文(comment_by_id)は引数の途中式として別途表示されるので、ここでは引数の式とその値だけを表示する
                if not isinstance(self.comment_by_id[arg_expr_part["expr_id"]], str):
                    sys.exit(f"analyzed comment of argument no.{i+1} of {func_name} is not found")
                arg_raw = self.get_raw_operand_by_id(arg_expr_part["expr_id"])
                arg_result = self.get_result_by_id(arg_expr_part["expr_id"])
                arg_str_list.append(f"{arg_raw}(={arg_result})" if arg_result is not None else arg_raw)

        self.comment_by_id[self.index_scanned_currently] = f'{func_name}({", ".join(arg_str_list)}): {return_value}'

        self.skipped_function_list = []

        self.index_scanned_currently += 1
        # 関数の解析待ちを解除する (解除しないと、呼び出し行に戻った後に残りの計算式の解析が再開されない)
        self.current_function_comment = None

    # region 標準ライブラリ関数の解析
    '''
    標準ライブラリ関数は、EvaluateExpressionで評価すると関数がもう一度実行されてプログラムの状態が変わってしまうため、
    プログラム上の呼び出し命令まで命令単位でステップ実行し、その呼び出しを実行した直後の戻り値レジスタから戻り値を取得する
    新たな関数に対応する場合は、解析メソッドを追加してself.std_function_analyzersに登録する
    '''
    def analyze_std_function(self, comment: Comment, frame: lldb.SBFrame) -> str | None:
        func_comment = self.get_std_function_comment(comment)
        analyzer = self.std_function_analyzers.get(func_comment["func_name"], self.analyze_generic_std_function)
        return analyzer(comment, frame)

    # 個別の解析を必要としない関数 (printf, fprintf, fgets, fscanf, setvbufなど) は、呼び出しを実行して戻り値を取得するだけにする
    def analyze_generic_std_function(self, comment: Comment, frame: lldb.SBFrame) -> str | None:
        return self.execute_std_function_call(comment, frame)

    def analyze_scanf(self, comment: Comment, frame: lldb.SBFrame) -> str | None:
        io = self.get_std_function_io()

        if (scanf_format := self.get_std_function_comment(comment).get("std_info", {}).get("format")) is None:
            sys.exit("format of scanf is not found")

        state, results, errors = self.receive_scanf_input(io, scanf_format, frame)

        return_value = self.execute_std_function_call(comment, frame)

        # 入力した値はscanfの実行後に変数に反映されるので、行の実行後に変数の値とともに送信する
        if state == "ok":
            message = (f"values ({', '.join(results)}) were set to stdin !!" if io.is_english else f"値 ({', '.join(results)}) がstdinに入力されました!!")
        else:
            message = (
                f"values do not match to scanf format \n({errors['mismatch']})"
                if io.is_english else
                f"値がscanfのフォーマットに合致しませんでした、、、\n({errors['mismatch']}で合致していません!!)"
            )
            if errors["incomplete"]:
                message += (
                    f"\fset random values for variables in\n{', '.join(errors['incomplete'])}"
                    if io.is_english else
                    f"\f{', '.join(errors['incomplete'])}\nに該当する変数にはランダムな値が設定されます"
                )
        io.add_std_function_notification(message)

        return return_value

    def analyze_fopen(self, comment: Comment, frame: lldb.SBFrame) -> str | None:
        std_info = self.get_std_function_comment(comment).get("std_info", {})

        return_value = self.execute_std_function_call(comment, frame)

        # ゲームはファイルの内容をディスクから読むので、書き込みが毎ステップ反映されるようにバッファリングを無効にする
        if return_value is not None and int(return_value, 16) != 0:
            if not disable_buffering(get_thread(frame).GetFrameAtIndex(0), f"(void*){return_value}"):
                self.get_std_function_io().use_fflush_every_step()

        self.get_std_function_io().add_file_info(
            FileInfo(type = "fopen", address = return_value, filename = std_info.get("filename", ""), varname = std_info.get("varname", ""))
        )
        return return_value

    def analyze_fclose(self, comment: Comment, frame: lldb.SBFrame) -> str | None:
        # 引数のアドレスは呼び出し前に取得しておく
        file_address = self.get_std_function_arg_results(comment)[0]

        return_value = self.execute_std_function_call(comment, frame)

        self.get_std_function_io().add_file_info(
            FileInfo(type = "fclose", address = normalize_address(file_address) if file_address is not None else None)
        )
        return return_value

    def analyze_malloc(self, comment: Comment, frame: lldb.SBFrame) -> str | None:
        vartype = self.get_allocation_vartype(comment)
        size_in_bytes = self.get_std_function_arg_results(comment)[0]

        return_value = self.execute_std_function_call(comment, frame)
        self.get_std_function_io().record_allocation(return_value, size_in_bytes)

        self.get_std_function_io().add_memory_info(
            MemoryAllocation(
                type = "malloc",
                size = self.get_allocation_element_count(frame, size_in_bytes, vartype),
                vartype = vartype,
                source_address = None
            )
        )
        return return_value

    def analyze_realloc(self, comment: Comment, frame: lldb.SBFrame) -> str | None:
        vartype = self.get_allocation_vartype(comment)
        source_address, size_in_bytes = self.get_std_function_arg_results(comment)[:2]

        return_value = self.execute_std_function_call(comment, frame)
        self.get_std_function_io().record_free(source_address)
        self.get_std_function_io().record_allocation(return_value, size_in_bytes)

        self.get_std_function_io().add_memory_info(
            MemoryAllocation(
                type = "realloc",
                size = self.get_allocation_element_count(frame, size_in_bytes, vartype),
                vartype = vartype,
                source_address = normalize_address(source_address) if source_address is not None else None
            )
        )
        return return_value

    def analyze_free(self, comment: Comment, frame: lldb.SBFrame) -> str | None:
        # 解放前のアドレスを取得しておく
        address = self.get_std_function_arg_results(comment)[0]
        varname = self.get_std_function_arg_raw_operands(comment)[0]

        return_value = self.execute_std_function_call(comment, frame)
        self.get_std_function_io().record_free(address)

        self.get_std_function_io().add_memory_info(
            MemoryFree(type = "free", varname = varname, address = normalize_address(address) if address is not None else None)
        )
        return return_value

    def analyze_strcpy(self, comment: Comment, frame: lldb.SBFrame) -> str | None:
        destination, original = self.get_std_function_arg_raw_operands(comment)[:2]

        # strcpyはコピー先のアドレスを返すので、そのアドレスからコピーされた文字列を読み取る
        return_value = self.execute_std_function_call(comment, frame)

        copied_str: str | None = None
        if return_value is not None:
            error = lldb.SBError()
            read_str = get_process_from_thread(get_thread(frame)).ReadCStringFromMemory(int(return_value, 16), 1024, error)
            if error.Success() and isinstance(read_str, str):
                copied_str = f'"{read_str}"'
            else:
                print(f"[warning] copied string of strcpy is not read: {error.GetCString()}")

        self.get_std_function_io().add_str_info(StrcpyInfo(value = copied_str, original = original, destination = destination))
        return return_value

    # 標準ライブラリ関数の呼び出し命令までステップ実行し、呼び出しを実行してその戻り値を取得する (void関数などで取得できない場合はNone)
    def execute_std_function_call(self, comment: Comment, frame: lldb.SBFrame) -> str | None:
        func_name = self.get_std_function_comment(comment)["func_name"]
        thread = get_thread(frame)
        process = get_process_from_thread(thread)
        target = get_target(process)

        current_frame = thread.GetFrameAtIndex(0)
        line = current_frame.GetLineEntry().GetLine()
        frame_count = thread.GetNumFrames()

        if not (call_addresses := self.get_std_function_call_addresses(target, current_frame, func_name, line)):
            # インライン展開などで呼び出し命令が存在しない場合は、何も実行せずに戻り値を未取得とする
            print(f"[warning] call instruction of {func_name} is not found in line {line}, so its return value is not obtained")
            return None

        for _ in range(MAX_INSTRUCTION_STEPS_TO_STD_FUNCTION_CALL):
            stepping_frame = thread.GetFrameAtIndex(0)
            # 行番0はコンパイラが生成した命令なので、同じ行の命令として扱う
            if thread.GetNumFrames() != frame_count or stepping_frame.GetLineEntry().GetLine() not in (line, 0):
                sys.exit(f"execution left line {line} before {func_name} was called")

            pc = stepping_frame.GetPC()
            # 呼び出し命令ではステップオーバーするので、関数の実行が終わった直後で止まる
            thread.StepInstruction(True)

            if process.GetState() != lldb.eStateStopped:
                sys.exit(f"process is not stopped after stepping an instruction for {func_name}")

            if pc in call_addresses:
                break
        else:
            sys.exit(f"call instruction of {func_name} was not reached in line {line}")

        frame_after_call = thread.GetFrameAtIndex(0)

        # 呼び出しが行の最後の命令だと、既に次の行の先頭に到達しているので、その後の行単位のステップ実行を行わないようにする
        if frame_after_call.GetLineEntry().GetLine() not in (line, 0):
            self.get_std_function_io().mark_line_completed_by_std_function_call()

        return read_return_value_from_register(frame_after_call, comment["expr_type"])

    # 現在の関数内の、指定した行にある指定した関数の呼び出し命令のアドレスを取得する
    def get_std_function_call_addresses(self, target: lldb.SBTarget, frame: lldb.SBFrame, func_name: str, line: int) -> set[int]:
        if not (function := frame.GetFunction()).IsValid():
            return set()

        instructions = function.GetInstructions(target)
        call_addresses: set[int] = set()

        for i in range(instructions.GetSize()):
            instruction = instructions.GetInstructionAtIndex(i)
            address = instruction.GetAddress()
            if address.GetLineEntry().GetLine() == line and is_call_instruction_to(target, instruction, func_name):
                call_addresses.add(address.GetLoadAddress(target))

        return call_addresses

    # scanfが読み取れる入力がそろうまで、ゲームから標準入力を受け取ってプログラムの標準入力に渡す
    def receive_scanf_input(self, io: StandardFunctionIO, scanf_format: str, frame: lldb.SBFrame) -> tuple[Literal["ok", "mismatch"], list[str], dict]:
        if io.is_skipping:
            io.send_stdin_request_in_skip(scanf_format)
        else:
            # 前のscanfの入力に対する応答がまだ送信されていない場合、ゲームはその応答を待っているので、入力を待つ前に送信する
            io.flush_std_function_notifications()

        process = get_process_from_thread(get_thread(frame))
        error_count = 0

        io.hint_provider = lambda: (NextActionHint(kind = "stdin", scanf_format = scanf_format), None)

        while True:
            if (event := io.event_receiver()) is None:
                continue

            if (new_stdin := event.get('stdin', None)) is None:
                error_count += 1
                io.event_sender(
                    Debugger2GameEvent(
                        message =
                            (f"input values in the format ({scanf_format}) !!" if io.is_english else f"値をフォーマット({scanf_format})\nに沿って入力してください!!")
                            if error_count >= 3 else
                            wrong_action_message(io.is_english),
                        status = "ng"
                    )
                )
                continue

            state, results, remaining, errors = self.match_scanf(scanf_format, io.stdin_buffer + new_stdin)

            if state == "incomplete":
                error_count += 1
                io.event_sender(
                    Debugger2GameEvent(
                        message =
                            (
                                f"HINT: Missing input ({', '.join(errors['incomplete'])})!! input again !!"
                                if io.is_english else
                                f"ヒント: 入力({', '.join(errors['incomplete'])})が足りていません!! もう一度入力してください!!"
                            )
                            if error_count >= 3 else
                            ("Missing input !! input again !!" if io.is_english else "入力が足りていません!! もう一度入力してください!!"),
                        status = "ng"
                    )
                )
                continue

            io.stdin_buffer = remaining
            process.PutSTDIN(new_stdin)
            return state, results, errors

    # scanf フォーマット → Python 正規表現パターンの対応表
    scanf_patterns = {
        "%d": (r"[-+]?\d+", "符号付き10進整数"),
        "%i": (r"[-+]?(0[xX][0-9a-fA-F]+|0[0-7]*|\d+)", "符号付き整数(何進数かは自動判定)"),
        "%u": (r"\d+", "符号なし10進整数"),
        "%o": (r"[0-7]+", "8進整数"),
        "%x": (r"[0-9a-f]+", "16進整数(小文字)"),
        "%X": (r"[0-9A-F]+", "16進整数(大文字)"),
        "%f": (r"[-+]?\d*(\.\d+)?([eE][-+]?\d+)?", "固定小数点"),
        "%F": (r"[-+]?\d*(\.\d+)?([eE][-+]?\d+)?", "固定小数点(INF, NANも可)"),
        "%e": (r"[-+]?\d+(\.\d+)?[eE][-+]?\d+", "指数表記(小文字)"),
        "%E": (r"[-+]?\d+(\.\d+)?[eE][-+]?\d+", "指数表記(大文字)"),
        "%g": (r"[-+]?\d+(\.\d+)?([eE][-+]?\d+)?", "固定小数点または指数表記の短い方(小文字)"),
        "%G": (r"[-+]?\d+(\.\d+)?([eE][-+]?\d+)?", "固定小数点または指数表記の短い方(大文字)"),
        "%c": (r".", "1文字"),
        "%s": (r"\S+", "文字列(区切りとなる空白以外)"),
        "%p": (r"0x[0-9a-fA-F]+", "ポインタ"),
        "%n": (r"", "出力された文字の個数")
    }

    @staticmethod
    def skip_whitespace(text: str, pos: int) -> int:
        """空白・改行・タブをスキップ"""
        while pos < len(text) and text[pos].isspace():
            pos += 1
        return pos

    # stateは、incomplete, mismatch, okのどれか(これで入力の過不足一致不一致を確認する)
    # resultsは一致した入力の結果、remaining_textは入力の過分
    def match_scanf(self, fmt: str, text: str):
        tokens = re.findall(r"%\*?[diuoxXfFeEgGcspn]", fmt)
        pos = 0
        results = []

        for i, token in enumerate(tokens):
            if token.endswith("c"):
                pass
            elif token.endswith("n"):
                results.append(str(pos))
                continue
            else:
                pos = self.skip_whitespace(text, pos)

            pat = self.scanf_patterns.get(token.lstrip("*"), (None, None))[0]
            if not pat:
                raise ValueError(f"Unsupported format specifier: {token}")

            if pos >= len(text):
                return "incomplete", results, "", {"incomplete": [f'{t}: {self.scanf_patterns.get(t.lstrip("*"), (r"", "不明な指定子"))[1]}' for t in tokens[i:]]}

            regex = re.compile(pat)
            match = regex.match(text, pos)
            # mismatchしたらscanfは終了して、mismatch以降の変数にはランダムな値が入るので、解析を終了する
            if not match:
                return "mismatch", results, text[pos:], {"mismatch": f'{token}: {self.scanf_patterns[token.lstrip("*")][1]}', "incomplete": [f'{t}: {self.scanf_patterns.get(t.lstrip("*"), (r"", "不明な指定子"))[1]}' for t in tokens[i+1:]]}

            value = match.group(0)
            # *がつく指定子では変数に代入しない
            if not token.startswith("%*"):
                results.append(value)
            pos = match.end()

        return "ok", results, text[pos:], {}

    def get_std_function_io(self) -> StandardFunctionIO:
        if (io := DynamicCommentHandler.std_function_io) is None:
            sys.exit("io for standard library functions is not set")
        return io

    def get_std_function_comment(self, comment: Comment) -> FunctionComment:
        func_comment = comment["comment"]
        if "func_name" not in func_comment or func_comment["is_custom"]:
            sys.exit("comment of standard library function is required")
        return func_comment

    def is_std_function_comment(self, expr_id: int) -> bool:
        func_comment = self.original_comments[expr_id]["comment"]
        return "func_name" in func_comment and not func_comment["is_custom"]

    # 標準ライブラリ関数の実引数の値を取得する (文字列リテラルなどの埋め込み文字列はそのまま返す)
    def get_std_function_arg_results(self, comment: Comment) -> list[str | None]:
        return [
            arg_expr_part["text"]
            if "text" in arg_expr_part else
            self.get_result_by_id(arg_expr_part["expr_id"])
            for arg_expr_part in self.get_std_function_comment(comment)["expr"]
        ]

    # 標準ライブラリ関数の実引数の計算式の文字列を取得する
    def get_std_function_arg_raw_operands(self, comment: Comment) -> list[str]:
        return [
            arg_expr_part["text"]
            if "text" in arg_expr_part else
            self.get_raw_operand_by_id(arg_expr_part["expr_id"])
            for arg_expr_part in self.get_std_function_comment(comment)["expr"]
        ]

    # malloc, reallocで確保したメモリの要素の型 (マップ生成部で、代入先のポインタが指す型が登録されている)
    def get_allocation_vartype(self, comment: Comment) -> str:
        func_comment = self.get_std_function_comment(comment)
        if (vartype := func_comment.get("std_info", {}).get("vartype")) is None:
            sys.exit(f"element type of memory allocated by {func_comment['func_name']} is not found")
        return vartype.strip()

    # 確保したメモリのバイト数を要素数に変換する (要素の型のサイズが取得できない場合はバイト数のまま返す)
    def get_allocation_element_count(self, frame: lldb.SBFrame, size_in_bytes: str | None, vartype: str) -> str:
        if size_in_bytes is None:
            return "?"

        target = get_target(get_process_from_thread(get_thread(frame)))
        try:
            size = int(size_in_bytes, 0)
        except ValueError:
            print(f"[warning] size \"{size_in_bytes}\" of allocated memory is not an integer")
            return size_in_bytes

        if (sb_type := resolve_sb_type(target, vartype)) is None or (element_size := sb_type.GetByteSize()) == 0:
            print(f"[warning] size of type \"{vartype}\" is not found")
            return str(size)

        return str(size // element_size)
    # endregion

    def check_value_bool(self, value: str | None, frame: lldb.SBFrame) -> bool | None:
        if value is None:
            return None
        return evaluate_expression_wrapper(frame, f"(int)!!({value})").GetValueAsSigned() != 0

    def get_reference_expr_comments(self, expr_part: ScalarVariablePart | StructVariablePart | ArrayVariablePart, frame: lldb.SBFrame):
        if expr_part["category"] == "scalar":
            # scalar variableの結果自体は取得する必要がない
            reference = expr_part["name"]
            reference_w_result = reference
        elif expr_part["category"] == "struct":
            # struct variableの結果自体は取得する必要がない。
            struct_base, struct_base_w_result = self.get_reference_expr_comments(expr_part["parent"], frame)
            reference = join_struct_members(struct_base, expr_part)
            reference_w_result = join_struct_members(struct_base_w_result, expr_part)
        else: # array
            reference_index_to_show_list: list[str] = []
            # LLDBでの評価に使う文字列
            reference_index_base_list: list[str] = []
            # indexごとにresultを取得する(arrayの結果自体はここで取得する必要がない)
            for index_part in expr_part["indexes"]:
                if "expr_id" in index_part:
                    # expr_id
                    reference_index_to_show_list.append(f"[<{self.get_raw_operand_by_id(index_part['expr_id'])}>(={self.get_result_by_id(index_part['expr_id'])})]")
                    # 評価用の文字列には、計算済みの添字の値を使う。for文の初期化式や更新式の副作用はLLDB上でまだ実行されていないので、
                    # 添字の計算式のまま評価すると古い値の要素を読み、a[i++] では評価のたびにプログラムの値も変えてしまう
                    reference_index_base_list.append(f"[{self.get_result_by_id(index_part['expr_id'])}]")
                else:
                    # text
                    reference_index_to_show_list.append(f"[{index_part['text']}]")
                    reference_index_base_list.append(f"[{index_part['text']}]")
            reference_top, reference_top_w_result = self.get_reference_expr_comments(expr_part["parent"], frame)
            reference = ''.join([reference_top, *reference_index_base_list])
            reference_w_result = ''.join([reference_top_w_result, *reference_index_to_show_list])
        return reference, reference_w_result

    def get_variable_value(self, frame: lldb.SBFrame, reference_str_base: str, value_type: str) -> tuple[str | None, bool]:
        data_value = frame.FindVariable(reference_str_base)

        if not (isinstance(data_value, lldb.SBValue) and data_value.IsValid()):
            data_value = evaluate_expression_wrapper(frame, reference_str_base)

        if not (isinstance(data_value, lldb.SBValue) and data_value.IsValid()):
            sys.exit(f"data value is not found for variable {reference_str_base}")

        pointer_count = 0
        pointer_count += value_type.count('*')
        pointer_count += value_type.count('[')

        result_value = get_value_wrapper(data_value)

        if pointer_count == 0 or result_value is not None:
            return result_value, False

        pointee = data_value
        for _ in range(pointer_count):
            if get_sb_value_type(pointee).IsPointerType():
                pointee = dereference_sb_value(pointee)
            else:
                pointee = pointee.AddressOf()
                if not isinstance(pointee, lldb.SBValue):
                    sys.exit("invalid dereferenced SBValue is found")

            if not pointee.IsValid():
                sys.exit("invalid dereferenced SBValue is found")

        return str(hex(pointee.GetValueAsUnsigned())), True

    def get_result_by_id(self, index: int = -1):
        if index >= len(self.result_by_id):
            sys.exit("error in id number for getting expression result")

        return self.result_by_id[index]

    def get_operand_by_id(self, index: int):
        if index >= len(self.operand_by_id):
            sys.exit("error in id number for getting string for evaluation")

        if (operand := self.operand_by_id[index]) is None:
            sys.exit(f"string for evaluation no.{index} is not found")

        return operand

    def get_raw_operand_by_id(self, index: int):
        if index >= len(self.raw_operand_by_id):
            sys.exit("error in id number for getting expression result")

        return self.raw_operand_by_id[index]

    # region 被演算子が表すオブジェクトの情報を取得するメソッド
    # 副作用演算子の被演算子のside_effect_valuesのキーを取得する
    def get_side_effect_key_by_id(self, index: int) -> str:
        if index >= len(self.object_reference_by_id):
            sys.exit("error in id number for getting object reference")

        if (object_reference := self.object_reference_by_id[index]) is None:
            sys.exit(f"operand no.{index} of side effect operator does not refer to an object")

        return get_side_effect_key(object_reference)

    # 途中式が表すオブジェクトの変数名を取得する (取得できない場合は計算式の生文字列を用いる)
    def get_object_name_by_id(self, index: int) -> str:
        if index < len(self.object_reference_by_id) and (object_reference := self.object_reference_by_id[index]) is not None:
            return object_reference["name"]
        return f"({self.get_raw_operand_by_id(index)})"

    # 解析済みの途中式のexprから、その途中式が表すオブジェクトの情報を取得する
    # 変数単体, *p 単体, ( 変数 ), ( 途中式 ) のいずれかの形の場合のみオブジェクトを表すとみなす
    def get_object_reference_of_expr(self, expr_parts: list[ExprDescriptionPart], object_reference_in_expr: ObjectReference | None) -> ObjectReference | None:
        if len(expr_parts) == 1:
            target_part = expr_parts[0]
        elif len(expr_parts) == 3 and expr_parts[0].get("text") == "(" and expr_parts[2].get("text") == ")":
            target_part = expr_parts[1]
        else:
            return None

        if "category" in target_part or target_part.get("addr_operator") == "*":
            return object_reference_in_expr
        if "expr_id" in target_part:
            return self.object_reference_by_id[target_part["expr_id"]]
        return None

    # 変数(スカラー, 構造体のメンバ, 配列の要素)が表すオブジェクトの情報を取得する
    def get_variable_object_reference(self, frame: lldb.SBFrame, expr_part: ScalarVariablePart | StructVariablePart | ArrayVariablePart) -> ObjectReference:
        sb_value, name = self.resolve_variable_sb_value(frame, expr_part)

        address: str | None = None
        if sb_value is not None and (load_address := sb_value.GetLoadAddress()) != lldb.LLDB_INVALID_ADDRESS:
            address = hex(load_address)

        return ObjectReference(address = address, name = name)

    '''
    変数のSBValueと、計算済みの添字を使った変数名を取得する
    計算式をEvaluateExpressionで評価するとプログラム側で副作用が起きる可能性があるため、SBValueの子要素をたどってオブジェクトを特定する
    SBValueを特定できない場合はNoneを返す (変数名は常に取得する)
    '''
    def resolve_variable_sb_value(self, frame: lldb.SBFrame, expr_part: ScalarVariablePart | StructVariablePart | ArrayVariablePart) -> tuple[lldb.SBValue | None, str]:
        if expr_part["category"] == "scalar":
            name = expr_part["name"]
            sb_value = frame.FindVariable(name)
            if not is_available_sb_value(sb_value):
                sb_value = frame.FindValue(name, lldb.eValueTypeVariableGlobal)
            if not is_available_sb_value(sb_value):
                sb_value = frame.FindValue(name, lldb.eValueTypeVariableStatic)
            return (sb_value if is_available_sb_value(sb_value) else None), name

        if expr_part["category"] == "struct":
            sb_value, name = self.resolve_variable_sb_value(frame, expr_part["parent"])
            for member_operator, member in zip(get_member_operators(expr_part), expr_part["members"]):
                name += f"{member_operator}{member}"
                if sb_value is None:
                    continue
                # "->" によるアクセスの場合は、ポインタの参照先の構造体からメンバを取得する
                if sb_value.GetType().IsPointerType():
                    sb_value = sb_value.Dereference()
                sb_value = sb_value.GetChildMemberWithName(member) if is_available_sb_value(sb_value) else None
                if not is_available_sb_value(sb_value):
                    sb_value = None
            return sb_value, name

        # array
        sb_value, name = self.resolve_variable_sb_value(frame, expr_part["parent"])
        for index_part in expr_part["indexes"]:
            if "expr_id" in index_part:
                if (index_str := self.get_result_by_id(index_part["expr_id"])) is None:
                    sys.exit("result of index of array is not found")
            else:
                index_str = index_part["text"]

            # 添字は計算済みの値(数値や文字リテラル)なので、評価しても副作用は起きない
            index = evaluate_expression_wrapper(frame, f"(long long)({index_str})").GetValueAsSigned()
            name += f"[{index}]"
            if sb_value is not None:
                sb_value = self.get_element_sb_value(sb_value, index)
        return sb_value, name

    # 配列またはポインタのSBValueから、添字indexの要素のSBValueを取得する (取得できない場合はNone)
    def get_element_sb_value(self, sb_value: lldb.SBValue, index: int) -> lldb.SBValue | None:
        sb_type = sb_value.GetType()
        if sb_type.IsArrayType():
            element_type = sb_type.GetArrayElementType()
            base_address = sb_value.GetLoadAddress()
        elif sb_type.IsPointerType():
            element_type = sb_type.GetPointeeType()
            base_address = sb_value.GetValueAsUnsigned()
        else:
            return None

        if not element_type.IsValid() or base_address == lldb.LLDB_INVALID_ADDRESS:
            return None

        element_value = sb_value.CreateValueFromAddress(f"[{index}]", base_address + index * element_type.GetByteSize(), element_type)
        return element_value if is_available_sb_value(element_value) else None
    # endregion

    def get_value_at_address(self, frame: lldb.SBFrame, addr_operand_part: AddressOperandPart) -> str | None:
        target = get_target(get_process_from_thread(get_thread(frame)))
        result_type = addr_operand_part["result_type"]
        pointer_count = result_type.count("*")
        base_type_name = result_type.replace("*", "").strip()

        sb_type = target.FindFirstType(base_type_name)

        if not (isinstance(sb_type, lldb.SBType) and sb_type.IsValid()):
            sys.exit(f"invalid type: {base_type_name}")

        for i in range(pointer_count):
            sb_type = sb_type.GetPointerType()
            if not (isinstance(sb_type, lldb.SBType) and sb_type.IsValid()):
                sys.exit(f"invalid type: {base_type_name}{'*' * (i+1)}")

        if (operand_address_str := self.get_result_by_id(addr_operand_part["operand_id"])) is None:
            sys.exit("result of operand of unary expression is not found")

        operand_address = lldb.SBAddress(int(operand_address_str, 16), target)

        sb_value = target.CreateValueFromAddress("value", operand_address, sb_type)

        if not (isinstance(sb_value, lldb.SBValue) and sb_value.IsValid()):
            sys.exit(f"value is not found at address {operand_address_str}")

        value = get_value_wrapper(sb_value)

        print(f"address pointed to {value} is {operand_address_str}")
        return value

    # 関数の仮引数の計算式コメントを取得する
    # この関数で得たコメントを実引数に設定する
    def get_arg_comment_of_current_function(self):
        if self.current_function_comment is None:
            sys.exit("current function comment is not found")

        return [
            self.get_result_by_id(expr_part["expr_id"]) if "expr_id" in expr_part else None
            for expr_part in self.current_function_comment["description"]
        ]

    def get_result_in_bool(self, frame: lldb.SBFrame):
        if len(self.result_by_id) != self.index_scanned_currently:
            sys.exit("expression is not completely analyzed yet")

        if (result_in_bool := self.check_value_bool(self.result_by_id[-1], frame)) is None:
            sys.exit("error in result")

        return result_in_bool

    # ゲーム上で表示するための解析済みのコメントを取得する
    def get_str_of_analyzed_comments(self, is_completed: bool = True) -> str:
        # 全て解析済みなら、全ての解析済みコメントがstrであることを確認する
        if is_completed:
            if any(not isinstance(expr_description, str) for expr_description in self.comment_by_id):
                sys.exit("this expression is not completely analyzed yet")
            comment_by_id = self.comment_by_id
        else:
            comment_by_id = self.comment_by_id[:self.index_scanned_currently]

        return self.join_analyzed_comments(range(len(comment_by_id)), comment_by_id)

    # 指定した途中式を根とする部分計算(その途中式と子孫の途中式)の解析済みのコメントを取得する
    def get_str_of_analyzed_sub_comments(self, expr_id: int) -> str:
        sub_expr_ids = sorted(self.get_sub_expr_ids(expr_id))
        if any(not isinstance(self.comment_by_id[i], str) for i in sub_expr_ids):
            sys.exit(f"sub expressions of expression no.{expr_id} are not completely analyzed yet")
        return self.join_analyzed_comments(sub_expr_ids, self.comment_by_id)

    # 解析済みのコメントを、表示しないもの(""や、変数単体・macro単体の途中式)を除いてつなげる
    # 最後のstrだけは確定で表示させる (そうしないと、最終的な値をプレイヤーが参照できないため。""である時以外)
    def join_analyzed_comments(self, expr_ids: Sequence[int], comment_by_id: list[str | Comment]) -> str:
        final_str_index = expr_ids[-1] if len(expr_ids) else -1

        return '\f'.join(
            expr
            for i in expr_ids
            if isinstance(expr := comment_by_id[i], str) and expr != "" and (i not in self.expr_id_w_one_category_or_macro or i == final_str_index)
        )

    # 途中式とその子孫の途中式のidを取得する
    def get_sub_expr_ids(self, expr_id: int) -> set[int]:
        sub_expr_ids = {expr_id}
        expr_description = self.original_comments[expr_id]["comment"]

        for expr_part in expr_description["expr"]:
            for child_expr_id in self.get_child_expr_ids_of_part(expr_part):
                sub_expr_ids |= self.get_sub_expr_ids(child_expr_id)

        return sub_expr_ids

    # 計算式のパーツが参照している途中式のidを取得する
    def get_child_expr_ids_of_part(self, expr_part: ExprDescriptionPart | ScalarVariablePart | StructVariablePart | ArrayVariablePart) -> list[int]:
        if "category" in expr_part:
            if expr_part["category"] == "scalar":
                return []
            child_expr_ids = self.get_child_expr_ids_of_part(expr_part["parent"])
            if expr_part["category"] == "array":
                child_expr_ids.extend(index_part["expr_id"] for index_part in expr_part["indexes"] if "expr_id" in index_part)
            return child_expr_ids
        if "operand_id" in expr_part:
            return [expr_part["operand_id"]]
        if "left_operand_id" in expr_part:
            return [expr_part["left_operand_id"], expr_part["right_operand_id"]]
        if "expr_id" in expr_part:
            return [expr_part["expr_id"]]
        return []


# 変数の実行処理ハンドラ
class DynamicVarInfo(TypedDict):
    dynamic_var_node: DynamicVarNode
    start: int
    end: int
    skipped_function_list: list[list[str]]
    current_comment_w_index: tuple[DynamicCommentHandler, int] | None
    # 同じ行で宣言される変数の計算式で共通の副作用値
    side_effect_values: dict[str, SideEffectValue]

class DynamicVarNode(TypedDict):
    name: str
    type: str
    children: list[DynamicVarNode]
    comments: DynamicCommentHandler | None
    initialized: bool
    is_analysis_completed: bool


# 変数以外の実行処理ハンドラのベース
class DynamicNonVarStatusHandler:
    def __init__(self, line: int, is_english: bool):
        self.line = line
        self.is_english = is_english

    def analyze_comment(self, frame: lldb.SBFrame):
        return None

    def get_next_function(self) -> tuple[DynamicCommentHandler, int] | None:
        return None

    def get_skipped_functions(self) -> list[list[str]] | None:
        return None

    def check_expr_automatically(self) -> Literal["progress", "end", "next_function"]:
        return "end"

    def get_analyzed_comments(self) -> AnalyzedComments | None:
        return None

    # 次に取るべき行動 (ヒント)。分岐の結果が未確定 (関数の解析待ち) ならresultを含めない
    def get_next_action_hint(self) -> NextActionHint | None:
        return None

    # 値が変わった変数ごとのコメントの取得に用いる副作用値 (計算式を持たない処理では空)
    def get_side_effect_values(self) -> dict[str, SideEffectValue]:
        return {}


class IfStatusHandler(DynamicNonVarStatusHandler):
    def __init__(self, line: int, conditions: list[IfConditionComment], is_english: bool):
        super().__init__(line, is_english)
        self.conditions = conditions
        '''
        副作用値は条件ごとに持たせる
        偽となった条件の副作用は、次の条件の行に進んだ時点でLLDB上で実行済みとなるため、次の条件の解析では参照しない
        また、値が変わった変数として送信されるのは最後に評価した条件の行の実行による変化のみなので、その条件の副作用値だけを照合に用いる
        '''
        self.dynamic_conditions = [DynamicCommentHandler(comments = if_condition_comment["comments"]) for if_condition_comment in conditions]
        self.scanning_condition_index: int = 0
        # (条件文のインデックス, 条件文の行番)のタプルを取得し、self.check_conditionsで合致するかを確認する
        self.true_condition: tuple[int, int] | None = None

    def analyze_comment(self, frame: lldb.SBFrame):
        if self.true_condition is not None:
            return

        ### 今までは全ての条件を一気に解析していたが、現在の実行状況(self.line_numberなど)と同期していなかったので、
        dynamic_comment_handler = self.dynamic_conditions[self.scanning_condition_index]

        if dynamic_comment_handler.current_function_comment is not None:
            return

        # まずは解析
        if dynamic_comment_handler.set_expr_comments(frame):
            # 解析が途中で終了する = 自作関数が現れた → ひとまずは解析を終了する
            return

        # 解析終了 → 本条件の値の真偽値を取得し、その結果をresultsに格納する
        # 条件がTrueならそれ以降の条件は確認しない
        if dynamic_comment_handler.get_result_in_bool(frame) is True:
            self.true_condition = (self.scanning_condition_index, self.conditions[self.scanning_condition_index]["line"])
            return

        self.scanning_condition_index += 1

        if len(self.conditions) == self.scanning_condition_index and self.true_condition is None:
            self.true_condition = (-1, self.conditions[-1]["line"])

    def get_next_function(self):
        if self.true_condition is not None:
            sys.exit("this if statement is already completely scanned")

        return self.dynamic_conditions[self.scanning_condition_index], self.scanning_condition_index

    def get_skipped_functions(self):
        return [dynamic_comment_handler.skipped_function_list for dynamic_comment_handler in self.dynamic_conditions]

    def get_side_effect_values(self):
        if self.true_condition is None:
            return {}
        # 全ての条件が偽(true_condition[0] == -1)の場合は、最後の条件が最後に評価された条件となる
        return self.dynamic_conditions[self.true_condition[0]].side_effect_values

    def check_conditions(self, send_event: Debugger2GameEvent, true_condition_index: int):
        if true_condition_index < -1 or len(self.conditions) <= true_condition_index:
            sys.exit(f"a given true condition index has to between -1 and {len(self.conditions)}")

        if self.true_condition is None:
            return "next_function"

        if self.true_condition[0] != true_condition_index:
            return "incorrect"

        condition_count = (len(self.dynamic_conditions) if true_condition_index == -1 else true_condition_index + 1)

        send_event["analyzed_comments"] = AnalyzedComments(
            type = "if",
            line = self.line,
            comments = [
                ExecutionAndResult(
                    execution=dynamic_comment_handler.get_str_of_analyzed_comments(),
                    result=(
                        f"so, the {i+1}th condition is {'True' if i == true_condition_index else 'False'}"
                        if self.is_english else
                        f"ゆえに、{i+1}番目の条件は{'真' if i == true_condition_index else '偽'}です"
                    )
                )
                for i, dynamic_comment_handler
                in enumerate(self.dynamic_conditions[:condition_count])
            ]
        )

        return "correct"

    def check_expr_automatically(self):
        if self.true_condition is not None:
            return "end"

        return "next_function"

    def get_analyzed_comments(self):
        comments: list[ExecutionAndResult] = []

        # true_condition_indexが特定の値(真となる条件までの全てのコメントの解析が終了している)なら、全てのresult文は「真」または「偽」の文となる
        # true_condition_indexがNone(真となる条件までの全てのコメントの解析が終了していない)なら、最後のresult文だけ「解析未終了」を意味する「???」となる
        for i, dynamic_comment_handler in enumerate(self.dynamic_conditions):
            if (is_scanning_currently := i == self.scanning_condition_index):
                if self.true_condition is not None:
                    execution = dynamic_comment_handler.get_str_of_analyzed_comments()
                    result = f"so, the {i+1}th condition is True" if self.is_english else f"ゆえに、{i+1}番目の条件は真です"
                else:
                    execution = dynamic_comment_handler.get_str_of_analyzed_comments(is_completed=False)
                    result = "???"
            else:
                execution = dynamic_comment_handler.get_str_of_analyzed_comments()
                result = f"so, the {i+1}th condition is False" if self.is_english else f"ゆえに、{i+1}番目の条件は偽です"

            comments.append(ExecutionAndResult(execution = execution, result = result))

            if is_scanning_currently:
                break

        return AnalyzedComments(type = "if", line = self.line, comments = comments)

    def get_next_action_hint(self):
        hint = NextActionHint(kind = "execution", type = "if", line = self.line)
        if self.true_condition is not None:
            hint["result"] = self.true_condition[0]
        return hint


# while 文と do-while 文の条件のハンドラ (違いは構文の種類だけ)
class ConditionLoopStatusHandler(DynamicNonVarStatusHandler):
    loop_type: Literal["while", "do_while"]

    def __init__(self, line: int, condition: list[Comment], is_english: bool):
        super().__init__(line, is_english)
        self.condition = condition
        self.dynamic_condition = DynamicCommentHandler(comments = condition)
        self.result: bool | None = None

    def analyze_comment(self, frame: lldb.SBFrame):
        if self.result is not None:
            return

        dynamic_comment_handler = self.dynamic_condition
        if dynamic_comment_handler.set_expr_comments(frame):
            return

        self.result = dynamic_comment_handler.get_result_in_bool(frame)

    def get_next_function(self) -> tuple[DynamicCommentHandler, int]:
        return self.dynamic_condition, 0

    def get_side_effect_values(self):
        return self.dynamic_condition.side_effect_values

    def get_skipped_functions(self):
        return [self.dynamic_condition.skipped_function_list]

    def check_condition(self, send_event: Debugger2GameEvent, condition: bool):
        if self.result is None:
            return "next_function"

        if self.result is not condition:
            return "incorrect"

        send_event["analyzed_comments"] = AnalyzedComments(
            type = self.loop_type,
            line = self.line,
            comments = [
                ExecutionAndResult(
                    execution = self.dynamic_condition.get_str_of_analyzed_comments(),
                    result = f"so, the condition is {'True' if self.result else 'False'}" if self.is_english else f"ゆえに、{'真' if self.result else '偽'}です"
                )
            ]
        )

        return "correct"

    def check_expr_automatically(self):
        if self.result is True:
            return "progress"
        elif self.result is False:
            return "end"

        return "next_function"

    def get_analyzed_comments(self):
        if self.result is None:
            execution = self.dynamic_condition.get_str_of_analyzed_comments(False)
            result = "???"
        else:
            execution = self.dynamic_condition.get_str_of_analyzed_comments()
            result = f"so, the condition is {'True' if self.result else 'False'}" if self.is_english else f"ゆえに、{'真' if self.result else '偽'}です"

        return AnalyzedComments(type = self.loop_type, line = self.line, comments = [ExecutionAndResult(execution = execution, result = result)])

    def get_next_action_hint(self):
        hint = NextActionHint(kind = "execution", type = self.loop_type, line = self.line)
        if self.result is not None:
            hint["result"] = self.result
        return hint


class WhileStatusHandler(ConditionLoopStatusHandler):
    loop_type = "while"


class DoWhileInitializerStatusHandler(DynamicNonVarStatusHandler):
    def __init__(self, line: int, is_english: bool):
        super().__init__(line, is_english)

    def check_arrival(self, send_event: Debugger2GameEvent):
        send_event["analyzed_comments"] = None
        return "correct"

    def get_next_action_hint(self):
        # doの位置への到達は、条件を持たない(condition = None)do_whileのアクションで確認する
        return NextActionHint(kind = "execution", type = "do_while", line = self.line, result = None)


class DoWhileStatusHandler(ConditionLoopStatusHandler):
    loop_type = "do_while"


class ForStatusHandler(DynamicNonVarStatusHandler):
    def __init__(
        self,
        line: int,
        expr: ForComment,
        is_english: bool,
        create_dynamic_var_node: Callable[[VarNode, dict[str, SideEffectValue]], DynamicVarNode]
    ):
        super().__init__(line, is_english)

        # 初期化式・条件式・更新式で共通の副作用値 (繰り返しで戻ってくる毎に、その再解析の前に初期化される)
        self.side_effect_values: dict[str, SideEffectValue] = {}
        self.initializer = ForInitializerStatus(
            expr = initializer,
            dynamic_expr = DynamicCommentHandler(comments = initializer, side_effect_values = self.side_effect_values),
        ) if (initializer := expr.get("initializer", None)) is not None else None

        # 初期化式で宣言される変数 (宣言順)。初期化の結果を条件式に引き継ぐため、副作用値を条件式と共有する
        self.var_initializer: list[ForVarInitializerStatus] = [
            ForVarInitializerStatus(
                var_info = var_info,
                dynamic_var_node = create_dynamic_var_node(var_info["var_node"], self.side_effect_values),
                is_acquired = False
            )
            for var_info in expr.get("var_initializer", [])
        ]
        # アイテム(初期化式で宣言される変数)の取得を間違えた回数 (ヒントを出すために数える)
        self.var_acquisition_error_count = 0
        # 直近の更新式による、初期化式で宣言された変数の更新後の値と部分計算のコメント ((変数名, 宣言行) → (値, コメント))
        self.declared_var_change_results: dict[tuple[str, int], tuple[str, str | None]] = {}

        self.condition = ForConditionStatus(
            expr = expr["condition"],
            dynamic_expr = DynamicCommentHandler(
                comments = condition,
                side_effect_values = self.side_effect_values
            ) if len(condition := expr["condition"]) else None,
            result = None,
            is_check_completed = False
        )

        self.change = ForChangeStatus(
            expr = change,
            # 一回目のループ直前には変更式に到達することはないのでDynamicCommentHandlerは生成しない
            dynamic_expr = None
        ) if (change := expr.get("change", None)) is not None else None

        self.is_first_arrival = True

    def analyze_comment(self, frame: lldb.SBFrame):
        # is_firstがTrue = まだ初期化が済んでいない
        if self.is_first_arrival:
            # 初期化部があるならその解析を行う
            if self.initializer is not None:
                if len(self.var_initializer):
                    sys.exit("variable initializer cannot be mixed with normal initializer")

                dynamic_comment_handler = self.initializer["dynamic_expr"]
                if (dynamic_comment_handler.set_expr_comments(frame)):
                    return

                self.commit_side_effect_values(dynamic_comment_handler)
            elif not self.analyze_var_initializer(frame):
                return

            if not self.analyze_condition(frame):
                return

            self.is_first_arrival = False
        else:
            if self.initializer is not None or self.is_waiting_for_var_acquisition():
                sys.exit("initializer or var_initializer have to be already done")

            if self.change is not None:
                # 戻ってきた直後には更新式がないので生成する
                if self.change["dynamic_expr"] is None:
                    self.change["dynamic_expr"] = DynamicCommentHandler(comments = self.change["expr"], side_effect_values = self.side_effect_values)

                dynamic_comment_handler = self.change["dynamic_expr"]
                if dynamic_comment_handler.set_expr_comments(frame):
                    return

                self.commit_side_effect_values(dynamic_comment_handler)

                self.record_declared_var_change_results(frame)

            self.analyze_condition(frame)

    # 条件式を解析する (関数の解析待ちで中断した場合はFalse)
    def analyze_condition(self, frame: lldb.SBFrame) -> bool:
        if (dynamic_comment_handler := self.condition["dynamic_expr"]):
            if dynamic_comment_handler.set_expr_comments(frame):
                return False

            self.condition["result"] = dynamic_comment_handler.get_result_in_bool(frame)
        # (else) 条件がない = 常に条件がTrue → 解析しない
        else:
            self.condition["result"] = True
        return True

    # 計算式の副作用で変わった値を確定する
    @staticmethod
    def commit_side_effect_values(dynamic_comment_handler: DynamicCommentHandler):
        for value in dynamic_comment_handler.side_effect_values.values():
            value["current_value_str"] = value["result_value_str"]
            value["result_value_str"] = None

    # 初期化式で宣言される変数の初期値を解析し、その値を条件式の解析に引き継ぐ (関数の解析待ちで中断した場合はFalse)
    # 最初の到達時は初期化前に止まっていて変数は不定値を持つので、初期値を副作用値として登録しないと条件式を不定値で解析してしまう
    def analyze_var_initializer(self, frame: lldb.SBFrame) -> bool:
        for var_status in self.var_initializer:
            var_node = var_status["dynamic_var_node"]
            if var_node["is_analysis_completed"]:
                continue

            if (dynamic_comment_handler := var_node["comments"]) is not None:
                if dynamic_comment_handler.set_expr_comments(frame):
                    return False

                # 前の変数の初期化で確定済みの値(result_value_strがNone)まで上書きしないように、本初期化式で変わった値だけを確定する
                for value in self.side_effect_values.values():
                    if value["result_value_str"] is not None:
                        value["current_value_str"] = value["result_value_str"]
                        value["result_value_str"] = None

                if var_node["initialized"] and (initial_value := dynamic_comment_handler.get_result_by_id()) is not None:
                    self.register_initial_value(frame, var_status["var_info"], initial_value)

            var_node["is_analysis_completed"] = True

        return True

    # 初期化式で宣言される変数のアドレス (side_effect_valuesのキー) を取得する (for文の行で止まっている間はスコープ内にある)
    def get_declared_var_side_effect_key(self, frame: lldb.SBFrame, var_info: VarInfo) -> str:
        name, line = var_info["var_node"]["name"], var_info["start"]
        # 外側の同名の変数と区別するため、宣言行も照合する
        for var in frame.GetVariables(False, True, False, True):
            if get_sb_value_name(var) != name or int(var.GetDeclaration().GetLine()) != line:
                continue

            if (load_address := var.GetLoadAddress()) == lldb.LLDB_INVALID_ADDRESS:
                sys.exit(f"address of variable {name} declared in for statement initializer of line {line} is not found")

            return hex(load_address)

        sys.exit(f"variable {name} declared in for statement initializer of line {line} is not found in the current scope")

    def register_initial_value(self, frame: lldb.SBFrame, var_info: VarInfo, initial_value: str):
        key = self.get_declared_var_side_effect_key(frame, var_info)
        self.side_effect_values[key] = SideEffectValue(current_value_str = initial_value, result_value_str = None, comment = None)

    # 更新式で値が変わる、初期化式で宣言された変数の更新後の値とその部分計算のコメントを記録する
    # ループを抜ける場合、更新式の実行後には変数がスコープ外になってLLDBの追跡で値の変化を検知できないので、スコープ内にある実行前に求めておく
    def record_declared_var_change_results(self, frame: lldb.SBFrame):
        self.declared_var_change_results = {}

        for var_status in self.var_initializer:
            var_info = var_status["var_info"]
            if (side_effect_value := self.side_effect_values.get(self.get_declared_var_side_effect_key(frame, var_info))) is None:
                continue

            # 副作用値は "1 + 1" のような計算式の文字列なので、変数の型に変換して評価する
            if (value := evaluate_expression(frame, f"({var_info['var_node']['type']})({side_effect_value['current_value_str']})")) is None:
                sys.exit(f"value of variable {var_info['var_node']['name']} after the change expression of for statement in line {self.line} cannot be evaluated")

            self.declared_var_change_results[(var_info["var_node"]["name"], var_info["start"])] = (value, side_effect_value["comment"])

    def is_waiting_for_var_acquisition(self) -> bool:
        return any(not var_status["is_acquired"] for var_status in self.var_initializer)

    def get_var_to_acquire(self) -> ForVarInitializerStatus | None:
        return next((var_status for var_status in self.var_initializer if not var_status["is_acquired"]), None)

    def get_declared_var_keys(self) -> list[tuple[str, int]]:
        return [(var_status["var_info"]["var_node"]["name"], var_status["var_info"]["start"]) for var_status in self.var_initializer]

    def get_next_function(self) -> tuple[DynamicCommentHandler, int]:
        if (var_status := self.get_var_to_acquire()) is not None:
            if (dynamic_comment_handler := var_status["dynamic_var_node"]["comments"]) is None:
                return None
        elif self.initializer is not None:
            dynamic_comment_handler = self.initializer["dynamic_expr"]
        elif self.change is not None and self.change["dynamic_expr"] is not None:
            dynamic_comment_handler = self.change["dynamic_expr"]
        elif (dynamic_comment_handler := self.condition["dynamic_expr"]) is not None:
            pass
        else:
            return None

        return dynamic_comment_handler, 0

    def get_side_effect_values(self):
        return self.side_effect_values

    def get_skipped_functions_of_var(self, var_status: ForVarInitializerStatus) -> list[list[str]]:
        if (dynamic_comment_handler := var_status["dynamic_var_node"]["comments"]) is None:
            return [[]]
        return [dynamic_comment_handler.skipped_function_list]

    def get_skipped_functions(self):
        if (var_status := self.get_var_to_acquire()) is not None:
            return self.get_skipped_functions_of_var(var_status)
        elif self.initializer is not None:
            return [self.initializer["dynamic_expr"].skipped_function_list]
        elif self.change is not None and self.change["dynamic_expr"] is not None:
            return [self.change["dynamic_expr"].skipped_function_list]
        elif (dynamic_comment_handler := self.condition["dynamic_expr"]) is not None:
            return [dynamic_comment_handler.skipped_function_list]
        else:
            return None

    def check_status(self, send_event: Debugger2GameEvent, execution_info: ForExecutionInfo):
        if execution_info["type"] == "for":
            if self.initializer is not None or self.is_waiting_for_var_acquisition():
                return "incorrect"

            if self.change is not None and self.change["dynamic_expr"] is not None:
                return "incorrect"

            if (result := self.condition["result"]) is None:
                return "next_function"

            if result is not execution_info["condition"]:
                return "incorrect"

            self.condition["is_check_completed"] = True

            if (dynamic_comment_handler := self.condition["dynamic_expr"]):
                execution_str = dynamic_comment_handler.get_str_of_analyzed_comments()
            else:
                execution_str = "no condition expression" if self.is_english else "条件式がない"
            result_str = f"so, the condition is {'True' if result else 'False'}" if self.is_english else f"ゆえに、{'真' if result else '偽'}です"
        elif execution_info["type"] == "for_initializer":
            if self.initializer is None:
                return "incorrect"

            if self.initializer["dynamic_expr"].current_function_comment is not None:
                return "next_function"

            # 初期化時(結果がNoneでない場合)はそのコメント(result)を取得する
            execution_str = self.initializer["dynamic_expr"].get_str_of_analyzed_comments()
            result_str = None

            self.initializer = None
        elif execution_info["type"] == "for_change":
            if self.change is None:
                return "incorrect"

            if (dynamic_comment_handler := self.change["dynamic_expr"]) is None:
                return "incorrect"

            if dynamic_comment_handler.current_function_comment is not None:
                return "next_function"

            # 変更式があるならその内容を登録する
            execution_str = dynamic_comment_handler.get_str_of_analyzed_comments()
            result_str = None

            self.change["dynamic_expr"] = None
        else:
            return "incorrect"

        send_event["analyzed_comments"] = AnalyzedComments(
            type = execution_info["type"],
            line = self.line,
            comments = [ExecutionAndResult(execution = execution_str, result = result_str)]
        )

        return "correct"

    def check_expr_automatically(self):
        if self.initializer is not None:
            if self.initializer["dynamic_expr"].current_function_comment is not None:
                return "next_function"

            # 手動の確認(check_status)と同様に初期化式の確認を完了させる (残したままだと次も初期化式と判定され、条件式の確認に進めない)
            self.initializer = None
            return "progress"

        # スキップ中はアイテムを取得させないので、関数の解析待ちでなければ取得済みとみなす (スキップ中の通常の変数宣言と同様)
        if (var_status := self.get_var_to_acquire()) is not None:
            if (dynamic_comment_handler := var_status["dynamic_var_node"]["comments"]) is not None and dynamic_comment_handler.current_function_comment is not None:
                return "next_function"

            for var_status in self.var_initializer:
                var_status["is_acquired"] = True
            return "progress"

        if self.change and (dynamic_comment_handler := self.change["dynamic_expr"]) is not None:
            if dynamic_comment_handler.current_function_comment is not None:
                return "next_function"

            self.change["dynamic_expr"] = None
            return "progress"

        if (result := self.condition["result"]) is None:
            return "next_function"

        self.condition["is_check_completed"] = True

        return "progress" if result else "end"

    def get_analyzed_comments(self):
        if self.initializer is not None:
            return AnalyzedComments(
                type = "for_initializer",
                line = self.line,
                comments = [ExecutionAndResult(execution = self.initializer["dynamic_expr"].get_str_of_analyzed_comments(False), result = None)]
            )
        # アイテム取得待ちの間の誤ったアクションには、check_item_eventが(通常の変数宣言と同様に)解説なしでngを送る
        elif self.is_waiting_for_var_acquisition():
            return None

        if self.change and (dynamic_comment_handler := self.change["dynamic_expr"]) is not None:
            return AnalyzedComments(
                type = "for_change",
                line = self.line,
                comments = [ExecutionAndResult(execution = dynamic_comment_handler.get_str_of_analyzed_comments(False), result = None)]
            )

        result = self.condition["result"]

        return AnalyzedComments(
            type = "for",
            line = self.line,
            comments = [
                ExecutionAndResult(
                    execution = dynamic_comment_handler.get_str_of_analyzed_comments(result is not None),
                    result = (
                        (f"so, the condition is {'True' if result else 'False'}" if self.is_english else f"ゆえに、{'真' if result else '偽'}です")
                        if result is not None else
                        "???"
                    )
                )
            ]
        ) if (dynamic_comment_handler := self.condition["dynamic_expr"]) else None

    # check_statusなどと同じ順 (初期化式の変数の取得 → 初期化式 → 更新式 → 条件式) で、次に確認すべきものを返す
    def get_next_action_hint(self):
        if (var_status := self.get_var_to_acquire()) is not None:
            var_info = var_status["var_info"]
            return NextActionHint(kind = "item", item = ItemInfo(name = var_info["var_node"]["name"], line = var_info["start"]))

        if self.initializer is not None:
            return NextActionHint(kind = "execution", type = "for_initializer", line = self.line)

        if self.change is not None and self.change["dynamic_expr"] is not None:
            return NextActionHint(kind = "execution", type = "for_change", line = self.line)

        hint = NextActionHint(kind = "execution", type = "for", line = self.line)
        if (result := self.condition["result"]) is not None:
            hint["result"] = result
        return hint

class ForInitializerStatus(TypedDict):
    expr: list[Comment]
    dynamic_expr: DynamicCommentHandler

class ForVarInitializerStatus(TypedDict):
    var_info: VarInfo
    dynamic_var_node: DynamicVarNode
    is_acquired: bool

class ForConditionStatus(TypedDict):
    expr: list[Comment]
    dynamic_expr: DynamicCommentHandler | None
    result: bool | None
    is_check_completed: bool

class ForChangeStatus(TypedDict):
    expr: list[Comment]
    dynamic_expr: DynamicCommentHandler | None


class SwitchStatusHandler(DynamicNonVarStatusHandler):
    def __init__(self, line: int, expr: SwitchConditionComment, is_english: bool):
        super().__init__(line, is_english)
        self.condition = expr["condition"]

        self.dynamic_condition = DynamicCommentHandler(comments = expr["condition"])
        self.condition_result: str | None = None
        self.case_expr_list_by_index = [
            [
                CaseStatus(
                    case_expr = case_expr["comments"],
                    dynamic_case_expr = DynamicCommentHandler(comments = case_expr["comments"]),
                    result = None,
                    line = case_expr["line"]
                )
                for case_expr in case_expr_list
            ] for case_expr_list in expr["case_exprs"]
        ]
        self.matched_case: tuple[int, int, str] | None = None
        self.default_index = expr.get("default_index", None)
        self.default_line = expr.get("default_line", None)

    def analyze_comment(self, frame: lldb.SBFrame):
        # matched_caseがNoneではない = 何らかのcaseが条件式の値と合致したことが確認済み = ラベル式の値の計算は終了済み
        if self.matched_case is not None:
            return

        # resultがNone = 条件文の計算処理は完了していない → その処理を実行しにいく
        if self.condition_result is None:
            dynamic_comment_handler = self.dynamic_condition
            if dynamic_comment_handler.set_expr_comments(frame):
                return

            if (result := dynamic_comment_handler.result_by_id[-1]) is None:
                sys.exit("error in result of switch condition")

            self.condition_result = result

        for i, case_expr_list in enumerate(self.case_expr_list_by_index):
            for case_expr in case_expr_list:
                if case_expr["result"] is not None:
                    continue

                if case_expr["dynamic_case_expr"].set_expr_comments(frame):
                    sys.exit("expression of case value cannot have any functions")

                if (result := case_expr["dynamic_case_expr"].result_by_id[-1]) is None:
                    sys.exit("error in result of case expression")

                case_expr["result"] = result

                if self.condition_result == result and result is not None:
                    self.matched_case = (i, case_expr["line"], result)
                    return

    def get_next_function(self) -> tuple[DynamicCommentHandler, int]:
        return self.dynamic_condition, 0

    def get_side_effect_values(self):
        return self.dynamic_condition.side_effect_values

    def get_skipped_functions(self):
        return [self.dynamic_condition.skipped_function_list]

    def check_status(self, send_event: Debugger2GameEvent, execution_info: SwitchCaseExecutionInfo):
        if self.dynamic_condition.current_function_comment is not None:
            return "next_function"

        if execution_info["true_case_index"] == -1:
            # どこかしらの条件がTrue → 間違った条件を選んでいる
            if self.matched_case is not None:
                return "incorrect"

            if self.default_index is not None:
                return "incorrect"

            result_str = "so, any case labels were not matched" if self.is_english else "ゆえに、どのcaseにも合致しませんでした"
        else:
            if self.matched_case is None:
                if execution_info["true_case_index"] != self.default_index:
                    return "incorrect"

                result_str = "so, default label is matched" if self.is_english else "ゆえに、defaultに合致しました"
            else:
                case_index, line, result = self.matched_case
                if execution_info["true_case_index"] != case_index:
                    return "incorrect"

                result_str = f"so, case label of line {line} (value = {result}) was matched" if self.is_english else f"ゆえに、{line}行のcase (値は{result}) に合致しました"

        send_event["analyzed_comments"] = AnalyzedComments(
            type = "switch",
            line = self.line,
            comments = [ExecutionAndResult(execution = self.dynamic_condition.get_str_of_analyzed_comments(), result = result_str)]
        )

        return "correct"

    def check_expr_automatically(self):
        if self.dynamic_condition.current_function_comment is not None:
            return "next_function"

        # defaultラベルがある場合、何かしらのmatched_caseを取得できている
        if self.default_index is not None and self.matched_case is not None:
            return "end"

        # defaultラベルがない場合、matched_caseが取得できている可能性、できていない可能性、どちらもある
        if self.default_index is None:
            return "end"

        sys.exit("all case exprs of switch statement have to be calculated at once")

    def is_waiting_for_function(self):
        return self.dynamic_condition.current_function_comment is not None

    # 合致したグループの先頭ラベルの行を返す (defaultがなく、どのcaseにも合致しない場合はNone)
    def get_matched_group_line(self) -> int | None:
        if self.matched_case is not None:
            group_index = self.matched_case[0]
        elif self.default_index is not None:
            group_index = self.default_index
        else:
            return None

        label_lines = [case_expr["line"] for case_expr in self.case_expr_list_by_index[group_index]]
        if group_index == self.default_index:
            if self.default_line is None:
                sys.exit("line of default label is not found")
            label_lines.append(self.default_line)

        return min(label_lines)

    def get_analyzed_comments(self):
        if self.dynamic_condition.current_function_comment is not None:
            execution_str = self.dynamic_condition.get_str_of_analyzed_comments(False)
            result_str = "???"
        else:
            execution_str = self.dynamic_condition.get_str_of_analyzed_comments()
            if self.matched_case is None:
                result_str = "so, any case labels are not matched" if self.is_english else "ゆえに、どのcaseにも合致しません"
            else:
                _, line, result = self.matched_case
                result_str = f"so, case label of line {line} (value = {result}) is being matched" if self.is_english else f"ゆえに、{line}行のcase (値は{result}) に合致します"

        return AnalyzedComments(type = "switch", line = self.line, comments = [ExecutionAndResult(execution = execution_str, result = result_str)])

    def get_next_action_hint(self):
        hint = NextActionHint(kind = "execution", type = "switch", line = self.line)
        if self.dynamic_condition.current_function_comment is not None:
            return hint

        # check_statusと同じく、合致したcase → default → どれにも合致しない(-1)の順
        if self.matched_case is not None:
            hint["result"] = self.matched_case[0]
        elif self.default_index is not None:
            hint["result"] = self.default_index
        else:
            hint["result"] = -1
        return hint

class CaseStatus(TypedDict):
    case_expr: list[Comment]
    dynamic_case_expr: DynamicCommentHandler
    result: str | None
    line: int


class ControlFlowStatusHandler(DynamicNonVarStatusHandler):
    def __init__(self, line: int, type: Literal["break", "continue"], condition_line: int, is_english: bool):
        super().__init__(line, is_english)
        self.type = type
        self.condition_line = condition_line

    def check_status(self, send_event: Debugger2GameEvent):
        # lineがあっている時点で正しい → 正しいcontinueまたはbreakを選んでいる
        send_event["analyzed_comments"] = None
        return "correct"

    def get_next_action_hint(self):
        return NextActionHint(kind = "execution", type = self.type, line = self.line)


class ExpressionStatusHandler(DynamicNonVarStatusHandler):
    def __init__(self, line: int, expr: list[Comment], is_english: bool):
        super().__init__(line, is_english)
        self.dynamic_expr = DynamicCommentHandler(comments = expr)

    def analyze_comment(self, frame: lldb.SBFrame):
        if self.dynamic_expr.result_by_id[-1] is not None:
            return

        self.dynamic_expr.set_expr_comments(frame)

    def get_next_function(self) -> tuple[DynamicCommentHandler, int]:
        return self.dynamic_expr, 0

    def get_skipped_functions(self):
        return [self.dynamic_expr.skipped_function_list]

    def get_side_effect_values(self):
        return self.dynamic_expr.side_effect_values

    def check_expr(self, send_event: Debugger2GameEvent):
        # 計算式を解析し終わっている → 次のアクションに進める → 計算式の結果を取得する
        if self.dynamic_expr.current_function_comment is not None:
            return "next_function"

        send_event["analyzed_comments"] = AnalyzedComments(
            type = "expression",
            line = self.line,
            comments = [ExecutionAndResult(execution = self.dynamic_expr.get_str_of_analyzed_comments(), result = None)]
        )

        return "correct"

    def check_expr_automatically(self):
        if self.dynamic_expr.current_function_comment is not None:
            return "next_function"

        return "end"

    def get_analyzed_comments(self):
        return AnalyzedComments(
            type = "expression",
            line = self.line,
            comments = [
                ExecutionAndResult(
                    execution = self.dynamic_expr.get_str_of_analyzed_comments(self.dynamic_expr.current_function_comment is None),
                    result = None
                )
            ]
        )

    def get_next_action_hint(self):
        return NextActionHint(kind = "execution", type = "expression", line = self.line)


class ReturnStatusHandler(DynamicNonVarStatusHandler):
    # void関数は戻り値を取得できないので、関数の終了後はこの値を戻り値として扱う (呼び出し元の計算式の解析結果にも使われる)
    VOID_RESULT = "void"

    def __init__(self, line: int, expr: list[Comment], thread: lldb.SBThread, is_english: bool, is_void: bool = False):
        super().__init__(line, is_english)
        self.dynamic_expr = DynamicCommentHandler(comments = expr)
        self.result: str | None = None
        self.thread = thread
        self.is_void = is_void

    def get_void_execution_and_result(self):
        return ExecutionAndResult(
            execution = "return (no return value)" if self.is_english else "return (戻り値なし)",
            result = "so, end the function and go back to the caller" if self.is_english else "ゆえに、関数を終了して呼び出し元に戻ります"
        )

    def analyze_comment(self, frame: lldb.SBFrame):
        # void関数の終了は解析する計算式がない (mainはvoidにできないので、ここに来ることはない)
        if self.is_void:
            return

        if self.dynamic_expr.set_expr_comments(frame) is not None:
            return

        # これで取得するのか?
        if (result := get_value_wrapper(self.thread.GetStopReturnValue())) is None:
            return

        self.result = result

    def get_next_function(self) -> tuple[DynamicCommentHandler, int]:
        return self.dynamic_expr, 0

    def get_side_effect_values(self):
        return self.dynamic_expr.side_effect_values

    def get_skipped_functions(self):
        return [self.dynamic_expr.skipped_function_list]

    def check_status(self, send_event: Debugger2GameEvent):
        # 計算式の解析が終わっている → 次のアクションに進める → 計算式の結果を取得する
        if (result := self.result) is None:
            return "next_function"

        send_event["analyzed_comments"] = AnalyzedComments(
            type = "return",
            line = self.line,
            comments = [
                self.get_void_execution_and_result()
                if self.is_void else
                ExecutionAndResult(
                    execution = self.dynamic_expr.get_str_of_analyzed_comments(),
                    result = f"so, got return value {result}" if self.is_english else f"ゆえに、戻り値 {result} を取得しました"
                )
            ]
        )

        return "correct"

    def check_expr_automatically(self):
        if self.result is None:
            return "next_function"

        return "end"

    # return文の解析が終了する見込みがあるならStepOutして戻り値を取得する
    def analyze_comment_before_end_of_program(self, frame: lldb.SBFrame, thread: lldb.SBThread):
        # void関数は解析する計算式も戻り値もないので、関数を抜けるだけにする
        # (return;の後にLLDBは閉じ波括弧の行でも止まるが、StepOutするのでその行は解析されない)
        if self.is_void:
            thread.StepOut()
            self.result = self.VOID_RESULT
            return True

        if self.dynamic_expr.set_expr_comments(frame) is not None:
            thread.StepInto()
            return False

        thread.StepOut()

        if (result := get_value_wrapper(self.thread.GetStopReturnValue())) is None:
            return True

        self.result = result
        return True

    def get_analyzed_comments(self):
        result = self.result

        if self.is_void:
            return AnalyzedComments(type = "return", line = self.line, comments = [self.get_void_execution_and_result()])

        if result is not None:
            execution_str = self.dynamic_expr.get_str_of_analyzed_comments()
            result_str = f"so, get return value {result}" if self.is_english else f"ゆえに、戻り値 {result} を取得します"
        else:
            execution_str = self.dynamic_expr.get_str_of_analyzed_comments(False)
            result_str = "???"

        return AnalyzedComments(type = "return", line = self.line, comments = [ExecutionAndResult(execution = execution_str, result = result_str)])

    def get_next_action_hint(self):
        return NextActionHint(kind = "execution", type = "return", line = self.line)


class SideEffectValue(TypedDict):
    current_value_str: str
    result_value_str: str | None
    # 副作用演算子の部分計算のコメント (例: a = b + 1 の解析済みコメント)
    comment: str | None
# endregion

def handle_client(conn: socket.socket, addr: tuple[str, int]) -> None:
    # エラーハンドリング (ログは、クラスの定義時ではなく捕捉したときに出す)
    class ProgramFinished(Exception):
        pass

    class RollBack(Exception):
        pass

    class NoConnection(Exception):
        pass

    class VarPreviousValue:
        def __init__(self, value: int | float | str | None, address: int | None):
            self.value = value
            self.address = hex(address) if address is not None else None
            self.children: dict[str, VarPreviousValue] = {}  # 配列の添字や構造体のメンバ
            self.pointee_values: PointeeValues | None = None  # ポインタの場合の、指す先の配列などの値の並び
            # pointee_values を読んだときの、ポインタの値と、指す先の範囲 (先頭と末尾の次のアドレス)
            self.pointee_location: tuple[int, tuple[int, int]] | None = None

        def update_value(self, value: int | float | str | None, address: int | None):
            """LLDBのSBValueから最新値を更新"""
            self.value = value
            self.address = hex(address) if address is not None else None

    class VarsTracker:
        def __init__(self):
            # プログラムのグローバル変数名 (初回にシンボルを走査して求め、巻き戻し後も同じバイナリなので使い回す)
            self.gvar_names: list[str] | None = None
            self.reset_state()

        def reset_state(self):
            self.previous_values: list[dict[tuple[str, int], VarPreviousValue]] = []
            self.global_previous_values: dict[tuple[str, int], VarPreviousValue] = {}
            self.vars_changed: dict[tuple[str, int], list[tuple[str, ...]]] = {}
            self.vars_unchanged: list[tuple[tuple[str, int], tuple[str, ...]]] = []
            self.vars_unchanged_count = 0
            self.vars_declared: list[dict[tuple[str, int], VariableValueWComment]] = []
            self.vars_removed: set[tuple[str, int]] = set()
            self.frames: list[str] = ['start']
            # ポインタの参照先としてたどっている途中の構造体 ((型名, アドレス))
            self.records_being_tracked: set[tuple[str, int]] = set()
            self.declared_variables_by_line: dict[str, list[VarInfo]] = {}
            self.dynamic_variable_info_by_line: dict[str, list[DynamicVarInfo]] = {}
            # マップデータに登録されているグローバル変数の構造と型 ((変数名, 宣言行) → VarNode)
            self.global_var_nodes: dict[tuple[str, int], VarNode] = {}
            # malloc などで確保しているメモリ (先頭のアドレス → バイト数)
            self.allocations: dict[int, int] = {}
            # 今止まっている所で、メモリ上にある変数の範囲 (ポインタがあったときに初めて調べる)
            self.objects_in_memory: list[tuple[int, int, lldb.SBType]] | None = None
            self.read_pointee_count = 0
            # 関数から戻った時に検知した呼び出し元の変数の変化 (((変数名, 宣言行), パス) → 変化させた関数名のリスト)
            # 戻った時点の応答は呼び出し先の行に対するものなので、呼び出し行の完遂の応答で送るまで保持する
            self.vars_changed_by_call: dict[tuple[tuple[str, int], tuple[str, ...]], list[str]] = {}
            # vars_changed_by_callを記録した呼び出し元のフレーム数
            self.vars_changed_by_call_frame_num: int | None = None

            self.track_gvar()

        def track_gvar(self):
            # 1行進むごとの追跡の初めに呼ばれるので、前の行で調べた変数の範囲をここで捨てる
            self.objects_in_memory = None
            self.read_pointee_count = 0

            # 全モジュールのシンボルの走査は1回数十msかかるので、毎ステップは行わない
            if self.gvar_names is None:
                self.gvar_names = []
                for module in target.module_iter():
                    for sym in module:
                        if sym.GetType() != lldb.eSymbolTypeData:  # データシンボル（変数)
                            continue

                        if (name := sym.GetName()) and target.FindFirstGlobalVariable(name).IsValid():
                            self.gvar_names.append(name)

            gvars = [var for name in self.gvar_names if (var := target.FindFirstGlobalVariable(name)).IsValid()]
            self.track_var(gvars, self.global_previous_values, is_local=False)

        def start_tracking(self, frame: lldb.SBFrame):
            current_frames = [thread.GetFrameAtIndex(i).GetFunctionName() for i in range(thread.GetNumFrames())]

            # 関数から戻ってきた場合の、直接呼び出していた関数名
            returned_func_name: str | None = None

            # 何かしらの関数に遷移したとき
            if len(current_frames) > len(self.frames):
                self.previous_values.append({})
                self.vars_declared.append({})
                self.frames = current_frames
            # 何かしらの関数から戻ってきたとき
            elif len(current_frames) < len(self.frames):
                # framesは最も内側の関数が先頭なので、戻った先(呼び出し元)の直前にあるのが直接呼び出した関数
                returned_func_name = self.frames[len(self.frames) - len(current_frames) - 1]
                self.previous_values.pop(-1)
                self.vars_declared.pop(-1)
                self.frames = current_frames

            self.vars_changed = {}
            self.vars_unchanged = []
            self.vars_unchanged_count = 0

            self.track_gvar()

            # GetVariablesはファイルスコープの静的変数(グローバル変数)も返すが、それらはtrack_gvarで追跡済みなので除く (二重に追跡すると子要素の変化が重複して登録される)
            self.track_var(
                [
                    var
                    for var in frame.GetVariables(True, True, True, True)
                    if (get_sb_value_name(var), int(var.GetDeclaration().GetLine())) not in self.global_previous_values
                ],
                self.previous_values[-1]
            )

            if returned_func_name is not None:
                self.record_vars_changed_by_call(returned_func_name, len(current_frames))

            self.analyze_var_nodes(str(frame.GetLineEntry().GetLine()), frame)

        # 関数から戻った直後に検知した呼び出し元のローカル変数の変化を、その関数による変化として記録する
        # (ポインタ引数経由の変更などは、呼び出し元の変数を追跡する時点でまとめて検知される)
        def record_vars_changed_by_call(self, func_name: str, frame_num: int):
            # 別の呼び出し元で記録したもの(スキップした関数内の呼び出しなど、完遂の応答を送らなかったもの)は破棄する
            if self.vars_changed_by_call_frame_num != frame_num:
                self.vars_changed_by_call = {}
                self.vars_changed_by_call_frame_num = frame_num

            for var_name, paths in self.vars_changed.items():
                # グローバル変数の変化は呼び出し先の各行の応答で送り済み
                if var_name in self.global_previous_values:
                    continue
                for path in paths:
                    func_names = self.vars_changed_by_call.setdefault((var_name, path), [])
                    if func_name not in func_names:
                        func_names.append(func_name)

        # 変数宣言リストの中から次に宣言される変数を取得して、その計算式の内容を解析する
        def analyze_var_nodes(self, line_number: str, frame: lldb.SBFrame):
            # ここで次の計算式で参照される変数の値を取得する
            if line_number not in self.declared_variables_by_line:
                return

            if len(dynamic_variable_info_list := self.dynamic_variable_info_by_line.pop(line_number, [])) == 0:
                side_effect_values = {}

                dynamic_variable_info_list.extend(
                    [
                        DynamicVarInfo(
                            dynamic_var_node = self.transform_2_dynamic_var_node(var_info["var_node"], side_effect_values),
                            start = var_info["start"],
                            end = var_info["end"],
                            skipped_function_list = [],
                            current_comment = None,
                            side_effect_values = side_effect_values
                        )
                        for var_info in self.declared_variables_by_line[line_number]
                    ]
                )

            for dynamic_variable_info in dynamic_variable_info_list:
                dynamic_variable_info["current_comment_w_index"] = None
                dynamic_variable_info["skipped_function_list"] = []

                if (dynamic_comment_handler_w_index := self.analyze_var_expr_comments(dynamic_variable_info["dynamic_var_node"], dynamic_variable_info["skipped_function_list"], frame)) is None:
                    continue
                dynamic_variable_info["current_comment_w_index"] = dynamic_comment_handler_w_index
                break

            self.dynamic_variable_info_by_line[line_number] = dynamic_variable_info_list

        def transform_2_dynamic_var_node(self, var_node: VarNode, side_effect_values: dict[str, SideEffectValue]):
            return DynamicVarNode(
                name = var_node["name"],
                type = var_node["type"],
                children = [self.transform_2_dynamic_var_node(child_var_node, side_effect_values) for child_var_node in var_node["children"]],
                comments = DynamicCommentHandler(
                    comments = var_node["comments"],
                    side_effect_values = side_effect_values
                ) if len(var_node["comments"]) != 0 else None,
                initialized = var_node["initialized"],
                is_analysis_completed = False
            )

        def analyze_var_expr_comments(self, var_node: DynamicVarNode, skipped_function_list_by_part: list[list[str]], frame: lldb.SBFrame) -> tuple[DynamicCommentHandler, int] | None:
            # コメントの解析が終了している階層はset_expr_commentsすることなく次の階層に遷移する
            if var_node["is_analysis_completed"]:
                skipped_function_list_by_part.append([])
            else:
                if (current_dynamic_comment_handler := var_node["comments"]) is not None:
                    dynamic_comment_handler = self.set_expr_comments(current_dynamic_comment_handler, frame)

                    skipped_function_list_by_part.append(current_dynamic_comment_handler.skipped_function_list)

                    if dynamic_comment_handler is not None:
                        return (dynamic_comment_handler, len(skipped_function_list_by_part)-1)

                    var_node["is_analysis_completed"] = True
                    for value in current_dynamic_comment_handler.side_effect_values.values():
                        value["current_value_str"] = value["result_value_str"]
                        value["result_value_str"] = None
                else:
                    var_node["is_analysis_completed"] = True

            for child_var_node in var_node["children"]:
                if (dynamic_comment_handler_w_index := self.analyze_var_expr_comments(child_var_node, skipped_function_list_by_part, frame)):
                    return dynamic_comment_handler_w_index

            return None

        # 解析した結果がTrueなら、その部分の計算式の解析は全て終了したことになる
        def set_expr_comments(self, dynamic_comment_handler: DynamicCommentHandler, frame: lldb.SBFrame):
            return dynamic_comment_handler.set_expr_comments(frame)

        def get_objects_in_memory(self) -> list[tuple[int, int, lldb.SBType]]:
            """呼び出し元を含む全ての関数のローカル変数と、グローバル変数の範囲 (先頭のアドレス、バイト数、型)"""
            if self.objects_in_memory is None:
                variables = [
                    var
                    for i in range(thread.GetNumFrames())
                    if (frame := thread.GetFrameAtIndex(i)).GetLineEntry().IsValid()
                    for var in frame.GetVariables(True, True, True, True)
                ]
                variables.extend(target.FindFirstGlobalVariable(name) for name in self.gvar_names or [])
                self.objects_in_memory = [
                    (address, var.GetByteSize(), get_sb_value_type(var))
                    for var in variables
                    if var.IsValid() and (address := get_var_address(var)) is not None
                ]
            return self.objects_in_memory

        def find_pointee_range(self, address: int, element_size: int, pointer: VarPreviousValue) -> tuple[int, int] | None:
            """address を含む配列・変数・確保したメモリの範囲 (先頭と末尾の次のアドレス)。分からなければ None"""
            # p++ などで配列の端の1つ外に出たら、そこにたまたま並ぶ別の変数ではなく、元の配列の範囲を使う
            if pointer.pointee_location is not None:
                previous_address, (start, end) = pointer.pointee_location
                is_just_outside = address in (start - element_size, end)
                if is_just_outside and abs(address - previous_address) in (0, element_size) and end - start > element_size:
                    return start, end

            for start, size, sb_type in self.get_objects_in_memory():
                if start <= address < start + size:
                    start, size = find_scalars_range(sb_type, start, size, address)
                    return start, start + size

            for start, size in self.allocations.items():
                if start <= address < start + size:
                    return start, start + size

            return None

        def track_pointee_values(self, type_name: str, pointee_type: lldb.SBType, address: int, pointer: VarPreviousValue):
            """ポインタの指す先の配列などの値を、今止まっている行で全て読んでおく

            1行進むと前の値は読めなくなるので、プレイヤーが見ようとしたときに読むのではなく、行ごとに読んで応答に含める
            """
            # NULL など、読めない所を指している
            if pointer.children['*'].value is None:
                pointer.pointee_values = None
                pointer.pointee_location = None
                return

            if (element_size := pointee_type.GetByteSize()) == 0:
                sys.exit(f"element size of {type_name} is not found")

            pointee_range = self.find_pointee_range(address, element_size, pointer)
            pointer.pointee_location = (address, pointee_range) if pointee_range is not None else None

            # first, last: 読む要素の、ポインタから数えたオフセットの範囲 (last は含まない)
            more_before = more_after = 0
            if pointee_range is None:
                first, last = -min(UNKNOWN_POINTEE_OFFSET, address // element_size), UNKNOWN_POINTEE_OFFSET + 1
            else:
                range_first, range_last = -((address - pointee_range[0]) // element_size), (pointee_range[1] - address) // element_size
                limit = MAX_POINTEE_VALUES if self.read_pointee_count < MAX_POINTEE_VALUES_PER_STEP else UNKNOWN_POINTEE_OFFSET * 2
                first = max(range_first, min(-(limit // 2), range_last - limit))
                last = min(range_last, first + limit)
                more_before, more_after = first - range_first, range_last - last

            self.read_pointee_count += last - first
            pointer.pointee_values = PointeeValues(
                first_offset = first,
                values = read_values_from_memory(process, type_name, address + first * element_size, element_size, last - first),
                is_range_known = pointee_range is not None,
                more_before = more_before,
                more_after = more_after
            )

        def get_pointee_values(self) -> list[PointerWithValues]:
            """現在の関数で宣言済みの変数とグローバル変数の、全てのポインタの指す先の値"""
            pointers: list[PointerWithValues] = []

            def collect(var_key: tuple[str, int], path: list[str], previous_value: VarPreviousValue):
                if previous_value.pointee_values is not None:
                    pointers.append(PointerWithValues(
                        item = VariableDeclarationInfo(name = var_key[0], line = var_key[1]),
                        path = path,
                        pointee_values = previous_value.pointee_values
                    ))
                for name, child in previous_value.children.items():
                    collect(var_key, [*path, name], child)

            if len(self.vars_declared) != 0:
                for var_key in self.vars_declared[-1]:
                    if var_key in self.previous_values[-1]:
                        collect(var_key, [], self.previous_values[-1][var_key])
            for var_key in self.global_var_nodes:
                if var_key in self.global_previous_values:
                    collect(var_key, [], self.global_previous_values[var_key])
            return pointers

        # 現在の関数で宣言済みの変数かを確かめる (グローバル変数の初回の追跡時は、まだ関数に入っていないのでFalseとなる)
        def is_declared_in_current_frame(self, var_name: tuple[str, int]) -> bool:
            return len(self.vars_declared) != 0 and var_name in self.vars_declared[-1]

        # 値が変わらなかった変数を数え、現在の関数で宣言済みなら、そのうちの3つを等しい確率で選んで残す (変数クイズに使う)
        def add_unchanged_var(self, var_key: tuple[str, int], path: tuple[str, ...]):
            self.vars_unchanged_count += 1

            if not self.is_declared_in_current_frame(var_key):
                return

            item = (var_key, path)
            if len(self.vars_unchanged) < 3:
                self.vars_unchanged.append(item)
            else:
                r = random.randint(0, self.vars_unchanged_count - 1)

                if r < 3:
                    self.vars_unchanged[r] = item

        def track_var(self, vars: list[lldb.SBValue] | lldb.SBValueList, var_previous_values: dict[tuple[str, int], VarPreviousValue], is_local: bool = True):
            crnt_vars: list[tuple[str, int]] = []

            for var in vars:
                name = get_sb_value_name(var)
                line = int(var.GetDeclaration().GetLine())
                full_name = name
                value = get_value_wrapper(var)
                address = get_var_address(var)

                var_previous_value = (var_previous_values[(name, line)].value if (name, line) in var_previous_values else None)

                if value != var_previous_value:
                    print(f"{full_name} = {value}    ← changed")
                    self.vars_changed[(name,line)] = [()]
                else:
                    print(f"{full_name} = {value}")
                    self.add_unchanged_var((name, line), tuple())

                if is_local:
                    crnt_vars.append((name, line))

                if (name, line) in var_previous_values:
                    var_previous_values[(name, line)].update_value(value, address)
                else:
                    var_previous_values[(name, line)] = VarPreviousValue(value, address)

                num_children = var.GetNumChildren()

                var_type = get_sb_value_type(var)
                if var_type.IsPointerType():
                    pointee_type = get_sb_pointer_type(var_type)
                    type_name = get_sb_type_name(pointee_type)

                    try:
                        if pointee_type.IsPointerType():
                            self.track_var_children(
                                [var.GetChildAtIndex(i) for i in range(num_children)],
                                var_previous_values[(name, line)].children,
                                line,
                                [name],
                                full_name
                            )
                            continue

                        address = int(get_value_wrapper(var), 16)
                        target = var.GetTarget()
                        process = get_process_from_target(target)

                        if type_name == "char":
                            value = read_char_value_from_var_address(process, address, full_name)
                        elif type_name in ("int", "float", "double"):
                            value = read_value_from_var_address(process, type_name, address, full_name)
                        else:
                            # 構造体などの場合
                            deref = dereference_sb_value(var)

                            if not deref.IsValid() or deref.GetNumChildren() == 0:
                                continue

                            print(f"→ Deref {full_name}")

                            self.track_record_of_pointer(
                                deref, (type_name, address), var_previous_values[(name, line)].children, line, [name], full_name
                            )

                            continue

                        previous_values = var_previous_values[(name, line)].children
                        var_previous_value = previous_values['*'].value if '*' in previous_values else None

                        if value != var_previous_value:
                            self.vars_changed.setdefault((name, line), []).append(('*',))

                        previous_values['*'] = VarPreviousValue(value, address)

                        self.track_pointee_values(type_name, pointee_type, address, var_previous_values[(name, line)])

                        continue
                    except Exception as e:
                        print(f"→ {full_name} deref error: {e}")
                        continue

                if num_children == 0:
                    continue

                # 子要素 (配列や構造体の子要素) があるならその値を解析する
                self.track_var_children(
                    [var.GetChildAtIndex(i) for i in range(num_children)],
                    var_previous_values[(name, line)].children,
                    line,
                    [name],
                    full_name
                )

            if not is_local or len(self.vars_declared) == 0:
                return

            vars_removed = set(var_previous_values.keys()) - set(crnt_vars)
            self.vars_removed.update(vars_removed)
            for var_removed in vars_removed:
                if var_removed not in self.vars_declared[-1]:
                    continue

                self.vars_declared[-1].pop(var_removed)
                var_previous_values.pop(var_removed, None)

        def track_record_of_pointer(
            self, record: lldb.SBValue, record_key: tuple[str, int], var_previous_values: dict[str, VarPreviousValue],
            line: int, vars_path: list[str], prefix: str, depth: int = 1
        ) -> None:
            """ポインタの参照先の構造体のメンバを追跡する

            たどっている途中の構造体に戻ったら、メンバを追跡しない (glibcのFILEのように互いを指す構造体を、際限なくたどらないようにする)
            """
            if record_key in self.records_being_tracked:
                return

            self.records_being_tracked.add(record_key)
            try:
                self.track_var_children(
                    [record.GetChildAtIndex(i) for i in range(record.GetNumChildren())],
                    var_previous_values, line, vars_path, prefix, depth
                )
            finally:
                self.records_being_tracked.discard(record_key)

        def track_var_children(self, vars: list[lldb.SBValue], var_previous_values: dict[str, VarPreviousValue], line: int, vars_path: list[str], prefix: str, depth: int = 1) -> list[str]:
            indent = "    " * depth

            for var in vars:
                name = '*' if get_sb_value_type(var).IsPointerType() else get_sb_value_name(var)

                # 変数の子要素の種類によってその子要素を意味するfull_nameが変わる
                if name == '*':
                    full_name = f"{name}{prefix}"
                elif name[0] == '[':
                    full_name = f"{prefix}{name}"
                else:
                    full_name = f"{prefix}.{name}"
                value = get_value_wrapper(var)
                address = get_var_address(var)

                var_previous_value = var_previous_values[name].value if name in var_previous_values else None

                if value != var_previous_value:
                    print(f"{indent}{full_name} = {value}    ← changed")
                    if (vars_path[0], line) in self.vars_changed:
                        self.vars_changed[(vars_path[0], line)].append((*vars_path[1:], name))
                    else:
                        self.vars_changed[(vars_path[0], line)] = [(*vars_path[1:], name)]
                else:
                    print(f"{indent}{full_name} = {value}")
                    self.add_unchanged_var((vars_path[0], line), (*vars_path[1:], name))

                if name in var_previous_values:
                    var_previous_values[name].update_value(value, address)
                else:
                    var_previous_values[name] = VarPreviousValue(value, address)

                num_children = var.GetNumChildren()

                var_type = get_sb_value_type(var)
                if var_type.IsPointerType():
                    pointee_type = get_sb_pointer_type(var_type)
                    type_name = get_sb_type_name(pointee_type)

                    try:
                        # 子要素がスカラーでない(ポインタである)なら子要素として解析を進める
                        if pointee_type.IsPointerType():
                            self.track_var_children(
                                [var.GetChildAtIndex(i) for i in range(num_children)],
                                var_previous_values[name].children,
                                line,
                                [*vars_path, name],
                                full_name,
                                depth + 1
                            )
                            continue

                        address = int(get_value_wrapper(var), 16)
                        target = var.GetTarget()
                        process = get_process_from_target(target)

                        if type_name == "char":
                            value = read_char_value_from_var_address(process, address, full_name, indent)
                        elif type_name in ("int", "float", "double"):
                            value = read_value_from_var_address(process, type_name, address, full_name, indent)
                        else:
                            # 構造体などの場合
                            deref = dereference_sb_value(var)

                            if not deref.IsValid() or deref.GetNumChildren() == 0:
                                continue

                            print(f"{indent}→ Deref {full_name}")

                            self.track_record_of_pointer(
                                deref, (type_name, address), var_previous_values[name].children, line, [*vars_path, name], full_name, depth + 1
                            )
                            continue

                        # 前回値との比較・更新を行う (NULL など、読めない所を指していれば None)
                        var_previous_value = var_previous_values[name].children.get('*')

                        if var_previous_value is None or value != var_previous_value.value:
                            if len(vars_path) == 0:
                                key = (name, line)
                                changed_path = ('*',)
                            else:
                                key = (vars_path[0], line)
                                changed_path = (*vars_path[1:], name, '*')

                            self.vars_changed.setdefault(key, []).append(changed_path)

                        var_previous_values[name].children['*'] = VarPreviousValue(value, address)

                        self.track_pointee_values(type_name, pointee_type, address, var_previous_values[name])

                        continue
                    except Exception as e:
                        print(f"{indent}→ {full_name} deref error: {e}")
                        continue

                if num_children == 0:
                    continue

                self.track_var_children(
                    [var.GetChildAtIndex(i) for i in range(num_children)],
                    var_previous_values[name].children,
                    line,
                    [*vars_path, name],
                    full_name,
                    depth + 1
                )

        def get_value(self):
            return [
                VariableInfo(
                    name = var_key[0],
                    line = var_key[1],
                    variable_value = VariableValue(
                        value = self.previous_values[-1][var_key].value,
                        children = self.get_value_by_part(self.previous_values[-1][var_key].children),
                        pointee_values = self.previous_values[-1][var_key].pointee_values
                    )
                )
                for var_key in self.vars_declared[-1].keys() if var_key in self.previous_values[-1]
            ]

        def get_local_var_by_frame(self):
            return [
                [
                    DeclaredVariableInfo(
                        name = var_key[0],
                        line = var_key[1],
                        declared_value = self.get_local_var_by_part(variableValue_w_comment, self.previous_values[i][var_key])
                    )
                    for var_key, variableValue_w_comment in self.vars_declared[i].items() if var_key in self.previous_values[i]
                ]
                for i in range(len(self.vars_declared))
            ]

        def get_local_var_by_part(self, variableValue_w_comment: VariableValueWComment, previous_value: VarPreviousValue):
            children: dict[str, VariableValueWComment] = {}

            for name, child_previous_value in previous_value.children.items():
                if name not in variableValue_w_comment["children"]:
                    sys.exit(f"variable-value-with-comment of part {name} is not found ")
                children[name] = self.get_local_var_by_part(variableValue_w_comment["children"][name], child_previous_value)

            return VariableValueWComment(
                value = previous_value.value,
                type = variableValue_w_comment["type"],
                comment = None,
                children = children,
                initialized = variableValue_w_comment["initialized"] or previous_value.value != variableValue_w_comment["value"],
                pointee_values = previous_value.pointee_values
            )

        # マップデータに登録されているグローバル変数について、型を含むアイテム情報を取得する
        def get_global_var(self) -> list[DeclaredVariableInfo]:
            global_var_info_list: list[DeclaredVariableInfo] = []

            for var_key, var_node in self.global_var_nodes.items():
                if (global_previous_value := self.global_previous_values.get(var_key)) is None:
                    sys.exit(f"value of global variable {var_key[0]} declared in line {var_key[1]} is not found")

                global_var_info_list.append(
                    DeclaredVariableInfo(
                        name = var_key[0],
                        line = var_key[1],
                        declared_value = self.get_arg_value_by_part(global_previous_value, var_node)
                    )
                )

            return global_var_info_list

        # ローカル変数(現在の関数のもの)、またはマップデータに登録されているグローバル変数であるかを確かめる
        def is_tracked_var(self, var_name: tuple[str, int]) -> bool:
            return (len(self.previous_values) != 0 and var_name in self.previous_values[-1]) or var_name in self.global_var_nodes

        def get_value_by_part(self, previous_values: dict[str, VarPreviousValue]):
            return {
                var_part: VariableValue(
                    value = previous_value.value,
                    children = self.get_value_by_part(previous_value.children),
                    pointee_values = previous_value.pointee_values
                )
                for var_part, previous_value in previous_values.items()
            }

        # 変数の部分(配列の要素や構造体のメンバなど)の記録を取得する (見つからない場合はNone)
        def get_previous_value_partly(self, var_name: tuple[str, int], value_path: list[str]) -> VarPreviousValue | None:
            temp_previous_value = self.previous_values[-1].get(var_name) if len(self.previous_values) else None
            if temp_previous_value is None:
                temp_previous_value = self.global_previous_values.get(var_name)

            for children_name in value_path:
                if temp_previous_value is None:
                    return None
                temp_previous_value = temp_previous_value.children.get(children_name)

            return temp_previous_value

        def get_value_partly(self, var_name: tuple[str, int], value_path: list[str]):
            # ローカル変数になければグローバル変数から探す
            if (previous_value := self.get_previous_value_partly(var_name, value_path)) is None:
                sys.exit(f"value of variable part {[var_name[0], *value_path]} declared in line {var_name[1]} is not found")
            return previous_value.value

        # frame_depth: 現在止まっている関数から、変数を宣言する関数までのフレームの深さ
        # (同じ行の自作関数の解析待ちで、LLDBが呼び出し先の関数で止まっている場合は1)
        def get_declared_var_value_w_comment(self, var: tuple[str, int], var_node: DynamicVarNode, frame_depth: int = 0):
            var_previous_value = self.previous_values[-1 - frame_depth].get(var)
            return self.get_declared_var_value_w_comment_by_part(var_node, var_previous_value)

        def get_declared_var_value_w_comment_by_part(self, var_node: DynamicVarNode | None, previous_value: VarPreviousValue | None):
            dynamic_comment_handler = var_node["comments"] if var_node else None

            # for文の条件が最初から偽の場合などは、取得時に変数がスコープ外で、previous_valueがない
            if dynamic_comment_handler:
                value = dynamic_comment_handler.get_result_by_id() or (previous_value.value if previous_value else None)
            else:
                value = previous_value.value if previous_value else None

            child_var_node_dict = {vn["name"]: vn for vn in var_node["children"]} if var_node else {}

            return VariableValueWComment(
                value = value,
                type = var_node["type"] if var_node else "",
                comment = dynamic_comment_handler.get_str_of_analyzed_comments() if dynamic_comment_handler else None,
                children = {
                    name: self.get_declared_var_value_w_comment_by_part(child_var_node_dict.get(name), child_previous_value)
                    for name, child_previous_value in previous_value.children.items()
                } if previous_value else {},
                initialized = var_node["initialized"] if var_node else True,
                pointee_values = previous_value.pointee_values if previous_value else None
            )

        def get_arg_value(self, var_info: VarInfo, comment: str | None):
            variable_value_w_comment = self.get_arg_value_by_part(
                self.previous_values[-1][(var_info["var_node"]["name"], var_info["start"])],
                var_info["var_node"]
            )

            variable_value_w_comment["comment"] = comment

            return variable_value_w_comment

        def get_arg_value_by_part(self, previous_value: VarPreviousValue, var_node: VarNode | None):
            child_var_node_dict = {vn["name"]: vn for vn in var_node["children"]} if var_node else {}

            return VariableValueWComment(
                value = previous_value.value,
                type = var_node["type"] if var_node else "",
                comment = None,
                children = {
                    name: self.get_arg_value_by_part(child_previous_value, child_var_node_dict.get(name))
                    for name, child_previous_value in previous_value.children.items()
                },
                initialized = var_node["initialized"] if var_node else True,
                pointee_values = previous_value.pointee_values
            )

        def set_variable_declared(self, name: tuple[str, int], variableValue_w_comment, frame_depth: int = 0):
            self.vars_declared[-1 - frame_depth][name] = variableValue_w_comment

    class DebugManager():
        def __init__(self):
            self.level_settings = LEVEL_SETTINGS[args.level]
            # 巻き戻しでは記録した操作を最初から実行し直すので、レベルによる乱数は毎回同じ種から作り直し、同じ箇所で同じ結果にする
            self.level_random_seed = random.randrange(2 ** 32)
            self.reset_state()
            self.vars_tracker = VarsTracker()
            self.rollback_index: int | None = None
            self.events_history: list[Game2DebuggerEvent] = []
            self.process: lldb.SBProcess | None = None
            self.thread: lldb.SBThread | None = None
            self.is_english: bool = args.english
            DynamicCommentHandler.std_function_io = self

        def reset_state(self):
            self.is_end = False
            self.line_number: int = 0
            self.next_line_number: int = 0
            self.line_loop_dict_by_frame: list[dict[int, LoopLineInfo]] = [{}]
            self.dynamic_comment_handler_being_checked: list[DynamicCommentHandler] = []
            # dynamic_comment_handler_being_checkedと対になる、関数を呼び出した行 (関数から戻った後に完遂させる行)
            self.call_line_being_checked: list[int] = []
            self.std_messages: list[str] = []
            # 標準出力やfopenしたファイルのバッファリングを無効にできなかった場合はTrue (毎ステップfflush(0)する)
            self.fflush_every_step = False
            # scanfで読み取られずに標準入力に残っている文字列
            self.stdin_buffer = ""
            self.file_info_to_send: list[FileInfo] = []
            self.memory_info_to_send: list[MemoryAllocation | MemoryFree] = []
            self.str_info_to_send: list[StrcpyInfo] = []
            # 行の実行後に送信する、標準ライブラリ関数の実行結果のメッセージ
            self.std_function_notifications: list[str] = []
            self.is_skipping = False
            # 入力を待つ箇所ごとに、その待ちの間にヒントを求められたときの次の行動を返す関数を設定する
            self.hint_provider: Callable[[], tuple[NextActionHint, AnalyzedComments | None]] | None = None
            self.is_line_completed_by_std_function_call = False
            self.skipped_var_declaration_lines: list[str] = []
            self.expr_status_handler_dict_by_frame: list[dict[int, DynamicNonVarStatusHandler]] = [{}]
            self.exprs_by_line: dict[str, NonVarComment] = {}
            self.switch_expr_status_handler: SwitchStatusHandler | None = None
            self.level_random = random.Random(self.level_random_seed)
            self.func_skip_refusal_count = 0
            # ループのスキップを止める乱数は、関数のスキップの拒否とは別に作る
            self.loop_random = random.Random(self.level_random_seed + 1)
            # ワープ装置が壊れた (スキップに失敗した) 場所のうち、プレイヤーがまだ自力で抜けていないものの数。
            # 0に戻ったら (最後の場所を抜けたら) 直ったことを伝える
            self.warp_broken_region_count = 0
            # スキップを拒否されて、プレイヤーが自力で進めている関数の呼び出しのコメントハンドラ (戻ったら壊れた場所を抜けたことにする)
            self.warp_broken_func_handlers: list[DynamicCommentHandler] = []
            # このステージで一度でもワープ装置が壊れたか (「また壊れて」と伝えるため)
            self.has_warp_device_broken = False
            # 次の応答で、ワープ装置が直ったことを伝えるか
            self.is_warp_device_fixed_to_send = False
            # 次の応答で伝える、自力で最後まで進めて抜けた関数・ループ
            self.manual_clears: list[ManualClearInfo] = []
            # ゲーム開始から実行した行数 (スキップ中に実行した行も含む)
            self.executed_line_count = 0

        def set_process_and_thread(self, process: lldb.SBProcess, thread: lldb.SBThread) -> None:
            self.process = process
            self.thread = thread

            if (next_state := self.get_next_state()):
                self.frame, self.file_name, self.next_line_number, self.func_crnt_name, self.next_frame_num = next_state

                with open(f"{DATA_DIR}/{self.file_name[:-2]}/{self.file_name[:-2]}_expression.json", 'r') as f:
                    expression_info: dict[str, dict | list] = json.load(f)
                    self.vars_tracker.declared_variables_by_line = expression_info["local"]
                    self.exprs_by_line = expression_info["expr"]
                    self.vars_tracker.global_var_nodes = {
                        (gvar_info["var_node"]["name"], gvar_info["start"]): gvar_info["var_node"]
                        for gvar_info in expression_info["global"]
                    }

                with open(f"{DATA_DIR}/{self.file_name[:-2]}/{self.file_name[:-2]}_line.json", 'r') as f:
                    self.line_data: dict[str, LineInfoDataByFunc] = json.load(f)
                    self.func_name = self.func_crnt_name
                    # main の呼び出し元 (start) のフレームも数えるので、1 に固定せず実際のフレーム数にする
                    self.frame_num: int = self.next_frame_num
                    # 毎ステップfflushを式評価で呼ぶと1回数十msかかるので、起動時に標準出力のバッファリングを無効にしておく
                    if not disable_buffering(self.frame, STDOUT_STREAM_EXPRESSION):
                        self.use_fflush_every_step()
                    self.get_std_outputs()

                    self.event_sender(
                        Debugger2GameEvent(
                            message = "The first step" if self.is_english else "最初の処理",
                            line = self.line_data[self.func_name]["start"],
                            gvars = self.vars_tracker.get_global_var(),
                            first_func = self.func_name,
                            status = "ok"
                        ),
                        False
                    )

                    line_number = self.line_data[self.func_name]["start"]
                    self.vars_tracker.start_tracking(self.frame)
                    self.flush_std_function_notifications()
                    if line_number != self.next_line_number:
                        while line_number != self.next_line_number:
                            self.skipped_var_declaration_lines.append(str(line_number))
                            line_number = self.get_next_line(line_number, False)
                            if line_number > self.next_line_number:
                                sys.exit(f"the final line after initial variable skip has to be self.next_line_number {self.next_line_number}")

                        self.check_skipped_var_declarations()

                    self.line_number = line_number - 1
            else:
                self.event_sender(Debugger2GameEvent(message = "", is_end = True, status = "ok"), False)
                self.is_end = True
                self.vars_tracker.start_tracking(self.frame)

            self.vars_checker(self.line_number)

        # region 標準ライブラリ関数の解析 (DynamicCommentHandler) のための窓口 (StandardFunctionIO の実装)
        def use_fflush_every_step(self) -> None:
            self.fflush_every_step = True

        def add_file_info(self, file_info: FileInfo) -> None:
            self.file_info_to_send.append(file_info)

        def add_memory_info(self, memory_info: MemoryAllocation | MemoryFree) -> None:
            self.memory_info_to_send.append(memory_info)

        def record_allocation(self, address: str | None, size: str | None) -> None:
            try:
                start, byte_size = int(address or "0", 16), int(size or "0", 0)
            except ValueError:
                print(f"[warning] range of allocated memory (address {address}, size {size}) is not obtained")
                return
            if start != 0 and byte_size > 0:
                self.vars_tracker.allocations[start] = byte_size

        def record_free(self, address: str | None) -> None:
            if address is not None:
                self.vars_tracker.allocations.pop(int(normalize_address(address), 16), None)

        def add_str_info(self, str_info: StrcpyInfo) -> None:
            self.str_info_to_send.append(str_info)

        def add_std_function_notification(self, message: str) -> None:
            self.std_function_notifications.append(message)

        # 標準ライブラリ関数の実行結果(scanfの入力結果など)を、その時点の変数の値とともに送信する
        def flush_std_function_notifications(self) -> None:
            # スキップ中はゲームがスキップの完了を待っているので送信せず、次の入力要求かスキップ完了のメッセージにまとめる
            if self.is_skipping:
                return

            while len(self.std_function_notifications):
                self.event_sender(
                    Debugger2GameEvent(message = self.std_function_notifications.pop(0), status = "ok", items = self.vars_tracker.get_value()),
                    False
                )

        def send_stdin_request_in_skip(self, scanf_format: str) -> None:
            message = self.prepend_std_function_notifications(
                f"input values in the format ({scanf_format}) for scanf !!\nskip resumes after input"
                if self.is_english else
                f"scanfへの値をフォーマット({scanf_format})\nに沿って入力してください!!\f入力が完了するとスキップを再開します"
            )
            self.event_sender(
                Debugger2GameEvent(message = message, status = "stdin_request", items = self.vars_tracker.get_value()),
                False
            )

        # スキップ中に溜まった標準ライブラリ関数の実行結果のメッセージを、送信するメッセージの前に付ける
        def prepend_std_function_notifications(self, message: str) -> str:
            notifications = self.std_function_notifications
            self.std_function_notifications = []
            return "\f".join([*notifications, message])

        def mark_line_completed_by_std_function_call(self) -> None:
            self.is_line_completed_by_std_function_call = True

        # 行単位でステップ実行する (標準ライブラリ関数の呼び出しで既に次の行に到達している場合は実行しない)
        def step_into_line(self) -> None:
            if self.is_line_completed_by_std_function_call:
                self.is_line_completed_by_std_function_call = False
                return
            self.thread.StepInto()
        # endregion

        # 初期化されない変数や静的変数はスキップされるので、その変数を後追いで見る
        def check_skipped_var_declarations(self):
            while len(self.skipped_var_declaration_lines):
                line = self.skipped_var_declaration_lines.pop(0)
                self.vars_tracker.analyze_var_nodes(line, self.frame)
                self.vars_checker(int(line), is_skipped_var_check = True)

        # 次の処理を取得するためのメソッド
        def step_conditionally(self):
            # プロセスの状態を更新
            if self.is_end:
                self.analyze_non_var_expr_comments(is_end = True)
                self.flush_std_function_notifications()
                self.get_std_outputs()
                return

            # switch文でdefaultに合致すると、LLDBはジャンプ先をその直前の行(前のグループのbreakなど)として止まることがある
            # その行の処理を解析しないように、合致したグループの先頭ラベルの行まで進める
            if (
                self.switch_expr_status_handler is not None
                and self.frame_num == self.next_frame_num
                and not self.switch_expr_status_handler.is_waiting_for_function()
            ):
                if (matched_line := self.switch_expr_status_handler.get_matched_group_line()) is not None:
                    while self.next_line_number < matched_line:
                        self.step_into_line()
                        if (next_state := self.get_next_state()) is None:
                            sys.exit(f"program ended before reaching matched case group of line {matched_line}")
                        self.frame, self.file_name, self.next_line_number, self.func_crnt_name, self.next_frame_num = next_state
                        if self.frame_num != self.next_frame_num:
                            sys.exit(f"frame changed before reaching matched case group of line {matched_line}")
                self.switch_expr_status_handler = None

            self.thread = get_thread(self.frame)
            self.process = get_process_from_thread(self.thread)

            self.check_skipped_var_declarations()

            if self.analyze_non_var_expr_comments() is not None:
                return

            if (next_state := self.get_next_state()):
                self.executed_line_count += 1
                self.line_number = self.next_line_number
                self.func_name = self.func_crnt_name
                self.frame_num = self.next_frame_num
                self.frame, self.file_name, self.next_line_number, self.func_crnt_name, self.next_frame_num = next_state

                self.vars_tracker.start_tracking(self.frame)

                # 実行した行で呼び出された標準ライブラリ関数の結果(scanfの入力結果など)を送信する
                self.flush_std_function_notifications()
            else:
                self.is_end = True
                self.line_number = self.next_line_number
                self.frame_num = self.next_frame_num
                self.func_name = self.func_crnt_name

            self.get_std_outputs()

            if self.is_end:
                return

            if not isinstance((current_expr_status_handler := self.get_expr_status_handler(False)), IfStatusHandler):
                return

            # 真となる条件が存在する = その行番はself.line_numberと合致 → 解析が終わっているのでこれ以上はstep_condtionallyを必要としない
            if current_expr_status_handler.true_condition is not None:
                return

            # 現在の処理が自作関数の確認で止まっている → その解析待ちなのでこれ以上はstep_conditionallyを必要としない
            if current_expr_status_handler.dynamic_conditions[current_expr_status_handler.scanning_condition_index].current_function_comment is not None:
                return

            # 今は次の行番に進めるはずなのに、次が同じ行番または他の関数に遷移する場合を考えていない (今後ありそうなら適宜修正する)
            if self.line_number == self.next_line_number:
                sys.exit(f"if-statement condition line {self.line_number} has to be already completely analyzed")

            if self.frame_num != self.next_frame_num:
                sys.exit(f"it is impossible that there is a function transfer from {self.func_name} to {self.func_crnt_name} here")

            self.expr_status_handler_dict_by_frame[self.next_frame_num-2][self.next_line_number] = self.pop_expr_status_handler(False)
            self.step_conditionally()

        # 次の処理の内容を設定する
        def set_expr_status(self, expr: NonVarComment, line: int) -> DynamicNonVarStatusHandler:
            if expr["type"] == "if":
                expr_status_handler = IfStatusHandler(line, expr["conditions"], self.is_english)
            elif expr["type"] == "while":
                expr_status_handler = WhileStatusHandler(line, expr["condition"], self.is_english)
                self.append_line_loop("while", line)
            elif expr["type"] == "do_while":
                # do (最初のdo-whileループに入る = コメントがない)
                expr_status_handler = (
                    DoWhileStatusHandler(line, expr["condition"], self.is_english) if len(expr["condition"]) else
                    DoWhileInitializerStatusHandler(line, self.is_english)
                )
                self.append_line_loop("do_while", line)
            elif expr["type"] == "for":
                expr_status_handler = ForStatusHandler(line, expr, self.is_english, self.vars_tracker.transform_2_dynamic_var_node)
                self.append_line_loop("for", line)
            elif expr["type"] == "switch":
                expr_status_handler = SwitchStatusHandler(line, expr, self.is_english)
            elif expr["type"] in ("continue", "break"):
                expr_status_handler = ControlFlowStatusHandler(line, expr["type"], expr["condition_line"], self.is_english)
            elif expr["type"] == "expression":
                expr_status_handler = ExpressionStatusHandler(line, expr["expr"], self.is_english)
            else: # return
                expr_status_handler = ReturnStatusHandler(line, expr["expr"], thread, self.is_english, expr.get("is_void", False))

            return expr_status_handler

        # 次の処理情報を取得して移行するためのメソッド
        def get_next_state(self) -> tuple[lldb.SBFrame, str, int, str, int] | None:
            frame: lldb.SBFrame = thread.GetFrameAtIndex(0)

            line_entry: lldb.SBLineEntry = frame.GetLineEntry()
            file_spec: lldb.SBFileSpec = line_entry.GetFileSpec()
            file_name = file_spec.GetFilename()
            line_number = line_entry.GetLine()
            func_name = frame.GetFunctionName()

            if func_name is None or file_name is None:
                return None

            frame_num = thread.GetNumFrames()

            print(f"{func_name} at {file_name}:{line_number}")

            return frame, file_name, line_number, func_name, frame_num

        def get_std_outputs(self):
            # 標準出力とfopenしたファイルは通常バッファリングを無効にしているので、無効にできなかった場合だけflushする
            if self.fflush_every_step:
                evaluate_expression_wrapper(self.frame, "(int)fflush(0)")

            # 新しい出力だけ読む
            out_chunk = stdout_r.read()
            err_chunk = stderr_r.read()

            if out_chunk:
                out_chunk = "/".join(out_chunk.rstrip("\n").split("\n"))
                self.std_messages.append(f"  [stdout]: {out_chunk}")
            if err_chunk:
                err_chunk = "/".join(err_chunk.rstrip("\n").split("\n"))
                self.std_messages.append(f". [stderr]: {err_chunk}")

        # 呼び出し行の完遂時に、関数呼び出しによって値が変わった呼び出し元の変数を、値が変化した変数に加える
        # 戻り値は、加えた変数の部分ごとのコメント
        def merge_vars_changed_by_call(self) -> dict[tuple[tuple[str, int], tuple[str, ...]], str]:
            tracker = self.vars_tracker
            # 呼び出し先の行(returnなど)に対する応答では送らない
            if len(tracker.vars_changed_by_call) == 0 or tracker.vars_changed_by_call_frame_num != self.frame_num:
                return {}

            comment_by_var_part: dict[tuple[tuple[str, int], tuple[str, ...]], str] = {}
            for (var_name, path), func_names in tracker.vars_changed_by_call.items():
                paths = tracker.vars_changed.setdefault(var_name, [])
                if path not in paths:
                    paths.append(path)
                comment_by_var_part[(var_name, path)] = (
                    f"changed by calling function {', '.join(func_names)}"
                    if self.is_english else
                    f"関数 {'、'.join(func_names)} の呼び出しによって値が変わりました"
                )

            # 関数から戻った後の追跡では値が変わらないので、値が変わっていない変数から除く
            tracker.vars_unchanged = [item for item in tracker.vars_unchanged if item not in comment_by_var_part]

            tracker.vars_changed_by_call = {}
            tracker.vars_changed_by_call_frame_num = None
            return comment_by_var_part

        def get_vars_w_value_changed(
            self,
            values_changed: list[tuple[str, int]],
            side_effect_values: dict[str, SideEffectValue] | None = None,
            comment_by_call: dict[tuple[tuple[str, int], tuple[str, ...]], str] | None = None
        ) -> list[VariablePartWithValue]:
            value_changed_dict_list = []

            for value_changed in values_changed:
                # マップデータに登録されていないグローバル変数(計算式で参照されないもの)はゲーム側にアイテムがないので送らない
                if not self.vars_tracker.is_tracked_var(value_changed):
                    continue

                for value_changed_tuple in self.vars_tracker.vars_changed[value_changed]:
                    value_path = [*value_changed_tuple]
                    value_changed_dict_list.append(
                        VariablePartWithValue(
                            item = VariableDeclarationInfo(name = value_changed[0], line = value_changed[1]),
                            path = value_path,
                            value = self.vars_tracker.get_value_partly(value_changed, value_path.copy()),
                            comment = (
                                self.get_side_effect_comment(value_changed, value_path, side_effect_values)
                                or (comment_by_call or {}).get((value_changed, value_changed_tuple))
                            )
                        )
                    )

            return value_changed_dict_list

        '''
        値が変わった変数の部分のアドレスとside_effect_valuesのキー(アドレス)を照合し、一致する場合はその部分計算のコメントを取得する
        構造体・配列全体は先頭の要素とアドレスが同じになるので、値を持つ部分(スカラー, ポインタ, 要素, メンバ)のみ照合する
        '''
        def get_side_effect_comment(self, var_name: tuple[str, int], value_path: list[str], side_effect_values: dict[str, SideEffectValue] | None) -> str | None:
            if not side_effect_values:
                return None

            previous_value = self.vars_tracker.get_previous_value_partly(var_name, value_path)
            if previous_value is None or previous_value.address is None or previous_value.value is None:
                return None

            if (side_effect_value := side_effect_values.get(previous_value.address)) is None:
                return None

            return side_effect_value["comment"]

        def get_vars_w_value_unchanged(self) -> list[VariablePartWithValue]:
            value_unchanged_dict_list = []

            for value_unchanged in self.vars_tracker.vars_unchanged:
                value_path = [*value_unchanged[1]]
                value_unchanged_dict_list.append(
                    VariablePartWithValue(
                        item = VariableDeclarationInfo(name = value_unchanged[0][0], line = value_unchanged[0][1]),
                        path = value_path,
                        value = self.vars_tracker.get_value_partly(value_unchanged[0], value_path.copy()),
                        comment = None
                    )
                )
            return value_unchanged_dict_list

        def set_next_line(self, send_event: Debugger2GameEvent, previous_line: int | tuple[int, int], is_func_entry: bool = False):
            self.skipped_var_declaration_lines = []

            if is_func_entry:
                if isinstance(previous_line, tuple):
                    sys.exit("previous line of function entry has to be integer")
                send_event["line"] = previous_line
                if previous_line == self.next_line_number:
                    return
                if str(previous_line) not in self.vars_tracker.declared_variables_by_line:
                    sys.exit(f"variable declaration info of {previous_line} is not found")

                self.skipped_var_declaration_lines.append(str(previous_line))

            next_line_number = self.get_next_line(previous_line, is_func_entry)

            if not is_func_entry:
                send_event["line"] = next_line_number

            while next_line_number != self.next_line_number:
                if str(next_line_number) not in self.vars_tracker.declared_variables_by_line:
                    return

                self.skipped_var_declaration_lines.append(str(next_line_number))
                next_line_number = self.get_next_line(next_line_number, is_func_entry)

        def get_next_line(self, previous_line: int | tuple[int, int], is_next: bool):
            if (line_data := self.line_data.get(self.func_crnt_name if is_next else self.func_name)) is None:
                sys.exit(f"line data of function {self.func_crnt_name if is_next else self.func_name} is not found")

            next_line_data_dict = line_data["next_lines"]
            if isinstance(previous_line, int):
                if (next_line_data := next_line_data_dict.get(str(previous_line))) is None:
                    sys.exit(f"next-line data is not found in line {previous_line}")
                if isinstance(next_line_data, dict):
                    sys.exit(f"next-line data in line {line} is integer")
                return next_line_data
            else:
                line, condition = previous_line
                if (next_line_data := next_line_data_dict.get(str(line))) is None:
                    sys.exit(f"next-line data is not found in line {line}")
                if isinstance(next_line_data, int):
                    sys.exit(f"next-line data in line {line} is integer")
                if (skipped_start_line := next_line_data.get(str(condition))) is None:
                    sys.exit(f"next line of line {line} with condition {condition} is not found")
                return skipped_start_line

        # 解析中の行の関数(変数を宣言する関数)が、LLDBが止まっている関数から何フレーム外側にあるかを取得する
        # 同じ行の後の変数の初期化式の自作関数が解析待ちの場合、LLDBはその関数の中で止まっているので1になる
        # (呼び出し先の関数に宣言すると、その関数から戻った時に宣言が破棄されてしまう)
        def get_declaring_frame_depth(self) -> int:
            return max(0, self.next_frame_num - self.frame_num)

        # アイテム取得のイベントが、取得すべき変数 var (変数名, 宣言行) に対するものかを確かめる
        # 異なる場合はngを送信してFalseを返す (error_countはそれまでに間違えた回数で、複数回間違えたらヒントを出す)
        def check_item_event(self, event: Game2DebuggerEvent, var: tuple[str, int], line_number: int, error_count: int) -> bool:
            is_hint = error_count + 1 >= 3

            if (item := event.get("item", None)) is None:
                message = (
                    ("HINT: Get a correct item !!" if self.is_english else "アイテムを取得してください !!")
                    if is_hint else
                    wrong_action_message(self.is_english)
                )
            # 変数宣言の処理の行番は完全一致ではなくbetweenで確認する
            elif (item["name"], item["line"]) != var or line_number < event["start"] or event["end"] < line_number:
                message = (
                    (f"HINT: Get item {var[0]} !!" if self.is_english else f"ヒント: アイテム {var[0]} を取得してください!!")
                    if is_hint else
                    wrong_action_message(self.is_english)
                )
            else:
                return True

            self.event_sender(Debugger2GameEvent(message = message, status = "ng"))
            return False

        def vars_checker(self, line_number: int, is_for_false: bool = False, is_skipped_var_check: bool = False):
            if self.is_end:
                return

            # これだとスコープ外の変数を拾ってしまうことがある (for文から出た時など)
            if is_for_false:
                declared_vars = []
            else:
                declared_vars = [
                    dynamic_variable_info
                    for dynamic_variable_info in self.vars_tracker.dynamic_variable_info_by_line.get(str(line_number), [])
                    if (dynamic_variable_info["dynamic_var_node"]["name"], line_number) not in self.vars_tracker.vars_declared[-1]
                ]

            # 本行で宣言される変数 (宣言前の不定値からの変化は値の変化として送らない)
            line_declared_var_keys = {(dynamic_variable_info["dynamic_var_node"]["name"], line_number) for dynamic_variable_info in declared_vars}

            # 変数は順番に取得させる
            while len(declared_vars):
                dynamic_variable_info = declared_vars.pop(0)
                var = (dynamic_variable_info["dynamic_var_node"]["name"], line_number)
                error_count = 0
                while True:
                    # 関数のスキップの選択でNoneにされるので、受信のたびに設定する
                    self.hint_provider = lambda var = var: (NextActionHint(kind = "item", item = ItemInfo(name = var[0], line = var[1])), None)
                    # 異なる変数の取得、または関数のスキップの後はメッセージを受信する
                    if (event := self.event_receiver()) is None:
                        continue

                    if not self.check_item_event(event, var, line_number, error_count):
                        error_count += 1
                        continue

                    # current_comment is None = 未処理の関数がない = アイテムを正しく取得できた → 次の変数に移る
                    if dynamic_variable_info["current_comment_w_index"] is None:
                        break

                    # non_varの時と同じくこのメソッドで次の関数を解析する
                    self.analyze_next_function(dynamic_variable_info)

                    # 関数後はまた解析する
                    self.vars_tracker.analyze_var_nodes(str(var[1]), self.frame)

                frame_depth = self.get_declaring_frame_depth()
                variableValue_w_comment = self.vars_tracker.get_declared_var_value_w_comment(var, dynamic_variable_info["dynamic_var_node"], frame_depth)

                # 取得した変数を宣言済リストに登録する
                self.vars_tracker.set_variable_declared(var, variableValue_w_comment, frame_depth)

                # 全ての宣言が完了した/完了していないに関わらずこの4つは共通しているので先に取得しておく
                send_event = Debugger2GameEvent(
                    message = f"You got item {var[0]} !!" if self.is_english else f"アイテム {var[0]} を正確に取得できました!!",
                    status = "ok",
                    item = DeclaredVariableInfo(declared_value = variableValue_w_comment, name = var[0], line = var[1]),
                    skipped_function_list = dynamic_variable_info["skipped_function_list"]
                )

                # まだ全ての宣言が完了していない場合
                if len(declared_vars):
                    self.event_sender(send_event, False)
                    continue

                # 全ての宣言が完了している場合
                # vars_changedとvarsTrackerの共通項と本行で宣言した変数の差項を、値が変化した変数として検知する
                # vars_changedにもkeysを使って宣言済みかつ値が変わった変数を取得できる
                # 本行で宣言した変数は、同じ行の関数の呼び出し前に初期化されていても呼び出し後の追跡でまとめて変化として検知され、
                # 関数の呼び出しによる変化とみなされてしまうので、ここでも除く
                comment_by_call = self.merge_vars_changed_by_call()
                send_event["vars_w_value_changed"] = self.get_vars_w_value_changed(
                    [
                        varname
                        for varname in self.vars_tracker.vars_changed.keys()
                        if (varname in self.vars_tracker.vars_declared[-1] or varname in self.vars_tracker.global_var_nodes) and varname not in line_declared_var_keys
                    ],
                    dynamic_variable_info["side_effect_values"],
                    comment_by_call
                )
                send_event["vars_w_value_unchanged"] = self.get_vars_w_value_unchanged()

                # 本行の宣言は全て完了したので解析結果を破棄する (繰り返し文などで再び到達した際に、新しい副作用値で解析し直すため)
                self.vars_tracker.dynamic_variable_info_by_line.pop(str(line_number), None)

                # 変数宣言が全て完了した時の処理
                if not is_skipped_var_check:
                    self.set_next_line(send_event, self.line_number)

                self.event_sender(send_event)

        # 変数宣言以外の計算式の解析
        def analyze_non_var_expr_comments(self, is_end: bool = False):
            if (previous_expr_status_handler := self.get_expr_status_handler(False)):
                # 条件式の結果が未確定 = 初期化式・条件式の自作関数の解析待ちなので、その関数に遷移するために進める
                if (
                    isinstance(previous_expr_status_handler, ForStatusHandler)
                    and not previous_expr_status_handler.condition["is_check_completed"]
                    and previous_expr_status_handler.condition["result"] is not None
                ):
                    return "not_next_line"

            #     return None

            if (expr_status_handler := self.register_next_expr_status_handler()) is None:
                if is_end:
                    sys.exit("main return statement is not found")

                self.step_into_line()
                return None

            # 繰り返し文は戻ってくる毎に再利用されるので、前回の解析結果がまだ残っている場合は初期化する
            # 前回の繰り返しの副作用はLLDB上で実行済みなので、副作用値もここで初期化する (チェック時の送信が終わった後なので、コメントの送信には影響しない)
            if isinstance(expr_status_handler, (WhileStatusHandler, DoWhileStatusHandler)) and expr_status_handler.result is not None:
                expr_status_handler.dynamic_condition.initialize_analysis(expr_status_handler.condition)
                expr_status_handler.dynamic_condition.side_effect_values.clear()
                expr_status_handler.result = None
            elif isinstance(expr_status_handler, ForStatusHandler) and expr_status_handler.condition["result"] is not None:
                expr_status_handler.side_effect_values.clear()
                if (dynamic_comment_handler := expr_status_handler.condition["dynamic_expr"]):
                    dynamic_comment_handler.initialize_analysis(expr_status_handler.condition["expr"])
                expr_status_handler.condition["is_check_completed"] = False
                expr_status_handler.condition["result"] = None

            if is_end:
                expr_status_handler.analyze_comment(self.frame)
            else:
                if isinstance(expr_status_handler, ReturnStatusHandler):
                    expr_status_handler.analyze_comment_before_end_of_program(self.frame, self.thread)
                    return None
                else:
                    # StepIntoの後に解析してしまうと副作用前の計算結果を解析できなくなってしまうので先に解析する
                    expr_status_handler.analyze_comment(self.frame)
                    self.step_into_line()

            # ここでswitch文の下処理(defaultの場合)を行う
            if isinstance(expr_status_handler, SwitchStatusHandler):
                self.switch_expr_status_handler = expr_status_handler

            return None

        def check_expr_status(self, current_expr_status_handler: DynamicNonVarStatusHandler, execution_info: ExecutionInfo) -> Literal["correct", "incorrect", "after_loop_skip", "after_function"]:
            send_event = Debugger2GameEvent(message = "", status = "ok")

            get_line = True

            # if文は、条件ごとに実行行が異なるので、これから変えないといけない?
            # (self.line_number, self.next_line_numberを気にしない解析を始めるのはどうか?)
            # 自動解析の時はどうするか? → これも同じく特別な処理に持っていく
            # 自作関数が現れたら、self.frame_num < self.next_frame_numになるまでstep_conditionallyを繰り返し実行する
            # これらは、他の実行文に対しても同じ (これによって、複数行にまたがる一処理も解析できるのでは?)
            # 要するに、引っ掛かりの行番(最初に実行される行番)でこれらの処理ハンドラを取得し、その解析に突入させると良いかも?
            if isinstance(current_expr_status_handler, IfStatusHandler) and execution_info["type"] == "if":
                true_condition_index = execution_info["true_condition_index"]
                check_result = current_expr_status_handler.check_conditions(send_event, true_condition_index)
                if check_result == "correct":
                    self.pop_expr_status_handler(False)
                    self.set_next_line(send_event, (self.line_number, int(true_condition_index != -1)))
            elif (isinstance(current_expr_status_handler, WhileStatusHandler) and execution_info["type"] == "while") or (isinstance(current_expr_status_handler, DoWhileStatusHandler) and execution_info["type"] == "do_while"):
                condition = execution_info["condition"]
                if condition is None:
                    return "incorrect"

                check_result = current_expr_status_handler.check_condition(send_event, condition)
                if check_result == "correct":
                    if condition:
                        return "after_loop_skip" if self.check_loop_statement_skip(send_event, current_expr_status_handler) else "correct"
                    else: # falseなら、一番下の行をstart_lineに設定して、next_line_numberをend_lineに設定する
                        self.pop_expr_status_handler(False)
                        self.set_next_line(send_event, (self.line_number, int(False)))
                        self.remove_line_loop(self.line_number)
            elif isinstance(current_expr_status_handler, DoWhileInitializerStatusHandler) and execution_info["type"] == "do_while":
                # あり得ないが
                if execution_info["condition"] is not None:
                    return "incorrect"

                check_result = current_expr_status_handler.check_arrival(send_event)
                self.pop_expr_status_handler(False)

                self.set_next_line(send_event, self.line_number)
            elif isinstance(current_expr_status_handler, ForStatusHandler):
                check_result = current_expr_status_handler.check_status(send_event, execution_info)

                # for falseの条件文チェックが完了した場合のみ、スキップされ得る次の変数リストを取得する
                if check_result == "correct":
                    if execution_info["type"] == "for":
                        if execution_info["condition"]:
                            return "after_loop_skip" if self.check_loop_statement_skip(send_event, current_expr_status_handler) else "correct"
                        else:
                            self.pop_expr_status_handler(False)
                            self.set_next_line(send_event, (self.line_number, int(False)))
                            self.remove_line_loop(self.line_number)
                            self.remove_for_declared_vars(current_expr_status_handler, send_event)
                    elif execution_info["type"] == "for_initializer":
                        get_line = False
                    else: # "for_change"
                        send_event["line"] = self.line_number
                        get_line = False
            elif isinstance(current_expr_status_handler, SwitchStatusHandler) and execution_info["type"] == "switch":
                check_result = current_expr_status_handler.check_status(send_event, execution_info)
                if check_result == "correct":
                    self.pop_expr_status_handler(False)
                    self.set_next_line(send_event, (self.line_number, execution_info["true_case_index"]))
            elif isinstance(current_expr_status_handler, ControlFlowStatusHandler):
                if current_expr_status_handler.type == execution_info["type"]:
                    check_result = current_expr_status_handler.check_status(send_event)
                    self.pop_expr_status_handler(False)
                    if execution_info["type"] == "break":
                        self.remove_line_loop(current_expr_status_handler.condition_line)
                    self.set_next_line(send_event, self.line_number)
                else:
                    check_result = "incorrect"
            elif isinstance(current_expr_status_handler, ExpressionStatusHandler) and execution_info["type"] == "expression":
                check_result = current_expr_status_handler.check_expr(send_event)
                if check_result == "correct":
                    self.pop_expr_status_handler(False)
                    self.set_next_line(send_event, self.line_number)
            elif isinstance(current_expr_status_handler, ReturnStatusHandler) and execution_info["type"] == "return":
                check_result = current_expr_status_handler.check_status(send_event)

                if check_result == "correct":
                    if (dynamic_comment_handler := self.dynamic_comment_handler_being_checked[-1] if len(self.dynamic_comment_handler_being_checked) else None) is not None:
                        # スキップせずに遷移した関数 (スキップを拒否された関数を含む) を、自力で最後まで進めて呼び出し元へ戻る
                        self.manual_clears.append(ManualClearInfo(kind = "function", func = self.func_name, line = 0, loop_type = ""))
                        for i in range(len(self.warp_broken_func_handlers) - 1, -1, -1):
                            if self.warp_broken_func_handlers[i] is dynamic_comment_handler:
                                del self.warp_broken_func_handlers[i]
                                self.leave_warp_broken_region()
                                break
                        # 呼び出し元では呼び出し行を完遂させるので、その行番を送る (void関数の呼び出し文は次の行に戻るため、次の行番ではいけない)
                        send_event["line"] = self.call_line_being_checked[-1]
                        send_event["return_value"] = current_expr_status_handler.result
                        send_event["items"] = self.vars_tracker.get_value()
                        dynamic_comment_handler.set_function_comment(current_expr_status_handler.result)

                    self.remove_line_loop_of_frame_by_return()
                    self.pop_top_expr_status_handler_dict()

                if self.is_end:
                    send_event["message"] = "Congratulations!! Here is a goal!!" if self.is_english else "おめでとうございます!! ここがゴールです!!"
                    send_event["is_finished"] = True
            else:
                return "incorrect"

            if not self.is_end:
                if check_result == "incorrect":
                    return "incorrect"
                elif check_result == "next_function":
                    self.analyze_next_function(current_expr_status_handler)
                    return "after_function"

                comment_by_call = self.merge_vars_changed_by_call()
                send_event["vars_w_value_changed"] = self.get_vars_w_value_changed(
                    list(self.vars_tracker.vars_changed.keys()),
                    current_expr_status_handler.get_side_effect_values(),
                    comment_by_call
                )
                send_event["vars_w_value_unchanged"] = self.get_vars_w_value_unchanged()

                if isinstance(current_expr_status_handler, ForStatusHandler) and execution_info["type"] == "for_change":
                    send_event["vars_w_value_changed"].extend(self.get_out_of_scope_for_var_changes(current_expr_status_handler))

            send_event["skipped_function_list"] = current_expr_status_handler.get_skipped_functions()

            self.event_sender(send_event, get_line = get_line)

            if self.is_end:
                raise ProgramFinished()

            return "correct"

        # for文の初期化式で宣言される変数のアイテム取得を確認する (ngの送信はcheck_item_eventが行う)
        def check_for_var_initializer(self, current_expr_status_handler: ForStatusHandler, event: Game2DebuggerEvent) -> Literal["correct", "incorrect", "after_function"]:
            if (var_status := current_expr_status_handler.get_var_to_acquire()) is None:
                sys.exit(f"no variable to acquire is found in for statement initializer of line {current_expr_status_handler.line}")

            var_info = var_status["var_info"]
            var = (var_info["var_node"]["name"], var_info["start"])

            if not self.check_item_event(event, var, current_expr_status_handler.line, current_expr_status_handler.var_acquisition_error_count):
                current_expr_status_handler.var_acquisition_error_count += 1
                return "incorrect"

            dynamic_var_node = var_status["dynamic_var_node"]
            dynamic_comment_handler = dynamic_var_node["comments"]

            # 初期化式の自作関数が未解析なら、通常の変数宣言と同様にその関数を解析させ、戻った後に再びアイテムを取得させる
            if dynamic_comment_handler is not None and dynamic_comment_handler.current_function_comment is not None:
                self.analyze_next_function(current_expr_status_handler)
                return "after_function"

            current_expr_status_handler.var_acquisition_error_count = 0
            var_status["is_acquired"] = True

            frame_depth = self.get_declaring_frame_depth()
            variableValue_w_comment = self.vars_tracker.get_declared_var_value_w_comment(var, dynamic_var_node, frame_depth)
            self.vars_tracker.set_variable_declared(var, variableValue_w_comment, frame_depth)

            send_event = Debugger2GameEvent(
                message = f"You got item {var[0]} !!" if self.is_english else f"アイテム {var[0]} を正確に取得できました!!",
                status = "ok",
                item = DeclaredVariableInfo(declared_value = variableValue_w_comment, name = var[0], line = var[1]),
                skipped_function_list = current_expr_status_handler.get_skipped_functions_of_var(var_status)
            )

            # 全ての宣言が完了したら、通常の変数宣言と同様に値が変わった(宣言済みの)変数を送る
            if not current_expr_status_handler.is_waiting_for_var_acquisition():
                declared_var_keys = current_expr_status_handler.get_declared_var_keys()
                comment_by_call = self.merge_vars_changed_by_call()
                send_event["vars_w_value_changed"] = self.get_vars_w_value_changed(
                    [
                        varname
                        for varname in self.vars_tracker.vars_changed.keys()
                        if (varname in self.vars_tracker.vars_declared[-1] or varname in self.vars_tracker.global_var_nodes) and varname not in declared_var_keys
                    ],
                    current_expr_status_handler.get_side_effect_values(),
                    comment_by_call
                )
                send_event["vars_w_value_unchanged"] = self.get_vars_w_value_unchanged()

            # 次は同じ行の条件式の確認になるので、行番は送らない
            self.event_sender(send_event, get_line = False)

            return "correct"

        # ループを抜ける時の更新式で、スコープ外になって追跡できなくなった初期化式の変数の値の変化を、記録しておいた更新後の値で作る
        # (この後の条件式の確認でアイテムは取り除かれるが、それまでは更新後の値を表示する)
        def get_out_of_scope_for_var_changes(self, for_status_handler: ForStatusHandler) -> list[VariablePartWithValue]:
            return [
                VariablePartWithValue(item = VariableDeclarationInfo(name = name, line = line), path = [], value = value, comment = comment)
                for name, line, value, comment in self.get_out_of_scope_for_var_change_results(for_status_handler)
            ]

        # 最後の更新式で値が変わった初期化式の変数のうち、ループを抜けてスコープ外になったものの (変数名, 宣言行, 値, 部分計算のコメント)
        def get_out_of_scope_for_var_change_results(self, for_status_handler: ForStatusHandler) -> list[tuple[str, int, str, str | None]]:
            return [
                (name, line, value, comment)
                for (name, line), (value, comment) in for_status_handler.declared_var_change_results.items()
                if not self.vars_tracker.is_tracked_var((name, line))
            ]

        # for文を抜けたら、初期化式で宣言した変数をスコープ外として取り除く
        # (LLDBの追跡でもスコープ外として検知されるが、条件が最初から偽の場合は追跡より後に宣言済みになるので、ここで確実に取り除く)
        def remove_for_declared_vars(self, for_status_handler: ForStatusHandler, send_event: Debugger2GameEvent):
            if len(declared_var_keys := for_status_handler.get_declared_var_keys()) == 0:
                return

            # 宣言前にスコープを外れた変数(条件が最初から偽の場合)は、追跡の記録が残ったままだと毎ステップ取り除かれた変数として検知され、
            # 入れ子のfor文で再び宣言した後に誤って取り除かれてしまうので、記録も消す
            for var_key in declared_var_keys:
                self.vars_tracker.vars_declared[-1].pop(var_key, None)
                self.vars_tracker.previous_values[-1].pop(var_key, None)
                self.vars_tracker.vars_removed.discard(var_key)

            send_event["removed"] = [VariableDeclarationInfo(name = name, line = line) for name, line in declared_var_keys]

        def should_refuse_func_skip(self, func_name: str) -> bool:
            """プレイヤーが選んだ関数のスキップを、レベルに応じた確率で拒否するか決める"""
            if self.func_skip_refusal_count >= self.level_settings["func_skip_refusal_max"]:
                return False
            # 関数の処理の行数として、次の行が決まっている行 (実行される行) の数を使う
            func_lines = len(self.line_data[func_name]["next_lines"]) if func_name in self.line_data else 0
            rate = skip_stop_rate(self.level_settings["func_skip_refusal_rate"], func_lines, self.func_skip_refusal_count, self.executed_line_count)
            return self.level_random.random() < rate

        def refuse_func_skip(self, func_name: str) -> Game2DebuggerEvent:
            """関数のスキップを拒否したことを伝え、関数へ遷移するためのメッセージ (skip=False と func_warp) を受け取って返す"""
            self.func_skip_refusal_count += 1
            # ゲームはこの応答を受け取るとすぐに関数へ遷移し、遷移の後にこのメッセージを出す
            if self.warp_broken_region_count > 0:
                head = (
                    f"The warp device was not fixed yet, and you were warped into function \"{func_name}\"..."
                    if self.is_english else
                    f"ワープ装置はまだ直っていなかったので、関数 {func_name} に遷移してしまいました..."
                )
            elif self.has_warp_device_broken:
                head = (
                    f"The warp device broke down again, and you were warped into function \"{func_name}\" !!"
                    if self.is_english else
                    f"ワープ装置がまた壊れて、関数 {func_name} に遷移してしまいました!!"
                )
            else:
                head = (
                    f"The warp device broke down, and you were warped into function \"{func_name}\" !!"
                    if self.is_english else
                    f"ワープ装置が壊れて、関数 {func_name} に遷移してしまいました!!"
                )
            tail = (
                f"It seems to take a while to fix it, so escape from function \"{func_name}\" by yourself !!"
                if self.is_english else
                f"直るまで時間がかかりそうなので、自力で関数 {func_name} を脱出しましょう!!"
            )
            message = f"{head}\f{tail}"
            self.enter_warp_broken_region()
            self.event_sender(Debugger2GameEvent(message = message, status = "ok", func_skip_refused = True))

            # 関数へ遷移するまではヒントを出さない
            self.hint_provider = None
            if (event := self.event_receiver()) is None:
                sys.exit("no message is received after refusing a function skip")
            if event.get("skip") is not False or "func_warp" not in event:
                sys.exit("a message to move to the function has to be sent after refusing a function skip")
            return event

        def analyze_next_function(self, expression_info_being_analyzed: DynamicNonVarStatusHandler | DynamicVarInfo):
            if isinstance(expression_info_being_analyzed, DynamicNonVarStatusHandler):
                skipped_function_list = expression_info_being_analyzed.get_skipped_functions()
                current_comment_w_index = expression_info_being_analyzed.get_next_function()
            else:
                skipped_function_list = expression_info_being_analyzed["skipped_function_list"]
                current_comment_w_index = expression_info_being_analyzed["current_comment_w_index"]

            if current_comment_w_index is None:
                sys.exit("function comment is not found even though next functions is being analyzed")

            current_comment_handler, index = current_comment_w_index
            current_function_comment = current_comment_handler.current_function_comment

            if current_function_comment is None:
                sys.exit("function comment is not found even though next functions is being analyzed")

            if self.func_crnt_name != current_function_comment["func_name"]:
                sys.exit(f"function which is currently handled by current comment does not match self.func_crnt_name {self.func_crnt_name}")

            skip_question = (
                f"Will you skip function \"{self.func_crnt_name}\" ?"
                if self.is_english else
                f"遷移先の関数 {self.func_crnt_name} の処理をスキップしますか?"
            )
            if self.has_stdin_in_function(self.func_crnt_name, set()):
                skip_question = f"{self.get_stdin_notice_before_skip()}\f{skip_question}"

            self.event_sender(
                Debugger2GameEvent(
                    message = skip_question,
                    status = "ok",
                    func_skip_index = index,
                    skipped_function_list = skipped_function_list,
                    skip_bonus_target = ManualClearInfo(kind = "function", func = self.func_crnt_name, line = 0, loop_type = "")
                )
            )

            # スキップするかの選択中はヒントを出さない
            self.hint_provider = None
            event = self.event_receiver()

            if self.next_frame_num > self.frame_num:
                if (is_skip := event.get("skip")) is None:
                    sys.exit("\"skip\" attribute is not found in a sent message")

                is_skip_refused = is_skip and self.should_refuse_func_skip(self.func_crnt_name)
                if is_skip_refused:
                    event = self.refuse_func_skip(self.func_crnt_name)
                    is_skip = False

                if is_skip:
                    back_line_number = self.line_number
                    back_frame_num = self.frame_num
                    self.dynamic_comment_handler_being_checked.append(current_comment_handler)
                    self.call_line_being_checked.append(back_line_number)

                    return_value = None
                    # 呼び出し先のreturnを経て関数を抜けたか (この時点ではまだ呼び出し行に戻ってきていない)
                    is_returned = False
                    was_skipping = self.is_skipping
                    self.is_skipping = True
                    try:
                        while True:
                            self.step_conditionally()

                            if back_line_number == self.line_number and back_frame_num == self.frame_num:
                                self.remove_line_loop_of_frame_by_return()
                                break

                            if (current_expr_status_handler := self.get_expr_status_handler(False)) is None:
                                continue

                            if (result := current_expr_status_handler.check_expr_automatically()) == "end":
                                if isinstance(current_expr_status_handler, ReturnStatusHandler):
                                    self.pop_top_expr_status_handler_dict()
                                    return_value = current_expr_status_handler.result
                                    self.remove_line_loop_of_frame_by_return()
                                    is_returned = True
                                    break

                                if isinstance(current_expr_status_handler,(WhileStatusHandler, DoWhileStatusHandler, ForStatusHandler)):
                                    self.remove_line_loop(current_expr_status_handler.line)
                                self.pop_expr_status_handler(False)
                            elif result == "next_function":
                                self.analyze_next_function_of_handler_in_skip(current_expr_status_handler)
                    finally:
                        self.is_skipping = was_skipping

                    current_comment_handler.set_function_comment(return_value)
                    skip_completed_message = "function skip is completed" if self.is_english else "スキップが完了しました"
                    self.event_sender(
                        Debugger2GameEvent(
                            message = self.prepend_std_function_notifications(skip_completed_message),
                            status = "ok",
                            items = self.vars_tracker.get_value(),
                            func = self.func_crnt_name,
                            return_value = return_value,
                            # スキップ後は呼び出し行を完遂させる
                            line = back_line_number
                        )
                    )

                    if is_returned:
                        self.back_to_call_line(back_line_number, back_frame_num)
                else:
                    if (func_warp := event.get("func_warp")) is None:
                        sys.exit("func_warp is not found")

                    arg_comment_list = current_comment_handler.get_arg_comment_of_current_function()

                    if len(arg_comment_list) != len(func_warp["args"]):
                        sys.exit("number of argument comments does not match number of arguments in func warp")

                    items: list[ArgumentItemInfo] = []

                    for i, var_info in enumerate(func_warp["args"]):
                        name = var_info["var_node"]["name"]
                        line = var_info["start"]
                        variableValue_w_comment = self.vars_tracker.get_arg_value(var_info, arg_comment_list[i])
                        self.vars_tracker.set_variable_declared((name, line), variableValue_w_comment)

                        items.append(ArgumentItemInfo(name = name, line = line, declared_value = variableValue_w_comment))

                    # ゲームは関数へ遷移した後にこのメッセージを出すので、過去形にする
                    warp_message = f"Moved to function \"{self.func_crnt_name}\"" if self.is_english else f"関数 {self.func_crnt_name} に遷移しました"
                    send_event = Debugger2GameEvent(
                        message = warp_message,
                        status = "ok",
                        func = self.func_name,
                        from_line = self.line_number,
                        next_func = NextFunctionInfo(name = func_warp["name"], x = func_warp["x"], y = func_warp["y"], items = items)
                    )

                    self.set_next_line(send_event, func_warp["line"], is_func_entry = True)

                    self.event_sender(send_event)

                    self.dynamic_comment_handler_being_checked.append(current_comment_handler)
                    if is_skip_refused:
                        self.warp_broken_func_handlers.append(current_comment_handler)
                    back_line_number = self.line_number
                    back_frame_num = self.frame_num
                    self.call_line_being_checked.append(back_line_number)

                    index_scanned_currently_before = current_comment_handler.index_scanned_currently

                    # 遷移先の関数の最初の行に飛んでおく必要がある
                    self.step_conditionally()
                    # ただし、遷移先の関数に変数がある場合は予め確認しておく必要がある
                    self.vars_checker(self.line_number)

                    while True:
                        if self.analyze_frame(back_line_number):
                            continue

                        if index_scanned_currently_before < current_comment_handler.index_scanned_currently:
                            break

                        if back_line_number == self.line_number and back_frame_num == self.frame_num:
                            break

                self.dynamic_comment_handler_being_checked.pop(-1)
                self.call_line_being_checked.pop(-1)
            # ここはインライン関数が来る可能性がある? (今はまだ対応しない)
            else:
                sys.exit("error in function move")

        # スキップ中に呼び出された関数を、そのreturnまで実行して戻り値を取得する
        # (呼ばれた時点では、現在の行は呼び出し元にあり、次の行が呼び出し先の最初の行になっている)
        def analyze_next_function_in_skip(self) -> str | None:
            caller_frame_num = self.frame_num

            while True:
                self.step_conditionally()

                # 呼び出し先のreturnを経ずに呼び出し元まで戻った場合
                if self.frame_num <= caller_frame_num:
                    return None

                if (current_expr_status_handler := self.get_expr_status_handler(False)) is not None:
                    if (result := current_expr_status_handler.check_expr_automatically()) == "end":
                        if isinstance(current_expr_status_handler, ReturnStatusHandler):
                            self.pop_top_expr_status_handler_dict()
                            self.remove_line_loop_of_frame_by_return()
                            return current_expr_status_handler.result
                        elif isinstance(current_expr_status_handler, (WhileStatusHandler, DoWhileStatusHandler, ForStatusHandler)):
                            self.remove_line_loop(current_expr_status_handler.line)
                        elif isinstance(current_expr_status_handler, ControlFlowStatusHandler) and current_expr_status_handler.type == "break":
                            self.remove_line_loop(current_expr_status_handler.condition_line)

                        self.pop_expr_status_handler(False)
                    elif result == "next_function":
                        self.analyze_next_function_of_handler_in_skip(current_expr_status_handler)

        # スキップ中に、構文・計算式の次の関数呼び出しを実行し、その戻り値を計算式の解析に設定する
        def analyze_next_function_of_handler_in_skip(self, status_handler: DynamicNonVarStatusHandler):
            comment_handler, _ = status_handler.get_next_function()
            comment_handler.set_function_comment(self.analyze_next_function_in_skip())

        # 呼び出し先の関数のreturnの後(LLDBは呼び出し元までStepOut済み)に、呼び出し行を完遂待ちの行にする
        def back_to_call_line(self, call_line: int, call_frame_num: int):
            if self.next_frame_num != call_frame_num:
                sys.exit(f"function did not go back to the caller of line {call_line}")

            if self.next_line_number == call_line:
                # 戻り値を使う場合などは呼び出し行の途中に戻るので、その行の残り(または同じ行の次の関数呼び出しまで)を実行する
                self.step_conditionally()
            else:
                # 値を使わない関数呼び出し文(void関数の呼び出しなど)は呼び出し元の次の行に戻るので、進めるとその行まで実行してしまう
                # LLDBは進めずに、解析中の行だけを呼び出し行に戻す
                self.line_number = call_line
                self.frame_num = self.next_frame_num
                self.func_name = self.func_crnt_name

        def analyze_frame(self, line_number_to_back: int | None = None) -> int: # Literal[PROGRESS, CONTINUE]
            if (current_expr_status_handler := self.get_expr_status_handler(False)) is not None:
                self.hint_provider = lambda: self.get_hint_of_expr_status_handler(current_expr_status_handler)
                if (event := self.event_receiver()) is None:
                    return CONTINUE

                # for文の初期化式で宣言される変数は、条件式の確認の前にアイテムとして取得させる
                if isinstance(current_expr_status_handler, ForStatusHandler) and current_expr_status_handler.is_waiting_for_var_acquisition():
                    if self.check_for_var_initializer(current_expr_status_handler, event) == "incorrect":
                        return CONTINUE
                    # 次も同じ行の処理(残りのアイテムの取得か条件式の確認)なので進めない
                    # (関数の解析待ちの場合は、ここで進めると関数の中に入ってしまう)
                    return PROGRESS

                # ここで何が返されるかによって次のアクションに向かうか、今のアクションを解析するか、間違ったアクションをしたのかを解析する
                execution_info = event.get("execution_info")
                if (
                    execution_info is None
                    or current_expr_status_handler.line != execution_info["line"]
                    or (result := self.check_expr_status(current_expr_status_handler, execution_info)) == "incorrect"
                ):
                    self.event_sender(
                        Debugger2GameEvent(
                            message = wrong_action_message(self.is_english),
                            status = "ng",
                            analyzed_comments = current_expr_status_handler.get_analyzed_comments()
                        )
                    )
                    return CONTINUE
                elif result == "after_loop_skip":
                    return CONTINUE
                elif result == "after_function":
                    # 関数から戻った後は呼び出し行で止まり、その行の完遂(または同じ行の次の関数呼び出し)をプレイヤーが行うまで進めない
                    return PROGRESS

                # 呼び出し先の関数を抜けたら、呼び出し行に戻る
                if (
                    isinstance(current_expr_status_handler, ReturnStatusHandler)
                    and line_number_to_back is not None
                    and self.next_frame_num < self.frame_num
                ):
                    self.back_to_call_line(line_number_to_back, self.next_frame_num)
                    return PROGRESS

            self.step_conditionally()

            if line_number_to_back != self.line_number:
                self.vars_checker(self.line_number)

            return PROGRESS

        def event_receiver(self):
            # JSONが複数回に分かれて送られてくる可能性があるためパース

            # rollbackアクションにて処理を再実行している最中は一処理につきindexをインクリメントする
            # この繰り返しで、rollback_indexがlen(self.events_history)と等しくなったとき、rollback終了の合図メッセージをゲーム側に送信する
            if self.rollback_index is not None:
                event = self.events_history[self.rollback_index]
                self.rollback_index += 1
                return event

            data = conn.recv(1024)
            # ここは後々変えるかも
            if not data:
                raise NoConnection()

            event: Game2DebuggerEvent = json.loads(data.decode())

            # ヒントの要求はプログラムの状態を進めないので、events_historyに記録せずに応答し、次のメッセージを待つ
            while "hint_request" in event:
                self.send_next_action_hint()
                data = conn.recv(1024)
                if not data:
                    raise NoConnection()
                event = json.loads(data.decode())

            if "rollback_request" in event:
                self.event_sender(Debugger2GameEvent(message = "", status = "rollback_accept"))
                data = conn.recv(1024)
                # ここは後々変えるかも
                if not data:
                    raise NoConnection()

                event = json.loads(data.decode())
                if event["rollback"]:
                    self.reset_state()
                    del self.events_history[event["index"]:]
                    raise RollBack()

                self.event_sender(Debugger2GameEvent(message = "", status = "rollback_fail"))
                return None

            self.events_history.append(event)

            return event

        def get_hint_of_expr_status_handler(self, expr_status_handler: DynamicNonVarStatusHandler) -> tuple[NextActionHint, AnalyzedComments | None] | None:
            if (hint := expr_status_handler.get_next_action_hint()) is None:
                return None
            # アイテム取得待ち (for文の初期化式の変数) には解説がない
            return hint, (expr_status_handler.get_analyzed_comments() if hint["kind"] == "execution" else None)

        def send_next_action_hint(self) -> None:
            send_event = Debugger2GameEvent(message = "", status = "hint")
            if self.hint_provider is not None and (hint_info := self.hint_provider()) is not None:
                send_event["hint"], send_event["analyzed_comments"] = hint_info
            else:
                send_event["message"] = "No hint is available now" if self.is_english else "今はヒントを出せません"
            # event_senderは正しいアクションの応答に変数などの情報を加えるため使わない
            conn.sendall(json.dumps(send_event).encode('utf-8'))

        def event_sender(self, send_event: Debugger2GameEvent, get_line: bool = True) -> None:
            if self.rollback_index is not None:
                '''
                処理を再実行していき、events_historyの大きさとrollback_indexが等しくなったらプレイヤーが指定した処理を全て再実行
                できたことになるのでrollbackアクションが終了したことを示すメッセージを送信する
                同時に現時点での全ての変数の内容もゲーム側に反映させるために送信する
                '''

                if len(self.events_history) != self.rollback_index:
                    return

                send_event = Debugger2GameEvent(
                    message = "",
                    status = "rollback_success",
                    gvars = self.vars_tracker.get_global_var(),
                    vars = self.vars_tracker.get_local_var_by_frame()
                )

                # ゲーム側で行番は取得済みなのでget_lineフラグはFalseにする
                get_line = False
                self.rollback_index = None
                # 実行し直した処理で抜けた関数・ループのボーナスと、ワープ装置が直ったことは、ゲームが既に受け取っている
                self.manual_clears = []
                self.is_warp_device_fixed_to_send = False

            # 正しいアクションを実行した時のみ送信するメッセージに情報を追加していく
            # stdin_requestでは、scanf直前のprintfなどの出力をプレイヤーが確認できるように標準出力なども送る
            if send_event["status"] in ("ok", "rollback_success", "stdin_request"):
                # ポインタ自身や先頭の値が変わらなくても、指す先の配列の途中の値は変わるので、値の変化とともに毎回全て送る
                if "vars_w_value_changed" in send_event:
                    send_event["pointers"] = self.vars_tracker.get_pointee_values()

                # 標準
                send_event["std"] = self.std_messages

                send_event["files"] = self.file_info_to_send
                self.file_info_to_send = []

                send_event["memory"] = self.memory_info_to_send
                self.memory_info_to_send = []

                send_event["str"] = self.str_info_to_send
                self.str_info_to_send = []

                if self.manual_clears:
                    send_event["manual_clears"] = self.manual_clears
                    self.manual_clears = []
                if self.is_warp_device_fixed_to_send:
                    send_event["warp_device_fixed"] = True
                    self.is_warp_device_fixed_to_send = False

                if get_line and "line" not in send_event:
                    if len(self.skipped_var_declaration_lines):
                        # 初期化されていない変数はスキップされてしまうので、そのような変数があるなら最初の行数を取得する
                        send_event["line"] = int(self.skipped_var_declaration_lines[0])
                    else:
                        send_event["line"] = self.next_line_number
                    # スコープから外れて除外された変数を取り除く
                    send_event["removed"] = [
                        VariableDeclarationInfo(name = var_removed[0], line = var_removed[1])
                        for var_removed in self.vars_tracker.vars_removed
                    ]
                    self.vars_tracker.vars_removed = set()
            elif send_event["status"] == "ng":
                self.events_history.pop(-1)

            send_data = json.dumps(send_event)
            conn.sendall(send_data.encode('utf-8'))

        # 次に実行する行の処理ハンドラを登録する時に呼ばれるので、次の行の関数とフレームを使う
        # (関数の最初に実行される行がループ文の場合、現在の行はまだ呼び出し元の関数にある)
        def append_line_loop(self, type: Literal["while", "do_while", "for"], line: int):
            if (opposite_edge := self.line_data[self.func_crnt_name]["loops"].get(str(line), None)) is None:
                sys.exit("opposite edge of a loop statement is not found")

            while len(self.line_loop_dict_by_frame) <= self.next_frame_num - 2:
                self.line_loop_dict_by_frame.append({})

            crnt_line_loop_dict = self.line_loop_dict_by_frame[self.next_frame_num - 2]

            if line in crnt_line_loop_dict:
                return

            if type in ("while", "for"):
                crnt_line_loop_dict[line] = LoopLineInfo(
                    type = type, top_edge = line, bottom_edge = opposite_edge, func = self.func_crnt_name,
                    iteration = 0, skip_stop_count = 0, manual_phase = "", is_warp_broken_here = False
                )
            else:
                top_edge = min(line, opposite_edge)
                bottom_edge = max(line, opposite_edge)

                # do-whileは条件を確認する前に1回目の繰り返しを進める
                crnt_line_loop_dict[bottom_edge] = LoopLineInfo(
                    type = type, top_edge = top_edge, bottom_edge = bottom_edge, func = self.func_crnt_name,
                    iteration = 1, skip_stop_count = 0, manual_phase = "", is_warp_broken_here = False
                )

        def remove_line_loop(self, line: int):
            if self.exprs_by_line.get(str(line), {}).get("type") == "switch":
                return None

            if len(self.line_loop_dict_by_frame) <= self.frame_num - 2:
                sys.exit(f"line loop info is not found in frame layer no.{self.frame_num-2}")

            if line not in self.line_loop_dict_by_frame[self.frame_num - 2]:
                sys.exit(f"line loop info of line {line} is not found in frame layer no.{self.frame_num-2}")

            loop_line_info = self.line_loop_dict_by_frame[self.frame_num - 2].pop(line)
            # 自力で進めていた1回分の途中で、条件が偽・breakでループを抜けた
            self.complete_manual_iteration(loop_line_info)
            return loop_line_info

        def complete_manual_iteration(self, loop_line_info: LoopLineInfo):
            """自力で進めていた1回分を終えた (条件の行に戻った、またはループを抜けた) ことを、次の応答でボーナスとして伝える"""
            if loop_line_info["manual_phase"] != "iterating":
                return
            loop_line_info["manual_phase"] = ""
            if loop_line_info["is_warp_broken_here"]:
                loop_line_info["is_warp_broken_here"] = False
                self.leave_warp_broken_region()
            self.manual_clears.append(
                ManualClearInfo(kind = "loop", func = loop_line_info["func"], line = loop_line_info["top_edge"], loop_type = loop_line_info["type"])
            )

        def remove_line_loop_of_frame_by_return(self):
            # ループ情報はループ文を含む関数のフレームまでしか作られないので、ループ文のない関数から呼ばれた関数では存在しないこともある
            # 自力で進めていた1回分の途中でreturnしても、その1回分を終えたことにする
            for line_loop_dict in self.line_loop_dict_by_frame[self.frame_num-2:]:
                for loop_line_info in line_loop_dict.values():
                    self.complete_manual_iteration(loop_line_info)
            del self.line_loop_dict_by_frame[self.frame_num-2:]

        # region スキップ範囲にscanfがあるかの判定 (スキップ前にプレイヤーへ入力が必要なことを予告するため)
        def has_stdin_in_lines(self, func_name: str, lines: Iterable[int], visited_funcs: set[str]) -> bool:
            if (line_info := self.line_data.get(func_name)) is None:
                return False

            lines = set(lines)
            if lines & set(line_info["stdins"]):
                return True

            # 範囲内で呼び出される自作関数の中にscanfがあるかも調べる
            for line in lines:
                for line_expr_info in (self.exprs_by_line.get(str(line)), self.vars_tracker.declared_variables_by_line.get(str(line))):
                    for callee in self.collect_custom_function_names(line_expr_info):
                        if callee not in visited_funcs and self.has_stdin_in_function(callee, visited_funcs):
                            return True

            return False

        def has_stdin_in_function(self, func_name: str, visited_funcs: set[str]) -> bool:
            visited_funcs.add(func_name)
            # 関数ポインタ経由の呼び出しなど、func_nameが関数定義でない場合はline_dataに存在しない
            if (line_info := self.line_data.get(func_name)) is None:
                return False
            # linesには変数宣言の行が含まれないので、宣言の初期化式での呼び出しも調べられるように関数の行範囲全体を見る
            last_line = max([line_info["start"], *line_info["lines"], *map(int, line_info["next_lines"].keys())])
            return self.has_stdin_in_lines(func_name, range(line_info["start"], last_line + 1), visited_funcs)

        def collect_custom_function_names(self, data) -> set[str]:
            names: set[str] = set()
            if isinstance(data, dict):
                if data.get("is_custom") is True and isinstance(func_name := data.get("func_name"), str):
                    names.add(func_name)
                for value in data.values():
                    names |= self.collect_custom_function_names(value)
            elif isinstance(data, list):
                for value in data:
                    names |= self.collect_custom_function_names(value)
            return names

        def get_stdin_notice_before_skip(self) -> str:
            return (
                "This part has scanf, so you will be asked\nto input values during the skip !!"
                if self.is_english else
                "この処理にはscanfがあるため、\nスキップの途中で値の入力を求められます!!"
            )
        # endregion

        def get_warp_broken_message(self, failure: str, instruction: str) -> str:
            """ループのスキップに失敗した (ワープ装置が壊れた) ことを伝えるメッセージ。壊れたままか、前にも壊れたことがあるかで変える"""
            if self.warp_broken_region_count > 0:
                head = "The warp device was not fixed yet..." if self.is_english else "ワープ装置はまだ直っていませんでした..."
            elif self.has_warp_device_broken:
                head = "The warp device broke down again !!" if self.is_english else "ワープ装置がまた壊れてしまいました!!"
            else:
                head = f"The warp device broke down, and {failure} !!" if self.is_english else f"ワープ装置が壊れて、{failure}!!"
            tail = f"It seems to take a while to fix it, so {instruction} !!" if self.is_english else f"直るまで時間がかかりそうなので、{instruction}!!"
            return f"{head}\f{tail}"

        def enter_warp_broken_region(self):
            self.warp_broken_region_count += 1
            self.has_warp_device_broken = True

        def leave_warp_broken_region(self):
            """ワープ装置が壊れた場所 (拒否された関数、失敗したループの1回分) をプレイヤーが自力で抜けた"""
            self.warp_broken_region_count -= 1
            if self.warp_broken_region_count == 0:
                self.is_warp_device_fixed_to_send = True

        def is_waiting_for_true_loop_condition(self, loop_status_handler: DynamicNonVarStatusHandler) -> bool:
            """ループの条件の行で、条件が真と分かっていて、その確認(プレイヤーの条件の確認に当たる処理)の前か"""
            if isinstance(loop_status_handler, (WhileStatusHandler, DoWhileStatusHandler)):
                return loop_status_handler.result is True
            if isinstance(loop_status_handler, ForStatusHandler):
                # for文では更新式を済ませた後に条件式を確認するので、更新式が残っている間は対象にしない
                return (
                    loop_status_handler.initializer is None
                    and not loop_status_handler.is_waiting_for_var_acquisition()
                    and (loop_status_handler.change is None or loop_status_handler.change["dynamic_expr"] is None)
                    and loop_status_handler.condition["result"] is True
                    and not loop_status_handler.condition["is_check_completed"]
                )
            return False

        def should_stop_loop_skip(self, loop_status_handler: DynamicNonVarStatusHandler, loop_line_info: LoopLineInfo, skipped_iterations: int, is_jump: bool) -> bool:
            """ループを飛ばしている間、条件の行に戻ってきた(次の繰り返しが始まる)ときに、飛ばすのを止めるか決める

            is_jump: 「スキップしない」を選んで、ランダムな繰り返しまで飛ばしている
            """
            if is_jump:
                return self.loop_random.random() < loop_jump_stop_rate(skipped_iterations)
            if loop_line_info["skip_stop_count"] >= self.level_settings["loop_skip_stop_max"]:
                return False

            # ループの処理の行数として、ループの範囲で次の行が決まっている行 (実行される行) の数を使う
            next_lines = self.line_data[self.func_name]["next_lines"] if self.func_name in self.line_data else {}
            body_lines = sum(1 for line in next_lines if loop_line_info["top_edge"] <= int(line) <= loop_line_info["bottom_edge"])
            rate = loop_skip_stop_rate(self.level_settings["loop_skip_stop_rate"], body_lines, loop_line_info["skip_stop_count"], skipped_iterations)
            return self.loop_random.random() < rate

        def check_loop_statement_skip(self, send_event: Debugger2GameEvent, current_expr_status_handler: DynamicNonVarStatusHandler):
            if (loop_line_info := self.line_loop_dict_by_frame[self.frame_num-2].get(current_expr_status_handler.line)
                if len(self.line_loop_dict_by_frame) > self.frame_num - 2 else None) is None:
                sys.exit(f"loop line info is not found in line of {current_expr_status_handler.line}")

            line_number_to_back = current_expr_status_handler.line
            back_frame_num = self.frame_num

            if loop_line_info["manual_phase"] == "waiting_check":
                # スキップが止まった後にプレイヤーが条件を確認した。この1回分はスキップを尋ねずにプレイヤーが進める
                loop_line_info["manual_phase"] = "iterating"
                send_event = Debugger2GameEvent(
                    message = "Go through this iteration by yourself !!" if self.is_english else "このループの1回分を自力で進めましょう!!",
                    status = "ok",
                    vars_w_value_changed = self.get_vars_w_value_changed(list(self.vars_tracker.vars_changed.keys())),
                    vars_w_value_unchanged = self.get_vars_w_value_unchanged(),
                    # ほかの処理の確認の応答と同じく、スキップされる関数を伝える
                    skipped_function_list = current_expr_status_handler.get_skipped_functions()
                )
                self.set_next_line(send_event, (self.line_number, int(True)))
                self.event_sender(send_event)
                return False

            # 自力で進めた1回分を終えて、条件の行に戻ってきた
            self.complete_manual_iteration(loop_line_info)
            loop_line_info["iteration"] += 1

            loop_type = loop_line_info["type"].replace("_", " ")  # do_while は do while と書く
            question = (
                f"Will you skip {loop_type} loop of line {loop_line_info['top_edge']} to {loop_line_info['bottom_edge']} ?"
                if self.is_english else
                f"{loop_line_info['top_edge']}から{loop_line_info['bottom_edge']}行の{loop_type}文の処理をスキップしますか?"
            )
            if self.has_stdin_in_lines(self.func_name, range(loop_line_info["top_edge"], loop_line_info["bottom_edge"] + 1), set()):
                question = f"{self.get_stdin_notice_before_skip()}\f{question}"
            send_event["message"] = question
            send_event["loop_skip"] = True
            send_event["skip_bonus_target"] = ManualClearInfo(kind = "loop", func = loop_line_info["func"], line = loop_line_info["top_edge"], loop_type = loop_line_info["type"])
            send_event["skipped_function_list"] = current_expr_status_handler.get_skipped_functions()

            self.event_sender(send_event)

            # スキップするかの選択中はヒントを出さない
            self.hint_provider = None
            if (event := self.event_receiver()) is None:
                raise ProgramFinished()

            if (is_skip := event.get("skip")) is None:
                sys.exit("\"skip\" attribute is not found in a sent message")
            # 「スキップしない」を選んでも、ランダムな繰り返しまで飛ばしてからプレイヤーに進めさせる
            is_jump = not is_skip

            is_stopped = False
            # このスキップで飛ばした繰り返しの回数
            skipped_iterations = 0
            # 条件の行への1回の到達につき、止めるかを1度だけ決める (for文などは同じ行で複数回処理されるため)
            is_stop_decided = False

            send_event = Debugger2GameEvent(message = "loop skip is completed" if self.is_english else "スキップが完了しました", status = "ok")

            was_skipping = self.is_skipping
            self.is_skipping = True
            try:
                while True:
                    self.step_conditionally()

                    if self.line_number != line_number_to_back or self.frame_num != back_frame_num:
                        is_stop_decided = False
                    elif not is_stop_decided and self.is_waiting_for_true_loop_condition(current_expr_status_handler):
                        is_stop_decided = True
                        loop_line_info["iteration"] += 1
                        skipped_iterations += 1
                        if self.should_stop_loop_skip(current_expr_status_handler, loop_line_info, skipped_iterations, is_jump):
                            is_stopped = True
                            break

                    # ループ本体の行の処理ハンドラは、関数スキップと同様に完了したら破棄して次の繰り返しで作り直す
                    # (残したままだと前回の解析結果が再利用され、scanfなどの標準ライブラリ関数が解析されずに実行されてしまう)
                    if (
                        (line_expr_status_handler := self.get_expr_status_handler(False)) is not None
                        and line_expr_status_handler is not current_expr_status_handler
                    ):
                        if (line_result := line_expr_status_handler.check_expr_automatically()) == "end":
                            if isinstance(line_expr_status_handler, (WhileStatusHandler, DoWhileStatusHandler, ForStatusHandler)):
                                self.remove_line_loop(line_expr_status_handler.line)
                            self.pop_expr_status_handler(False)
                        elif line_result == "next_function":
                            self.analyze_next_function_of_handler_in_skip(line_expr_status_handler)

                    if self.line_data.get(self.func_name, None) and self.line_number in self.line_data[self.func_name]["lines"]:
                        if (result := current_expr_status_handler.check_expr_automatically()) == "end":
                            if isinstance(current_expr_status_handler, ControlFlowStatusHandler) and current_expr_status_handler.type == "break":
                                # マップにて、該当するbreakのワープゾーンまで遷移させるために、current_expr_status_handler.lineをsend_eventに登録する
                                send_event["break_line_after_loop_skip"] = current_expr_status_handler.line
                                send_event["line"] = current_expr_status_handler.line
                                break
                            elif isinstance(current_expr_status_handler, (WhileStatusHandler, DoWhileStatusHandler, ForStatusHandler)):
                                # スキップ開始行に戻っているならスキップは終了目前であるため、スキップ終了の手続きを開始する
                                if current_expr_status_handler.line == line_number_to_back:
                                    send_event["line"] = line_number_to_back
                                    break
                            elif isinstance(current_expr_status_handler, ReturnStatusHandler):
                                # マップにて、該当するreturnのキャラまで遷移させるために、current_expr_status_handler.lineをsend_eventに登録する
                                send_event["return_line_after_loop_skip"] = current_expr_status_handler.line
                                send_event["line"] = current_expr_status_handler.line
                                break

                            self.pop_expr_status_handler(False)
                        elif result == "next_function":
                            self.analyze_next_function_of_handler_in_skip(current_expr_status_handler)
            finally:
                self.is_skipping = was_skipping

            if is_stopped:
                # 次の繰り返しの条件の確認から、その1回分をプレイヤーに進めさせる (プレイヤーは条件のキャラの前にいる)
                loop_line_info["manual_phase"] = "waiting_check"
                stopped_event = Debugger2GameEvent(
                    message = "", status = "ok", loop_skip_stopped = True, iteration = loop_line_info["iteration"],
                    items = self.vars_tracker.get_value(), line = line_number_to_back
                )
                if is_jump:
                    stopped_event["loop_jumped"] = True
                    stopped_message = (
                        f"You moved on to iteration {loop_line_info['iteration']} of the loop !!"
                        if self.is_english else
                        f"{loop_line_info['iteration']}回目のループに入りました!!"
                    )
                else:
                    loop_line_info["skip_stop_count"] += 1
                    stopped_message = self.get_warp_broken_message(
                        "the loop skip stopped halfway" if self.is_english else "ループのスキップが途中で止まってしまいました",
                        "go through this loop by yourself" if self.is_english else "このループを自力で進めましょう"
                    )
                    self.enter_warp_broken_region()
                    loop_line_info["is_warp_broken_here"] = True
                stopped_event["message"] = self.prepend_std_function_notifications(stopped_message)
                self.event_sender(stopped_event, get_line = False)
                return True

            if is_jump:
                # 止める繰り返しに着く前に、ループが終わった (条件が偽、break、return)
                send_event["message"] = (
                    "You went through to the end of the loop !!"
                    if self.is_english else
                    "ループの最後まで進みました!!"
                )

            send_event["message"] = self.prepend_std_function_notifications(send_event["message"])
            send_event["items"] = self.vars_tracker.get_value()

            # for文の条件が偽になって抜けた場合、初期化式で宣言した変数はスコープ外になっていて追跡できないので、最後の更新式の値を送る
            if isinstance(current_expr_status_handler, ForStatusHandler):
                send_event["items"].extend(
                    VariableInfo(name = name, line = line, variable_value = VariableValue(value = value, children = {}, pointee_values = None))
                    for name, line, value, _ in self.get_out_of_scope_for_var_change_results(current_expr_status_handler)
                )

            self.event_sender(send_event, get_line = False)

            return True

        def get_expr_status_handler(self, is_next: bool):
            frame_num = self.next_frame_num if is_next else self.frame_num
            line_number = self.next_line_number if is_next else self.line_number

            if len(self.expr_status_handler_dict_by_frame) > frame_num -2:
                return self.expr_status_handler_dict_by_frame[frame_num-2].get(line_number)

            return None

        def pop_expr_status_handler(self, is_next: bool):
            frame_num = self.next_frame_num if is_next else self.frame_num
            line_number = self.next_line_number if is_next else self.line_number

            if len(self.expr_status_handler_dict_by_frame) <= frame_num - 2:
                sys.exit(f"expr status handler dict is not found in frame no.{frame_num -2}")

            if line_number not in self.expr_status_handler_dict_by_frame[frame_num-2]:
                sys.exit(f"expr status handler is not found in line {line_number} of frame no.{frame_num - 2}")

            return self.expr_status_handler_dict_by_frame[frame_num-2].pop(line_number)

        def pop_top_expr_status_handler_dict(self):
            if len(self.expr_status_handler_dict_by_frame) == 0:
                sys.exit("no expr status handler is found in self.expr_status_handler_dict_by_frame")

            self.expr_status_handler_dict_by_frame.pop(-1)

        def register_next_expr_status_handler(self):
            frame_index = self.next_frame_num - 2
            line = self.next_line_number

            if (missing_count := frame_index - len(self.expr_status_handler_dict_by_frame) + 1) >= 1:
                self.expr_status_handler_dict_by_frame.extend({} for _ in range(missing_count))

            if line not in self.expr_status_handler_dict_by_frame[frame_index]:
                if (next_non_var_comment := self.exprs_by_line.get(str(line))) is None:
                    return None

                self.expr_status_handler_dict_by_frame[frame_index][line] = self.set_expr_status(next_non_var_comment, line)

            return self.expr_status_handler_dict_by_frame[frame_index][line]

    def create_target() -> tuple[lldb.SBDebugger, lldb.SBTarget]:
        """デバッガを作り、対象プログラムのmain関数にブレークポイントを設定したターゲットを返す (デバッガは呼び出し側で保持する)"""
        lldb.SBDebugger.Initialize()
        debugger: lldb.SBDebugger = lldb.SBDebugger.Create()
        debugger.SetAsync(False)
        target: lldb.SBTarget = debugger.CreateTargetWithFileAndArch(args.name, lldb.LLDB_ARCH_DEFAULT)
        if not target:
            print("failed in build of target")
            exit(-1)
        target.BreakpointCreateByName("main", target.GetExecutable().GetFilename())
        return debugger, target

    def error_lines(e: Exception) -> list[int]:
        """エラーの行番号をトラックする"""
        tb = e.__traceback__
        lines = [tb.tb_lineno]
        while tb is not None and tb.tb_next is not None:
            tb = tb.tb_next
            lines.append(tb.tb_lineno)
        return lines

    def launch_process(target: lldb.SBTarget):
        stdout_file = tempfile.NamedTemporaryFile(delete=False)
        stderr_file = tempfile.NamedTemporaryFile(delete=False)

        launch_info = lldb.SBLaunchInfo([])
        launch_info.SetWorkingDirectory(os.getcwd())

        launch_info.AddOpenFileAction(1, stdout_file.name, True, True)
        launch_info.AddOpenFileAction(2, stderr_file.name, True, True)

        error = lldb.SBError()
        process = target.Launch(launch_info, error)

        if not isinstance(process, lldb.SBProcess):
            sys.exit("failed in launching process")

        return stdout_file, stderr_file, process, error

    def error_message_of(e: BaseException) -> str:
        """ゲームに表示するエラー内容を返す (set_sys_exit_error_msgによる終了なら整形済みのメッセージをそのまま使う)"""
        if isinstance(e, ErrorMsgExit):
            return str(e.code)
        if isinstance(e, SystemExit):
            return format_error_msg(e.code if isinstance(e.code, str) else f"debugger exited with code {e.code}")
        return format_error_msg(f"{type(e).__name__}: {e}")

    def send_error(message: str) -> None:
        """エラー内容をゲームに送る (接続が切れていて送れない場合は出力のみ)"""
        print(message)
        try:
            conn.sendall(json.dumps(Debugger2GameEvent(message = message, status = "error")).encode('utf-8'))
        except OSError as e:
            print("failed to send the error to the game:" if args.english else "ゲームへのエラー送信に失敗しました:", e)

    print(f"[connected] {addr} is connected" if args.english else f"[接続] {addr} が接続しました")

    debugger = None
    process = None
    stdout_file = None
    stderr_file = None
    stdout_r = None
    stderr_r = None

    # スレッド内のsys.exit(SystemExit)は捕捉しないと何も出力されずに消えるため、Exceptionと合わせて捕捉してゲームに送る
    try:
        debugger, target = create_target()
        stdout_file, stderr_file, process, error = launch_process(target)

        debug_manager = DebugManager()

        while True:
            try:
                # 読み取り用にlogファイルを常にopenしておく
                stdout_r = open(stdout_file.name, "r")
                stderr_r = open(stderr_file.name, "r")

                if not error.Success() or not process or not process.IsValid():
                    print("failed in operation")
                    exit(-1)

                thread: lldb.SBThread = process.GetThreadAtIndex(0)
                if not thread.IsValid():
                    print("no valid thread found")
                    exit(-1)

                debug_manager.set_process_and_thread(process, thread)
                # 変数は次の行での値を見て考える(まず変数チェッカーで次の行に進み変数の更新を確認) => その行と前の行で構文や関数は比較する(構文内の行の移動及び関数の移動は次の行と前の行が共に必要)
                while process.GetState() == lldb.eStateStopped:
                    debug_manager.analyze_frame()
            except ProgramFinished:
                print("program finished" if args.english else "プログラムが終了しました")
                break
            except RollBack:
                print("starting rollback" if args.english else "処理の巻き戻しを実行します")
                for file in (stdout_r, stderr_r, stdout_file, stderr_file):
                    file.close()
                os.unlink(stdout_file.name)
                os.unlink(stderr_file.name)

                # 作り直す前に、止まったままの古いデバッグ対象のプロセスとデバッガを終了させる (残すと巻き戻すたびに溜まる)
                # 作り直しの途中で失敗したときに finally で二重に後片付けしないよう、終了させたものは None にする
                process.Kill()
                process = None
                lldb.SBDebugger.Destroy(debugger)
                debugger = None

                # 新しい一時ファイルを作成してプロセスを再起動
                debugger, target = create_target()
                stdout_file, stderr_file, process, error = launch_process(target)

                debug_manager.rollback_index = 0
                debug_manager.reset_state()
                debug_manager.vars_tracker.reset_state()
    except NoConnection:
        print("Disconnected from the client" if args.english else "クライアントとの接続が切れました")
    except (Exception, SystemExit) as e:
        print("line:", error_lines(e))
        send_error(error_message_of(e))
        print("サーバ終了")
    finally:
        for file in (stdout_r, stderr_r, stdout_file, stderr_file):
            if file is not None:
                file.close()
        for file in (stdout_file, stderr_file):
            if file is not None and os.path.exists(file.name):
                os.unlink(file.name)
        # デバッグ対象のプロセスを残さないように終了させる
        if process is not None and process.IsValid():
            process.Kill()
        if debugger is not None:
            lldb.SBDebugger.Destroy(debugger)
        conn.close()


# region コマンドライン引数の確認
parser = argparse.ArgumentParser(description='for the c-backdoor')
parser.add_argument('--name', type=str, required=True, help='string')
parser.add_argument('--english', action='store_true', help='Enable english mode')
parser.add_argument('--level', type=int, default=MIN_LEVEL, choices=range(MIN_LEVEL, MAX_LEVEL + 1), help='game level')
args = parser.parse_args()
# endregion

set_error_msg_language(args.english, "デバッグ中に内部エラーが発生しました")

# ゲームからの接続を1つだけ受け付ける
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
    host, port = 'localhost', 9999
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((host, port))
    s.listen()
    print(f"[サーバ起動] {host}:{port} で待機中...")
    conn, addr = s.accept()
    server_thread = threading.Thread(target=handle_client, args=(conn, addr), daemon=True)
    server_thread.start()
    server_thread.join()
