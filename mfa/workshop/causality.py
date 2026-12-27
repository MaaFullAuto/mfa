"""Read Nine-Colored Deer's counter on the workshop screen.

The 0–9 bitmaps are from the original MFA reader, adapted from
ArkMowers/arknights-mower (MIT, PR #1134, riic_base_digits).
"""

from io import BytesIO

from PIL import Image


def _pack(rows):
    # Pack 28 binary scan lines into one integer. The margin lets us shift
    # the glyph by a few pixels without spilling into the next scan line.
    return sum(row << (32 * y) for y, row in enumerate(rows))


# Each hexadecimal number is one row, least significant bit on the left.
# fmt: off
_DIGITS = (
    _pack((  # 0
        0x07fe0, 0x1fff8, 0x3fffc, 0x7c03e, 0xfc01e, 0xfc00f, 0xfe007,
        0xef007, 0xe7007, 0xe7807, 0xe3807, 0xe1c07, 0xe1e07, 0xe0e07,
        0xe0f07, 0xe0787, 0xe0387, 0xe03c7, 0xe01c7, 0xe01e7, 0xe00ff,
        0xe007f, 0xe007f, 0xf003e, 0x7803e, 0x3fffc, 0x1fff8, 0x0fff0,
    )),
    _pack((  # 1
        0x00060, 0x000f0, 0x000f8, 0x000fc, 0x000fe, 0x000ef, 0x000e7,
        0x000e0, 0x000e0, 0x000e0, 0x000e0, 0x000e0, 0x000e0, 0x000e0,
        0x000e0, 0x000e0, 0x000e0, 0x000e0, 0x000e0, 0x000e0, 0x000e0,
        0x000e0, 0x000e0, 0x000e0, 0x000e0, 0x00ffe, 0x00fff, 0x00ffe,
    )),
    _pack((  # 2
        0x07ff8, 0x0ffff, 0x1ffff, 0x3c007, 0x78000, 0x70000, 0x70000,
        0x70000, 0x70000, 0x70000, 0x70000, 0x78000, 0x3c000, 0x1e000,
        0x0f800, 0x07c00, 0x01f00, 0x00f80, 0x003e0, 0x001f0, 0x0007c,
        0x0003e, 0x0000f, 0x00007, 0x00007, 0x7ffff, 0x7ffff, 0x7ffff,
    )),
    _pack((  # 3
        0x7fffe, 0x7ffff, 0x7fffe, 0x7c000, 0x3c000, 0x1f000, 0x0f800,
        0x03c00, 0x01e00, 0x00f00, 0x00780, 0x007c0, 0x0ffc0, 0x1ffc0,
        0x3ff80, 0x78000, 0x70000, 0x70000, 0x70000, 0x70000, 0x70000,
        0x70000, 0x70000, 0x70000, 0x78006, 0x3ffff, 0x1fffe, 0x0fff8,
    )),
    _pack((  # 4
        0x0c000, 0x1e000, 0x1f000, 0x1f800, 0x1fc00, 0x1de00, 0x1cf00,
        0x1c780, 0x1c3c0, 0x1c1c0, 0x1c1e0, 0x1c0f0, 0x1c078, 0x1c03c,
        0x1c01e, 0x1c00f, 0x1c007, 0x1c003, 0x7ffff, 0x7ffff, 0x7ffff,
        0x1c000, 0x1c000, 0x1c000, 0x1c000, 0x1c000, 0x1c000, 0x0c000,
    )),
    _pack((  # 5
        0x3fffe, 0x3ffff, 0x3ffff, 0x00007, 0x00007, 0x00007, 0x00007,
        0x00007, 0x00007, 0x00007, 0x00007, 0x03fff, 0x07fff, 0x0ffff,
        0x1e000, 0x3c000, 0x38000, 0x30000, 0x30000, 0x30000, 0x30000,
        0x30000, 0x38000, 0x38000, 0x3c002, 0x1ffff, 0x0ffff, 0x07ffc,
    )),
    _pack((  # 6
        0x0ffe0, 0x7fff8, 0x7fffc, 0x7003e, 0x0000e, 0x0000f, 0x00007,
        0x00007, 0x00007, 0x00007, 0x00007, 0x0ffff, 0x1ffff, 0x3ffff,
        0x7800f, 0xf0007, 0xe0007, 0xe0007, 0xe0007, 0xe0007, 0xe0007,
        0xe0007, 0xe0007, 0xf000f, 0x7801e, 0x3fffc, 0x1fff8, 0x0fff0,
    )),
    _pack((  # 7
        0x7fffe, 0x7ffff, 0x7fffe, 0x70000, 0x70000, 0x70000, 0x78000,
        0x38000, 0x3c000, 0x1c000, 0x0e000, 0x0f000, 0x07000, 0x07800,
        0x03800, 0x01c00, 0x01e00, 0x00e00, 0x00f00, 0x00700, 0x00780,
        0x00380, 0x00380, 0x00380, 0x00380, 0x00380, 0x00380, 0x00300,
    )),
    _pack((  # 8
        0x03ff0, 0x0fff8, 0x1fffc, 0x3c01e, 0x7800f, 0x78007, 0x70007,
        0x70007, 0x70007, 0x70007, 0x78007, 0x3c00f, 0x1fffe, 0x1fffc,
        0x1fffe, 0x3c01f, 0x78007, 0x70007, 0x70007, 0x70007, 0x70007,
        0x70007, 0x70007, 0x78007, 0x3c00f, 0x1fffe, 0x0fffc, 0x07ff8,
    )),
    _pack((  # 9
        0x07fe0, 0x1fff8, 0x3fffc, 0x7c03e, 0x7000f, 0xf000f, 0xe0007,
        0xe0007, 0xe0007, 0xe0007, 0xe0007, 0xe0007, 0xe000f, 0xf001e,
        0xffffc, 0xffff8, 0xffff0, 0xe0000, 0xe0000, 0xe0000, 0xe0000,
        0xe0000, 0xe0000, 0xf0000, 0x78006, 0x3fffe, 0x1fffe, 0x0fff8,
    )),
)
# fmt: on


