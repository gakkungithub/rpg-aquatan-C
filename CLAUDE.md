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

**共有型定義:** `rpg_aquatan_utils/types/`(`expr_descriptions.py`、`execution_info.py`、`json_data_type.py`、`map_data_generator.py`、`types.py`、`level_settings.py`)が、マップ生成部・ゲーム本体・サーバ間の JSON の取り決めを定義している。マップ生成部とサーバは、これらを import するためにリポジトリのルートを `sys.path` に追加している。

**多言語対応:** ユーザー向けの文字列は `"English" if ISENGLISH else "日本語"` の形でインラインに書かれている(マップ生成部/サーバでは `is_english` / `args.english`)。メッセージを追加する際は両言語を用意すること。

**操作方法:** ゲーム本体のグローバル変数 `INPUT_MODE`(`"keyboard"`: キーボード・マウス(既定)、`"touch"`: タッチパネル)をステージ選択画面で選び(K / T キーまたはボタン)、ステージ中は変えない。キーボード・マウスでは画面上のボタンを出さず、キーとクリックの両方を受け付ける。移動と、選択肢・巻き戻す行・ポーズ画面のページの選択には、矢印キーと WASD キーの両方を常に使える(`MOVE_KEYS`、`move_key_direction`、`held_move_key_direction`)。コマンドウィンドウに文字を打つ間と Cmd などを押している間は、WASD キーで移動しない。移動のキーかボタンを `DASH_HOLD_MS` 押し続けるとダッシュになる。矢印ボタンの入力(`cmd`)は長押しイベントのたびにしか届かず1マスの移動の合間に途切れるので、押し続けているかは入力の届き方ではなく、ボタンとキーを押している状態から判定する(`Player.update_move_hold`。ボタンはメインループが毎フレーム `held_move_button` に設定する)。タッチパネルでは画面上の矢印ボタンなど(`ArrowButtonWindow`)、ハイライトのない選択肢のボタン、コマンド入力用の画面キーボード(`OnScreenKeyboard`)を出し、ステージ中とポーズ画面ではパソコンのキーボードの入力を受け付けない(Cmd+W での終了を除く)。画面キーボードは `is_on_screen_key=True` を付けた KEYDOWN イベントを送り、文字の入力は実物のキーと同じく `CommandWindow.read_input` で処理する。操作ガイドウィンドウとポーズ画面のボタンの表示も操作方法に合わせて変わるので、操作を追加・変更する際は両方の操作方法を用意すること。選んだ操作方法は `foot_print.csv` に `input_mode,<値>` の行で記録する。

**レベル選択:** ステージ選択画面の音量の設定(`SoundManageWindow`)の下、見出しの右の空きに `LevelSelectWindow` を置き、ゲームのレベル(`level_settings.py` の `MIN_LEVEL` 1 〜 `MAX_LEVEL` 3)を選ぶ。直線の下にレベルの数値を等間隔に並べ、選択中のレベルの上にキャラ(`charachip/15070.png`。ステージ選択画面では `load_charachips()` 前なのでこの画像だけを読む)を立たせる。左上には「レベル」(英語では「Lv.」)のラベルを、レベル1の上のキャラの左の空きに収まる大きさ(`LABEL_FONT_SIZE`)で描く。左右の矢印ボタン(キーボード・マウスでは ←/→ キーと a/d キーも)でレベルを1つ変えると、キャラが `Character` と同じ速さと絵の切り替え方で次のレベルの上まで歩く。歩いている間と端では変えない。選んだレベルは `main()` の `game_level` に持ち、ステージ選択画面に戻っても残す(ファイルには保存しない)。レベルを変えると、ステージのボタンをそのレベルの記録で描き直す(`load_sb`)。キャラを動かすため、ステージ選択のループは入力がなくても毎フレーム(`MAX_FRAME_PER_SEC`)描き直す。

