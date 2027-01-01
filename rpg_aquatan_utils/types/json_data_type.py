from __future__ import annotations
from typing import TYPE_CHECKING, TypedDict, Literal
# Python 3.9 で動く LLDB サーバからも読み込むため、NotRequired は型チェック時だけ読み込む (expr_descriptions.py を参照)
if TYPE_CHECKING:
    from typing import NotRequired
# このモジュールを import * するファイルに、型の別名 ExecutionInfo が execution_info.py からと二重に入ると、
# pyright が別名を変数とみなして注釈で使えなくなる。そのため import * をせず、別名は _ を付けて読み込み、外に出さない
from rpg_aquatan_utils.types.expr_descriptions import ExprDescription, VarInfo
from rpg_aquatan_utils.types.execution_info import ExecutionInfo as _ExecutionInfo

class CommentWindowInfo(TypedDict):
    detail: list[list[str]]
    hover: list[list[ExprDescription]]
    func_groups: list[FuncWarpGroup | None]

''' 
nameは関数の名前, x,yはワープ先の位置, argsは引数の名前をキー、その引数の情報を値とする辞書, lineは遷移元の行番, 
childrenは当関数に内包されている関数の数 (例: func1(func2+func3, func4)の場合は、引数に使われているfunc2~func4の総数の3になる) 
'''
class FuncWarp(TypedDict):
    name: str
    x: int
    y: int
    args: list[VarInfo]
    line: int
    children: int

'''
変数の階層ごとに関数の情報を取得する
nameは階層の名前(変数名), funcは関数情報のリスト
'''
class FuncWarpGroup(TypedDict):
    name: str
    func_warps: list[FuncWarp]
        
class MapData(TypedDict):
    row: int
    col: int
    default: int
    floor: int
    map: list[list[int]]
    events: list[MoveEventData | TreasureData | SDoorData]
    characters: list[CharaReturnData | CharaCheckConditionData | CharaExpressionData]
    execution_lines: dict[int | str, int]

class TreasureData(TypedDict):
    type: Literal["TREASURE"]
    x: int
    y: int
    name: str
    start: int
    end: int
    func_groups: list[FuncWarpGroup | None]
    func: str

class MoveEventData(TypedDict):
    type: Literal["MOVE"]
    x: int
    y: int
    func: str
    dest_x: int
    dest_y: int
    dest_map: str
    execution_info: _ExecutionInfo | None
    detail: CommentWindowInfo | None
    mapchip: int

class CharaReturnData(TypedDict):
    type: Literal["CHARARETURN"]
    name: str
    x: int
    y: int
    dir: int
    movetype: int
    message: str
    execution_info: _ExecutionInfo
    detail: CommentWindowInfo
    func: str

class CharaCheckConditionData(TypedDict):
    type: Literal["CHARACHECKCONDITION"]
    name: str
    x: int
    y: int
    dir: int
    moveDir: int
    movetype: int
    message: str
    func: str
    execution_info: _ExecutionInfo
    detail: CommentWindowInfo

class ExpressionDetail(TypedDict):
    expr: CommentWindowInfo
    execution_info: _ExecutionInfo

class CharaExpressionData(TypedDict):
    type: Literal["CHARAEXPRESSION"]
    name: str
    x: int
    y: int
    dir: int
    movetype: int
    message: str
    func: str
    comments: dict[int | str, ExpressionDetail]

class SDoorData(TypedDict):
    type: Literal["SDOOR"]
    x: int 
    y: int
    door_name: str
    dir: int

class LineInfoDataByFunc(TypedDict):
    lines: list[int]
    loops: dict[int | str, int]
    returns: list[int]
    next_lines: dict[int | str, int | dict[int | str, int]]
    stdins: list[int]
    start: int
    input: dict[int | str, list[int]]
    file: dict[int | str, list[dict]]
    memory: dict[int | str, list[dict]]
    string: dict[int | str, list[dict]]

