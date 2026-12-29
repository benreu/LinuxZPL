"""TLC39 encoder - returns the dots a printer lays down for ^BT.

The telecommunications industry's can-tag symbol: a Code 39 carrying a part's
six-digit ECI number, and a four-column MicroPDF417 carrying its serial
number and whatever else follows. ^BT's field data is those, comma
separated - `123456,ABCd12345678901234,5551212,88899` - and when the seventh
character is not a comma there is no MicroPDF417 at all, only the Code 39.

The two parts have module widths and heights of their own (^BT's w1, r1 and
h1 for the Code 39, w2 and h2 for the MicroPDF417), so the symbol is drawn
here, in dots, and leaves as runs of dark dots as a MaxiCode does.

As a ZT410 drew several hundred of them (FUNCTIONAL_SPEC.md section 18): the
MicroPDF417 on top, one of the Code 39's modules in from the left and a dot
down from the top; the Code 39 one of its own modules below it, at the left;
and beside the Code 39, ten of its modules away, a lone Code 39 T with no
start or stop, standing past it by about a fifth of its height at each end -
the link to the MicroPDF417, whose first codeword is the linkage flag. The
MicroPDF417 writes the commas after the ECI number as asterisks and leaves
out whatever else is not a letter or a digit.
"""

import functools
from typing import NamedTuple

from . import code39, micropdf417, pdf417

# The ECI number's length, which the Code 39 carries alone.
ECI_LENGTH = 6

# What a printer takes after the ECI number: this many characters between
# commas, and this many in all.
FIELD_LENGTH, DATA_LENGTH = 25, 150

# The MicroPDF417's four-column sizes a printer uses, smallest first: ^BF's
# modes 23 to 32, six rows to 44. The four rows of mode 33 it never does.
_FOUR_COLUMNS = tuple(range(23, 33))
# A serial number alone this long gets the smallest of them, and any longer
# the next.
_ALONE_LENGTH = 22

# The character that links the Code 39 to the MicroPDF417, and how far it
# stands from the Code 39, in the Code 39's modules, and past each of its
# ends, as a part of its height. That part is as near as bars 5 to 5170 dots
# tall give it, each rounded down.
_LINK = 'T'
_LINK_GAP = 10
_LINK_OVERHANG = 0.21358


def split(data: str) -> tuple:
    """(ECI number, what the MicroPDF417 carries or None) - the latter as it
    is written: letters and digits, with asterisks for commas, but not for
    one at the end."""
    eci = data[:ECI_LENGTH]
    if len(eci) < ECI_LENGTH or not (eci.isascii() and eci.isdigit()):
        raise ValueError("a TLC39 starts with its six-digit ECI number, "
                         f"and {data[:ECI_LENGTH]!r} is not one")
    if data[ECI_LENGTH:ECI_LENGTH + 1] != ',':
        return eci, None
    kept = ''.join(char for char in data[ECI_LENGTH + 1:]
                   if char == ',' or char.isascii() and char.isalnum())
    kept = kept.removesuffix(',')
    longest = max(map(len, kept.split(',')))
    if longest > FIELD_LENGTH:
        raise ValueError(f"{longest} characters without a comma between them, "
                         f"and a TLC39 takes {FIELD_LENGTH}")
    if len(kept) > DATA_LENGTH:
        raise ValueError(f"{len(kept)} characters after the ECI number, and a "
                         f"TLC39 takes {DATA_LENGTH}")
    return eci, kept.replace(',', '*')


def laid_out_mode(rest: str) -> int:
    """The four-column MicroPDF417 a printer leaves room for: by how many
    characters there are, whatever they are. With more than a serial number,
    the smallest that holds them in bytes alone."""
    if '*' not in rest:
        return _FOUR_COLUMNS[len(rest) > _ALONE_LENGTH]
    needed = len(pdf417.byte_codewords(rest))
    return next(mode for mode in _FOUR_COLUMNS
                if needed <= micropdf417.capacity(mode))