def _digit(crop):
    w, h = crop.size
    if not 9 <= w <= 23 or not 24 <= h <= 32:
        return None
    pixels = crop.load()
    bits = _pack(sum(1 << x for x in range(w) if pixels[x, y]) for y in range(h))
    # Normalized squared difference on binary pixels. Search the small
    # alignment uncertainty left by scaling and the threshold.
    candidate = bits << (3 * 32 + 3)
    scores = []
    for digit, template in enumerate(_DIGITS):
        delta = min(
            (candidate ^ (template << (32 * y + x))).bit_count() for y in range(7) for x in range(7)
        )
        scores.append((delta / (bits.bit_count() * template.bit_count()) ** 0.5, digit))
    scores.sort()
    score, digit = scores[0]
    if score < 0.5 and scores[1][0] - score > 0.05:
        return digit


def read_causality(png):
    """Return a confirmed numerator in 0..39 or None for an uncertain reading."""
    with Image.open(BytesIO(png), formats=["PNG"]) as screen:
        w, h = screen.size
        if w * 9 != h * 16:
            return None
        # Crop the numerator only, excluding the fixed /40 denominator.
        rect = (95 * w / 1920, 290 * h / 1080, 140 * w / 1920, 335 * h / 1080)
        crop = screen.resize((60, 60), Image.Resampling.BILINEAR, rect).convert("L")
    binary = crop.point(lambda value: 255 if value > 160 else 0)
    digits = []
    start = None
    for x, occupied in enumerate([*binary.getprojection()[0], 0]):
        if occupied and start is None:
            start = x
        elif not occupied and start is not None:
            blob = binary.crop((start, 0, x, 60))
            blob = blob.crop(blob.getbbox())
            start = None
            if blob.height < 24 and x == 60:  # left edge of the slash
                continue
            digit = _digit(blob)
            if digit is None:
                return None
            digits.append(digit)
    if len(digits) == 1:
        return digits[0]
    if len(digits) == 2 and 1 <= digits[0] <= 3:
        return digits[0] * 10 + digits[1]
