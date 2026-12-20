# 開発環境のセットアップ (macOS)

日本語 | [English](INSTALL.en.md)

## 前提

- Apple Silicon の Mac
- Xcode Command Line Tools: `xcode-select --install` (C プログラムのコンパイルと、LLDB の debugserver に必要)
- [Homebrew](https://brew.sh/)

## 手順

```bash
git clone git@github.com:gakkungithub/rpg-aquatan-C.git
cd rpg-aquatan-C
./scripts/setup_mac.sh
.venv/bin/python simple.py
```

`scripts/setup_mac.sh` は何度実行してもよく、次の処理を行います。

1. `Brewfile` のツール (`python@3.13`、`graphviz`、`clang-format`、`llvm@20`) を `brew bundle` で導入する
2. `.venv` を作り、`requirements.txt` の Python パッケージを導入する
3. `mapdata/` がなければ `mapdata_for_distribute/` からコピーする (ステージの読み書きは `mapdata/` で行う)
4. `llvm@20` の LLDB の Python モジュールの場所と、それに対応する Python を調べて `.local_env` に書き出す

`.local_env` と `.venv/` はその Mac 専用のため git の管理対象外です。

## LLDB サーバの設定

ゲームは LLDB サーバ (`debugger-C/c-backdoor.py`) を別の Python で起動します。LLDB の Python モジュールはビルドした Python のバージョン専用なので、ゲーム本体とは別に指定します。使用する設定の優先順位は次のとおりです。

1. 環境変数 `LLDB_PYTHON` (サーバを動かす Python) と `LLDB_PYTHONPATH` (`lldb -P` が出力するディレクトリ)
2. `.local_env` の同名の項目
3. どちらもなければ、従来どおり `/opt/homebrew/opt/python@3.13/bin/python3.13` と同梱の `debugger-C/lldb/` を使う (Homebrew の `llvm` 20.1.3 に依存するため、新しい環境では動かない)

配布版のアプリは Xcode Command Line Tools の LLDB (`xcrun lldb -P`) と `/usr/bin/python3` (Python 3.9) でサーバを動かします。そのため **LLDB サーバ (`debugger-C/c-backdoor.py`) と共有型定義 (`rpg_aquatan_utils/types/`) は Python 3.9 で動く書き方を保ってください** (f-string の中で外側と同じ引用符を使わない、`type` 文・`match` 文を使わない、`X | Y` は `from __future__ import annotations` のある注釈の中だけで使う、`NotRequired` は `TYPE_CHECKING` の中で読み込む、など)。次のコマンドで構文を確認できます。

```bash
/usr/bin/python3 -c "import ast; ast.parse(open('debugger-C/c-backdoor.py').read())"
/usr/bin/python3 -c "import rpg_aquatan_utils.types.json_data_type, rpg_aquatan_utils.types.map_data_generator"
```

## 配布版のアプリを作る

```bash
APP_VERSION=0.1.0 ./scripts/build_app.sh
```

`scripts/build_app.sh` は次の処理を行い、`dist/AquaDungeonC-<版>-macos-arm64.zip` を作ります (Apple Silicon の Mac で実行すること)。

1. `requirements-build.txt` (PyInstaller) を `.venv` に導入する
2. `scripts/prebuild_maps.py` で、ステージ選択画面のステージ (`simple.py` の `code_names`) ごとに日本語/英語の 2 通りで C ソースを整形・解析し、整形済みの C ソース・`<stage>.dot`・解析結果 `<stage>_parsed.pickle` を `build/prebuilt_mapdata/<ja|en>/` に保存する (`c-flowchart.py --parse-only`。チュートリアルは生成済みのマップデータを `fixed/` にコピー)
3. `data/app_icon.png` (1024×1024 以上の正方形の PNG) に `app_icon.py` で macOS のアイコンの余白を付け、`sips` で各サイズに縮め、`iconutil` でアプリのアイコン `build/AppIcon.icns` を作る。アイコンを変えるときは、この PNG を置き換える (ゲームの起動中のウィンドウと Dock のアイコンにも、同じ処理をして使う)。PNG は次のどちらかにする
   - 背景を透明にした絵: 角は丸めず、透明でない部分を余白の内側に縦横比を保って収める。作ったアプリでは、macOS 26 が角丸の正方形でないアイコンを灰色の枠に入れて表示することがある
   - 四隅まで描いた不透明な正方形: 角を丸める。角は丸めずに描き、四隅の頂点から縦横約 100px (1024px のとき) の範囲にはキャラなどの大事な部分を置かない (角丸で欠けるため)
4. `packaging/CProgrammingDungeon.spec` で `dist/AquaDungeon C.app` を作る (簡易署名)。マップ生成部のうち配置の段階 (`generate_bit_map.py`、numpy、pydot、python-astar) は含め、解析の段階 (`parse.py`、libclang、graphviz)、matplotlib、`debugger-C/lldb/` は含めない

アプリの動作は開発時と次の点が異なります (`app_paths.py`、`simple.py` を参照)。

- 書き込むデータ (`mapdata/`、`achievement.json`、`foot_print.csv`、デバッグ対象の作業フォルダ `work/`) は `~/Library/Application Support/CProgrammingDungeon/` に置く
- C の解析はビルド時に済ませ、プレイ時は解析結果から部屋の配置 (`BitMapGenerator`) だけをゲームのプロセス内で生成する。遊ぶたびに異なるマップになり、カラーユニバーサルデザインもこの段階で反映する
- 開発時だけ生成するもの: フローチャートの画像 `fc_<stage>.png`、マップの画像 `bm_<stage>.png` (確認用)。アプリは `<stage>.dot` と解析結果を同梱するが、これらの画像は作らない
- LLDB サーバは Apple の LLDB で動かす。Xcode Command Line Tools がない場合はステージ選択画面に導入方法を表示する

配布するときは、zip を GitHub Releases などに置きます。署名していないため、プレイヤーは初回に「システム設定 > プライバシーとセキュリティ > このまま開く」を操作する必要があります。

## 注意

- 初めてステージに入ったとき、macOS がデバッグ (開発者ツール) の許可を求めることがあります。
- `mapdata_for_distribute/` がステージの管理対象のソースです。ステージの C ソースを変更する場合はこちらを編集し、`mapdata/` に反映してください。
