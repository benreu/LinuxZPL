"""^BR's twelve symbologies - the GS1 DataBar family and its relations.

^BR's own b parameter picks one of twelve, and only six of them are DataBar.
Types 7 to 10 are the UPC and EAN symbols and types 11 and 12 are GS1-128,
all of which already have encoders here; this module is what maps ^BR's
numbering onto them, and what splits a composite field from its linear part.

Types 1 to 6 - DataBar Omnidirectional, Truncated, Stacked, Stacked
Omnidirectional, Limited and Expanded - are not drawn. Their data characters
are ranked combinations of element widths whose tables this implementation
could not establish to the standard the rest of these symbologies are held
to; see FUNCTIONAL_SPEC.md section 18.
"""

import math

from . import code128
from . import ean8
from . import ean13
from . import upce

# ^BR's b: which symbology, by the manual's own numbering.
TYPES = {
    '1': 'omnidirectional', '2': 'truncated', '3': 'stacked',
    '4': 'stacked_omnidirectional', '5': 'limited', '6': 'expanded',
    '7': 'upca', '8': 'upce', '9': 'ean13', '10': 'ean8',
    '11': 'gs1_128_cc_ab', '12': 'gs1_128_cc_c',
}
DEFAULT_TYPE = '1'

# The six this module can draw.
NAMES = {'upca': "UPC-A", 'upce': "UPC-E", 'ean13': "EAN-13", 'ean8': "EAN-8"}
GS1_128 = ('gs1_128_cc_ab', 'gs1_128_cc_c')

# The six it cannot, with the name the manual gives each.
DATABAR = {
    'omnidirectional': "GS1 DataBar Omnidirectional",
    'truncated': "GS1 DataBar Truncated",
    'stacked': "GS1 DataBar Stacked",
    'stacked_omnidirectional': "GS1 DataBar Stacked Omnidirectional",
    'limited': "GS1 DataBar Limited",
    'expanded': "GS1 DataBar Expanded",
}

# What a printer makes of each type's size, in modules, all read off a ZT410.
# The blank it keeps either side of the bars is part of the symbol, which ^FO
# and ^FT place with it in:
QUIET = dict.fromkeys(NAMES, 7)
QUIET.update(dict.fromkeys(GS1_128, 10))
# The bars' height, where the command's own height does nothing - which is
# every type but the two GS1-128s:
HEIGHT = {'upca': 74, 'upce': 74, 'ean13': 74, 'ean8': 60,
          'omnidirectional': 33, 'truncated': 13, 'stacked': 12,
          'stacked_omnidirectional': 66, 'limited': 10, 'expanded': 34}
# how many separators are between a stacked symbol's rows, each as many
# modules high as ^BR's d says:
SEPARATORS = {'stacked': 1, 'stacked_omnidirectional': 3}
# and how wide the types not drawn are, whatever their data. An Expanded one
# is as wide as its data makes it.
WIDTH = {'omnidirectional': 96, 'truncated': 96, 'stacked': 50,
         'stacked_omnidirectional': 50, 'limited': 74}

# The height the bars of the other two get when the command gives none
DEFAULT_HEIGHT = 25
# How many digits a UPC or an EAN may be given before nothing prints
MOST_DIGITS = 12
# How many symbol characters a GS1-128 with CC-C needs after its FNC1, being
# as wide as the narrowest CC-C: a printer draws nothing for fewer
CC_C_LEAST = 3

# ^BR's field data is the linear value, a vertical bar, and the composite
# component that prints above it.
SEPARATOR = '|'


def split(data: str) -> tuple:
    """(linear, composite) - the field data either side of its bar.

    The manual's own examples are `12345678901|this is composite info`. A
    field with no bar in it is all linear, which is what a symbology with no
    composite component gets.
    """
    linear, _bar, composite = (data or '').partition(SEPARATOR)
    return linear, composite


def kind(number) -> str:
    """The type ^BR's b names. A printer draws one it does not have as 1."""
    return TYPES.get(str(number), TYPES[DEFAULT_TYPE])


def height_is_fixed(number) -> bool:
    """Whether the printer gives this type's bars their height, whatever
    ^BR's own says."""
    return kind(number) in HEIGHT


def height(number, separator: int = 1):
    """Modules down a type whose height is fixed, or None."""
    name = kind(number)
    if name not in HEIGHT:
        return None
    return HEIGHT[name] + SEPARATORS.get(name, 0) * separator


def _check_digit(data: str) -> str:
    """The check digit a printer gives a ^BR's UPC or EAN. It is over all of
    the data, digits left out of the bars among them, and takes a character
    that is no digit for its code past '0'."""
    total = sum((ord(char) - ord('0')) * (1 if i % 2 else 3)
                for i, char in enumerate(reversed(data)))
    digit = 10 - int(math.fmod(total, 10))
    return str(digit) if digit < 10 else '0'


def _bars(data: str, kind: str) -> list:
    """A UPC's or an EAN's bars from ^BR, which does not fit the data to them
    as ^BU, ^B9, ^BE and ^B8 do. One digit too many is taken off the front, and
    a UPC-A's then sets the parity as an EAN-13's first digit does."""
    if len(data) > MOST_DIGITS:
        raise ValueError(f"^BR prints no {NAMES[kind]} for more than "
                         f"{MOST_DIGITS} digits")
    digits, check = ean13.digits(data), _check_digit(data)
    if kind == 'ean8':
        return ean8.bars(digits[-ean8.LENGTH:].rjust(ean8.LENGTH, '0') + check)
    if kind == 'upce':
        body = upce.compress(digits[-upce.LENGTH:].rjust(upce.LENGTH, '0'))
        return upce.bars('0' + body + check)
    return ean13.bars(digits.rjust(12, '0') + check)


def encode(data: str, kind: str = 'omnidirectional') -> list:
    """Module widths for ^BR's linear part, alternating bar/space."""
    linear, _composite = split(data)
    if kind in NAMES:
        return _bars(linear, kind)
    if kind in GS1_128:
        # Types 11 and 12 are GS1-128: Code 128 with an FNC1 in front, so a
        # reader takes the digits as application identifiers.
        syms = code128.databar_symbol(linear)
        if kind == 'gs1_128_cc_c' and len(syms) - 2 < CC_C_LEAST:
            raise ValueError(
                "a GS1-128 with CC-C is too short to print with fewer than 3 "
                "characters, or with 4 when they are all digits")
        return code128.encode_symbol(syms)
    raise ValueError(
        f"{DATABAR.get(kind, kind)} is not drawn yet - its own data "
        "characters are not implemented; the field round-trips unchanged")