def micro_symbol(rest: str) -> tuple:
    """(the MicroPDF417 as rows of modules, how many rows it was left room
    for). It is the size it was left room for or, when it does not fit that,
    the next, which reaches up past the top of the field."""
    laid_out = laid_out_mode(rest)
    room = micropdf417.size(laid_out)[1]
    for mode in (laid_out, laid_out + 1):
        try:
            return micropdf417.encode(rest, mode, linked=True), room
        except ValueError:
            continue
    raise ValueError(f"a printer leaves the MicroPDF417 off {rest!r}, which "
                     "does not fit the size it picks by the number of "
                     "characters - capitals together and digits together "
                     "take less room")


def _bars(widths, module: int, ratio: float) -> list:
    """Code 39 elements, 1 narrow and 2 wide, as its bars' (x, width) in
    dots: a narrow element `module` dots wide and a wide one `ratio` times
    that, rounded down to a whole dot as in any other bar code."""
    wide = int(module * ratio + 1e-9)
    bars, x = [], 0
    for index, width in enumerate(widths):
        dots = wide if width == 2 else module
        if index % 2 == 0:
            bars.append((x, dots))
        x += dots
    return bars


def placeholder(module: int, ratio: float, height: int) -> tuple:
    """(width, height) of the Code 39 alone, for a TLC39 whose data cannot
    be drawn: where it will stand once the data is put right."""
    x, width = _bars(code39.encode('0' * ECI_LENGTH), module, ratio)[-1]
    return x + width, height


def _spans(row, module: int) -> list:
    """A row of MicroPDF417 modules as its dark runs' (x, width) in dots."""
    spans, start = [], None
    for column, dark in enumerate(tuple(row) + (False,)):
        if dark and start is None:
            start = column
        elif not dark and start is not None:
            spans.append((start * module, (column - start) * module))
            start = None
    return spans


class Symbol(NamedTuple):
    """A TLC39 in dots, measured from the point its field is put at: how far
    right its Code 39 and T go, which is what a printer turns and justifies
    it by - a MicroPDF417 wider than they are runs on past that; how far down
    it goes; its runs of dark dots as (x, y, length) one dot tall; how far it
    reaches up past the point; and how far down its Code 39 ends, whose last
    row is the one an ^FT names."""
    width: int
    height: int
    runs: tuple
    above: int = 0
    line: int = 0


@functools.lru_cache(maxsize=32)
def symbol(data: str, module: int, ratio: float, height: int,
           micro_module: int, micro_row: int) -> Symbol:
    """The whole TLC39. Kept, because both canvases ask on every paint."""
    module, height = max(1, module), max(1, height)
    micro_module, micro_row = max(1, micro_module), max(1, micro_row)
    eci, rest = split(data)
    widths = code39.encode(eci)
    bars = _bars(widths, module, ratio)
    width = bars[-1][0] + bars[-1][1]
    if rest is None:
        runs = [(x, y, length) for y in range(height) for x, length in bars]
        return Symbol(width, height, tuple(runs), line=height)

    runs = []
    rows, room = micro_symbol(rest)
    micro_top = 1 + (room - len(rows)) * micro_row
    for index, row in enumerate(rows):
        spans = _spans(row, micro_module)
        for dy in range(micro_row):
            runs.extend((module + x, micro_top + index * micro_row + dy,
                         length) for x, length in spans)

    top = 1 + room * micro_row + module
    line = top + height
    runs.extend((x, y, length) for y in range(top, line) for x, length in bars)

    # The T is put where the Code 39 would end with its wide elements not
    # rounded, so at a ratio between two whole ones it stands further off
    wides = widths.count(2)
    narrows = len(widths) - wides + _LINK_GAP
    link_x = int(module * (wides * ratio + narrows) + 1e-9)
    overhang = int(height * _LINK_OVERHANG)
    link = _bars(code39._TABLE[_LINK], module, ratio)
    runs.extend((link_x + x, y, length)
                for y in range(top - overhang, line + overhang)
                for x, length in link)
    return Symbol(link_x + link[-1][0] + link[-1][1], line + overhang,
                  tuple(runs), max(0, -micro_top, overhang - top), line)
