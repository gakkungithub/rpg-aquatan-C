"""ゲームが読み込む素材と、書き込むデータの場所

開発時はどちらもリポジトリのルートを基準にする (従来どおり)。
PyInstaller で作ったアプリでは、素材はアプリ内の展開先から読み、
書き込むデータは書き込み可能な ~/Library/Application Support/ に置く (.app の中に書き込むと署名が壊れるため)。
環境変数 CPD_USER_DATA_DIR があれば、書き込むデータをそこに置く (Docker のコンテナで、ソースを読み取り専用にしてデータだけをボリュームに残すため)。
"""
import os
import sys

# データの保存先のフォルダ名。ゲーム名を AquaDungeon C に変えた後も、以前のクリア記録を引き継ぐため旧名のまま残す
APP_NAME = "CProgrammingDungeon"
IS_FROZEN = bool(getattr(sys, "frozen", False))
USER_DATA_DIR_OVERRIDE = os.environ.get("CPD_USER_DATA_DIR")

# 素材 (画像・フォント・音・事前生成マップ・サーバのソース)
RESOURCE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))

# 書き込むデータ (mapdata・achievement.json・foot_print.csv)
if USER_DATA_DIR_OVERRIDE:
    USER_DATA_DIR = USER_DATA_DIR_OVERRIDE
elif IS_FROZEN:
    USER_DATA_DIR = os.path.join(os.path.expanduser("~/Library/Application Support"), APP_NAME)
else:
    USER_DATA_DIR = RESOURCE_DIR

# ステージごとの C ソース・マップデータ・コンパイル済みバイナリ
DATA_DIR = os.path.join(USER_DATA_DIR, "mapdata")

# デバッグ対象のプログラムの作業フォルダ (fopen で作るファイルの置き場所で、ゲームもここから読む)
DEBUGGEE_WORK_DIR = (os.path.join(USER_DATA_DIR, "work") if IS_FROZEN or USER_DATA_DIR_OVERRIDE
                     else os.path.join(RESOURCE_DIR, "debugger-C"))


def resource_path(relative_path: str) -> str:
    return os.path.join(RESOURCE_DIR, relative_path)


def user_data_path(relative_path: str) -> str:
    return os.path.join(USER_DATA_DIR, relative_path)


def ensure_user_dirs() -> None:
    """書き込み先のフォルダを作る (アプリの初回起動時にはまだない)"""
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(DEBUGGEE_WORK_DIR, exist_ok=True)
