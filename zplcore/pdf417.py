"""PDF417 encoder - returns the grid of dark modules for drawing.

A stacked symbology: three to ninety rows, each one a start pattern, a row
indicator, some codewords, another row indicator and a stop pattern. Every
codeword is four bars and four spaces in seventeen modules, which is what the
name counts, and a reader tells one row from the next by which of three
clusters its patterns come from.

The three sections below are the three things that have to happen: the text
is compacted into codewords, in whichever of three modes a printer would put
each run of it, the codewords are given Reed-Solomon correction over GF(929),
and the result is cut into rows, each with the indicators that say where in
the symbol it sits.
"""

import functools
import re

from .pdf417_patterns import CODEWORD, PATTERNS, START, STOP, STOP_WIDTH

# ZPL's own limits for ^B7's c and r, and the number of codewords a symbol
# may not reach.
MAX_COLUMNS = 30
MIN_ROWS, MAX_ROWS = 3, 90
MAX_CODEWORDS = 929

# How many modules tall a row is taken to be when the command leaves the
# symbol's shape to the printer, whatever height it gives them
_ROW_MODULES = 3


def width(columns: int, truncate: bool = False) -> int:
    """Modules across a symbol of this many columns: the start pattern and
    the left row indicator, the codewords, then the right row indicator and
    the stop pattern - or, truncated, the one bar that closes it (encode)."""
    tail = 1 if truncate else 17 + STOP_WIDTH
    return 17 + 17 + 17 * columns + tail

# The codewords that switch compaction mode.
_LATCH_TEXT = 900
_LATCH_BYTE = 901
_LATCH_BYTE_SIX = 924
_LATCH_NUMERIC = 902
_SHIFT_BYTE = 913                # for the one byte after it


# --- text compaction --------------------------------------------------------

# The four submodes, as the character each of their thirty values stands for.
# A dot is a value that switches submode rather than printing anything, and
# is never matched against a character.
_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ \0\0\0"
_LOWER = "abcdefghijklmnopqrstuvwxyz \0\0\0"
_MIXED = "0123456789&\r\t,:#-.$/+%*=^\0 \0\0\0"
_PUNCT = ";<>@[\\]_`~!\r\t,:\n-.$/\"|*()?{}'\0"
_SUBMODES = ('upper', 'lower', 'mixed', 'punct')
_TABLES = {'upper': _UPPER, 'lower': _LOWER, 'mixed': _MIXED, 'punct': _PUNCT}

# What each submode spends to reach each other one, as the values to emit.
# Latches stay; the two shifts - upper from lower, punct from anywhere - last
# a single character, which is what makes a lone capital or a lone semicolon
# cost one value rather than two.
_LATCH = {
    ('upper', 'lower'): (27,), ('upper', 'mixed'): (28,),
    ('upper', 'punct'): (28, 25),
    ('lower', 'upper'): (28, 28), ('lower', 'mixed'): (28,),
    ('lower', 'punct'): (28, 25),
    ('mixed', 'upper'): (28,), ('mixed', 'lower'): (27,),
    ('mixed', 'punct'): (25,),
    ('punct', 'upper'): (29,), ('punct', 'lower'): (29, 27),
    ('punct', 'mixed'): (29, 28),
}
_SHIFT = {('lower', 'upper'): 27, ('upper', 'punct'): 29,
          ('lower', 'punct'): 29, ('mixed', 'punct'): 29}

# How many characters in a row, of those a shift reaches one at a time, a
# printer latches for instead: five capitals from lower case, and four of
# punctuation from anywhere.
_LATCH_FROM = {'upper': 5, 'punct': 4}


def _run_in(text: str, index: int, submode: str) -> int:
    """How many characters from `index` on a submode holds, one after
    another."""
    end = index
    while end < len(text) and _TABLES[submode].find(text[end]) >= 0:
        end += 1
    return end - index


