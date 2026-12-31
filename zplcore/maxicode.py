"""MaxiCode encoder - returns the dots a printer lays down for ^BD.

UPS's parcel symbol: always the same size, about an inch across, and read by
a camera over a conveyor rather than scanned. It is 33 rows of 30 hexagons
round a bullseye of three dark rings, and the bullseye is what a reader finds
it by at any angle.

Every symbol carries 144 six-bit codewords. The first ten are the primary
message, which in modes 2 and 3 is a parcel's sorting code - class of
service, country and postal code - packed as bits; the rest is the secondary
message, text in five code sets. Both halves carry their own Reed-Solomon
correction, and the secondary's is split between its odd and even codewords.

Because the symbol is hexagons and rings rather than squares, it cannot be
handed on as a grid the way the other matrix codes are. It is drawn here, at
the head's own resolution, and leaves as runs of dark dots.
"""

import functools
import math

import numpy as np

from . import aztec
from .maxicode_map import MODULE_BITS, DARK

ROWS, COLUMNS = 33, 30

# The modes ^BD's m can name, and how many codewords of message each leaves.
# Modes 2 and 3 spend the whole primary on the sorting code; 4 and 6 start
# their message there instead; 5 gives up sixteen codewords of it for more
# correction.
CAPACITY = {2: 84, 3: 84, 4: 93, 5: 77, 6: 93}

# A printer printed nothing for a shorter message than this in modes 4 and 6
FEWEST = 6

# --- the five code sets -----------------------------------------------------

# What each of the 64 values means in each code set, from ISO/IEC 16023
# Table 2. A string longer than one character is a function rather than a
# character: a shift covers the next character only, a latch lasts, and LOCK
# makes the set just shifted into a latch.
_ECI, _NS, _PAD, _LOCK = 'ECI', 'NS', 'PAD', 'LOCK'
_END = 63
_SPECIAL = ('\x1c', '\x1d', '\x1e')      # FS, GS and RS, in every set


def _run(first, last):
    return tuple(chr(code) for code in range(first, last + 1))


CODE_SETS = {
    'A': (('\r',) + _run(ord('A'), ord('Z')) + (_ECI,) + _SPECIAL + (_NS,)
          + (' ', _PAD) + tuple('"#$%&\'()*+,-./') + tuple('0123456789:')
          + ('SHIFT B', 'SHIFT C', 'SHIFT D', 'SHIFT E', 'LATCH B')),
    'B': (('`',) + _run(ord('a'), ord('z')) + (_ECI,) + _SPECIAL + (_NS,)
          + tuple('{') + (_PAD,) + tuple('}~\x7f;<=>?[\\]^_ ,./:@!|')
          + (_PAD, '2SHIFT A', '3SHIFT A', _PAD)
          + ('SHIFT A', 'SHIFT C', 'SHIFT D', 'SHIFT E', 'LATCH A')),
    'C': (_run(0xC0, 0xDA) + (_ECI,) + _SPECIAL + (_NS,)
          + _run(0xDB, 0xDF)
          + tuple(chr(c) for c in (0xAA, 0xAC, 0xB1, 0xB2, 0xB3, 0xB5, 0xB9,
                                   0xBA, 0xBC, 0xBD, 0xBE))
          + _run(0x80, 0x89)
          + ('LATCH A', ' ', _LOCK, 'SHIFT D', 'SHIFT E', 'LATCH B')),
    'D': (_run(0xE0, 0xFA) + (_ECI,) + _SPECIAL + (_NS,)
          + _run(0xFB, 0xFF)
          + tuple(chr(c) for c in (0xA1, 0xA8, 0xAB, 0xAF, 0xB0, 0xB4, 0xB7,
                                   0xB8, 0xBB, 0xBF, 0x8A))
          + _run(0x8B, 0x94)
          + ('LATCH A', ' ', 'SHIFT C', _LOCK, 'SHIFT E', 'LATCH B')),
    'E': (_run(0x00, 0x1A) + (_ECI, _PAD, _PAD, '\x1b', _NS)
          + _SPECIAL
          + tuple(chr(c) for c in (0x1F, 0x9F, 0xA0, 0xA2, 0xA3, 0xA4, 0xA5,
                                   0xA6, 0xA7, 0xA9, 0xAD, 0xAE, 0xB6))
          + _run(0x95, 0x9E)
          + ('LATCH A', ' ', 'SHIFT C', 'SHIFT D', _LOCK, 'LATCH B')),
}

