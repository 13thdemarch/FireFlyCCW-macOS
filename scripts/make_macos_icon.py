#!/usr/bin/env python3
"""Render the macOS rounded-square app icon from the shipped avatar artwork.

macOS draws app icons as a squircle ("continuous-curvature" rounded square) on a
1024 px canvas, with the artwork inset from the edges. This script rebuilds
``src/fireflyccw/conversation/web/assets/firefly_avatar.icns`` from
``firefly_avatar.png`` so the bundle does not show a plain square crop in the
Dock, Finder and Spotlight.

Requires macOS with PyObjC (the ``macos`` extra). Run it from the repository
root; it writes the ``.iconset`` next to the artwork and replaces the ``.icns``.
"""
from __future__ import annotations

import math
import shutil
import subprocess
import sys
from pathlib import Path

ASSETS = Path("src/fireflyccw/conversation/web/assets")
SOURCE = ASSETS / "firefly_avatar.png"
TARGET = ASSETS / "firefly_avatar.icns"
#: iconutil names: (pixel size, @1x/@2x stem)
VARIANTS = (
    (16, "icon_16x16.png"),
    (32, "icon_16x16@2x.png"),
    (32, "icon_32x32.png"),
    (64, "icon_32x32@2x.png"),
    (128, "icon_128x128.png"),
    (256, "icon_128x128@2x.png"),
    (256, "icon_256x256.png"),
    (512, "icon_256x256@2x.png"),
    (512, "icon_512x512.png"),
    (1024, "icon_512x512@2x.png"),
)

CANVAS = 1024
#: macOS insets the artwork inside the 1024 px canvas (824 px of content).
CONTENT = 824
SUPERELLIPSE_EXPONENT = 5.0


def squircle_points(center: float, radius: float, steps: int = 720) -> list[tuple[float, float]]:
    """Sample a superellipse; macOS squircle corners are nearly this shape."""
    points = []
    n = SUPERELLIPSE_EXPONENT
    for index in range(steps):
        theta = 2.0 * math.pi * index / steps
        cos_t, sin_t = math.cos(theta), math.sin(theta)
        x = radius * math.copysign(abs(cos_t) ** (2.0 / n), cos_t)
        y = radius * math.copysign(abs(sin_t) ** (2.0 / n), sin_t)
        points.append((center + x, center + y))
    return points


def main() -> int:
    if sys.platform != "darwin":
        print("make_macos_icon.py only runs on macOS", file=sys.stderr)
        return 1
    try:
        import Quartz
    except ImportError:
        print("PyObjC is required: uv sync --extra macos", file=sys.stderr)
        return 1
    if not SOURCE.is_file():
        print(f"missing source artwork: {SOURCE}", file=sys.stderr)
        return 1

    width = height = CANVAS
    color_space = Quartz.CGColorSpaceCreateDeviceRGB()
    context = Quartz.CGBitmapContextCreate(
        None, width, height, 8, width * 4, color_space,
        Quartz.kCGImageAlphaPremultipliedLast,
    )
    if context is None:
        print("could not create the drawing context", file=sys.stderr)
        return 1

    pixel = float(CONTENT) / 2.0
    center = width / 2.0
    path = Quartz.CGPathCreateMutable()
    for index, (x, y) in enumerate(squircle_points(center, pixel)):
        if index == 0:
            Quartz.CGPathMoveToPoint(path, None, x, y)
        else:
            Quartz.CGPathAddLineToPoint(path, None, x, y)
    Quartz.CGPathCloseSubpath(path)

    # Backdrop: deep-sea vertical gradient, visible only where the artwork is empty.
    gradient = Quartz.CGGradientCreateWithColorComponents(
        color_space,
        (0.05, 0.10, 0.14, 1.0, 0.06, 0.22, 0.21, 1.0),
        (0.0, 1.0),
        2,
    )
    # Soft shadow under the squircle, the way macOS renders app icons.
    Quartz.CGContextSaveGState(context)
    Quartz.CGContextSetShadowWithColor(
        context, Quartz.CGSizeMake(0, -14), 32,
        Quartz.CGColorCreate(color_space, (0.0, 0.0, 0.0, 0.35)),
    )
    Quartz.CGContextAddPath(context, path)
    Quartz.CGContextSetFillColorWithColor(
        context, Quartz.CGColorCreate(color_space, (0.05, 0.10, 0.14, 1.0))
    )
    Quartz.CGContextFillPath(context)
    Quartz.CGContextRestoreGState(context)

    Quartz.CGContextAddPath(context, path)
    Quartz.CGContextClip(context)
    Quartz.CGContextDrawLinearGradient(
        context, gradient,
        Quartz.CGPointMake(0, height), Quartz.CGPointMake(0, 0), 0,
    )

    image_source = Quartz.CGImageSourceCreateWithURL(
        Quartz.CFURLCreateFromFileSystemRepresentation(
            None, str(SOURCE).encode(), len(str(SOURCE).encode()), False
        ),
        None,
    )
    image = Quartz.CGImageSourceCreateImageAtIndex(image_source, 0, None)
    source_w = Quartz.CGImageGetWidth(image)
    source_h = Quartz.CGImageGetHeight(image)
    scale = max(CONTENT / source_w, CONTENT / source_h)
    draw_w, draw_h = source_w * scale, source_h * scale
    draw_rect = Quartz.CGRectMake(
        center - draw_w / 2.0, center - draw_h / 2.0, draw_w, draw_h
    )
    Quartz.CGContextSetInterpolationQuality(context, Quartz.kCGInterpolationHigh)
    Quartz.CGContextDrawImage(context, draw_rect, image)

    # Hairline inner border, the way Big Sur-and-later icons separate from the Dock.
    Quartz.CGContextAddPath(context, path)
    Quartz.CGContextSetStrokeColorWithColor(
        context, Quartz.CGColorCreate(color_space, (1.0, 1.0, 1.0, 0.18))
    )
    Quartz.CGContextSetLineWidth(context, 3.0)
    Quartz.CGContextStrokePath(context)

    iconset = ASSETS / "firefly_avatar.iconset"
    if iconset.exists():
        shutil.rmtree(iconset)
    iconset.mkdir()
    for size, name in VARIANTS:
        out = iconset / name
        destination = Quartz.CGImageDestinationCreateWithURL(
            Quartz.CFURLCreateFromFileSystemRepresentation(
                None, str(out).encode(), len(str(out).encode()), False
            ),
            "public.png", 1, None,
        )
        if size == CANVAS:
            Quartz.CGImageDestinationAddImage(destination, Quartz.CGBitmapContextCreateImage(context), None)
        else:
            sub = Quartz.CGBitmapContextCreate(
                None, size, size, 8, size * 4, color_space,
                Quartz.kCGImageAlphaPremultipliedLast,
            )
            Quartz.CGContextSetInterpolationQuality(sub, Quartz.kCGInterpolationHigh)
            Quartz.CGContextDrawImage(
                sub, Quartz.CGRectMake(0, 0, size, size),
                Quartz.CGBitmapContextCreateImage(context),
            )
            Quartz.CGImageDestinationAddImage(destination, Quartz.CGBitmapContextCreateImage(sub), None)
        Quartz.CGImageDestinationFinalize(destination)

    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(TARGET)], check=True)
    shutil.rmtree(iconset)
    print(f"wrote {TARGET} ({TARGET.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