**レベルの設定:** レベルごとの値(初期 HP・MP、変数クイズで増やす問題数)は `rpg_aquatan_utils/types/level_settings.py` の `LEVEL_SETTINGS` にまとめ、ゲーム本体は遊んでいるステージのレベル `GAME_LEVEL`(チュートリアルは常に `MIN_LEVEL`)の値を `level_settings()` で読む。HP の警告(警告音、画面の赤み、ステータスの赤字)は、初期 HP の `HP_WARNING_PERCENT`(30%)以下で出す。ただし、ミス1回(`DAMAGE_AMOUNT`)で0になる HP では必ず出す(`hp_warning_threshold`)。選んだレベルは `foot_print.csv` に `level,<値>` の行で記録する。

**関数スキップの拒否:** ゲームはサーバに `--level` でレベルを渡す。プレイヤーが関数のスキップを選ぶと、サーバ(`should_refuse_func_skip`)はレベルの `func_skip_refusal_rate` を初期値とする確率で拒否する(1回のステージで `func_skip_refusal_max` 回まで)。確率は `skip_stop_rate`(`level_settings.py`)で、関数の行数・今までに拒否した回数・ゲーム開始から実行した行数(`executed_line_count`。スキップ中の行も含む)が大きいほど下がり、`SKIP_STOP_MIN_RATE` を下限とする。拒否すると `func_skip_refused` を付けた `ok` を返し(`refuse_func_skip`)、ゲームはすぐに、「スキップしない」を選んだときと同じく `skip=False` と `func_warp` を送って関数へ遷移し(`warp_into_checking_function`)、遷移の後に拒否のメッセージ(「関数 f に遷移してしまいました」)を選択肢なしで出す。拒否の応答も履歴の1件で、巻き戻し先には選べない。スキップの失敗(関数の拒否と、「はい」でのループのスキップの停止)は「ワープ装置が壊れた」と表現する。サーバは、壊れた場所(拒否された関数の呼び出し `warp_broken_func_handlers`、失敗したループの1回分 `LoopLineInfo.is_warp_broken_here`)のうちプレイヤーがまだ自力で抜けていない数(`warp_broken_region_count`)を持つ。失敗のメッセージ(`get_warp_broken_message`)は、その数が1以上なら「まだ直っていませんでした」、このステージで前に壊れたことがあれば「また壊れてしまいました」、初めてなら「壊れて、…」にする。最後の場所を抜けたら(関数から return で戻る、ループの1回分を終える。`leave_warp_broken_region`)、次の応答に `warp_device_fixed` を付け、ゲームは「ワープ装置が直りました!!」を `bonus_messages` で出す。スキップの成功では直ったことにしない。巻き戻しは記録した操作を最初から実行し直すので、レベルによる乱数は `reset_state` で同じ種(`level_random_seed`)から作り直し、同じ箇所で同じ結果になるようにしている。レベルによる判定を追加する場合も、`reset_state` で同じ種から作り直す乱数を使うこと。

