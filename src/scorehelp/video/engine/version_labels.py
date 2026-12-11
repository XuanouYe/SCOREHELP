"""Render comparison credits using bundled fonts with explicit glyph coverage."""
from functools import lru_cache
from itertools import groupby

from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

from scorehelp.paths import VIDEO_RESOURCES


PRIMARY = VIDEO_RESOURCES / 'assets/fonts/SourceHanSerifSC-Regular.otf'
FALLBACK = VIDEO_RESOURCES / 'version-fonts/SourceSerif4-Regular.otf'


@lru_cache(maxsize=2)
def coverage(path):
    with TTFont(path, lazy=True) as font:
        return frozenset(font.getBestCmap())


def font_runs(label):
    primary = coverage(PRIMARY)
    fallback = coverage(FALLBACK)
    missing = sorted(set(map(ord, label)) - primary - fallback)
    if missing:
        codes = ', '.join(f'U+{code:04X}' for code in missing)
        raise ValueError(f'Version label has unsupported characters: {codes} ({label})')
    return [(path, ''.join(chars)) for path, chars in
            groupby(label, key=lambda char: PRIMARY if ord(char) in primary else FALLBACK)]


def label_strip(runs):
    image = Image.new('RGB', (3840, 96), '#FAF8F1')
    draw = ImageDraw.Draw(image)
    paths = {path for path, _ in runs}
    fonts = {path: ImageFont.truetype(str(path), 36) for path in paths}
    x = 72
    for path, text in runs:
        font = fonts[path]
        draw.text((x, 64), text, font=font, fill='#59645F', anchor='ls')
        x += draw.textlength(text, font=font)
    return image
