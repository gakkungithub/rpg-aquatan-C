# セットアップ (macOS / Windows)

日本語 | [English](INSTALL.en.md)

- macOS: 下の「前提 (macOS)」と「手順 (macOS)」
- Windows で遊ぶ: [Windows の配布版 (専用の WSL 環境)](#windows-の配布版-専用の-wsl-環境)
- Windows で開発する: [Windows で動かす (Docker)](#windows-で動かす-docker)

## 前提 (macOS)

- Apple Silicon の Mac
- Xcode Command Line Tools: `xcode-select --install` (C プログラムのコンパイルと、LLDB の debugserver に必要)
- [Homebrew](https://brew.sh/)

## 手順 (macOS)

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
3. `packaging/app_icon.png` (1024×1024 以上の正方形の PNG) に `app_icon.py` で macOS のアイコンの余白を付け、`sips` で各サイズに縮め、`iconutil` でアプリのアイコン `build/AppIcon.icns` を作る。アイコンを変えるときは、この PNG を置き換える (ゲームの起動中のウィンドウと Dock のアイコンにも、同じ処理をして使う)。PNG は次のどちらかにする
   - 背景を透明にした絵: 角は丸めず、透明でない部分を余白の内側に縦横比を保って収める。作ったアプリでは、macOS 26 が角丸の正方形でないアイコンを灰色の枠に入れて表示することがある
   - 四隅まで描いた不透明な正方形: 角を丸める。角は丸めずに描き、四隅の頂点から縦横約 100px (1024px のとき) の範囲にはキャラなどの大事な部分を置かない (角丸で欠けるため)
4. `packaging/CProgrammingDungeon.spec` で `dist/AquaDungeon C.app` を作る (簡易署名)。マップ生成部のうち配置の段階 (`generate_bit_map.py`、numpy、pydot、python-astar) は含め、解析の段階 (`parse.py`、libclang、graphviz)、matplotlib、`debugger-C/lldb/` は含めない

アプリの動作は開発時と次の点が異なります (`app_paths.py`、`simple.py` を参照)。

- 書き込むデータ (`mapdata/`、`achievement.json`、`foot_print.csv`、デバッグ対象の作業フォルダ `work/`) は `~/Library/Application Support/CProgrammingDungeon/` に置く
- C の解析はビルド時に済ませ、プレイ時は解析結果から部屋の配置 (`BitMapGenerator`) だけをゲームのプロセス内で生成する。遊ぶたびに異なるマップになり、カラーユニバーサルデザインもこの段階で反映する
- 開発時だけ生成するもの: フローチャートの画像 `fc_<stage>.png`、マップの画像 `bm_<stage>.png` (確認用)。アプリは `<stage>.dot` と解析結果を同梱するが、これらの画像は作らない
- LLDB サーバは Apple の LLDB で動かす。Xcode Command Line Tools がない場合はステージ選択画面に導入方法を表示する

配布するときは、zip を GitHub Releases などに置きます。署名していないため、プレイヤーは初回に「システム設定 > プライバシーとセキュリティ > このまま開く」を操作する必要があります。

## Windows の配布版 (専用の WSL 環境)

配布用の zip だけで遊べる版です。Docker Desktop、Git、Python は要りません。ゲームは、専用の WSL 環境 `AquaDungeonC` の中の Docker コンテナで動きます。

### 必要なもの

- x64 (Intel / AMD) の Windows 11、または Windows 10 21H2 以降
- ディスクの空き 5GB 以上
- WSL2 (入っていなければ、初回に案内が出る。管理者の許可、インターネット接続、再起動が必要)

### 使い方

| すること | 方法 |
|---|---|
| 初回 | zip を右クリックして「すべて展開」を選び、中の `AquaDungeonC.bat` をダブルクリックする。準備に数分かかる |
| 起動 | `AquaDungeonC.bat` をダブルクリックする。遊んでいる間は、一緒に開いた黒いウィンドウを閉じない |
| 更新 | 新しい zip を展開し、その中の `AquaDungeonC.bat` を開いて「y」と答える。記録は引き継がれる |
| 記録の書き出し | `Manage.bat` を開いて 1 を選ぶ。「ドキュメント」の `AquaDungeonC` フォルダに `achievement.json` と `foot_print.csv` が書き出される |
| 削除 | `Manage.bat` を開いて 2 を選ぶ。記録を書き出してから、専用の環境だけを削除する (WSL 自体とほかの WSL 環境は残る) |

- 署名していないため、初回に「Windows によって PC が保護されました」と出ることがあります。配布元が正しいことを確かめてから「詳細情報 > 実行」を選びます。
- 更新で引き継ぐのは記録だけです。ステージのデータは新しい版のものに替わります。

### 困ったとき

| 症状 | 原因と対処 |
|---|---|
| `Extract the whole zip file first` | zip を展開せずに開いている。「すべて展開」してから開く |
| 環境を入れられない (仮想化が必要という内容) | パソコンの設定 (BIOS / UEFI) で、CPU の仮想化を有効にする |
| `WSLg (画面の表示) が使えません` | PowerShell で `wsl --update` を実行する |
| `Docker Engine が起動しません` | Docker Desktop や、Docker の入ったほかの WSL 環境を終了してから起動し直す |
| 更新が途中で止まった | 同じ `AquaDungeonC.bat` をもう一度開くと、続きから進み、記録も戻る。退避した記録は `%LOCALAPPDATA%\AquaDungeonC\backup` にも残る |
| 固まって閉じられない | PowerShell で `wsl --terminate AquaDungeonC` を実行する (このゲームの環境だけが止まる) |

**`wsl --unregister AquaDungeonC` を直接実行すると、記録も消えて元に戻せません。** 削除には `Manage.bat` を使ってください。

### 配布物を作る (開発者向け)

Docker が動いている Mac か Linux で実行します。`dist/AquaDungeonC-<版>-windows-x64.zip` ができます。

```bash
APP_VERSION=0.3.0 ./scripts/build_windows.sh
```

- `docker/wsl/`: 専用の WSL 環境 (Debian 13 + Docker Engine + 圧縮したゲームのイメージ) の中身。Windows のドライブとプログラムは使えないようにしています (`wsl.conf`)。
- `docker/compose.wsl.yaml`: `docker/compose.yaml` に重ねる設定。安全のための制限はそのまま引き継ぎます。
- `packaging/windows/`: ランチャー。処理は `launcher.ps1` にまとめ、Windows 標準の Windows PowerShell 5.1 で動く書き方を保ちます。
- 更新と削除では、取り出した記録の SHA256 が元と一致したときだけ、古い環境を消します。更新で退避した記録の場所は、戻し終わるまで `%LOCALAPPDATA%\AquaDungeonC\pending-restore.txt` に残します。

#### 作った配布物を Mac で確かめる (開発者向け)

`build_windows.sh` で zip を作った後に、Windows 版を Mac の中で確かめられます (約10分。Apple Silicon の Mac と、Docker が必要)。

```bash
APP_VERSION=0.3.0 ./scripts/check_windows.sh
```

- 時間がかかるので、ビルドのたびには実行しません。マップ生成部、LLDB サーバ、C のコンパイル、ステージの C プログラム、`docker/` を変えたときに使います。画面だけの変更では不要です。
- WSL 環境を Mac の CPU 用に作り直してコンテナの中で起動し、ゲームの起動とコンテナの制限を確かめます。
- 配布する x86_64 のゲームは、仮想マシン (QEMU) で動かします。Mac の Docker の x86_64 エミュレーションでは、LLDB がブレークポイントで止まれないためです。
- どちらでも、全ステージをスキップあり・なしで最後まで自動で進め、行動の順番を macOS 版と比べます。結果とログは `build/windows_check/result/` に残ります。
- 実行中はポート 9999 を使うので、ゲームを終了しておいてください。
- ランチャー、WSL への取り込み、WSLg の画面と音、実際の速さは、Windows の実機でしか確かめられません。

## Windows で動かす (Docker)

開発者向けに、Docker Desktop を使ってリポジトリから直接動かす方法です。遊ぶだけなら、上の配布版を使ってください。

Windows では、ゲーム本体・マップ生成部・LLDB サーバの3つを、Docker の Linux (Debian 13) コンテナの中で動かします。Python や gcc などを Windows に入れる必要はありません。`python simple.py` を Windows で直接実行しても動きません。

Windows 11 23H2 (x86_64) で、ゲームの起動と、2回目以降の起動ができることを確認しています。

### 必要なもの

- Windows 11、または Windows 10 21H2 以降 (ゲームを普通のウィンドウで表示する WSLg に必要)
- WSL2: 入っていなければ、管理者として開いた PowerShell で `wsl --install --no-distribution` を実行し、再起動する
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (WSL2 バックエンド): 組織の規模によって有料のライセンスが必要になるので、利用条件を確認してください
- [Git for Windows](https://git-scm.com/)
- ディスクの空き: イメージだけで約1.3GB。ビルドのキャッシュなども増えるので、余裕を持たせてください

### 初回の手順

1. Docker Desktop を起動し、左下が「Engine running」になるまで待ちます。
2. PowerShell でリポジトリを clone し、ルートディレクトリで起動します。初回はイメージのビルドに数分以上かかります。

```powershell
git clone https://github.com/gakkungithub/rpg-aquatan-C.git
cd rpg-aquatan-C
.\scripts\run_docker_windows.bat
```

### 起動・更新・終了

| すること | 方法 |
|---|---|
| 起動 (普通のウィンドウ、音あり) | `.\scripts\run_docker_windows.bat` (エクスプローラーでダブルクリックしてもよい) |
| 起動 (ブラウザ、音なし) | `.\scripts\run_docker_windows.bat novnc` を実行し、http://localhost:6080/vnc.html を開く。WSLg が使えないとき用 |
| 更新 | `git pull` の後に、いつもどおり起動する (変わった分だけイメージを作り直す) |
| ゲームの終了 | ステージ中はポーズ画面の「ゲームを終了」ボタンか、ウィンドウの×ボタンを押す (どちらも確認が出る)。ステージ選択画面ではウィンドウを閉じる (ブラウザ版は、起動した PowerShell で Ctrl+C を押す) |
| Docker の終了 (メモリを空ける) | タスクバー右下のクジラのアイコンを右クリックして「Quit Docker Desktop」を選び、アイコンが消えてから `wsl --shutdown` を実行する |

### 記録の保存場所

クリア記録 (`achievement.json`)、`foot_print.csv`、ステージのデータは、Docker のボリューム `c-programming-dungeon_cpd-data` に残ります。**Docker Desktop の Volumes のページなどでこのボリュームを消すと、記録は元に戻せません。** 消した場合も、ステージのデータは次の起動時に作り直されます。

### 困ったとき

| 症状 | 原因と対処 |
|---|---|
| 「Docker が起動していません」、`Internal Server Error for API route` | Docker のエンジンが動いていない。Docker Desktop を起動し、「Engine running」になってから実行し直す |
| Docker Desktop が「Starting the Docker Engine...」「Engine stopped」のまま | Windows を再起動する。直らなければ Docker Desktop を最新版にし、`wsl --update` を実行する。Windows Update の処理中は進まないことがあるので、終わるのを待つか、一時停止して再起動する (落ち着いたら必ず再開する) |
| `Audio is not available` と出て音が出ない | 音声サーバにつながらず、音なしで続けている。Docker Desktop を終了し、`wsl --shutdown` を実行してから起動し直すと、つながる場合がある |
| `f-string: unmatched '['` | Windows の Python で直接実行している。`run_docker_windows.bat` で起動する |
| ゲームだけでなくパソコン全体が重い | 下の「パソコン全体が重いとき」を参照 |
| `wsl --shutdown` の後も `VmmemWSL` が残る、また増える | Docker Desktop などが WSL を起動し直している。先に Docker Desktop を終了する。WSL は使われなくなると、しばらくして自動で止まる。`wslservice.exe` は待機中のサービスで、残っていて正常 |
| `docker-scout` がメモリを使う | イメージの脆弱性を調べる Docker の付属機能で、このゲームには不要。タスクマネージャーで終了してよい |

#### パソコン全体が重いとき

CPU の使用率が正常に見えても、CPU の速度が落ちていることがあります。次のコマンドで約20〜30秒測り、その間に重くなる操作をしてください (値を読むだけで、設定は変えません)。

```powershell
1..20 | ForEach-Object { $o = Get-CimInstance Win32_OperatingSystem; $d = Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk -Filter "Name='_Total'"; $c = Get-CimInstance Win32_PerfFormattedData_Counters_ProcessorInformation -Filter "Name='_Total'"; [pscustomobject]@{ TotalGB = [math]::Round($o.TotalVisibleMemorySize/1MB,1); FreeGB = [math]::Round($o.FreePhysicalMemory/1MB,1); DiskBusy = 100 - $d.PercentIdleTime; CpuUse = $c.PercentProcessorTime; CpuSpeed = $c.PercentProcessorPerformance }; Start-Sleep 1 } | Format-Table
```

| 列 | 疑わしい値 | 原因と対処 |
|---|---|---|
| `CpuSpeed` (基本速度が100) | `CpuUse` が高いのに50未満が続く | CPU の速度が制限されている。純正の充電器をつなぎ、直らなければ強制再起動する。繰り返すなら、バッテリーや本体を点検する |
| `FreeGB` | 1未満 | メモリ不足。ほかのアプリを閉じる |
| `DiskBusy` | 100近くが続く | ディスクの待ち。Windows Update やウイルス対策のスキャンが終わるのを待つ |

`CpuSpeed` が70〜140程度の間で変わるのは正常です。約2年使っていなかった Surface で平均12まで落ち、ゲームも Windows も非常に重くなった例では、強制再起動 (シャットダウンして充電器を外し、電源ボタンを約20秒、ロゴが出るまで押す) で80前後に戻り、ゲームも軽くなりました。強制再起動の方法は機種によって違います。

### 仕組み (開発者向け)

`scripts/run_docker_windows.bat` は `run_docker_windows.ps1` を呼び、`docker/compose.yaml` のサービス `wslg` か `novnc` を起動します。リポジトリのルートで直接実行する場合は次のとおりです。

```bash
docker compose -f docker/compose.yaml run --rm --build wslg
docker compose -f docker/compose.yaml run --rm --build --service-ports novnc
```

- 画面: コンテナの中には画面がないので、`wslg` では Windows の WSLg の表示サーバ (X11/Wayland) と音声サーバ (PulseAudio) のソケットをコンテナに渡し、`novnc` では仮想の画面 (Xvfb、1024×768) をブラウザ (noVNC) で表示します。`novnc` は WSLg が使えない環境や、macOS での動作確認に使います。
- データ: `mapdata/`、`achievement.json`、`foot_print.csv`、デバッグ対象の作業フォルダ `work/` は、環境変数 `CPD_USER_DATA_DIR` (`/data`) を通じて Docker のボリューム `c-programming-dungeon_cpd-data` に置き、コンテナを消しても残します。ステージのデータは、起動時に `mapdata_for_distribute/` からまだないステージだけをコピーします (`docker/entrypoint.sh`)。
- 音: 音声サーバにつながらないとき、ゲームは警告を出して音なしで続けます (`simple.py` の `ensure_mixer`)。WSLg では、2回目以降の起動でつながらないことがありました (原因は未解明)。
- 安全のための制限 (`docker/compose.yaml`): ソースは読み取り専用で、書き込めるのはボリュームと tmpfs だけです。root 以外のユーザで動かし、全ての capability を外し、メモリ・CPU・プロセス数に上限を設けています。`wslg` はネットワークを使いません (`novnc` はブラウザに表示するため、この PC の中からだけ開けるポートを出します)。
- seccomp: Docker の既定の seccomp では、LLDB がアドレスのランダム化を無効にする `personality(ADDR_NO_RANDOMIZE)` が禁止され、プログラムを起動できません (`personality set failed: Operation not permitted`)。`docker/seccomp-lldb.json` は、Docker 27.4.0 の既定の設定 (moby の `profiles/seccomp/default.json`) に、この呼び出しだけを許可する規則を足したものです。
- Linux 向けの処理 (macOS の動作は変わらない): `parse.py` は macOS の SDK を使わず、pip の libclang にない組み込みのヘッダの場所を `CPD_CLANG_BUILTIN_INCLUDE` で受け取ります。ゲームは gcc の代わりに `clang -g -fno-builtin -mllvm -fast-isel=false` でコンパイルします (gcc では行情報が macOS と異なり、サーバが行を見失う。`-fno-builtin` は標準ライブラリ関数の呼び出しを別の関数に置き換えさせないため)。サーバは標準出力を glibc の `stdout` として扱い、`scanf@plt` や `__isoc99_scanf` のような関数名もソース上の名前にそろえます。
- 改行コード: Windows の Git は clone 時に改行を CRLF に変えることがある (`core.autocrlf=true`) ため、`.gitattributes` で `*.sh` と `docker/` を LF、`*.bat` と `*.ps1` を CRLF に固定しています (`entrypoint.sh` が CRLF だとコンテナの起動時に `/bin/sh` が失敗する)。
- macOS の Safari は矢印キーをテンキーの矢印 (`KP_Up` など) として送るので、`novnc` の x11vnc は `-remap` で普通の矢印に置き換えます (`docker/entrypoint.sh`)。置き換えないと、Safari では矢印キーで移動できません。
- 移動は押し続けているキーで判定するため、操作を自動化するツールなどで一瞬だけキーを送ると、noVNC 越しでは移動しないことがあります (人が押す分には問題ない)。

### macOS で Linux 版を確かめる (開発者向け)

Windows の実機なしで、同じコンテナの動作を macOS で確かめられます。次のコマンドでコンテナを起動し、準備ができたらブラウザで noVNC の画面を開きます (Docker Desktop の起動が必要。終了は Ctrl+C で、コンテナも止めて消す)。確かめられるのは ARM64 の Linux での動作で、Windows の WSLg による表示と音、x86_64 の LLDB は確かめられません。macOS で普段動かすときは、Docker を使わず上の「手順 (macOS)」で動かします。

```bash
.venv/bin/python simple.py --docker
```

## 注意

- 初めてステージに入ったとき、macOS がデバッグ (開発者ツール) の許可を求めることがあります。
- `mapdata_for_distribute/` がステージの管理対象のソースです。ステージの C ソースを変更する場合はこちらを編集し、`mapdata/` に反映してください。
