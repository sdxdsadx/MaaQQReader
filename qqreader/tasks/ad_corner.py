"""精简 Python 环境的 PNG 顶角 X 检测，不依赖 OpenCV 或 Pillow。"""
import struct
import zlib
import math


def png_corner_x(data: bytes, *, y_min=50, y_max=140):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    offset, compressed = 8, bytearray()
    width = height = channels = 0
    while offset + 12 <= len(data):
        size = struct.unpack_from(">I", data, offset)[0]
        kind, chunk = data[offset + 4:offset + 8], data[offset + 8:offset + 8 + size]
        if kind == b"IHDR":
            width, height, depth, color, _, _, interlace = struct.unpack(">IIBBBBB", chunk)
            if depth != 8 or color not in (2, 6) or interlace:
                return None
            channels = 3 if color == 2 else 4
        elif kind == b"IDAT":
            compressed.extend(chunk)
        offset += size + 12
    if not channels or width < 260 or height < 150:
        return None
    try:
        decoded = zlib.decompress(compressed)
    except zlib.error:
        return None
    stride = width * channels
    previous = bytearray(stride)
    gray = []
    for y in range(min(height, 160)):
        start = y * (stride + 1)
        filter_type = decoded[start]
        row = bytearray(decoded[start + 1:start + 1 + stride])
        for i in range(stride):
            a = row[i - channels] if i >= channels else 0
            b = previous[i]
            c = previous[i - channels] if i >= channels else 0
            if filter_type == 1:
                predict = a
            elif filter_type == 2:
                predict = b
            elif filter_type == 3:
                predict = (a + b) // 2
            elif filter_type == 4:
                p = a + b - c
                distances = (abs(p - a), abs(p - b), abs(p - c))
                predict = (a, b, c)[distances.index(min(distances))]
            elif filter_type == 0:
                predict = 0
            else:
                return None
            row[i] = (row[i] + predict) & 255
        gray.append([(row[i] * 299 + row[i + 1] * 587 + row[i + 2] * 114) // 1000
                     for i in range(0, stride, channels)])
        previous = row
    best = None
    for y in range(max(25, y_min), min(y_max, len(gray) - 27)):
        for x in (*range(25, 125), *range(width - 125, width - 25)):
            da = db = axes = 0
            for d in range(3, 10):
                da += gray[y + d][x + d] + gray[y - d][x - d]
                db += gray[y + d][x - d] + gray[y - d][x + d]
                axes += gray[y][x + d] + gray[y][x - d] + gray[y + d][x] + gray[y - d][x]
            a, b = da / 14 - axes / 28, db / 14 - axes / 28
            if min(a, b) >= 55:
                rays = [sum(gray[y + sy * d][x + sx * d] for d in range(3, 10)) / 7 - axes / 28
                        for sx, sy in ((1, 1), (-1, -1), (1, -1), (-1, 1))]
                if min(rays) < 55:
                    continue
                # 必须同时有环形边缘，排除提示横条中文字的交叉笔画。
                ring_hits = 0
                for radius in range(21, 25):
                    hits = 0
                    for angle in range(12):
                        c, s = math.cos(angle * math.pi / 6), math.sin(angle * math.pi / 6)
                        inside = gray[y + round(16 * s)][x + round(16 * c)]
                        if max(abs(gray[y + round(r * s)][x + round(r * c)] - inside)
                               for r in range(radius - 1, radius + 2)) >= 22:
                            hits += 1
                    ring_hits = max(ring_hits, hits)
                if ring_hits < 11:
                    continue
                score = min(abs(a), abs(b))
                if best is None or score > best[0]:
                    best = score, x, y
    return (best[1], best[2]) if best else None
