# CLAUDE.md

このファイルは、このリポジトリで作業する Claude Code (claude.ai/code) 向けのガイドです。

## 概要

「C言語プログラムダンジョン」(C Programming Dungeon): C プログラムをダンジョンマップに変換し、プレイヤーがその実際の実行をステップ実行していく pygame 製 RPG。関数は部屋、条件文・ループ・return・計算式は話しかける NPC、変数はアイテムとして表現され、プレイヤーの各アクションがコンパイル済み C プログラムを対象とした LLDB セッションを進める。「RPG風あくあたん」の pygame エンジンからのフォーク(旧エンジン由来のイベント種別のうち、現在使われているのは `TREASURE`、`SDOOR`、`MOVE` のみ)。

## 実行方法

```bash
./scripts/setup_mac.sh        # 初回 (と依存を更新したとき)。詳細は INSTALL.md
.venv/bin/python simple.py
```

- 実質的に macOS (Apple Silicon) + Homebrew + Xcode Command Line Tools 専用。`setup_mac.sh` が `Brewfile`(python@3.13、graphviz、clang-format、llvm@20)を導入し、`.venv` に `requirements.txt` を入れ、`mapdata_for_distribute/` を `mapdata/` にコピーし、LLDB サーバ用の設定を `.local_env` に書き出す。
- ゲーム本体とマップ生成部は同じ Python(`sys.executable`)で動く。LLDB サーバは LLDB の Python モジュールと同じバージョンの Python が必要なため別に起動し、その Python と `lldb -P` のパスは `load_debugger_settings()` が環境変数 `LLDB_PYTHON` / `LLDB_PYTHONPATH` > `.local_env` > 既定値(`/opt/homebrew/opt/python@3.13/bin/python3.13` と同梱の `debugger-C/lldb/`)の順に決める。`c-backdoor.py` は `LLDB_PYTHONPATH` を `sys.path` の先頭に入れ、同梱の LLDB より優先する。同梱の LLDB は Homebrew の `llvm` 20.1.3 にリンクされているため、新しい環境では読み込めない。
- 共有型定義が `type` 文を使うため、LLDB サーバの Python は 3.12 以上が必要。
- 実行時に呼び出される外部ツール: `clang-format`、`gcc`、`dot`(graphviz)。
- Python の依存パッケージは `requirements.txt` で固定している。import 時の `import_lib.ensure_package(...)` による自動インストールも残っている。
- テストスイート、lint 設定、ビルド手順は存在しない。

特定ステージのマップ生成部のみを実行する場合(`mapdata_generator/` から実行し、`../mapdata/<stage>/` に出力される):

```bash
cd mapdata_generator && ../.venv/bin/python c-flowchart.py -p 04_conditional_branch -c ../mapdata/04_conditional_branch/04_conditional_branch.c
```

`-e` = 英語モード、`-u` = カラーユニバーサルデザインモード。

## アーキテクチャ

3つのプロセス/コンポーネントが、`rpg_aquatan_utils/types/` の型定義を共有しながら連携する:

1. **マップ生成部** (`mapdata_generator/`): `c-flowchart.py` → `parse.py`(`AST2Flowchart`。libclang の `clang.cindex` で C の AST を走査し、Graphviz の制御フローグラフ `<stage>.dot` と、関数・変数・式・行のメタデータを出力)→ `generate_bit_map.py`(`BitMapGenerator`。dot グラフから A* で部屋と通路を配置し、`<stage>.json`(マップ + イベント)、`<stage>_expression.json`(ローカル変数 `local`・グローバル変数 `global`・変数以外の計算式 `expr` の情報)、`<stage>_line.json`、`<stage>.ini` を書き出す)。
2. **ゲーム本体** (`simple.py`、約4500行の単一ファイル): `main()` 内のタイトル/ステージ選択ループ。ステージが選ばれると `clang-format -i`、マップ生成部(`tutorial`/`tutorial_en` はマップデータが生成済みでコミットされているためスキップ)、`gcc -g` を順に実行し、LLDB サーバを起動して `EventSender` 経由で接続する。モジュールレベルのグローバル変数(`PLAYER`、`MSGWND`、`ITEMWND`、`ISENGLISH` など)を多用している。大きなセクションは `# region` コメントで区切られている。
3. **LLDB サーバ** (`debugger-C/c-backdoor.py`、`cwd=debugger-C` で実行): `<stage>_expression.json` / `<stage>_line.json` を読み込み、LLDB Python API でコンパイル済みバイナリを操作し、プレイヤーの各アクションを実際のプログラム状態と照合して判定する。構文ごとのロジックは `*StatusHandler` クラス群(`If`、`While`、`DoWhile`、`For`、`Switch`、`ControlFlow`、`Expression`、`Return`)と `DynamicCommentHandler`(プレイヤーに表示する式の動的な解説を組み立てる)にある。