# Where each character can be written, as {code set: value}. Every character
# from 0 to 255 is somewhere; a few - the space, FS, GS and RS - are in all
# five, which is what lets a message move between sets without spending a
# codeword on each.
_WHERE = {}
for _name, _values in CODE_SETS.items():
    for _value, _meaning in enumerate(_values):
        if len(_meaning) == 1:
            _WHERE.setdefault(_meaning, {})[_name] = _value


def _latch(from_set: str, to_set: str) -> tuple:
    """The codewords that move the message into another set for good: a
    latch where the set has one, otherwise a shift and then LOCK."""
    here = CODE_SETS[from_set]
    if 'LATCH ' + to_set in here:
        return (here.index('LATCH ' + to_set),)
    return (here.index('SHIFT ' + to_set), CODE_SETS[to_set].index(_LOCK))


_LATCHES = {(a, b): _latch(a, b) for a in CODE_SETS for b in CODE_SETS
            if a != b}


def _digits(text: str) -> bool:
    return bool(text) and all('0' <= char <= '9' for char in text)


def _in(code_set: str, char: str) -> bool:
    """Whether a printer writes `char` in this set when the message is in it:
    any it holds, but that of those both A and B hold B writes only the space
    and the separators, and leaves the punctuation to A."""
    places = _WHERE[char]
    return code_set in places and (
        code_set != 'B' or 'A' not in places or char == ' '
        or char in _SPECIAL)


def _compact(text: str) -> list:
    """The message as codewords, the way a printer writes it, from set A.

    Left to right, with no looking ahead but along the run of characters that
    are not in the set it is in. Nine digits anywhere go in a Numeric Shift. One
    character of B from A takes a shift, up to three of A from B one shift for
    them all, and up to three of C, D or E a shift each; more latch the other
    set, and so does any run from C, D or E back to A or B. A space
    after a character of C, D or E belongs to its run. The first four
    characters after a latch are written as they are, digits too.
    """
    for char in text:
        if char not in _WHERE:
            raise ValueError(f"MaxiCode has no way to carry {char!r}")

    words = []
    code_set = 'A'
    i = 0
    while i < len(text):
        here = CODE_SETS[code_set]
        digits = text[i:i + 9]
        if len(digits) == 9 and _digits(digits):
            # As one 30-bit number in five codewords
            number = int(digits)
            words.append(here.index(_NS))
            words += [(number >> shift) & 0x3F for shift in (24, 18, 12, 6, 0)]
            i += 9
            continue
        if _in(code_set, text[i]):
            words.append(_WHERE[text[i]][code_set])
            i += 1
            continue
        other = next(name for name in CODE_SETS if _in(name, text[i]))
        far = other in 'CDE'
        run = ''
        for char in text[i:]:
            if other not in _WHERE[char] or (
                    _in(code_set, char) and not (far and char == ' ')):
                break
            run += char
        values = [_WHERE[char][other] for char in run]
        if ('SHIFT ' + other not in here
                or len(run) > (1 if code_set + other == 'AB' else 3)):
            words += _LATCHES[(code_set, other)]
            words += values[:4]
            code_set = other
            i += len(values[:4])
            continue
        if code_set == 'B' and other == 'A' and len(run) > 1:
            words.append(here.index(f'{len(run)}SHIFT A'))
            words += values
        else:
            for value in values:
                words += (here.index('SHIFT ' + other), value)
        i += len(run)
    return words


# --- the primary message ----------------------------------------------------

