#!/usr/bin/env python3
"""The app icons: every theme's logo (nanokit/web/logos/<theme>.png) on a black, dark or light background.

AppIcon (the one an install starts with) is the original theme's logo (dark) on the dark background; the rest are
alternate icons, picked in Settings → App icon. The logos are 192 px: each is two flat colors on one η shape, so the
shape is scaled up once (smoothly, then its edge sharpened) and filled with the logo's two colors, which keeps it crisp.
Run: python3 ios/tools/gen_app_icons.py
"""
import json, pathlib, shutil
import numpy as np
from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parents[2]
LOGOS = ROOT / "nanokit/web/logos"
ASSETS = ROOT / "ios/Nanocode/Assets.xcassets"
BACKGROUNDS = {"black": (0, 0, 0), "dark": (0x28, 0x2C, 0x34), "light": (0xF5, 0xF5, 0xF7)}
SIZE, GLYPH_H = 1024, 600
# Logos made here (no theme has them): the η of gpt's shape in other colors, as (left half, right half).
EXTRA = {"white": ("gpt", (0xEE, 0xEE, 0xEE), (0xA6, 0xA6, 0xA6))}


def shape_and_colors(path):
    im = np.array(Image.open(path).convert("RGBA"))
    alpha = im[..., 3]
    ys, xs = np.where(alpha > 0)
    box = (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)
    solid = alpha == 255
    left = im[solid & (np.arange(im.shape[1])[None, :] <= 90)][:, :3]
    right = im[solid & (np.arange(im.shape[1])[None, :] > 90)][:, :3]
    col = lambda px: tuple(int(v) for v in np.median(px, axis=0))
    return alpha, box, col(left), col(right)


def render(path, bg, colors=None):
    alpha, box, c_left, c_right = shape_and_colors(path)
    if colors:
        c_left, c_right = colors
    crop = Image.fromarray(alpha).crop(box)
    scale = GLYPH_H / crop.height
    w, h = round(crop.width * scale), GLYPH_H
    a = np.asarray(crop.resize((w, h), Image.LANCZOS), dtype=np.float32) / 255
    a = np.clip((a - 0.5) * 2.2 + 0.5, 0, 1)                      # a sharper edge than the scaled-up one
    split = round((90.5 - box[0]) * scale)                         # the two colors meet here
    fg = np.zeros((h, w, 3), np.float32)
    fg[:, :split] = c_left
    fg[:, split:] = c_right
    out = np.empty((SIZE, SIZE, 3), np.float32)
    out[:] = bg
    x0, y0 = (SIZE - w) // 2, (SIZE - h) // 2
    region = out[y0:y0 + h, x0:x0 + w]
    out[y0:y0 + h, x0:x0 + w] = region * (1 - a[..., None]) + fg * a[..., None]
    return Image.fromarray(np.round(out).astype(np.uint8), "RGB")


def iconset(name, image):
    d = ASSETS / (name + ".appiconset")
    d.mkdir(exist_ok=True)
    image.save(d / "icon-1024.png", optimize=True)
    (d / "Contents.json").write_text(json.dumps({
        "images": [{"filename": "icon-1024.png", "idiom": "universal", "platform": "ios", "size": "1024x1024"}],
        "info": {"author": "xcode", "version": 1}}, indent=2) + "\n")


def main():
    for old in ASSETS.glob("Icon-*.appiconset"):
        shutil.rmtree(old)
    logos = sorted(p.stem for p in LOGOS.glob("*.png"))
    for logo in logos:
        for bg_name, bg in BACKGROUNDS.items():
            img = render(LOGOS / (logo + ".png"), bg)
            if logo == "dark" and bg_name == "dark":
                iconset("AppIcon", img)
            else:
                iconset("Icon-%s-%s" % (logo, bg_name), img)
    for name, (shape, left, right) in EXTRA.items():
        for bg_name, bg in BACKGROUNDS.items():
            iconset("Icon-%s-%s" % (name, bg_name), render(LOGOS / (shape + ".png"), bg, (left, right)))
        thumb(name, LOGOS / (shape + ".png"), left, right)
    print(len(logos) + len(EXTRA), "logos ×", len(BACKGROUNDS), "backgrounds")


def thumb(name, shape, left, right):
    """The picker's tile for a made logo: its shape at 192 px (as the theme logos), in its colors, on clear."""
    im = np.array(Image.open(shape).convert("RGBA"))
    xs = np.arange(im.shape[1])[None, :]
    im[..., :3] = np.where((xs <= 90)[..., None], left, right)
    d = ASSETS / ("Logo-" + name + ".imageset")
    d.mkdir(exist_ok=True)
    Image.fromarray(im, "RGBA").save(d / (name + ".png"), optimize=True)
    (d / "Contents.json").write_text(json.dumps({
        "images": [{"filename": name + ".png", "idiom": "universal"}], "info": {"author": "xcode", "version": 1}}, indent=2) + "\n")


if __name__ == "__main__":
    main()