class Debugger2GameEvent(TypedDict):
    message: str
    # stdin_request: スキップ中にscanfへ到達し、入力が揃い次第スキップを再開することを示す
    # error: デバッグシステムがエラーで終了することを示す (messageに表示用のエラー内容を入れる)
    # hint: hint_requestへの応答。プログラムの状態は進めない (hintがない場合は今はヒントを出せない)
    status: Literal["ok", "ng", "rollback_accept", "rollback_success", "rollback_fail", "stdin_request", "error", "hint"]
    first_func: NotRequired[str]
    line: NotRequired[int]
    from_line: NotRequired[int]
    is_end: NotRequired[Literal[True]]
    is_finished: NotRequired[Literal[True]]
    items: NotRequired[list[VariableInfo]]
    item: NotRequired[DeclaredVariableInfo]
    func: NotRequired[str]
    func_skip_index: NotRequired[int]
    # レベルにより関数のスキップを拒否したことを示す (ゲームはすぐにskip=Falseとfunc_warpを送って関数へ遷移し、遷移の後にmessageを出す)
    func_skip_refused: NotRequired[Literal[True]]
    loop_skip: NotRequired[Literal[True]]
    # スキップするかの質問 (func_skip_index、loop_skip) で、スキップせずに自力で進めたときにボーナスの対象になる関数・ループ
    skip_bonus_target: NotRequired[ManualClearInfo]
    # ループを飛ばすのを止めたことを示す (次の繰り返しの1回分をプレイヤーが条件の確認から進める)
    loop_skip_stopped: NotRequired[Literal[True]]
    # loop_skip_stoppedのうち、「スキップしない」を選んでランダムな繰り返しまで飛ばしたもの (ほかはレベルによるスキップの失敗)
    loop_jumped: NotRequired[Literal[True]]
    # loop_skip_stoppedの場合のみ。止めた繰り返しが何回目か (ゲームのログに使う)
    iteration: NotRequired[int]
    # この応答の処理で、自力で最後まで進めて抜けた関数と、自力で1回分を進め終えたループ (ゲームはHPを回復するボーナスを与える)
    manual_clears: NotRequired[list[ManualClearInfo]]
    # この応答の処理で、ワープ装置が壊れた場所 (拒否された関数、失敗したループの1回分) を全て自力で抜けた (直ったことを伝える)
    warp_device_fixed: NotRequired[Literal[True]]
    break_line_after_loop_skip: NotRequired[int]
    return_line_after_loop_skip: NotRequired[int]
    skipped_function_list: NotRequired[list[list[str]] | None]
    next_func: NotRequired[NextFunctionInfo]
    vars_w_value_changed: NotRequired[list[VariablePartWithValue]]
    vars_w_value_unchanged: NotRequired[list[VariablePartWithValue]]
    # vars_w_value_changedがある応答での、全てのポインタの指す先の値
    pointers: NotRequired[list[PointerWithValues]]
    return_value: NotRequired[str]
    gvars: NotRequired[list[DeclaredVariableInfo]]
    vars: NotRequired[list[list[DeclaredVariableInfo]]]
    std: NotRequired[list[str]]
    files: NotRequired[list[FileInfo]]
    memory: NotRequired[list[MemoryAllocation | MemoryFree]]
    str: NotRequired[list[StrcpyInfo]]
    removed: list[VariableDeclarationInfo]
    analyzed_comments: AnalyzedComments | None
    hint: NotRequired[NextActionHint]

class ManualClearInfo(TypedDict):
    kind: Literal["function", "loop"]
    func: str  # 関数名 (ループならループのある関数)
    line: int  # ループの先頭の行 (関数では0)
    loop_type: str  # ループの種類 (while / do_while / for。関数では空)

class DeclaredVariableInfo(TypedDict):
    name: str
    line: int
    declared_value: VariableValueWComment

class VariableValueWComment(TypedDict):
    value: str | None
    type: str
    comment: str | None
    children: dict[str, VariableValueWComment]
    initialized: bool
    pointee_values: PointeeValues | None
    
