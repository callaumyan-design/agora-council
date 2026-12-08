#!/usr/bin/env python3
"""Pure Python stdlib Apple .icns & PNG icon generator for AgoraCouncil.app.

Renders Logo A4 (浑天三辰仪 / Classical Bronze Armillary Sphere — pure geometric symbol,
zero characters) via analytical signed-distance-fields (SDF) with subpixel smoothstep
anti-aliasing in canonical 120x120 coordinates.
"""

from __future__ import annotations

import math
import struct
import sys
import zlib
from pathlib import Path


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _clamp01(x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    return x


def _cov(sdf: float, px: float) -> float:
    """Smooth subpixel anti-aliased coverage for signed distance sdf (inside <= 0)."""
    t = _clamp01(0.5 - sdf / px)
    return t * t * (3.0 - 2.0 * t)


def _lerp_rgb(c0: tuple[float, float, float], c1: tuple[float, float, float], t: float) -> tuple[float, float, float]:
    t = _clamp01(t)
    return (
        c0[0] + (c1[0] - c0[0]) * t,
        c0[1] + (c1[1] - c0[1]) * t,
        c0[2] + (c1[2] - c0[2]) * t,
    )


def _blend(
    dst_r: float,
    dst_g: float,
    dst_b: float,
    src_r: float,
    src_g: float,
    src_b: float,
    alpha: float,
) -> tuple[float, float, float]:
    if alpha <= 0.0:
        return dst_r, dst_g, dst_b
    if alpha >= 1.0:
        return src_r, src_g, src_b
    inv = 1.0 - alpha
    return (
        dst_r * inv + src_r * alpha,
        dst_g * inv + src_g * alpha,
        dst_b * inv + src_b * alpha,
    )


def _ellipse_ring_sdf(dx: float, dy: float, a: float, b: float, half_w: float) -> float:
    """Gradient-normalized SDF to an ellipse stroke of semi-axes (a, b)."""
    inv_a2 = 1.0 / (a * a)
    inv_b2 = 1.0 / (b * b)
    f = dx * dx * inv_a2 + dy * dy * inv_b2 - 1.0
    gx = 2.0 * dx * inv_a2
    gy = 2.0 * dy * inv_b2
    grad = math.hypot(gx, gy)
    if grad < 1e-6:
        return min(a, b) - half_w
    return abs(f) / grad - half_w


def _pedestal_sdf(u: float, v: float) -> float:
    """Smooth SDF for classical cloud/pedestal base: M36 96 C46 88 74 88 84 96 L88 101.5 H32 Z."""
    ax = abs(u - 60.0)
    # Top arch curve: y_top = 90.0 at center (ax=0), 96.0 at ax=24
    # Clamp ax for the parabolic arch so outer flanks slope cleanly from (24, 96) to (28, 101.5)
    t_arch = min(ax / 24.0, 1.0)
    y_top = 90.0 + 6.0 * t_arch * t_arch
    d_top = y_top - v
    d_bottom = v - 101.5

    # Sloped side line passing through (ax=24, v=96) and (ax=28, v=101.5)
    # Normal vector pointing outward: (5.5, -4.0) normalized
    side_nx = 5.5 / 6.800735254367722
    side_ny = -4.0 / 6.800735254367722
    d_side = (ax - 24.0) * side_nx + (v - 96.0) * side_ny
    d_outer_x = ax - 28.0

    # Combine half-spaces with smooth intersection max
    return max(d_top, d_bottom, d_side, d_outer_x)


def render_icon_png(size: int) -> bytes:
    """Render Logo A4 (浑天三辰仪 — Bronze Armillary Sphere on Imperial Black Lacquer)."""
    rows = bytearray()
    px = 120.0 / float(size)

    # Ensure crisp, unbroken stroke visibility at 16x16 / 24x24 / 32x32 / 48x48 taskbar & Explorer sizes
    if size <= 48:
        border_hw = max(1.3, 0.85 * px)
        axis_hw = max(0.95, 0.72 * px)
        colure_hw = max(1.0, 0.72 * px)
        ecliptic_hw = max(1.2, 0.80 * px)
        meridian_hw = max(1.65, 0.92 * px)
    else:
        border_hw = max(1.3, 0.65 * px)
        axis_hw = max(0.95, 0.58 * px)
        colure_hw = max(1.0, 0.58 * px)
        ecliptic_hw = max(1.2, 0.64 * px)
        meridian_hw = max(1.65, 0.72 * px)

    # Precompute rotation for -24 deg tilted ecliptic ring (rotate point by +24 deg)
    rad24 = math.radians(24.0)
    cos24 = math.cos(rad24)
    sin24 = math.sin(rad24)

    # Palette constants
    bg_tl = (28.0, 24.0, 20.0)     # #1C1814 warm black lacquer
    bg_br = (13.0, 11.0, 9.0)      # #0D0B09 deep obsidian lacquer
    gold_hi = (244.0, 219.0, 158.0)  # #F4DB9E bright burnished gold
    gold_lo = (154.0, 110.0, 36.0)   # #9A6E24 deep antique bronze-gold
    bronze_mid = (169.0, 124.0, 47.0)  # #A97C2F colure bronze
    ecliptic_c = (228.0, 195.0, 124.0)  # #E4C37C ecliptic gold
    axis_c = (242.0, 215.0, 152.0)   # #F2D798 polar axis gold
    bezel_c = (245.0, 221.0, 164.0)  # #F5DDA4 pearl gold rim
    cin_hi = (192.0, 48.0, 48.0)     # #C03030 imperial cinnabar highlight
    cin_lo = (130.0, 26.0, 26.0)     # #821A1A deep cinnabar shadow
    glint_c = (255.0, 242.0, 204.0)  # #FFF2CC specular pearl highlight

    for y in range(size):
        rows.append(0)  # PNG filter type 0
        v = (y + 0.5) * px
        dy = v - 54.0
        qy = abs(v - 60.0) - 32.0

        for x in range(size):
            u = (x + 0.5) * px
            qx = abs(u - 60.0) - 32.0

            # 1. Outer rounded squircle (x=4..116, y=4..116, rx=24)
            sdf_box = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - 24.0
            if sdf_box > px:
                rows.extend((0, 0, 0, 0))
                continue

            outer_cov = _cov(sdf_box, px)
            if outer_cov <= 0.0:
                rows.extend((0, 0, 0, 0))
                continue

            # Diagonal gradient parameter across 0..1
            diag_t = _clamp01((u + v) / 240.0)
            r, g, b = _lerp_rgb(bg_tl, bg_br, diag_t)

            # Subtle warm imperial ambient radial glow behind the armillary sphere
            dx = u - 60.0
            d_core = math.hypot(dx, dy)
            if d_core < 46.0:
                glow = (1.0 - d_core / 46.0)
                glow = glow * glow * 0.11
                r, g, b = _blend(r, g, b, 223.0, 184.0, 107.0, glow)

            # 2. Squircle burnished-gold border
            sdf_border = abs(sdf_box + border_hw) - border_hw
            if sdf_border < px:
                gr, gg, gb = _lerp_rgb(gold_hi, gold_lo, diag_t)
                r, g, b = _blend(r, g, b, gr, gg, gb, _cov(sdf_border, px))

            # 3. Polar axis shaft: (60, 15.5) -> (60, 92.5)
            vy = 15.5 if v < 15.5 else (92.5 if v > 92.5 else v)
            sdf_axis = math.hypot(dx, v - vy) - axis_hw
            if sdf_axis < px:
                r, g, b = _blend(r, g, b, axis_c[0], axis_c[1], axis_c[2], _cov(sdf_axis, px) * 0.92)

            # 4. Vertical inner colure ellipse (rx=13, ry=33)
            sdf_colure = _ellipse_ring_sdf(dx, dy, 13.0, 33.0, colure_hw)
            if sdf_colure < px:
                r, g, b = _blend(r, g, b, bronze_mid[0], bronze_mid[1], bronze_mid[2], _cov(sdf_colure, px))

            # 5. Tilted ecliptic gold ellipse (rx=33, ry=12.2, rotate=-24 deg)
            ex = dx * cos24 - dy * sin24
            ey = dx * sin24 + dy * cos24
            sdf_ecliptic = _ellipse_ring_sdf(ex, ey, 33.0, 12.2, ecliptic_hw)
            if sdf_ecliptic < px:
                r, g, b = _blend(r, g, b, ecliptic_c[0], ecliptic_c[1], ecliptic_c[2], _cov(sdf_ecliptic, px))

            # 6. Outer meridian burnished-gold ring (r=33)
            sdf_meridian = abs(d_core - 33.0) - meridian_hw
            if sdf_meridian < px:
                mr, mg, mb = _lerp_rgb(gold_hi, gold_lo, _clamp01((dx + dy + 66.0) / 132.0))
                r, g, b = _blend(r, g, b, mr, mg, mb, _cov(sdf_meridian, px))

            # 7. Classical pedestal base (浑天云座)
            if v >= 87.5 and v <= 104.0 and abs(dx) <= 31.0:
                sdf_ped = _pedestal_sdf(u, v)
                if sdf_ped < px:
                    pr, pg, pb = _lerp_rgb(gold_hi, gold_lo, _clamp01((u - 30.0) / 60.0 * 0.6 + (v - 89.0) / 14.0 * 0.4))
                    r, g, b = _blend(r, g, b, pr, pg, pb, _cov(sdf_ped, px))

            # 8. Central Cinnabar-Gold Celestial Pivot Pearl (cx=60, cy=54)
            if d_core < 11.0 + px:
                # Outer gold bezel
                sdf_bezel = d_core - 8.4
                if sdf_bezel < px:
                    r, g, b = _blend(r, g, b, bezel_c[0], bezel_c[1], bezel_c[2], _cov(sdf_bezel, px))

                # Inner cinnabar orb with directional shading
                sdf_orb = d_core - 6.7
                if sdf_orb < px:
                    shade_t = _clamp01((dx + dy + 8.0) / 16.0)
                    cr, cg, cb = _lerp_rgb(cin_hi, cin_lo, shade_t)
                    r, g, b = _blend(r, g, b, cr, cg, cb, _cov(sdf_orb, px))

                # Subtle specular pearl glint
                d_glint = math.hypot(u - 57.9, v - 51.9) - 2.1
                if d_glint < px:
                    r, g, b = _blend(r, g, b, glint_c[0], glint_c[1], glint_c[2], _cov(d_glint, px) * 0.85)

            rows.extend((
                int(max(0.0, min(255.0, round(r)))),
                int(max(0.0, min(255.0, round(g)))),
                int(max(0.0, min(255.0, round(b)))),
                int(max(0.0, min(255.0, round(outer_cov * 255.0)))),
            ))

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