def _text_values(text: str, current: str = 'upper') -> tuple:
    """(submode values, the submode they end in) for a run of text, with the
    switches between submodes among them.

    Chosen a character at a time, as a printer chooses them: a character the
    current submode holds is written as it is; one a shift reaches - a
    capital from lower case, or punctuation from any submode - is shifted,
    unless the run it starts is long enough to latch for (_LATCH_FROM); and
    anything else latches to the first submode that holds it. `current` is
    the submode the run starts in: a lone byte shifted into text leaves it
    where it was.
    """
    values = []
    for index, char in enumerate(text):
        if _TABLES[current].find(char) < 0:
            shifted = next((wanted for (source, wanted) in _SHIFT
                            if source == current
                            and _TABLES[wanted].find(char) >= 0), None)
            if (shifted is not None
                    and _run_in(text, index, shifted) < _LATCH_FROM[shifted]):
                values += [_SHIFT[(current, shifted)],
                           _TABLES[shifted].index(char)]
                continue
            wanted = shifted or next(name for name in _SUBMODES
                                     if _TABLES[name].find(char) >= 0)
            values.extend(_LATCH[(current, wanted)])
            current = wanted
        values.append(_TABLES[current].index(char))
    return values, current


def _pairs(values: list) -> list:
    """Codewords for a run of submode values: two of them in each."""
    if len(values) % 2:
        values = values + [29]               # pad with a shift, which is inert
    return [values[i] * 30 + values[i + 1] for i in range(0, len(values), 2)]


# --- byte and numeric compaction --------------------------------------------

def _bytes(raw: bytes) -> list:
    """Codewords for a run of bytes: six of them in every five codewords."""
    out = []
    index = 0
    while index + 6 <= len(raw):
        total = int.from_bytes(raw[index:index + 6], 'big')
        chunk = []
        for _ in range(5):
            total, remainder = divmod(total, 900)
            chunk.append(remainder)
        out.extend(reversed(chunk))
        index += 6
    # Whatever is left over goes one byte to a codeword, as itself.
    out.extend(raw[index:])
    return out


def _numeric(digits: str) -> list:
    """Codewords for a run of digits: forty-four at a time, base 900.

    A one is put in front of the run before the conversion, so a run that
    starts with a zero does not lose it.
    """
    out = []
    for start in range(0, len(digits), 44):
        total = int('1' + digits[start:start + 44])
        chunk = []
        while total:
            total, remainder = divmod(total, 900)
            chunk.append(remainder)
        out.extend(reversed(chunk))
    return out


def byte_codewords(data: str) -> list:
    """The message in byte compaction alone, whatever it holds."""
    raw = data.encode('utf-8')
    return [_LATCH_BYTE_SIX if len(raw) % 6 == 0
            else _LATCH_BYTE] + _bytes(raw)


# Runs a printer changes mode for: this many digits, in among text; this many
# with nothing but bytes or the ends of the message round them, from text
# mode - from any other mode one is enough; and this much text, in among
# bytes. A shorter run of text goes into the bytes with them.
_NUMERIC_FROM = 14
_NUMERIC_ALONE_FROM = 8
_TEXT_FROM = 5

_TEXT_CHARACTERS = frozenset(''.join(_TABLES.values())) - {'\0'}
_DIGITS = frozenset('0123456789')


def _digits_at(data: str, index: int) -> int:
    end = index
    while end < len(data) and data[end] in _DIGITS:
        end += 1
    return end - index


def _text_at(data: str, index: int) -> int:
    """How far text runs from `index`: to a byte text compaction cannot
    hold, a run of digits long enough for numeric, or the end."""
    end = index
    while end < len(data) and data[end] in _TEXT_CHARACTERS:
        digits = _digits_at(data, end)
        if digits >= _NUMERIC_FROM:
            break
        end += max(1, digits)
    return end - index