class VariableInfo(TypedDict):
    name: str
    line: int
    variable_value: VariableValue

class VariableValue(TypedDict):
    value: str | None
    children: dict[str, VariableValue]
    pointee_values: PointeeValues | None

class PointeeValues(TypedDict):
    """ポインタの指す先の配列 (または変数、確保したメモリ) の値の並び"""
    first_offset: int  # valuesの先頭の要素の、ポインタから数えたオフセット (p-2から始まるなら-2)
    values: list[int | float | str | None]  # 読めない要素はNone
    is_range_known: bool  # Falseなら、指す先の範囲が分からないので、前後の決まった数だけを読んだもの
    # 範囲の中だが、多すぎるのでvaluesに含めなかった要素の数
    more_before: int
    more_after: int

class PointerWithValues(TypedDict):
    item: VariableDeclarationInfo
    path: list[str]
    pointee_values: PointeeValues

class VariablePartWithValue(TypedDict):
    item: VariableDeclarationInfo
    path: list[str]
    value: str | None
    # 副作用演算子(=, +=, ++ など)によって値が変わった場合の、その部分計算のコメント (該当しない場合はNone)
    comment: str | None

class VariableDeclarationInfo(TypedDict):
    name: str
    line: int

class NextFunctionInfo(TypedDict):
    name: str
    x: int
    y: int
    items: list[ArgumentItemInfo]

class ArgumentItemInfo(TypedDict):
    name: str
    line: int
    declared_value: VariableValueWComment

class AnalyzedComments(TypedDict):
    type: Literal["if", "while", "do_while", "for", "for_initializer", "for_change", "switch", "continue", "break", "expression", "return"]
    line: int
    comments: list[ExecutionAndResult]

# 次に取るべき行動 (MPを消費して得るヒント)
class NextActionHint(TypedDict):
    # execution: 構文・計算式のキャラまたはイベント, item: 宝箱 (変数の宣言), stdin: stdinコマンドでのscanfへの入力
    kind: Literal["execution", "item", "stdin"]
    # executionの場合のみ。ExecutionInfoのtypeとline
    type: NotRequired[Literal["if", "while", "do_while", "for", "for_initializer", "for_change", "switch", "continue", "break", "expression", "return"]]
    line: NotRequired[int]
    # executionの場合で分岐の結果が確定しているときのみ
    # (ifはtrue_condition_index, while/do_while/forはcondition, switchはtrue_case_index。関数の解析待ちで未確定ならキーを持たない)
    result: NotRequired[int | bool | None]
    # itemの場合のみ
    item: NotRequired[ItemInfo]
    # stdinの場合のみ
    scanf_format: NotRequired[str]

class ExecutionAndResult(TypedDict):
    execution: str
    result: str | None

class FileInfo(TypedDict):
    type: Literal["fopen", "fclose"]
    address: str | None
    # fopenの場合のみ
    filename: NotRequired[str]
    varname: NotRequired[str]

class MemoryAllocation(TypedDict):
    type: Literal["malloc", "realloc"]
    size: str
    vartype: str
    # reallocの場合のみ、元のメモリのアドレス
    source_address: str | None

class MemoryFree(TypedDict):
    type: Literal["free"]
    varname: str
    address: str | None

class StrcpyInfo(TypedDict):
    # コピーされた文字列 (ダブルクォート込み)
    value: str | None
    # コピー元とコピー先の計算式の文字列
    original: str
    destination: str

class Game2DebuggerEvent(TypedDict):
    stdin: NotRequired[str]
    item: NotRequired[ItemInfo]
    start: NotRequired[int]
    end: NotRequired[int]
    skip: NotRequired[bool]
    func_warp: NotRequired[FuncWarp]
    execution_info: NotRequired[_ExecutionInfo]
    rollback_request: NotRequired[Literal[True]]
    rollback: NotRequired[bool]
    index: NotRequired[int]
    hint_request: NotRequired[Literal[True]]


class ItemInfo(TypedDict):
    name: str
    line: int
