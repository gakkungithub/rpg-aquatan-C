# CLAUDE.md

このファイルは、このリポジトリで作業する Claude Code (claude.ai/code) 向けのガイドです。

## 概要

「C言語プログラムダンジョン」(C Programming Dungeon): C プログラムをダンジョンマップに変換し、プレイヤーがその実際の実行をステップ実行していく pygame 製 RPG。関数は部屋、条件文・ループ・return・計算式は話しかける NPC、変数はアイテムとして表現され、プレイヤーの各アクションがコンパイル済み C プログラムを対象とした LLDB セッションを進める。「RPG風あくあたん」の pygame エンジンからのフォーク(旧エンジンのイベント種別 `SDOOR`、`MOVE`、`AUTO` などは `README_simple.md` を参照)。

## 実行方法

```bash
mv mapdata_for_distribute mapdata   # 初回のみ。mapdata/ は gitignore 対象で、ステージの読み書きはここで行われる
python3.13 simple.py
```

- 実質的に macOS + Homebrew 専用。Python **3.13** が必要(`Pipfile` の 3.11 は古い情報)。`simple.py` は LLDB サーバを `/opt/homebrew/opt/python@3.13/bin/python3.13` というハードコードされたインタプリタで起動し、`debugger-C/lldb/` は CPython 3.13/darwin 向けにビルドされた LLDB バインディングを同梱したもの。
- 実行時に呼び出される外部ツール: `clang-format`、`gcc`、`dot`(graphviz)。
- Python の依存パッケージは import 時に `import_lib.ensure_package(...)` で自動インストールされる(pygame、ephem、clang、graphviz、pydot)。`generate_bit_map.py` は numpy、scipy、matplotlib、`astar`(python-astar)も必要とするが、これらは自動インストール *されない*。
- テストスイート、lint 設定、ビルド手順は存在しない。

特定ステージのマップ生成部のみを実行する場合(`mapdata_generator/` から実行し、`../mapdata/<stage>/` に出力される):

```bash
cd mapdata_generator && python3.13 c-flowchart.py -p 04_conditional_branch -c ../mapdata/04_conditional_branch/04_conditional_branch.c
```

`-e` = 英語モード、`-u` = カラーユニバーサルデザインモード。

## アーキテクチャ

3つのプロセス/コンポーネントが、`rpg_aquatan_utils/types/` の型定義を共有しながら連携する:

1. **マップ生成部** (`mapdata_generator/`): `c-flowchart.py` → `parse.py`(`AST2Flowchart`。libclang の `clang.cindex` で C の AST を走査し、Graphviz の制御フローグラフ `<stage>.dot` と、関数・変数・式・行のメタデータを出力)→ `generate_bit_map.py`(`BitMapGenerator`。dot グラフから A* で部屋と通路を配置し、`<stage>.json`(マップ + イベント)、`<stage>_expression.json`(ローカル変数 `local`・グローバル変数 `global`・変数以外の計算式 `expr` の情報)、`<stage>_line.json`、`<stage>.ini` を書き出す)。
2. **ゲーム本体** (`simple.py`、約7000行の単一ファイル): `main()` 内のタイトル/ステージ選択ループ。ステージが選ばれると `clang-format -i`、マップ生成部(`tutorial`/`tutorial_en` はマップデータが生成済みでコミットされているためスキップ)、`gcc -g` を順に実行し、LLDB サーバを起動して `EventSender` 経由で接続する。モジュールレベルのグローバル変数(`PLAYER`、`MSGWND`、`ITEMWND`、`ISENGLISH` など)を多用している。大きなセクションは `# region` コメントと figlet のアスキーアートバナーで区切られている。
3. **LLDB サーバ** (`debugger-C/c-backdoor.py`、`cwd=debugger-C` で実行): `<stage>_expression.json` / `<stage>_line.json` を読み込み、LLDB Python API でコンパイル済みバイナリを操作し、プレイヤーの各アクションを実際のプログラム状態と照合して判定する。構文ごとのロジックは `*StatusHandler` クラス群(`If`、`While`、`DoWhile`、`For`、`Switch`、`ControlFlow`、`Expression`、`Return`)と `DynamicCommentHandler`(プレイヤーに表示する式の動的な解説を組み立てる)にある。

**ゲーム ↔ サーバ間プロトコル:** TCP `localhost:9999`、改行区切りの JSON。メッセージの形は `rpg_aquatan_utils/types/json_data_type.py` の `TypedDict` である `Game2DebuggerEvent` / `Debugger2GameEvent` で定義される。レスポンスの `status` は `"ok"`、`"ng"`(誤ったアクション → プレイヤーがダメージを受ける)、`"rollback_accept"`、`"rollback_fail"` のいずれか。メッセージの項目を変更する場合は、TypedDict と、`simple.py`(`EventSender.receive_json` とその呼び出し元)、`c-backdoor.py`(`handle_client`)の両方を合わせて更新すること。

**巻き戻し(rollback)** は、サーバ側で記録済みの `events_history` を最初から再実行する(`rollback_index`)ことで実装されている。ゲーム側は並行して `ProgramCodeWindow.history` に `ProgramHistory` のリストを保持し、プレイヤーの位置・アイテム・ログを復元する。

**共有型定義:** `rpg_aquatan_utils/types/`(`expr_descriptions.py`、`execution_info.py`、`json_data_type.py`、`map_data_generator.py`、`types.py`)が、マップ生成部・ゲーム本体・サーバ間の JSON の取り決めを定義している。マップ生成部とサーバは、これらを import するためにリポジトリのルートを `sys.path` に追加している。

**多言語対応:** ユーザー向けの文字列は `"English" if ISENGLISH else "日本語"` の形でインラインに書かれている(マップ生成部/サーバでは `is_english` / `args.english`)。メッセージを追加する際は両言語を用意すること。

## リポジトリに関する注意

- `mapdata_for_distribute/` がステージの管理対象のソース(ステージごとに `<stage>.c` を含むディレクトリ)。`mapdata/` は作業用コピーで gitignore 対象のため、ステージの C ソースの変更は `mapdata_for_distribute/` に対して行う必要がある。
- `debugger-C/c-backdoor_1.py` は `c-backdoor.py` のほぼ複製の別版で、ゲームからは起動されない。`debugger-C/checking_lldb.py` は現在コメントアウトされている「LLDB チェック」モード用。
- `mapeditor.py` と `*.sh` スクリプトは元のあくあたんエンジン(Raspberry Pi のフレームバッファ構成)の名残で、ダンジョンの処理フローには含まれない。
- `score.json`(ステージクリア記録)と `foot_print.csv` は実行時に書き込まれる。
