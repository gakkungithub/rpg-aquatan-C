#!/bin/sh
# 今のフォルダにあるゲームのファイルの一覧から、内容を表すハッシュを出す。動作に関わらない説明書とスクリプトは除く
find . -type f ! -path './scripts/*' ! -name '*.md' ! -path './.github/*' ! -path './.claude/*' \
    | LC_ALL=C sort | xargs -d '\n' sha256sum | sha256sum | cut -d ' ' -f1