def unescape(data: str) -> str:
    """The message in the field data of a ^B7, a ^BF or a ^BC in its mode A,
    in which a backslash starts an escape: `\\&` is a carriage return with a
    line feed and `\\\\` a backslash, as the manual has them for the first
    two. A ZT410 drops the backslash before any other character, and one at
    the end, whatever the ^CI."""
    return re.sub(r'\\(.?)', lambda found: '\r\n' if found[1] == '&'
                  else found[1], data, flags=re.DOTALL)


def compact(data: str, mode: str = 'text') -> list:
    """The whole message as codewords, in the modes a printer puts it in.

    `mode` is the one the symbol starts in, which needs no latch: text for a
    PDF417, bytes for a MicroPDF417. The runs that change mode and the lone
    byte that is shifted rather than latched are as a ZT410 wrote about 1300
    ^B7 and ^BF symbols, every one of them these codewords - which are not
    always the fewest the message could have.
    """
    data = data.encode('utf-8').decode('latin-1')    # a character to a byte
    out = []
    submode = 'upper'
    index = 0
    while index < len(data):
        digits, text = _digits_at(data, index), _text_at(data, index)
        if digits >= _NUMERIC_FROM or digits and digits == text and (
                mode != 'text' or digits >= _NUMERIC_ALONE_FROM):
            out.append(_LATCH_NUMERIC)
            out.extend(_numeric(data[index:index + digits]))
            index += digits
            mode = 'numeric'
            continue
        end = index + text
        # Text too short to be worth it goes in with the bytes it meets, but
        # not with a single one that ends the message
        if text and (text >= _TEXT_FROM or end >= len(data) - 1
                     or data[end] in _TEXT_CHARACTERS):
            if mode != 'text':
                out.append(_LATCH_TEXT)
                submode = 'upper'
                mode = 'text'
            values, submode = _text_values(data[index:end], submode)
            out.extend(_pairs(values))
            index = end
            continue
        end = index
        while end < len(data) and _digits_at(data, end) < _NUMERIC_FROM:
            text = _text_at(data, end)
            if text >= _TEXT_FROM:
                break
            end += max(1, text)
        raw = data[index:end].encode('latin-1')
        index = end
        if len(raw) == 1 and mode == 'text':
            out += [_SHIFT_BYTE, raw[0]]
            continue
        out.append(_LATCH_BYTE_SIX if len(raw) % 6 == 0 else _LATCH_BYTE)
        out.extend(_bytes(raw))
        mode = 'byte'
    return out


def fitted(codewords: list, data: str, room: int) -> list:
    """`codewords`, which carry `data` - or, when only that fits in `room`,
    the message in bytes alone, as a printer falls back to."""
    if len(codewords) > room:
        in_bytes = byte_codewords(data)
        if len(in_bytes) <= room:
            return in_bytes
    return codewords


# --- Reed-Solomon over GF(929) ----------------------------------------------

_MODULUS = 929


def error_codewords(data: list, count: int) -> list:
    """The Reed-Solomon check codewords, over the prime field GF(929).

    Not a power of two, so there are no logarithm tables here and no carry-
    less multiplication: the arithmetic is ordinary integers modulo 929.
    """
    poly = [1]
    for power in range(1, count + 1):
        root = pow(3, power, _MODULUS)
        poly = [0] + poly
        for index in range(len(poly) - 1):
            poly[index] = (poly[index] - poly[index + 1] * root) % _MODULUS

    remainder = [0] * count
    for value in data:
        factor = (value + remainder[-1]) % _MODULUS
        for index in range(count - 1, 0, -1):
            remainder[index] = (remainder[index - 1]
                                - factor * poly[index]) % _MODULUS
        remainder[0] = (-factor * poly[0]) % _MODULUS
    return [(-value) % _MODULUS for value in reversed(remainder)]


# --- the symbol -------------------------------------------------------------

