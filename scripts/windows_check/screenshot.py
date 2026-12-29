"""仮の画面 (Xvfb) の内容を保存した XWD ファイルを PNG にする (scripts/check_windows.sh が使う)。使い方: screenshot.py <xwd> <png>"""
import struct
import sys

import pygame

source, target = sys.argv[1:3]
with open(source, "rb") as f:
    data = f.read()
# XWD のヘッダは4バイトの整数の並び。0: ヘッダの長さ、4: 幅、5: 高さ、12: 1行のバイト数、19: 色の表の数 (1つ12バイト)
header = struct.unpack(">25I", data[:100])
width, height, row_bytes = header[4], header[5], header[12]
start = header[0] + header[19] * 12
# 1画素は B, G, R, 未使用 の4バイト。未使用のバイトは透明度ではないので、描き写して捨てる
pixels = pygame.image.frombuffer(data[start:start + row_bytes * height], (row_bytes // 4, height), "BGRA")
pixels = pygame.image.fromstring(pygame.image.tostring(pixels, "RGB"), pixels.get_size(), "RGB")
pygame.image.save(pixels.subsurface((0, 0, width, height)), target)
