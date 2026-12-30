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

Widths only: the letters drawn are a stand-in's (fonts.resident_face), each
fitted to the width here.
"""

import unicodedata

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
