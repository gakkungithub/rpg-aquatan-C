'''計算式コメントの型情報'''
from __future__ import annotations
from typing import TYPE_CHECKING, TypedDict, Literal, Union
# LLDB サーバは Apple の LLDB に合わせて Python 3.9 で動くため、3.11 で追加された NotRequired は型チェック時だけ読み込む
# (from __future__ import annotations により注釈は実行時に評価されない)
if TYPE_CHECKING:
    from typing import NotRequired

ExprDescriptionPart = Union[
    "ExprIdPart",
    "TextPart",
    "ScalarVariablePart",
    "StructVariablePart",
    "ArrayVariablePart",
    "MacroPart",
    "UnaryExprPart",
    "AddressOperandPart",
    "AssignmentExprPart",
]

class FuncReference(TypedDict):
    name: str
    children: NotRequired[int]

class ExprIdPart(TypedDict):
    expr_id: int

class TextPart(TypedDict):
    text: str

class ScalarVariablePart(TypedDict):
    name: str
    category: Literal["scalar"]
    value_type: str

class StructVariablePart(TypedDict):
    parent: ScalarVariablePart | ArrayVariablePart
    category: Literal["struct"]
    members: list[str]
    # membersの各要素にアクセスする演算子 ("." または "->")。membersと同じ長さ
    # この情報を持たない生成済みのマップデータもあるため NotRequired にしている
    member_operators: NotRequired[list[Literal[".", "->"]]]
    value_type: str

class ArrayVariablePart(TypedDict):
    parent: ScalarVariablePart | StructVariablePart
    category: Literal["array"]
    indexes: list[ExprIdPart | TextPart]
    value_type: str

class MacroPart(TypedDict):
    macro: str

class UnaryExprPart(TypedDict):
    operator: Literal["+", "-", "!", "~", "++", "--"]
    operand_id: int
    is_front_operator: bool

class AddressOperandPart(TypedDict):
    addr_operator: Literal["*", "&"]
    operand_id: int
    result_type: str

class AssignmentExprPart(TypedDict):
    operator: Literal[
        "=",
        "+=", "-=", "*=", "/=", "%=",
        "&=", "|=", "^=", "<<=", ">>="
    ]
    left_operand_id: int
    right_operand_id: int

'''
関数コメントはexprリスト, descriptionリストのどちらに含まれているか、is_customの真偽によってexpr_descriptionによるコメントの構築の仕方を変える
descriptionリストかつis_custom is Trueなら、self.is_englishによって、TextPart(text = f"execute function {func_name} with") + TextPart(text = f"for #{i+1} argument,"), TextPart(text = f"として関数{func_name}を実行します") + TextPart(text = f"を{i+1}個目の実引数,")のどちらかを加える
exprリストかつis_custom is Trueなら、TextPart(text=FunctionPart["func_name"]), TextPart("("), TextPart(")")といったPartを加える
is_custom is Falseについてもそれぞれのルールで構築する
'''
class FunctionComment(TypedDict):
    func_name: str
    is_custom: bool
    description: list[TextPart | ExprIdPart]
    expr: list[TextPart | ExprIdPart]
    # 標準ライブラリ関数の動的解析に必要な情報 (標準ライブラリ関数かつ情報がある場合のみ)
    std_info: NotRequired[StandardFunctionInfo]

class StandardFunctionInfo(TypedDict, total=False):
    # scanfのフォーマット文字列 (ダブルクォート込み)
    format: str
    # fopenで開くファイル名 (ダブルクォート込み)
    filename: str
    # fopenの戻り値の代入先の変数名
    varname: str
    # malloc, reallocの戻り値の代入先のポインタが指す型
    vartype: str
    # malloc, reallocのサイズ引数の文字列
    size: str

class Comment(TypedDict):
    id: int
    comment: ExprDescription | FunctionComment
    execution_condition: dict[int | str, bool]
    expr_type: str

class ExprDescription(TypedDict):
    description: list[ExprDescriptionPart]
    expr: list[ExprDescriptionPart]

# 変数の初期化情報のためのクラス
class VarNode(TypedDict):
    name: str
    type: str
    children: list[VarNode]
    comments: list[Comment]
    funcs: list[FuncReference]
    initialized: bool

class VarInfo(TypedDict):
    var_node: VarNode
    start: int
    end: int

class ExprNodeInfo(TypedDict):
    funcs: list[FuncReference]
    comments: list[Comment]
    line: int

NonVarComment = Union[
    "IfConditionsComment",
    "WhileConditionComment",
    "DoWhileConditionComment",
    "ForComment",
    "SwitchConditionComment",
    "ControlFlowComment",
    "ExpressionComment",
    "ReturnComment",
]

# # IfExecutionInfo 
# # 最初の if の行をキーとして登録する
# # 条件式を値として登録する
# # condition A ~ condition B の行情報も登録しておく
# # その行番内にあればスキップしない ( {} の最後の } で止まらないようにする )
class IfConditionsComment(TypedDict):
    type: Literal["if"]
    conditions: list[IfConditionComment]

class IfConditionComment(TypedDict):
    line: int
    comments: list[Comment]

# # WhileExecutionInfo
# # condition A の行をキーとして登録する 条件式を値として登録する?
class WhileConditionComment(TypedDict):
    type: Literal["while"]
    condition: list[Comment]

# # DoWhileExecutionInfo
# # condition A の行をキーとして登録する 条件式を値として登録する?
class DoWhileConditionComment(TypedDict):
    type: Literal["do_while"]
    condition: list[Comment]

# # ForExecutionInfo
# # condition A の行をキーとして登録する 条件式を値として登録する
class ForComment(TypedDict):
    type: Literal["for"]
    initializer: NotRequired[list[Comment]]
    var_initializer: NotRequired[list[VarInfo]]
    condition: list[Comment]
    change: NotRequired[list[Comment]]

# # SwitchCaseExecutionInfo
# # condition A の行をキーとして登録する
# # caseごとの条件を登録しておく
class SwitchConditionComment(TypedDict):
    type: Literal["switch"]
    condition: list[Comment]
    case_exprs: list[list[SwitchCaseComment]]
    default_index: NotRequired[int]
    default_line: NotRequired[int]

class SwitchCaseComment(TypedDict):
    comments: list[Comment]
    line: int

# # ControlFlowInfo
# # break, continueまたはgotoラベルの行番をキーとして登録する (gotoラベルはまだ対応していない。今後余裕があれば対応する)
class ControlFlowComment(TypedDict):
    type: Literal["break", "continue"]
    condition_line: int

# # ExpressionExecutionInfo
# # expressionの行番をキーとして登録する
# # その計算式を値として登録する
class ExpressionComment(TypedDict):
    type: Literal["expression"]
    expr: list[Comment]

class ReturnComment(TypedDict):
    type: Literal["return"]
    expr: list[Comment]
    # void関数の終了 (閉じ波括弧またはreturn;) ならTrue (生成済みのtutorialには存在しない)
    is_void: NotRequired[bool]
