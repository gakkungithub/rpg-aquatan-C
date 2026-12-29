"""アプリのアイコン (packaging/app_icon.png) を、macOS のアイコンの大きさ (余白) にそろえる

元の絵は次のどちらでもよい。
- 四隅まで描いた不透明な正方形: 外周の白い線を削り、余白と角丸を付ける
- 背景を透明にした絵 (C の形など): 角は丸めず、透明でない部分を縦横比を保って余白の内側に収める
Dock は渡された画像をそのまま描くので、ソースから起動したとき (set_icon) とアプリのアイコン (build_app.sh) の両方でこれを使う。

使い方 (build_app.sh から): python app_icon.py <元の PNG> <出力する PNG>
"""
import sys

import numpy as np
import pygame

# Apple の macOS のアイコンの格子 (1024px の画像に、824px の本体と約185px の角の半径)
ICON_SIZE = 1024
BODY_SIZE = 824
CORNER_RADIUS = 185
# 角の丸みを超楕円で近似する次数 (円の角 (2) より滑らかに直線へつながる、macOS の角に近い形にする)
CORNER_EXPONENT = 5
# 外周の白い線とみなす明るさ (辺の1列の RGB の平均がこれ以上なら削る)
EDGE_WHITE_THRESHOLD = 240
MAX_EDGE_TRIM = 16  # 白い線として削る幅の上限 (絵の中身まで削らないため)
# この不透明度より小さい画素があれば、背景を透明にした絵とみなす (縁のなめらかな部分だけで判定しないよう半分にする)
TRANSPARENT_ALPHA = 128


def trim_white_edges(surface: pygame.Surface) -> pygame.Surface:
    """外周の白い線を削る (残すと、角を丸めた後も直線の辺に縁のように見えるため)"""
    rgb = pygame.surfarray.array3d(surface)  # (x, y, 3)
    width, height = surface.get_size()

    def count(lines) -> int:
        trimmed = 0
        for line in lines:
            if trimmed >= MAX_EDGE_TRIM or line.mean() < EDGE_WHITE_THRESHOLD:
                break
            trimmed += 1
        return trimmed

    left = count(rgb[x] for x in range(width))
    right = count(rgb[x] for x in range(width - 1, -1, -1))
    top = count(rgb[:, y] for y in range(height))
    bottom = count(rgb[:, y] for y in range(height - 1, -1, -1))
    return surface.subsurface(pygame.Rect(left, top, width - left - right, height - top - bottom)).copy()


def corner_mask(size: int, radius: int) -> np.ndarray:
    """角を丸めた正方形の不透明度 (0〜1、(x, y) の順)。境界は1px でなめらかにする"""
    centers = np.arange(size) + 0.5
    # 角の円弧の中心からの距離を、半径で割った値 (角の範囲の外は 0)
    dist = np.clip(np.abs(centers - size / 2) - (size / 2 - radius), 0, None) / radius
    dx, dy = np.meshgrid(dist, dist, indexing="ij")
    norm = (dx ** CORNER_EXPONENT + dy ** CORNER_EXPONENT) ** (1 / CORNER_EXPONENT)
    return np.clip((1 - norm) * radius + 0.5, 0, 1)


def area_weights(source_size: int, target_size: int) -> np.ndarray:
    """面積平均で縮めるときの重み (target_size × source_size)。各行は、縮めた後の1画素が覆う元の画素の割合で、和は1"""
    edges = np.arange(target_size + 1) * (source_size / target_size)  # 縮めた後の各画素の、元の画素での範囲の境界
    starts = np.arange(source_size)
    # 縮めた後の画素 i の範囲 [edges[i], edges[i + 1]) と、元の画素 j の範囲 [j, j + 1) の重なり
    overlap = (np.minimum(edges[1:, None], starts[None, :] + 1) - np.maximum(edges[:-1, None], starts[None, :]))
    return np.clip(overlap, 0, None) / (source_size / target_size)


