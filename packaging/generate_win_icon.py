#!/usr/bin/env python3
"""Pure Python stdlib Windows .ico icon generator for AgoraCouncil.exe."""

from __future__ import annotations

import struct
import sys
from pathlib import Path

from generate_mac_icon import render_icon_png


def build_ico(output_path: Path, sizes: tuple[int, ...] = (16, 32, 48, 64, 128, 256)) -> None:
    """Pack multi-resolution PNG-compressed icons into a standard Windows .ico file."""
    images = [(sz, render_icon_png(sz)) for sz in sizes]
    count = len(images)

    # ICONDIR header: reserved(2)=0, type(2)=1 (ICO), count(2)
    header = struct.pack("<HHH", 0, 1, count)
    entries = bytearray()
    payload = bytearray()

    offset = 6 + 16 * count
    for sz, png_bytes in images:
        dim_byte = 0 if sz >= 256 else sz
        # ICONDIRENTRY: width, height, colors, reserved, planes, bitcount, bytes_in_res, image_offset
        entries.extend(
            struct.pack(
                "<BBBBHHII",
                dim_byte,
                dim_byte,
                0,
                0,
                1,
                32,
                len(png_bytes),
                offset,
            )
        )
        payload.extend(png_bytes)
        offset += len(png_bytes)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(header + bytes(entries) + bytes(payload))


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("packaging/AgoraCouncil.png")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.suffix.lower() == ".png":
        png256 = render_icon_png(256)
        target.write_bytes(png256)
        # Also emit native SDF-rendered PNGs for every Windows Explorer / Taskbar size
        # so go-winres embeds crisp small icons instead of downsampling thin 256px strokes.
        stem = target.stem
        for dim in (256, 128, 64, 48, 32, 24, 16):
            data = png256 if dim == 256 else render_icon_png(dim)
            (target.parent / f"{stem}_{dim}.png").write_bytes(data)
    else:
        build_ico(target)