**ループのスキップと停止:** ループの条件が真と確認されると、サーバ(`check_loop_statement_skip`)はスキップするかを尋ねる(`loop_skip`)。「はい」ならスキップし、「いいえ」でも、ランダムな繰り返しまで飛ばしてからプレイヤーに進めさせる(`is_jump`。メッセージは「スキップしなかったので、n回目のループに入りました」で、失敗ではないのでワープ装置が壊れたとは表現しない。止まる前にループが終わったら、ループの最後まで進んだことを伝える)。ゲームはどちらの答えでもスキップと同じ形の応答を `handle_skip_result` で処理する。飛ばしている間、条件の行に戻ってきて条件が真のとき(for 文は更新式を済ませた後、`is_waiting_for_true_loop_condition`)に、`should_stop_loop_skip` が止めるかを決める。「はい」ではレベルの `loop_skip_stop_rate` を初期値とする確率(`loop_skip_stop_rate()`。ループの範囲の行数と、このループ文の実行で止めた回数で下がり、そのスキップで飛ばした繰り返しの回数が多いほど上がる)で止め(スキップの失敗)、ループ文の1回の実行(`LoopLineInfo`)につき `loop_skip_stop_max` 回まで。「いいえ」では全レベル共通の `loop_jump_stop_rate()`(飛ばした回数に比例し、`LOOP_JUMP_MAX_ITERATIONS` 回で必ず止める)で止める。乱数(`loop_random`)は関数スキップの拒否とは別。止めると `loop_skip_stopped`(「いいえ」では `loop_jumped` も)を付けた `ok`(変数の値と条件の行を含む)を返し、`LoopLineInfo` の `manual_phase` を `waiting_check` にする。プレイヤーは条件のキャラの前にいるまま(do-while の真の条件は床のイベントなので、ゲームがその隣へ移す。`move_player_to_loop_condition`)、条件の確認からその1回分を進める。その確認にはスキップを尋ねずに応答し(`iterating` にする)、次に条件の行に戻ったら、また通常どおりスキップするかを尋ねる。何回目の繰り返しか(`iteration`)はメッセージに使う。止めた応答は巻き戻し先に選べるが、スキップの質問の応答は選べない。

**自力で進めたボーナス:** 関数を最後まで自力で進めて抜けたとき、ループの1回分を自力で進め終えたとき、ゲームは HP を `MANUAL_CLEAR_HEAL_AMOUNT`(10)回復する(初期 HP まで。全レベル共通)。関数は、スキップせずに遷移した関数(スキップを拒否された関数を含む)から return で呼び出し元へ戻ったとき。ループは、スキップが止まった後の1回分(`manual_phase` が `iterating`)を終えて条件の行に戻ったとき、またはその途中で条件が偽・break・return で抜けたとき(`complete_manual_iteration`)。サーバはこれを `manual_clears` に貯めて次の応答に付け(巻き戻しで実行し直した分は捨てる)、ゲームは `Player.apply_manual_clear_bonuses` で回復し、`MessageWindow.bonus_messages` を処理のメッセージの後(選択肢のある質問では質問の前)に出す(メッセージを出さない処理で受け取った場合は、メインループで出す)。同じ関数(再帰を含む)・同じループでは1回のステージに1度だけで、受け取った記録(`manual_clear_bonus_keys`)と回復した HP は巻き戻しでも戻さない(巻き戻してやり直して何度も回復できないようにするため)。

**おとりの宝箱:** ゲームはステージの開始時(最初の `Map.load_map_data`)に、レベルの `decoy_treasure_rate`(レベル2は0.25、レベル3は0.5)の割合の変数宣言の部屋(本物の宝箱の `func` と `start` の組)に、おとりの宝箱(`DecoyTreasure`)を1つずつ置く(`create_decoy_data`)。名前は、その部屋と同じ関数の1つ前の宣言の部屋で宣言されない、同じ関数のほかの変数の名前(なければほかの関数の変数の名前)。場所は本物の宝箱から3マス以内で本物の宝箱と隣り合わない、部屋の中の空いた床で、名前の表示が本物の宝箱の名前の表示や宝箱と重ならない床を優先する(`find_decoy_position`)。マップのデータとサーバは変えず、配置は `Map.decoy_data` に持つ。マップに置いてよいのは、今の行(`ProgramCodeWindow.linenum`)が、同じ関数の1つ前の宣言の部屋の行(`shown_from`)からその部屋の宣言の最後の行までの間だけで、メインループが毎フレーム `update_decoys` で置いたり外したりする(全てを置くと、次に取る変数と同じ名前の宝箱が、本物とほかの部屋のおとりの2つ以上あるように見えるため)。後から現れる宝箱はおとりだと分かってしまうので、置くのは、おとりと名前の表示が画面の外にあるときか、ワープや巻き戻しで画面が切り替わったとき(前のフレームから2マスより大きく動いた)だけにする。一度置いたおとりは、マップを読み込み直しても置き直す(`is_placed`)。外すのは期間が終わったときですぐに行い、期間が終わったおとりはループで同じ行に戻っても置かない(`is_finished`)。ミニマップは画面より広く映すので、開けていない、期間が終わっていないおとりの点は、ステージの開始時から本物と同じ青い点で描く(`get_minimap_decoy_positions`)。見た目は本物と同じで、ヒントは本物だけを指す。開けるとサーバには送らず、ゲームが10ダメージを与えて消す(`open_decoy`)。開けたおとりとそのダメージは、巻き戻しでも戻さない。

