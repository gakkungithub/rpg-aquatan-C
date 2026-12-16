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
- **LLDB サーバ (`c-backdoor.py`) と共有型定義は Python 3.9 で動く書き方を保つこと。** 配布版のアプリは Xcode Command Line Tools の LLDB (`xcrun lldb -P`) と `/usr/bin/python3` (3.9) でサーバを動かすため。f-string の中で外側と同じ引用符を使わない、`type` 文・`match` 文を使わない、`X | Y` は `from __future__ import annotations` のある注釈内だけ、`NotRequired` は `TYPE_CHECKING` の中で読み込む。ゲーム本体とマップ生成部は 3.13 のままでよい。
- 実行時に呼び出される外部ツール: `clang-format`、`gcc`、`dot`(graphviz)。
- Python の依存パッケージは `requirements.txt` で固定している。import 時の `import_lib.ensure_package(...)` による自動インストールも残っている。
- 配布版の macOS アプリは `scripts/build_app.sh` で作る (`scripts/prebuild_maps.py` で C の解析だけを事前に行い、`packaging/CProgrammingDungeon.spec` で PyInstaller を実行)。詳細は INSTALL.md。
- ファイルの場所は `app_paths.py` で決める。素材は `resource_path()`(アプリでは展開先)、書き込むデータ(`DATA_DIR` = `mapdata/`、`achievement.json`、`foot_print.csv`、デバッグ対象の作業フォルダ `DEBUGGEE_WORK_DIR`)は開発時はリポジトリ直下と `debugger-C/`、アプリでは `~/Library/Application Support/CProgrammingDungeon/`。起動フォルダからの相対パスでファイルを読み書きしないこと。サーバとマップ生成部はマップデータの場所を環境変数 `RPG_DATA_DIR` で受け取る。
- `resource_path("prebuilt_mapdata")` があるとき(アプリ)は、同梱の解析結果(`<stage>.dot`、`<stage>_parsed.pickle`)をコピーし、部屋の配置だけをゲームのプロセス内で生成する(`prepare_prebuilt_mapdata` → `generate_map_layout`。アプリの `sys.executable` はアプリ本体なので c-flowchart.py を別プロセスで動かせない)。マップ生成部の `sys.exit` は `MapPreparationError` に変換してステージ選択画面に表示する。アプリでは確認用画像 `fc_*.png` / `bm_*.png` を作らない。
- マップ生成部は scipy を使わない(畳み込みと膨張処理は `generate_bit_map.py` の numpy 実装)。matplotlib は開発時の `bm_*.png` の出力にだけ使い、必要になったときに import する。
- テストスイートと lint 設定は存在しない。

特定ステージのマップ生成部のみを実行する場合(`mapdata_generator/` から実行し、`../mapdata/<stage>/` に出力される):

```bash
cd mapdata_generator && ../.venv/bin/python c-flowchart.py -p 04_conditional_branch -c ../mapdata/04_conditional_branch/04_conditional_branch.c
```

`-e` = 英語モード、`-u` = カラーユニバーサルデザインモード。

## アーキテクチャ

3つのプロセス/コンポーネントが、`rpg_aquatan_utils/types/` の型定義を共有しながら連携する:

1. **マップ生成部** (`mapdata_generator/`): `c-flowchart.py`(`--parse-only` で解析結果だけを保存。保存・読み込みと配置の呼び出しは `parsed_flowchart.py`)→ `parse.py`(`AST2Flowchart`。libclang の `clang.cindex` で C の AST を走査し、Graphviz の制御フローグラフ `<stage>.dot` と、関数・変数・式・行のメタデータを出力)→ `generate_bit_map.py`(`BitMapGenerator`。dot グラフから A* で部屋と通路を配置し、`<stage>.json`(マップ + イベント)、`<stage>_expression.json`(ローカル変数 `local`・グローバル変数 `global`・変数以外の計算式 `expr` の情報)、`<stage>_line.json`、`<stage>.ini` を書き出す)。
2. **ゲーム本体** (`simple.py`、約5800行の単一ファイル): `main()` 内のタイトル/ステージ選択ループ。ステージが選ばれると `clang-format -i`、マップ生成部(`tutorial`/`tutorial_en` はマップデータが生成済みでコミットされているためスキップ)、`gcc -g` を順に実行し、LLDB サーバを起動して `EventSender` 経由で接続する。モジュールレベルのグローバル変数(`PLAYER`、`MSGWND`、`ITEMWND`、`ISENGLISH` など)を多用している。大きなセクションは `# region` コメントで区切られている。
3. **LLDB サーバ** (`debugger-C/c-backdoor.py`。作業フォルダ `app_paths.DEBUGGEE_WORK_DIR` で実行し、そこがデバッグ対象プログラムの作業フォルダになる): `<stage>_expression.json` / `<stage>_line.json` を読み込み、LLDB Python API でコンパイル済みバイナリを操作し、プレイヤーの各アクションを実際のプログラム状態と照合して判定する。構文ごとのロジックは `*StatusHandler` クラス群(`If`、`While`、`DoWhile`、`For`、`Switch`、`ControlFlow`、`Expression`、`Return`)と `DynamicCommentHandler`(プレイヤーに表示する式の動的な解説を組み立てる)にある。

