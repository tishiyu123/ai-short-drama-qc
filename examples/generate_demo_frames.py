#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 ep01-demo 的三张演示帧 (1920x1080 PNG, 纯标准库, 无需 PIL)。

GitHub 仓库里不直接存放二进制图片, 克隆后先跑这个脚本生成演示帧,
再跑 qc_check.py 就能看到完整的像素尺寸检查。

用法: python3 examples/generate_demo_frames.py
"""
import struct
import zlib
from pathlib import Path

W, H = 1920, 1080
FRAMES = [
    ("镜01_推门入场.png", (70, 110, 160)),
    ("镜02_白板讲解.png", (90, 140, 110)),
    ("镜03_合上笔记本.png", (150, 110, 80)),
]


def chunk(tag, data):
    c = struct.pack(">I", len(data)) + tag + data
    c += struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return c


def solid_png(path, rgb):
    raw = b""
    for y in range(H):
        # 简单竖向渐变: 每行亮度微调, 让图不至于是一张纯色块
        f = 0.85 + 0.3 * (y / H)
        row = bytes(min(255, int(v * f)) for v in rgb) * W
        raw += b"\x00" + row
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 6))
    png += chunk(b"IEND", b"")
    Path(path).write_bytes(png)


def main():
    out_dir = Path(__file__).parent / "ep01-demo"
    for name, rgb in FRAMES:
        solid_png(out_dir / name, rgb)
        print(f"generated {name} ({W}x{H})")


if __name__ == "__main__":
    main()
