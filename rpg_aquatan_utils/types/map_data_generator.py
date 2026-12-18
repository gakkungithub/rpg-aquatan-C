from __future__ import annotations
import sys
import unicodedata
from typing import TypedDict
# 使う名前だけを読み込む (理由は json_data_type.py を参照)
from rpg_aquatan_utils.types.expr_descriptions import VarInfo

# エラーメッセージの言語と内部エラーの見出し。マップ生成部・デバッグシステムの起動時に set_error_msg_language() で一度だけ設定する
_is_english = False
_internal_error_header_ja = "マップ生成中に内部エラーが発生しました"

def set_error_msg_language(is_english: bool, internal_error_header_ja: str = "マップ生成中に内部エラーが発生しました"):
    global _is_english, _internal_error_header_ja
    _is_english = is_english
    _internal_error_header_ja = internal_error_header_ja

class ErrorMsgExit(SystemExit):
    """set_sys_exit_error_msg() による終了 (メッセージは表示用に整形済み)

    捕捉しなければ通常のsys.exitと同じくメッセージを出力して終了する
    """

def _char_width(ch: str) -> int:
    """全角文字は半角2文字分として数える"""
    return 2 if unicodedata.east_asian_width(ch) in ("F", "W") else 1

def _wrap_line(line: str, max_width: int) -> list[str]:
    """表示幅max_width以内で折り返す (幅内に空白があればそこで区切り、なければ幅いっぱいで区切る)"""
    result = []
    while sum(_char_width(ch) for ch in line) > max_width:
        width = 0
        limit_index = len(line)
        for i, ch in enumerate(line):
            width += _char_width(ch)
            if width > max_width:
                limit_index = i
                break

        split_index = -1
        for i in range(limit_index - 1, 0, -1):
            if line[i].isspace():
                split_index = i
                break
        if split_index == -1:
            split_index = max(limit_index, 1)

        result.append(line[:split_index].rstrip())
        line = line[split_index:].lstrip()

    result.append(line)
    return result

def format_error_msg(msg: str, msg_ja: str | None = None) -> str:
    """表示言語に合わせてエラーメッセージを選び、表示幅で折り返す

    msg: 英語のメッセージ
    msg_ja: 日本語のメッセージ。利用者がCプログラムを修正して対処できるエラーにのみ渡す。
            日本語モードで省略された場合は、内部エラーとして見出しを付けた英語のmsgを返す
    """
    if _is_english:
        text = msg
    elif msg_ja is not None:
        text = msg_ja
    else:
        text = f"{_internal_error_header_ja}:\n{msg}"

    max_width = 100
    return "\n".join(wrapped for line in text.split("\n") for wrapped in _wrap_line(line, max_width))

def set_sys_exit_error_msg(msg: str, msg_ja: str | None = None):
    """エラーメッセージを出力して終了する (引数は format_error_msg() と同じ)"""
    raise ErrorMsgExit(format_error_msg(msg, msg_ja))

class GotoRoomInfo(TypedDict):
    to_nodeID: str
    from_nodeID: str
    
class FuncInfo:
    def __init__(self, nodeID: str):
        self.start_nodeID: str = f'"{nodeID}"'
        self.args: list[VarInfo]
        self.funcs: set[str] = set()
        self.start: int = 0

    def set_func_reference(self, func: str):
        self.funcs.add(func)

    def set_start(self, line: int):
        if self.start:
            return
        self.start = line

class LineInfo:
    def __init__(self):
        self.lines: set[int] = set()
        self.loops: dict[int, int] = {}
        self.returns: set[int] = set()
        # キーの行番(int型、現在の処理の行番)から次はどの行番(次の処理)に行くか、その関係をリストアップする辞書
        # 値について、intならその行番に行く、boolキーの辞書ならその条件(if, while, do-while, for の True/Falseと、switchのcase群index)
        self.next_lines: dict[int, int | dict[int, int]] = {}
        self.stdins: set[int] = set()
        self.start = 0

    def set_execution_line(self, line: int):
        self.lines.add(line)

    def set_loop_start_and_goal(self, condition_line: int, edge_line: int):
        self.loops[condition_line] = edge_line

    def set_return(self, line: int):
        self.returns.add(line)

    def set_next_line(self, previous_line: int | tuple[int, int], next_line: int):
        if isinstance(previous_line, int):
            if previous_line == next_line:
                return True
            
            if previous_line in self.next_lines:
                return False

            self.next_lines[previous_line] = next_line
        else:
            line, condition = previous_line

            if (next_line_info := self.next_lines.get(line)) is None:
                self.next_lines[line] = {condition: next_line}
                return True

            if isinstance(next_line_info, int):
                return False

            if condition in next_line_info:
                return False

            next_line_info[condition] = next_line

        return True

    def set_stdin(self, line: int):
        self.stdins.add(line)

    def set_start(self, line: int, not_to_set: bool = False):
        if self.start or not_to_set:
            return
        self.start = line