**ゲーム ↔ サーバ間プロトコル:** TCP `localhost:9999`、改行区切りの JSON。メッセージの形は `rpg_aquatan_utils/types/json_data_type.py` の `TypedDict` である `Game2DebuggerEvent` / `Debugger2GameEvent` で定義される。レスポンスの `status` は `"ok"`、`"ng"`(誤ったアクション → プレイヤーがダメージを受ける)、`"rollback_accept"`、`"rollback_success"`、`"rollback_fail"`、`"stdin_request"`(ループ・関数のスキップ中に scanf に到達した。ゲームはスキップを中断し、`stdin` コマンドの入力を送るとサーバがスキップを再開して、次の `stdin_request` かスキップ完了を返す)、`"error"`(サーバがエラーで終了する。`message` が表示用のエラー内容)、`"hint"`(`hint_request` への応答)のいずれか。

**サーバのエラー終了:** サーバの処理は `handle_client` のスレッド内で動くため、`sys.exit` は捕捉しないと何も出力されずに消える。`handle_client` が `SystemExit` と例外を捕捉して `"error"` を送り、デバッグ対象のプロセスと LLDB を後片付けする。利用者が C プログラムを直して対処できるエラーは、マップ生成部と同じ `set_sys_exit_error_msg(英語, 日本語)`(`rpg_aquatan_utils/types/map_data_generator.py`)で終了させる。ゲームは `"error"` の受信や接続切れを `DebuggerError` として扱い、ステージを終了してサーバを確実に止め(`stop_server`)、エラー内容をステージ選択画面に表示する(スコアは記録しない)。メッセージの項目を変更する場合は、TypedDict と、`simple.py`(`EventSender.receive_json` とその呼び出し元)、`c-backdoor.py`(`handle_client`)の両方を合わせて更新すること。

**ヒント:** プレイヤーは MP を `HINT_MP_COST`(1)消費して、次に取るべき行動のヒントを得られる(M キーまたはステータスウィンドウのボタン → 確認の選択肢 `'hint'`)。ゲームが `hint_request` を送ると、サーバは `event_receiver` の中で応答し(`events_history` には記録しない)、そのまま次のメッセージを待つ。応答の `hint`(`NextActionHint`)は次の行動の種類(構文・計算式 / 宝箱 / stdin 入力)と、構文なら種類・行番・分岐の結果(関数の解析待ちで未確定なら含めない)を持つ。サーバは入力を待つ箇所ごとに `hint_provider` を設定し、構文の次の行動は各 `*StatusHandler.get_next_action_hint` が返す(スキップの選択中は `None` で、ヒントを出さない)。ヒントを出せない応答(`hint` なし)では MP を消費しない。ゲームは `Map.find_hint_targets` で対象のキャラ・イベントを探し、点滅させ(チュートリアルと共通の処理)、`analyzed_comments` を設定する。構文・計算式のヒントのメッセージには、行番に加えて、最も近い対象の説明文(話しかけたときの `CodeElementWindow` の説明文の各リンクの位置に式を入れたもの。`CodeElementWindow.get_detail_text`)を載せ、条件の真偽や合致する case が分かるようにする。分岐の結果が関数の解析待ちで未確定のときは、候補を全て点滅させ、真偽を断定しない。ミニマップ(`MiniMapWindow.draw_hint_arrow`)では、プレイヤーから最も近い対象を輪で囲み、プレイヤーの点の縁から輪の縁へ直線の矢印を描く(通路に沿った経路は毎フレーム求めると重いので、向きだけを示す)。表示範囲の外の対象には、ウィンドウの縁で切った矢印を描く。矢じりも描けないほど近い(4マス以内程度)ときは輪だけになる。ミニマップの1マスの幅(`MIN_MAP_SIZE / tile_num`)は整数にならないことが多く、先に切り捨てると座標が大きいほど左上にずれるので、ミニマップ上の位置は点・輪・矢印とも `MiniMapWindow.tile_center` で求めること。ヒントの対象は `ok` / `stdin_request` / `rollback_success` を受け取ったら消える。入力を待つ箇所を追加する場合は `hint_provider` も設定すること。