def _primary(data: str, mode: int) -> list:
    """The ten codewords of a structured carrier message, read from the
    high-priority message at the front of the field data - the parcel's
    class of service, country and postal code, in the order ZPL gives them.
    """
    if mode == 2:
        head = data[:15]
        if len(head) < 15 or not _digits(head):
            raise ValueError(
                "mode 2 starts with 15 digits: a 3-digit class of service, "
                "a 3-digit country code and a 9-digit postal code")
        service, country = int(head[0:3]), int(head[3:6])
        postcode, postcode_length = int(head[6:15]), 9
        return [((postcode & 0x03) << 4) | 2,
                (postcode & 0xFC) >> 2,
                (postcode & 0x3F00) >> 8,
                (postcode & 0xFC000) >> 14,
                (postcode & 0x3F00000) >> 20,
                ((postcode & 0x3C000000) >> 26)
                | ((postcode_length & 0x03) << 4),
                ((postcode_length & 0x3C) >> 2) | ((country & 0x03) << 4),
                (country & 0xFC) >> 2,
                ((country & 0x300) >> 8) | ((service & 0x0F) << 2),
                (service & 0x3F0) >> 4]

    head = data[:12]
    postcode = head[6:12].upper()
    if (len(head) < 12 or not _digits(head[:6])
            or not all(char >= ' ' and 'A' in _WHERE.get(char, {})
                       for char in postcode)):
        raise ValueError(
            "mode 3 starts with a 3-digit class of service, a 3-digit "
            "country code and a 6-character postal code of letters and "
            "digits")
    service, country = int(head[0:3]), int(head[3:6])
    code = [_WHERE[char]['A'] for char in postcode]
    return [((code[5] & 0x03) << 4) | 3,
            ((code[4] & 0x03) << 4) | ((code[5] & 0x3C) >> 2),
            ((code[3] & 0x03) << 4) | ((code[4] & 0x3C) >> 2),
            ((code[2] & 0x03) << 4) | ((code[3] & 0x3C) >> 2),
            ((code[1] & 0x03) << 4) | ((code[2] & 0x3C) >> 2),
            ((code[0] & 0x03) << 4) | ((code[1] & 0x3C) >> 2),
            ((code[0] & 0x3C) >> 2) | ((country & 0x03) << 4),
            (country & 0xFC) >> 2,
            ((country & 0x300) >> 8) | ((service & 0x0F) << 2),
            (service & 0x3F0) >> 4]


# --- the whole symbol -------------------------------------------------------

