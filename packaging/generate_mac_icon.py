#!/usr/bin/env python3
"""Pure Python stdlib Apple .icns icon generator for AgoraCouncil.app."""

from __future__ import annotations

import math
import struct
import sys
import zlib
from pathlib import Path


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def render_icon_png(size: int) -> bytes:
    """Render a crisp macOS squircle emblem (Deep Verdigris + Ivory Deliberation Ring & Nodes)."""
    rows = bytearray()
    pad = size * 0.08
    rad = size * 0.22
    cx = cy = (size - 1) / 2.0
    ring_r = size * 0.24
    ring_w = max(2.0, size * 0.045)
    dot_r = max(2.5, size * 0.062)

    # 4 council nodes around central arbiter node
    nodes = [
        (cx, cy - ring_r),
        (cx + ring_r, cy),
        (cx, cy + ring_r),
        (cx - ring_r, cy),
    ]

    for y in range(size):
        rows.append(0)  # Filter type 0
        for x in range(size):
            # Rounded squircle check
            x0, x1 = pad + rad, size - 1 - pad - rad
            y0, y1 = pad + rad, size - 1 - pad - rad
            dx = max(x0 - x, 0.0, x - x1)
            dy = max(y0 - y, 0.0, y - y1)
            edge_dist = math.hypot(dx, dy) - rad

            if edge_dist > 0.8:
                rows.extend((0, 0, 0, 0))
                continue

            alpha = 255 if edge_dist < -0.5 else int(255 * (0.8 - edge_dist) / 1.3)

            # Subtle vertical tonal gradient (Deep Verdigris #1F6E5D -> #154E42)
            t = y / max(1, size - 1)
            bg_r = int(31 * (1 - t) + 21 * t)
            bg_g = int(110 * (1 - t) + 78 * t)
            bg_b = int(93 * (1 - t) + 66 * t)

            # Distance to central arbiter core + deliberation ring + 4 council nodes
            d_center = math.hypot(x - cx, y - cy)
            d_ring = abs(d_center - ring_r)
            d_nodes = min(math.hypot(x - nx, y - ny) for nx, ny in nodes)

            if d_center <= dot_r * 1.15:
                # Warm amber-gold central arbiter seal (#E5A94E)
                rows.extend((232, 174, 88, alpha))
            elif d_nodes <= dot_r or d_ring <= ring_w * 0.5:
                # Warm ivory council seats & connecting ring (#FAF8F5)
                rows.extend((250, 248, 245, alpha))
            else:
                rows.extend((bg_r, bg_g, bg_b, alpha))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(rows), level=9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def build_icns(output_path: Path) -> None:
    blocks = []
    for ostype, dim in ((b"ic07", 128), (b"ic08", 256), (b"ic09", 512)):
        png_data = render_icon_png(dim)
        blocks.append(ostype + struct.pack(">I", 8 + len(png_data)) + png_data)
    body = b"".join(blocks)
    icns_bytes = b"icns" + struct.pack(">I", 8 + len(body)) + body
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(icns_bytes)


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("dist/AppIcon.icns")
    build_icns(target)