**巻き戻し(rollback)** は、サーバ側で記録済みの `events_history` を最初から再実行する(`rollback_index`)ことで実装されている。ゲーム側は並行して `ProgramCodeWindow.history` に `ProgramHistory` のリストを保持し、プレイヤーの位置・アイテム・ログを復元する。ゲーム側の履歴は、サーバ側の `events_history` と1対1に対応させる必要がある(`ng` 以外の応答1つにつき1件。`stdin_request` も履歴に加え、スキップ途中の地点は `history_index_not_allowed_chosen_list` で巻き戻し先に選べないようにしている)。

**共有型定義:** `rpg_aquatan_utils/types/`(`expr_descriptions.py`、`execution_info.py`、`json_data_type.py`、`map_data_generator.py`、`types.py`)が、マップ生成部・ゲーム本体・サーバ間の JSON の取り決めを定義している。マップ生成部とサーバは、これらを import するためにリポジトリのルートを `sys.path` に追加している。

**多言語対応:** ユーザー向けの文字列は `"English" if ISENGLISH else "日本語"` の形でインラインに書かれている(マップ生成部/サーバでは `is_english` / `args.english`)。メッセージを追加する際は両言語を用意すること。

**操作方法:** ゲーム本体のグローバル変数 `INPUT_MODE`(`"keyboard"`: キーボード・マウス(既定)、`"touch"`: タッチパネル)をステージ選択画面で選び(K / T キーまたはボタン)、ステージ中は変えない。キーボード・マウスでは画面上のボタンを出さず、キーとクリックの両方を受け付ける。移動と、選択肢・巻き戻す行・ポーズ画面のページの選択には、矢印キーと WASD キーの両方を常に使える(`MOVE_KEYS`、`move_key_direction`、`held_move_key_direction`)。コマンドウィンドウに文字を打つ間と Cmd などを押している間は、WASD キーで移動しない。移動のキーかボタンを `DASH_HOLD_MS` 押し続けるとダッシュになる。矢印ボタンの入力(`cmd`)は長押しイベントのたびにしか届かず1マスの移動の合間に途切れるので、押し続けているかは入力の届き方ではなく、ボタンとキーを押している状態から判定する(`Player.update_move_hold`。ボタンはメインループが毎フレーム `held_move_button` に設定する)。タッチパネルでは画面上の矢印ボタンなど(`ArrowButtonWindow`)、ハイライトのない選択肢のボタン、コマンド入力用の画面キーボード(`OnScreenKeyboard`)を出し、ステージ中とポーズ画面ではパソコンのキーボードの入力を受け付けない(Cmd+W での終了を除く)。画面キーボードは `is_on_screen_key=True` を付けた KEYDOWN イベントを送り、文字の入力は実物のキーと同じく `CommandWindow.read_input` で処理する。操作ガイドウィンドウとポーズ画面のボタンの表示も操作方法に合わせて変わるので、操作を追加・変更する際は両方の操作方法を用意すること。選んだ操作方法は `foot_print.csv` に `input_mode,<値>` の行で記録する。

**ウィンドウのスクロール:** ステージ中のウィンドウは、ドラッグ(タッチ)とホイール(トラックパッドの2本指)の両方でスクロールでき、処理を共有している。移動量はメインループの `scroll_game_window` で `scroll_offset`(内容の端で止める)を通して反映し、ホイール(`wheel_scroll_amount` でドラッグと同じ向きに変換)ではカーソルの下のウィンドウを `game_window_under_cursor` で決める。ドラッグは、ウィンドウごとの `*_scroll_mouse_pos` をマウスを押したときに設定し、動かしている間に移動量を渡し、離したときに戻す。スクロールするウィンドウを追加する場合は、この3か所と `scroll_game_window` の対象を合わせて追加すること。ステージ一覧(`StageButtonWindow`)のスクロールも同じ `scroll_offset` / `wheel_scroll_amount` を使う。

**ポーズ画面の操作説明:** `PauseWindow` は、画像(`data/*.png`)と説明文を組にしたページを左右のボタン(キーボード・マウスでは ←/→ キーと a/d キーも。`change_guide_page`)で切り替えて表示し、右下に「今のページ / 全ページ数」を出す。ページは `guide_image_names` と `guide_texts_list` / `guide_texts_list_en` の同じ位置が対応し、各ページの画像の数と説明文の組の数をそろえること。`PauseWindow` はステージの開始時(操作方法が決まった後)に作られるので、`__init__` で `INPUT_MODE` に合う画像(`command_window_on_<操作方法>.png`、`hint_<操作方法>.png`)と説明文(タッチパネルではキーの代わりに矢印ボタン、Forward / Foot / Command ボタン、ステータスのヒントボタン)を選ぶ。操作方法で見た目が変わらない画像(`stdin.png` など)は、両方の操作方法で同じ画像を使う。操作の細部(巻き戻しの行の選び方、コマンドウィンドウの閉じ方など)は操作ガイドウィンドウでその場で分かるので、ポーズ画面では入口の操作だけを説明する。