**宝箱の名前の表示:** 宝箱の名前は、宝箱のすぐ上のマスに宝箱を中心として描き、幅は名前の長さで1マスを超えることがある。マップ生成部の `set_treasure` は、名前の表示がほかの宝箱の名前の表示や宝箱と重ならない場所を優先して選ぶ(`is_treasure_label_clear`。表示の大きさはゲームの等幅フォントの1文字約10pxで見積もる)。部屋が狭くて避けられなかった場合に備えて、ゲームは宝箱が増減したとき(マップの読み込み、宝箱を開けた・置き直したとき、おとりを置いた・外したとき)に `Map.layout_treasure_labels` で表示の位置を決め直し、重なる表示を宝箱の下や1段上などにずらして、宝箱と線で結ぶ。

**ウィンドウのスクロール:** ステージ中のウィンドウは、ドラッグ(タッチ)とホイール(トラックパッドの2本指)の両方でスクロールでき、処理を共有している。移動量はメインループの `scroll_game_window` で `scroll_offset`(内容の端で止める)を通して反映し、ホイール(`wheel_scroll_amount` でドラッグと同じ向きに変換)ではカーソルの下のウィンドウを `game_window_under_cursor` で決める。ドラッグは、ウィンドウごとの `*_scroll_mouse_pos` をマウスを押したときに設定し、動かしている間に移動量を渡し、離したときに戻す。スクロールするウィンドウを追加する場合は、この3か所と `scroll_game_window` の対象を合わせて追加すること。ステージ一覧(`StageButtonWindow`)のスクロールも同じ `scroll_offset` / `wheel_scroll_amount` を使う。

**ポーズ画面の操作説明:** `PauseWindow` は、画像(`data/*.png`)と説明文を組にしたページを左右のボタン(キーボード・マウスでは ←/→ キーと a/d キーも。`change_guide_page`)で切り替えて表示し、右下に「今のページ / 全ページ数」を出す。ページは `guide_image_names` と `guide_texts_list` / `guide_texts_list_en` の同じ位置が対応し、各ページの画像の数と説明文の組の数をそろえること。`PauseWindow` はステージの開始時(操作方法が決まった後)に作られるので、`__init__` で `INPUT_MODE` に合う画像(`command_window_on_<操作方法>.png`、`hint_<操作方法>.png`)と説明文(タッチパネルではキーの代わりに矢印ボタン、Forward / Foot / Command ボタン、ステータスのヒントボタン)を選ぶ。操作方法で見た目が変わらない画像(`stdin.png` など)は、両方の操作方法で同じ画像を使う。操作の細部(巻き戻しの行の選び方、コマンドウィンドウの閉じ方など)は操作ガイドウィンドウでその場で分かるので、ポーズ画面では入口の操作だけを説明する。

