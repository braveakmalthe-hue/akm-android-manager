#!/usr/bin/env python3
"""Generate the AKM Android Dev Manager icon as a 256x256 PNG.

Standard library only (zlib, struct). No Pillow needed.
Usage: python3 assets/make_icon.py [output.png]
"""
import math
import os
import struct
import sys
import zlib

W = H = 256
SS = 2  # supersampling factor for smooth edges
SIZE = W * SS


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def in_round_rect(x, y, x0, y0, x1, y1, r):
    if x < x0 or x > x1 or y < y0 or y > y1:
        return False
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    dx = x - cx
    dy = y - cy
    return dx * dx + dy * dy <= r * r


def dist_segment(px, py, x1, y1, x2, y2):
    vx, vy = x2 - x1, y2 - y1
    wx, wy = px - x1, py - y1
    c1 = wx * vx + wy * vy
    if c1 <= 0:
        return math.hypot(wx, wy)
    c2 = vx * vx + vy * vy
    if c2 <= c1:
        return math.hypot(px - x2, py - y2)
    t = c1 / c2
    return math.hypot(px - (x1 + t * vx), py - (y1 + t * vy))


def sample(x, y):
    """Return (r, g, b, a) for a point in 256x256 space."""
    if not in_round_rect(x, y, 0, 0, 255, 255, 46):
        return (0, 0, 0, 0)

    # Background gradient
    t = max(0.0, min(1.0, (x + y) / 510.0))
    r, g, b = lerp((15, 42, 67), (21, 101, 192), t)

    # Terminal window
    win = in_round_rect(x, y, 50, 68, 206, 190, 14)
    if win:
        if y < 98:
            r, g, b = 217, 230, 242  # header bar
        else:
            r, g, b = 248, 250, 252  # body
        # Window outline
        outer = in_round_rect(x, y, 48, 66, 208, 192, 14)
        inner = in_round_rect(x, y, 51, 69, 205, 189, 12)
        if outer and not inner:
            r, g, b = 255, 255, 255
        # Header dots
        for cx, color in ((68, (239, 68, 68)), (82, (245, 158, 11)), (96, (34, 197, 94))):
            if math.hypot(x - cx, y - 86) <= 4.2:
                r, g, b = color
        # Green prompt chevron
        if (dist_segment(x, y, 80, 118, 98, 136) <= 5.0
                or dist_segment(x, y, 98, 136, 80, 154) <= 5.0):
            r, g, b = 34, 160, 80
        # Underscore cursor
        if in_round_rect(x, y, 112, 146, 162, 155, 4):
            r, g, b = 16, 42, 67

    return (r, g, b, 255)


def render():
    """Render with supersampling; return RGBA bytes for a WxH image."""
    # Sample grid at SIZE x SIZE
    samples = []
    for iy in range(SIZE):
        y = (iy + 0.5) / SS
        row = []
        for ix in range(SIZE):
            x = (ix + 0.5) / SS
            row.append(sample(x, y))
        samples.append(row)

    # Downsample with premultiplied alpha
    pixels = bytearray()
    for oy in range(H):
        for ox in range(W):
            sr = sg = sb = sa = 0
            for dy in range(SS):
                for dx in range(SS):
                    r, g, b, a = samples[oy * SS + dy][ox * SS + dx]
                    sr += r * a
                    sg += g * a
                    sb += b * a
                    sa += a
            count = SS * SS
            alpha = sa // count
            if sa > 0:
                pixels.extend((sr // sa, sg // sa, sb // sa, alpha))
            else:
                pixels.extend((0, 0, 0, 0))
    return bytes(pixels)


def write_png(path, width, height, rgba):
    def chunk(kind, data):
        c = struct.pack(">I", len(data)) + kind + data
        c += struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        return c

    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)  # filter type 0
        raw.extend(rgba[y * stride:(y + 1) * stride])

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += chunk(b"IEND", b"")
    with open(path, "wb") as fh:
        fh.write(png)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "akm.png")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    write_png(out, W, H, render())
    print("Wrote icon: %s (%d bytes)" % (out, os.path.getsize(out)))


if __name__ == "__main__":
    main()
