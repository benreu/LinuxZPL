"""
How wide the printer's resident font 0 prints, character by character.

Font 0 is CG Triumvirate Bold Condensed, in the printer's firmware. There is no
file of it to measure, but a printer will draw a field into its own memory and
hand the picture back, dot for dot (^IS, then ^HG), so its widths were read off
one, a 203 dpi ZT410, on 2026-12-29: ASCII at 17 sizes from 10 to 133 dots, the
rest at four.

Every width is a whole number of 54ths of the font width ^A asks for. The font
height has no part in it, and there is no kerning: a row is the sum of its
characters, each rounded to a whole dot - down, for some, where it is a half
(_JUST_UNDER). That gives the printed width of every row measured, and every
line break of eight ^FB blocks, exactly.

Fonts P to V are font 0 as well, at sizes of their own (FIXED).

Widths only: the letters drawn are a stand-in's (fonts.resident_face), each
fitted to the width here.
"""

import unicodedata
from typing import NamedTuple, Optional

# The parts of the font width a character's own width is counted in
EM = 54

# Characters by width. The ones a printer drew nothing for - it leaves a space's
# width - are left out, and so are measured as any not asked about is.
_BY_WIDTH = {
    5: '·•',
    13: '‹›',
    14: 'ijlìíîïıĺł',
    15: 'IftÌÍÎÏİţ',
    16: ' !\'(),./:;[]`\xa0\xad¡‘’',
    18: 'rľŕř',
    19: 'ť',
    20: 'ª²³¹º',
    21: 'zźżž',
    22: '«»',
    23: 'sśşš“„',
    24: '?Jckvxy¿çýÿćč',
    25: 'aàáâãäåăą',
    26: '"#$*0123456789L\\eo¢£¤¥§¨°´¶¸èéêëðòóôõöøęěĹĽŁőƒˆ”†‡€',
    27: 'EFTZ^_bdghnpqu{|}¦©®¯ÈÉÊËñùúûüþđĘĚğĳńňŢŤůűŹŻŽ',
    28: 'ß',
    29: 'CSVÇĆČŚŞŠ',
    30: 'ABKPXYÀÁÂÃÄÅÝÞĂĄŸ',
    31: 'OQÒÓÔÕÖØďŐ',
    32: 'DGRµÐĎĐĞŔŘ',
    33: '&HNUÑÙÚÛÜŃŇŮŰ™',
    36: 'w',
    38: 'Ĳ',
    39: 'æ',
    40: 'œ',
    41: 'Mm',
    44: 'WŒ',
    47: 'Æ',
    49: '%+-=@¬±¼½¾×÷–—…',
    54: '<>~˜',
    69: '‰',
}
_WIDTHS = {char: width for width, chars in _BY_WIDTH.items() for char in chars}

# The odd widths that print a dot narrower where they come to half a dot - an
# H 45 wide is 27 dots, not 28 - as the printer's own, finer, widths are just
# under these. The rest are on them or just over, and print the dot wider.
_JUST_UNDER = {13, 15, 21, 23, 25, 29, 33, 41, 47, 49}


def char_width(char: str, font_width: int):
    """Dots `char` takes across at ^A0's `font_width`, or None for one that was
    not measured. A combining mark sits on the letter before it, and a line
    break is not a character (textraster.advance): both take none."""
    if char in '\r\n' or unicodedata.combining(char):
        return 0
    width = _WIDTHS.get(char)
    if width is None:
        return None
    # to the nearest dot
    half = EM - (width in _JUST_UNDER)
    return (2 * width * max(1, int(font_width)) + half) // (2 * EM)


# Fonts P to V are font 0's letters in seven sizes, each magnified by whole
# numbers from 1 to 10 as the bitmap fonts are, but not to whole multiples of
# its own size: these are read off the same printer, a row for each - the
# matrix the manual gives it, H x W, then at each magnification the font 0
# width and height it is drawn at, the depth of the baseline, and that of the
# frame it is placed by. Its characters are font 0's at that width: 544 of 547
# measured are to the dot, and three, at eight times and up, a dot off.
_FIXED = {
    'P': ((20, 18),
          (16, 33, 49, 65, 81, 98, 114, 130, 146, 163),
          (18, 34, 49, 64, 81, 97, 113, 129, 145, 160),
          (15, 30, 45, 60, 75, 90, 105, 120, 135, 150),
          (20, 39, 58, 76, 96, 115, 134, 153, 172, 190)),
    'Q': ((28, 24),
          (23, 45, 66, 89, 113, 136, 161, 184, 207, 230),
          (24, 46, 68, 91, 114, 137, 159, 182, 205, 228),
          (22, 42, 63, 84, 105, 126, 147, 168, 189, 210),
          (28, 54, 80, 107, 134, 161, 187, 214, 241, 267)),
    'R': ((35, 31),
          (29, 58, 87, 117, 146, 175, 204, 233, 262, 291),
          (30, 59, 89, 118, 148, 177, 206, 236, 265, 294),
          (28, 54, 81, 108, 135, 162, 189, 216, 243, 270),
          (36, 69, 104, 138, 172, 207, 241, 275, 310, 344)),
    'S': ((40, 35),
          (33, 66, 99, 132, 165, 198, 231, 264, 297, 330),
          (34, 67, 101, 134, 167, 200, 235, 268, 302, 335),
          (30, 62, 93, 124, 155, 186, 217, 248, 279, 310),
          (39, 79, 119, 158, 197, 236, 276, 315, 355, 394)),
    'T': ((48, 42),
          (39, 79, 117, 156, 196, 236, 282, 324, 357, 400),
          (40, 81, 121, 161, 200, 241, 281, 322, 361, 402),
          (36, 74, 111, 148, 184, 222, 259, 296, 333, 370),
          (46, 95, 142, 189, 234, 283, 330, 377, 424, 471)),
    'U': ((59, 53),
          (50, 100, 150, 200, 249, 300, 350, 401, 452, 498),
          (50, 99, 149, 198, 248, 297, 347, 397, 446, 496),
          (46, 92, 138, 184, 230, 275, 322, 368, 414, 460),
          (59, 117, 176, 234, 292, 350, 409, 468, 526, 584)),
    'V': ((80, 71),
          (66, 132, 200, 268, 334, 400, 466, 532, 598, 664),
          (67, 134, 201, 268, 335, 402, 469, 536, 602, 669),
          (62, 124, 186, 248, 310, 372, 434, 496, 558, 620),
          (79, 158, 237, 315, 394, 473, 552, 630, 709, 788)),
}


class Fixed(NamedTuple):
    """A font P to V as it prints: the font 0 height and width its letters
    are drawn at, how far down its frame the baseline is, and how deep the
    frame is."""
    height: int
    width: int
    baseline: int
    frame: int


def fixed_matrix(code: str) -> Optional[tuple]:
    """The (height, width) a font P to V is magnified from, or None for any
    other font."""
    return _FIXED[code][0] if code in _FIXED else None


def fixed(code: str, down: int, across: int) -> Fixed:
    """A font P to V magnified `down` its height and `across` its width."""
    _matrix, widths, heights, baselines, frames = _FIXED[code]
    return Fixed(heights[down - 1], widths[across - 1], baselines[down - 1],
                 frames[down - 1])
