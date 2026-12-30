"""EAN-8 barcode encoder - returns module widths for drawing.

The shortened EAN: four digits either side of the centre guard rather than
six, and no parity pattern at all - the left-hand group is always the odd
set - so its eight digits cost sixty-seven modules where EAN-13's thirteen
cost ninety-five.
"""

from . import code128
from . import ean13

# The seven digits ^B8's field data carries, before its own check digit.
LENGTH = 7


def normalize(data: str) -> str:
    """The eight digits EAN-8 actually carries, check digit included.

    A ZT410 took 9 to 13 digits for an EAN-13's: the sixth to the twelfth of
    them.
    """
    base = ean13.fit(data[5:12] if 8 < len(data) < 14 else data, LENGTH)
    return base + code128.ucc_check_digit(base)


def encode(data: str) -> list:
    """Module widths for an EAN-8 barcode, alternating bar/space."""
    return bars(normalize(data))


def bars(digits: str) -> list:
    """Module widths for all 8 digits of an EAN-8, whatever its last is."""
    bits = ean13.EDGE
    for digit in digits[:4]:
        bits += ean13.CODES['A'][int(digit)]
    bits += ean13.MIDDLE
    for digit in digits[4:]:
        bits += ean13.CODES['C'][int(digit)]
    bits += ean13.EDGE
    return ean13.bits_to_modules(bits)