**ゲーム ↔ サーバ間プロトコル:** TCP `localhost:9999`、改行区切りの JSON。メッセージの形は `rpg_aquatan_utils/types/json_data_type.py` の `TypedDict` である `Game2DebuggerEvent` / `Debugger2GameEvent` で定義される。レスポンスの `status` は `"ok"`、`"ng"`(誤ったアクション → プレイヤーがダメージを受ける)、`"rollback_accept"`、`"rollback_success"`、`"rollback_fail"`、`"stdin_request"`(ループ・関数のスキップ中に scanf に到達した。ゲームはスキップを中断し、`stdin` コマンドの入力を送るとサーバがスキップを再開して、次の `stdin_request` かスキップ完了を返す)、`"error"`(サーバがエラーで終了する。`message` が表示用のエラー内容)のいずれか。

**サーバのエラー終了:** サーバの処理は `handle_client` のスレッド内で動くため、`sys.exit` は捕捉しないと何も出力されずに消える。`handle_client` が `SystemExit` と例外を捕捉して `"error"` を送り、デバッグ対象のプロセスと LLDB を後片付けする。利用者が C プログラムを直して対処できるエラーは、マップ生成部と同じ `set_sys_exit_error_msg(英語, 日本語)`(`rpg_aquatan_utils/types/map_data_generator.py`)で終了させる。ゲームは `"error"` の受信や接続切れを `DebuggerError` として扱い、ステージを終了してサーバを確実に止め(`stop_server`)、エラー内容をステージ選択画面に表示する(スコアは記録しない)。メッセージの項目を変更する場合は、TypedDict と、`simple.py`(`EventSender.receive_json` とその呼び出し元)、`c-backdoor.py`(`handle_client`)の両方を合わせて更新すること。

**巻き戻し(rollback)** は、サーバ側で記録済みの `events_history` を最初から再実行する(`rollback_index`)ことで実装されている。ゲーム側は並行して `ProgramCodeWindow.history` に `ProgramHistory` のリストを保持し、プレイヤーの位置・アイテム・ログを復元する。ゲーム側の履歴は、サーバ側の `events_history` と1対1に対応させる必要がある(`ng` 以外の応答1つにつき1件。`stdin_request` も履歴に加え、スキップ途中の地点は `history_index_not_allowed_chosen_list` で巻き戻し先に選べないようにしている)。

**共有型定義:** `rpg_aquatan_utils/types/`(`expr_descriptions.py`、`execution_info.py`、`json_data_type.py`、`map_data_generator.py`、`types.py`)が、マップ生成部・ゲーム本体・サーバ間の JSON の取り決めを定義している。マップ生成部とサーバは、これらを import するためにリポジトリのルートを `sys.path` に追加している。

**多言語対応:** ユーザー向けの文字列は `"English" if ISENGLISH else "日本語"` の形でインラインに書かれている(マップ生成部/サーバでは `is_english` / `args.english`)。メッセージを追加する際は両言語を用意すること。

## リポジトリに関する注意

- `mapdata_for_distribute/` がステージの管理対象のソース(ステージごとに `<stage>.c` を含むディレクトリ)。`mapdata/` は作業用コピーで gitignore 対象のため、ステージの C ソースの変更は `mapdata_for_distribute/` に対して行う必要がある。
- 元のあくあたんエンジン由来の Raspberry Pi(フレームバッファ)対応・マップエディタ・シェルスクリプトは削除済み。`INSTALL.md` は現在の macOS 向けセットアップ手順。
- `score.json`(ステージクリア記録)と `foot_print.csv` は実行時に書き込まれる。