配置は、右上の音量の設定(`SoundManageWindow`、大きさは変えない)の下端から、ステージ選択画面の見出しと同じ間隔(`StageButtonWindow.INPUT_MODE_BUTTON_TO_HEADER_GAP`)を空けて「Pause」ラベルを置き、その下にゲーム/ステージ選択画面に戻るボタン、操作説明(`guide_top_y` から)を上から順に並べる。大きさと間隔は `PauseWindow` の定数(`TITLE_FONT_SIZE`、`MENU_BUTTON_SIZE`、`GUIDE_IMAGE_SIZE`(275×220)、`GUIDE_IMAGE_GAP`、`GUIDE_TEXT_FONT_SIZE` など)にまとめてある。ステージの画面(各ステージの `.ini` の `[screen]` で 1024×768)に画像を2枚並べたとき、下端が白枠の内側から10px空くように決めてあり、画像を大きくしたり上の要素を広げたりするとはみ出す。1ページに収まる画像は2枚までなので、3枚以上になる場合はページを分けること。画像が1枚のページは、2枚並べたときの範囲の縦の中央に置く。左右のページ切り替えボタン(`GUIDE_PAGE_BUTTON_SIZE`。`Button` の `size` で、ゲーム画面の矢印ボタンの `BUTTON_WIDTH` とは別に決める)は、2枚並びの画像と画像の間の高さに置く。説明文が長いと右のボタンに重なるので、追加・変更したら両方の操作方法と両言語で、1024×768 の画面で表示を確かめること(スクリーンショットは拡大されていることがあるので、その大きさを画面サイズとみなさない)。

**ポインタの指す先の一覧:** アイテムウィンドウでポインタの行のアイコンを押すと、`PointerValueWindow` が開き、`*(p-20)` 〜 `*(p+20)` の値(`ItemValue.pointer_comments`。サーバから数値のまま届くこともあるので文字列にして描く)を並べ、`*p` の行を帯で示して縦の中央に置く。同じアイコンでもう一度押すと閉じ、ほかのポインタのアイコンで切り替わる。スクロールはほかのウィンドウと同じ(`scroll_game_window` / `game_window_under_cursor` の `"pointer"`)。キャラの説明(`CodeElementWindow`)と重なると、半透明の背景で文字が混ざり、スクロールも下のウィンドウに取られるので、アイテムウィンドウの左の、`CodeElementWindow` の下端とミニマップの上端の間に置く。位置が重なるファイルの表示(`FileWindow`)とは、後から開いた方だけを残す。どちらも、開いた後にプレイヤーが1マスでも動くか、足元・前方を調べたら閉じる(`close_item_popups`)。そのポインタがアイテムからなくなったとき(巻き戻しや関数からの戻り)も閉じる。以前の `offset` コマンドは廃止した。

## リポジトリに関する注意

- `mapdata_for_distribute/` がステージの管理対象のソース(ステージごとに `<stage>.c` を含むディレクトリ)。`mapdata/` は作業用コピーで gitignore 対象のため、ステージの C ソースの変更は `mapdata_for_distribute/` に対して行う必要がある。
- 元のあくあたんエンジン由来の Raspberry Pi(フレームバッファ)対応・マップエディタ・シェルスクリプトは削除済み。`INSTALL.md` は現在の macOS 向けセットアップ手順。
- `achievement.json`(ステージクリア記録)と `foot_print.csv` は実行時に書き込まれる。`achievement.json` はステージ名 → レベル(文字列のキー)ごとの `StageAchievement`(`score`: 最後にクリアしたときの点数で上書きする。初期 HP に対する残り HP の割合で 0〜5、`no_mp_clear`: MP を使わずにクリアしたか。一度 true になったら戻さない)で、ゴール後に `record_goal` が一時ファイルに書いてから置き換える。`achievement.json` がないときは、以前の `score.json`(点数)と `no_mp_clear.json`(MP を使わずにクリアしたステージ名の一覧)からレベル1の記録として引き継ぐ(`load_achievements`。古いファイルは書き換えも削除もしない)。レベルを導入する前の形式(ステージ名 → `StageAchievement`)の `achievement.json` も、レベル1の記録として読み、次のゴールで新しい形式で書き直す。ステージ選択画面のボタンには、選択中のレベルの記録で、満点なら右上に金色のメダル、`no_mp_clear` なら左上に「MP」に斜線を引いた青い盾を描く(`StageButton`)。MP はヒントにしか使わず巻き戻しでも戻らないので、ゴール時にレベルの初期 MP のままなら MP を使わずにクリアしたとみなす。初期 MP が0のレベルはヒントを使えないので、このバッジの対象にしない。