配置は、右上の音量の設定(`SoundManageWindow`、大きさは変えない)の下端から、ステージ選択画面の見出しと同じ間隔(`StageButtonWindow.INPUT_MODE_BUTTON_TO_HEADER_GAP`)を空けて「Pause」ラベルを置き、その下にゲーム/ステージ選択画面に戻るボタン、操作説明(`guide_top_y` から)を上から順に並べる。大きさと間隔は `PauseWindow` の定数(`TITLE_FONT_SIZE`、`MENU_BUTTON_SIZE`、`GUIDE_IMAGE_SIZE`(275×220)、`GUIDE_IMAGE_GAP`、`GUIDE_TEXT_FONT_SIZE` など)にまとめてある。ステージの画面(各ステージの `.ini` の `[screen]` で 1024×768)に画像を2枚並べたとき、下端が白枠の内側から10px空くように決めてあり、画像を大きくしたり上の要素を広げたりするとはみ出す。1ページに収まる画像は2枚までなので、3枚以上になる場合はページを分けること。画像が1枚のページは、2枚並べたときの範囲の縦の中央に置く。左右のページ切り替えボタン(`GUIDE_PAGE_BUTTON_SIZE`。`Button` の `size` で、ゲーム画面の矢印ボタンの `BUTTON_WIDTH` とは別に決める)は、2枚並びの画像と画像の間の高さに置く。説明文が長いと右のボタンに重なるので、追加・変更したら両方の操作方法と両言語で、1024×768 の画面で表示を確かめること(スクリーンショットは拡大されていることがあるので、その大きさを画面サイズとみなさない)。

**ポインタの指す先の一覧:** アイテムウィンドウでポインタの行のアイコンを押すと、`PointerValueWindow` が開き、`*(p-20)` 〜 `*(p+20)` の値(`ItemValue.pointer_comments`。サーバから数値のまま届くこともあるので文字列にして描く)を並べ、`*p` の行を帯で示して縦の中央に置く。同じアイコンでもう一度押すと閉じ、ほかのポインタのアイコンで切り替わる。スクロールはほかのウィンドウと同じ(`scroll_game_window` / `game_window_under_cursor` の `"pointer"`)。キャラの説明(`CodeElementWindow`)と重なると、半透明の背景で文字が混ざり、スクロールも下のウィンドウに取られるので、アイテムウィンドウの左の、`CodeElementWindow` の下端とミニマップの上端の間に置く。位置が重なるファイルの表示(`FileWindow`)とは、後から開いた方だけを残す。どちらも、開いた後にプレイヤーが1マスでも動くか、足元・前方を調べたら閉じる(`close_item_popups`)。そのポインタがアイテムからなくなったとき(巻き戻しや関数からの戻り)も閉じる。以前の `offset` コマンドは廃止した。

## リポジトリに関する注意

- `mapdata_for_distribute/` がステージの管理対象のソース(ステージごとに `<stage>.c` を含むディレクトリ)。`mapdata/` は作業用コピーで gitignore 対象のため、ステージの C ソースの変更は `mapdata_for_distribute/` に対して行う必要がある。
- 元のあくあたんエンジン由来の Raspberry Pi(フレームバッファ)対応・マップエディタ・シェルスクリプトは削除済み。`INSTALL.md` は現在の macOS 向けセットアップ手順。
- `achievement.json`(ステージクリア記録)と `foot_print.csv` は実行時に書き込まれる。`achievement.json` はステージ名ごとの `StageAchievement`(`score`: 最後にクリアしたときの点数で上書きする、`no_mp_clear`: MP を使わずにクリアしたか。一度 true になったら戻さない)で、ゴール後に `record_goal` が一時ファイルに書いてから置き換える。`achievement.json` がないときは、以前の `score.json`(点数)と `no_mp_clear.json`(MP を使わずにクリアしたステージ名の一覧)から引き継ぐ(`load_achievements`。古いファイルは書き換えも削除もしない)。ステージ選択画面のボタンには、満点なら右上に金色のメダル、`no_mp_clear` なら左上に「MP」に斜線を引いた青い盾を描く(`StageButton`)。MP はヒントにしか使わず巻き戻しでも戻らないので、ゴール時に `INITIAL_MP` のままなら MP を使わずにクリアしたとみなす。