def codewords(data: str, mode: int = 2, number: int = 1,
              count: int = 1) -> list:
    """All 144 codewords, correction included, in the order the module map
    numbers them.

    `number` of `count` is the structured append: a symbol that is one of
    several carrying a single message says which it is, as a PAD and one
    codeword at the very start of its own message.
    """
    if mode not in CAPACITY:
        raise ValueError(f"MaxiCode has no mode {mode}")
    if mode in (2, 3):
        primary = _primary(data, mode)
        message = data[15 if mode == 2 else 12:]
    else:
        primary, message = None, data

    body = []
    if count > 1:
        body += [CODE_SETS['A'].index(_PAD),
                 ((number - 1) & 0x07) << 3 | ((count - 1) & 0x07)]
    if message:
        body += _compact(message)
    elif primary is not None:
        # A sorting code with no message after it is followed by spaces
        body += [CODE_SETS['A'].index(' ')] * (CAPACITY[mode] - len(body))
    capacity = CAPACITY[mode]
    if len(body) > capacity:
        raise ValueError(
            f"too much data for one symbol: {len(body)} codewords where "
            f"mode {mode} holds {capacity}")
    if len(body) < capacity:
        # The last value of a set, which is a latch in every one, and then PADs
        body.append(_END)
        body += [CODE_SETS['A'].index(_PAD)] * (capacity - len(body))

    if primary is None:
        primary, body = [mode] + body[:9], body[9:]
    words = primary + aztec.error_codewords(primary, 10, 6)

    correction = 40 if mode != 5 else 56
    secondary = [0] * (len(body) + correction)
    secondary[:len(body)] = body
    for parity in (0, 1):
        checks = aztec.error_codewords(body[parity::2], correction // 2, 6)
        secondary[len(body) + parity::2] = checks
    return words + secondary


def encode(data: str, mode: int = 2, number: int = 1,
           count: int = 1) -> list:
    """The 33 rows of 30 modules, dark where True."""
    words = codewords(data, mode, number, count)
    grid = []
    for row in MODULE_BITS:
        cells = []
        for bit in row:
            if bit >= 0:
                cells.append(bool((words[bit // 6] >> (5 - bit % 6)) & 1))
            else:
                cells.append(bit == DARK)
        grid.append(cells)
    return grid


# --- drawing it -------------------------------------------------------------

# The standard's nominal symbol is 28.14 mm across - Zebra gives it as 1.11
# inches - with the blank module it has to have either side of its thirty, so
# a module pitch is a thirty-second of that. A printer lays the pitch out in
# whole dots.
SYMBOL_WIDTH_MM = 28.14
QUIET = 1
_PITCH_MM = SYMBOL_WIDTH_MM / (COLUMNS + 2 * QUIET)
_SQRT3 = math.sqrt(3)
# Rows of hexagons nest, so they are closer together than a hexagon is tall
_ROW = _SQRT3 / 2
# A hexagon a dot narrower than its pitch, and drawn a shade smaller than
# that, so that neighbours stay apart
_SHRINK = 0.98
# ... which is what a 203 dpi printer draws to the dot. A 300 dpi one steps its
# hexagon out a dot a row at either end, these many dots across.
_HEXAGONS = {300: (3, 5, 7, 9, 9, 9, 9, 7, 5, 3)}
# The bullseye (ISO/IEC 16023 section 4.11.4) is centred on the fifteenth
# module of row 16. Between its light centre, 0.51 mm in radius, and the edge of
# its outermost ring, 3.87 mm, are five bands of equal width, dark and light by
# turns, the first dark.
_INNER_MM = 0.51
_OUTER_MM = 3.87
# The blank column and row a printer leaves between the point ^FO names and
# the symbol
_MARGIN = 1


def _pitches(dpi: int) -> tuple:
    """(across, down): the dots from one module to the next in a row, and
    from one row to the next, at this resolution."""
    pitch = dpi / 25.4 * _PITCH_MM
    return max(2, round(pitch)), max(2, round(pitch * _ROW))


def size(dpi: int) -> tuple:
    """(width, height) in dots: the one size a MaxiCode prints at."""
    across, down = _pitches(dpi)
    return COLUMNS * across - 1 + _MARGIN, ROWS * down + 1 + _MARGIN


def placed_width(dpi: int) -> int:
    """The dots a right justified MaxiCode is placed by, which is the width
    the standard gives it, blank modules and all."""
    across, _down = _pitches(dpi)
    return (COLUMNS + 2 * QUIET) * across


def _hexagon(wide: int, tall: int, dpi: int) -> np.ndarray:
    """One dark module's dots, standing on a point."""
    ys, xs = np.mgrid[0:tall, 0:wide]
    off = np.abs(xs + 0.5 - wide / 2)
    if dpi in _HEXAGONS:
        return off * 2 < np.array(_HEXAGONS[dpi])[:, None]
    side = _SHRINK * wide / _SQRT3
    return ((off <= _SHRINK * wide / 2)
            & (off <= _SQRT3 * (side - np.abs(ys + 0.5 - tall / 2))))


def raster(grid: list, dpi: int) -> np.ndarray:
    """The symbol as dots at this resolution, dark where True: each dark
    module a hexagon standing on a point, and the bullseye's rings, a dot dark
    when its centre is in one."""
    across, down = _pitches(dpi)
    width, height = size(dpi)
    dark = np.zeros((height, width), dtype=bool)

    wide, tall = across - 1, down + 1
    hexagon = _hexagon(wide, tall, dpi)
    for row, cells in enumerate(grid):
        top = _MARGIN + row * down
        for column, on in enumerate(cells):
            if on:
                left = _MARGIN + column * across + (row & 1) * (wide // 2)
                dark[top:top + tall, left:left + wide] |= hexagon

    middle = (_MARGIN + 14 * across + math.ceil(wide / 2),
              _MARGIN + 16 * down + tall // 2 + 1)
    ys, xs = np.mgrid[0:height, 0:width]
    distance = np.hypot(xs + 0.5 - middle[0], ys + 0.5 - middle[1])
    inner, outer = (round(mm / 25.4 * dpi) for mm in (_INNER_MM, _OUTER_MM))
    band = np.floor((distance - inner) * 5 / (outer - inner)).astype(int)
    dark |= (distance >= inner) & (distance < outer) & (band % 2 == 0)
    return dark


def _runs(dark: np.ndarray) -> tuple:
    """Every horizontal run of dark dots, as (x, y, length)."""
    height, width = dark.shape
    edged = np.zeros((height, width + 2), dtype=np.int8)
    edged[:, 1:-1] = dark
    change = np.diff(edged, axis=1)
    runs = []
    for y in range(height):
        starts = np.flatnonzero(change[y] == 1)
        ends = np.flatnonzero(change[y] == -1)
        runs.extend((int(start), y, int(end - start))
                    for start, end in zip(starts, ends))
    return tuple(runs)


@functools.lru_cache(maxsize=64)
def symbol(data: str, mode: int, number: int, count: int, dpi: int) -> tuple:
    """(width, height, runs) for this field data at this resolution.

    Kept, because both canvases ask for it on every paint and a symbol that
    has not changed should not be encoded and drawn again each time.
    """
    if mode > 3 and len(data) < FEWEST:
        raise ValueError(
            f"a printer prints no MaxiCode in mode {mode} for fewer than "
            f"{FEWEST} characters")
    width, height = size(dpi)
    return (width, height,
            _runs(raster(encode(data, mode, number, count), dpi)))