def _shape(count: int, columns: int, rows: int, truncate: bool = False):
    """How many columns and rows to use for `count` codewords.

    With neither given, the manual's "1:2 row-to-column aspect ratio": the
    columns that make the symbol nearest half as tall as it is wide, the
    fewest of them where two are as near. A printer reckons that in whole
    parts of a hundred, which decides a few of them, and it is what a ZT410
    chose at every count of codewords tried, 4 to 928.
    """
    if columns and rows:
        return columns, rows
    if columns:
        return columns, max(MIN_ROWS, -(-count // columns))
    if rows:
        return max(1, min(MAX_COLUMNS, -(-count // rows))), rows
    best = None
    for candidate in range(1, MAX_COLUMNS + 1):
        needed = max(MIN_ROWS, -(-count // candidate))
        if needed > MAX_ROWS or candidate * needed >= MAX_CODEWORDS:
            # Too tall, or over the codeword limit
            continue
        height = 100 * 2 * _ROW_MODULES * needed // width(candidate, truncate)
        score = abs(height - 100)
        if best is None or score < best[0]:
            best = (score, candidate, needed)
    if best is None:
        raise ValueError(f"{count} codewords do not fit any PDF417 symbol")
    return best[1], best[2]


def encode(data: str, columns: int = 0, rows: int = 0, security: int = 0,
           truncate: bool = False, macro: tuple = ()) -> list:
    """The symbol as rows of booleans, one per module, dark where True.

    One row per row of codewords. ^B7 draws each of those several modules
    tall - its own h - which the caller applies, because it is the caller
    that has to work out an omitted h from how many rows there turned out to
    be. `macro` is the control block that makes this symbol one of an ^FM
    series (control_block), if it is one.
    """
    security = max(0, min(8, security))
    checks = 2 ** (security + 1)

    payload = compact(data)
    if columns and rows:
        payload = fitted(payload, data,
                         columns * rows - checks - 1 - len(macro))
    columns, rows = _shape(len(payload) + 1 + len(macro) + checks,
                           columns, rows, truncate)
    columns = max(1, min(MAX_COLUMNS, columns))
    rows = max(MIN_ROWS, min(MAX_ROWS, rows))

    capacity = columns * rows
    if capacity >= MAX_CODEWORDS:
        raise ValueError(
            f"{columns} columns by {rows} rows is {capacity} codewords, and "
            f"PDF417 holds fewer than {MAX_CODEWORDS}")
    needed = len(payload) + 1 + len(macro) + checks
    if needed > capacity:
        raise ValueError(
            f"the data needs {needed} codewords, more than "
            f"the {capacity} a {columns} by {rows} symbol holds")

    # The first codeword is how many there are, itself included but not the
    # check codewords; the gap between that and the symbol's capacity is
    # padded with the text-mode latch, which decodes to nothing - as a
    # printer padded a ^B7, where a MicroPDF417 pads otherwise. A series'
    # control block comes after the padding, as a printer put it.
    body = [0] + payload
    body += [_LATCH_TEXT] * (capacity - checks - len(macro) - len(body))
    body += list(macro)
    body[0] = len(body)
    body += error_codewords(body, checks)

    grid = []
    for row in range(rows):
        cluster = row % 3
        third = row // 3
        left = (third * 30 + {0: (rows - 1) // 3,
                              1: security * 3 + (rows - 1) % 3,
                              2: columns - 1}[cluster])
        right = (third * 30 + {0: columns - 1,
                               1: (rows - 1) // 3,
                               2: security * 3 + (rows - 1) % 3}[cluster])
        codewords = body[row * columns:(row + 1) * columns]

        bits = format(START, '017b')
        bits += format(PATTERNS[cluster][left], '017b')
        for value in codewords:
            bits += format(PATTERNS[cluster][value], '017b')
        if truncate:
            # The right row indicator and the stop pattern come off, leaving
            # a single narrow bar to close the symbol. It is about a fifth
            # narrower, and worth having only where the label will not be
            # damaged: there is less redundancy left to recover from.
            bits += '1'
        else:
            bits += format(PATTERNS[cluster][right], '017b')
            bits += format(STOP, f'0{STOP_WIDTH}b')
        grid.append([bit == '1' for bit in bits])
    return grid


# --- Macro PDF417: one message across several symbols -----------------------
#
# What ^FM prints: a message too long for one symbol, cut into pieces, each
# its own symbol carrying a control block that says which piece it is and of
# how many. A reader puts the pieces back together in order, wherever on the
# label they were found. The control block is what a printer wrote, read back
# from both series on one label (FUNCTIONAL_SPEC.md section 18): the marker,
# the piece's index, a file ID, an optional field giving the count, and a
# terminator on the last piece - after the padding, as zint puts it too.

_MACRO = 928
_MACRO_FIELD = 923
_MACRO_COUNT = 1                # the optional field that is the piece count
_MACRO_LAST = 922
# The file ID a printer writes, three codewords: 000 000 036 in every series
# read, two on one printed label and two drawn since with other data.
FILE_ID = (0, 0, 36)
# The codewords a control block costs, and the one more on the last piece -
# which a printer leaves room for in every piece, not only the last.
MACRO_LENGTH = 10


def _five_digits(number: int) -> tuple:
    """A number up to 99999 in numeric compaction's two codewords, which is
    how the control block spells a piece's index and the piece count."""
    return ((100000 + number) // 900, (100000 + number) % 900)


def control_block(index: int, count: int) -> tuple:
    """The control block for piece `index`, from 0, of `count`."""
    block = ((_MACRO,) + _five_digits(index) + FILE_ID
             + (_MACRO_FIELD, _MACRO_COUNT) + _five_digits(count))
    return block + ((_MACRO_LAST,) if index == count - 1 else ())


def split(data: str, fits) -> tuple:
    """`data` cut into the pieces a series of symbols carries, greedily.

    `fits(piece)` says whether a piece fits one symbol with its control
    block. Each piece but the last is the longest that fits, found by
    halving - compaction is not strictly monotonic, so a piece may come out a
    character or two short of the longest possible, which costs nothing but
    a little room. Whatever is left always goes into the last piece, so no
    piece is empty.
    """
    pieces = []
    rest = data
    while not fits(rest):
        low, high = 0, len(rest) - 1
        while low < high:
            middle = (low + high + 1) // 2
            if fits(rest[:middle]):
                low = middle
            else:
                high = middle - 1
        if not low:
            raise ValueError("not one character of the data fits a symbol "
                             "of this size with its control block")
        pieces.append(rest[:low])
        rest = rest[low:]
    pieces.append(rest)
    return tuple(pieces)


def _largest(columns: int, rows: int) -> int:
    """The most codewords a symbol of this ^B7 can hold: exactly what both
    ask for when both are given, and otherwise as many as the one given and
    the limits allow."""
    if columns and rows:
        return columns * rows
    if columns:
        return columns * min(MAX_ROWS, (MAX_CODEWORDS - 1) // columns)
    if rows:
        return min(MAX_COLUMNS, (MAX_CODEWORDS - 1) // rows) * rows
    return MAX_CODEWORDS - 1


@functools.lru_cache(maxsize=32)
def series(data: str, columns: int = 0, rows: int = 0,
           security: int = 0) -> tuple:
    """The pieces an ^FM series of ^B7 symbols carries `data` in - just the
    one when the whole of it fits a single symbol, which still carries a
    control block, as a printed one did.

    Every piece fills the largest symbol the command allows, less the whole
    of a control block - the last piece's, terminator and all, which a
    printer left room for in every piece - and each is compacted on its own,
    as a reader decodes each on its own.
    """
    checks = 2 ** (max(0, min(8, security)) + 1)
    room = _largest(columns, rows) - checks - 1     # the length codeword
    return split(data, lambda piece:
                 len(compact(piece)) + MACRO_LENGTH + 1 <= room)
