# -*- mode: python ; coding: utf-8 -*-
# 配布版の macOS アプリ (AquaDungeon C.app) を作る PyInstaller の設定。
# 内部の名前 (このファイル名、EXE・COLLECT の name、bundle_identifier) は旧名のまま残す (bundle_identifier を変えると macOS が別のアプリとして扱うため)。
# scripts/build_app.sh から実行する (先に scripts/prebuild_maps.py で build/prebuilt_mapdata を作っておく)。
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
PREBUILT = os.path.join(ROOT, "build", "prebuilt_mapdata")
if not os.path.isdir(PREBUILT):
    raise SystemExit("build/prebuilt_mapdata がありません。先に scripts/prebuild_maps.py を実行してください")
# アプリのアイコン。scripts/build_app.sh が data/app_icon.png に macOS のアイコンの余白を付けて作る
ICON = os.path.join(ROOT, "build", "AppIcon.icns")
if not os.path.isfile(ICON):
    raise SystemExit("build/AppIcon.icns がありません。scripts/build_app.sh からビルドしてください")

# 素材 (読み込み専用)。app_paths.RESOURCE_DIR からの相対パスで配置する
RESOURCE_DIRS = ["font", "data", "mapchip", "charachip", "itemchip", "backgroundchip", "sound_effect"]
ROOT_IMAGES = ["arrow.png", "color_support.png", "command.png", "comment.png", "foot.png", "forward.png", "info.png",
               "item_info_close.png", "item_info_open.png", "keyboard.png", "language.png", "mouse_click.png",
               "mouse_scroll.png", "pause.png", "reaction.png", "star.png",
               "status_hp.png", "status_mp.png", "status_place.png", "status_rp.png",
               "title_code.png", "title_item.png", "title_log.png", "touch_click_guide.png",
               "touch_panel.png", "touch_scroll_guide.png", "tutorial_icon.png"]

datas = [(os.path.join(ROOT, d), d) for d in RESOURCE_DIRS]
datas += [(os.path.join(ROOT, f), ".") for f in ROOT_IMAGES]
datas += [(PREBUILT, "prebuilt_mapdata")]
# LLDB サーバは /usr/bin/python3 (Apple の LLDB 用) でソースのまま実行するので、.py をそのまま入れる。
# debugger-C/lldb (開発用の同梱 LLDB) は入れない
datas += [(os.path.join(ROOT, "debugger-C", "c-backdoor.py"), "debugger-C")]
datas += [(os.path.join(ROOT, "rpg_aquatan_utils", "types", f), os.path.join("rpg_aquatan_utils", "types"))
          for f in os.listdir(os.path.join(ROOT, "rpg_aquatan_utils", "types")) if f.endswith(".py")]
if os.path.exists(os.path.join(ROOT, "rpg_aquatan_utils", "__init__.py")):
    datas += [(os.path.join(ROOT, "rpg_aquatan_utils", "__init__.py"), "rpg_aquatan_utils")]

a = Analysis(
    [os.path.join(ROOT, "simple.py")],
    # マップ生成部の配置の段階 (generate_bit_map.py) はプレイ時にゲームの中で動かす
    pathex=[ROOT, os.path.join(ROOT, "mapdata_generator")],
    hiddenimports=["generate_bit_map", "parsed_flowchart"],
    datas=datas,
    # 解析の段階 (parse.py: libclang・graphviz) はビルド時に済ませるので入れない。
    # matplotlib は開発時の確認用画像にだけ使う。scipy は使っていない
    excludes=["scipy", "matplotlib", "clang", "graphviz", "parse", "tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CProgrammingDungeon",
    console=False,
    target_arch="arm64",
)
coll = COLLECT(exe, a.binaries, a.datas, name="CProgrammingDungeon")
app = BUNDLE(
    coll,
    name="AquaDungeon C.app",
    icon=ICON,
    bundle_identifier="io.github.gakkungithub.c-programming-dungeon",
    info_plist={
        "CFBundleName": "AquaDungeon C",
        "CFBundleDisplayName": "AquaDungeon C",
        "CFBundleShortVersionString": os.environ.get("APP_VERSION", "0.1.0"),
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
    },
)
