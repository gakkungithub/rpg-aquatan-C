# 開発環境のセットアップ (macOS)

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

共有型定義 (`rpg_aquatan_utils/types/`) が `type` 文を使うため、LLDB サーバの Python は 3.12 以上が必要です。

## 注意

- 初めてステージに入ったとき、macOS がデバッグ (開発者ツール) の許可を求めることがあります。
- `mapdata_for_distribute/` がステージの管理対象のソースです。ステージの C ソースを変更する場合はこちらを編集し、`mapdata/` に反映してください。