def shrink(values: np.ndarray, width: int, height: int) -> np.ndarray:
    """(x, y, チャンネル) の値を、面積平均で width × height に縮める (小数のまま返す)

    pygame の smoothscale は、倍率が整数でないと (1017px → 824px など) 色がわずかに暗くなる (真っ白が 251 になる) ので使わない。
    """
    weights_x = area_weights(values.shape[0], width)
    weights_y = area_weights(values.shape[1], height)
    # 横、縦の順に1方向ずつ縮める (行列の積2回で済む)
    scaled_x = np.tensordot(weights_x, values.astype(np.float64), axes=(1, 0))  # (width, y, チャンネル)
    return np.tensordot(weights_y, scaled_x, axes=(1, 1)).transpose(1, 0, 2)  # (width, height, チャンネル)


def to_uint8(values: np.ndarray) -> np.ndarray:
    return np.clip(values.round(), 0, 255).astype(np.uint8)


def has_transparent_background(surface: pygame.Surface) -> bool:
    """背景を透明にした絵か"""
    if not surface.get_flags() & pygame.SRCALPHA:
        return False
    return bool((pygame.surfarray.array_alpha(surface) < TRANSPARENT_ALPHA).any())


def make_square_body(source: pygame.Surface) -> tuple[np.ndarray, np.ndarray]:
    """四隅まで描いた不透明な正方形の絵から、角を丸めた BODY_SIZE 四方の本体の色と不透明度を作る (元の透明度は使わない)"""
    rgb = shrink(pygame.surfarray.array3d(trim_white_edges(source)), BODY_SIZE, BODY_SIZE)
    return to_uint8(rgb), to_uint8(corner_mask(BODY_SIZE, CORNER_RADIUS) * 255)


def make_transparent_body(source: pygame.Surface) -> tuple[np.ndarray, np.ndarray]:
    """背景を透明にした絵から、透明でない部分を BODY_SIZE 四方に収まるよう縦横比を保って縮めた本体の色と不透明度を作る

    色は不透明度を掛けてから縮め、縮めた後に割り戻す (そのまま縮めると、透明な画素の色 (多くは黒) が縁ににじむため)。
    """
    alpha = pygame.surfarray.array_alpha(source)
    xs, ys = np.nonzero(alpha)
    if len(xs) == 0:
        raise ValueError("アイコンの絵が全て透明です")
    left, right, top, bottom = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    scale = BODY_SIZE / max(right - left, bottom - top)
    width, height = max(1, round((right - left) * scale)), max(1, round((bottom - top) * scale))

    weight = alpha[left:right, top:bottom, None].astype(np.float64) / 255
    rgb = pygame.surfarray.array3d(source)[left:right, top:bottom]
    scaled_premultiplied = shrink(rgb * weight, width, height)
    scaled_weight = shrink(weight, width, height)
    scaled_rgb = np.divide(scaled_premultiplied, scaled_weight, out=np.zeros_like(scaled_premultiplied),
                           where=scaled_weight > 0)
    return to_uint8(scaled_rgb), to_uint8(scaled_weight[..., 0] * 255)


def make_app_icon(path: str) -> pygame.Surface:
    """元の絵を読み、macOS のアイコンの余白を付けた ICON_SIZE 四方のアイコンを返す"""
    source = pygame.image.load(path)
    rgb, alpha = (make_transparent_body if has_transparent_background(source) else make_square_body)(source)
    icon = pygame.Surface((ICON_SIZE, ICON_SIZE), pygame.SRCALPHA)
    left = (ICON_SIZE - rgb.shape[0]) // 2
    top = (ICON_SIZE - rgb.shape[1]) // 2
    # blit で重ねると透明な背景と混ぜる計算が入るので、色と不透明度をそのまま書き込む
    pygame.surfarray.pixels3d(icon)[left:left + rgb.shape[0], top:top + rgb.shape[1]] = rgb
    pygame.surfarray.pixels_alpha(icon)[left:left + rgb.shape[0], top:top + rgb.shape[1]] = alpha
    return icon


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("使い方: python app_icon.py <元の PNG> <出力する PNG>")
    pygame.image.save(make_app_icon(sys.argv[1]), sys.argv[2])
