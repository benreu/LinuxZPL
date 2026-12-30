"""UPC-E barcode encoder - returns module widths for drawing.

UPC-E is UPC-A with its zeros squeezed out: six digits where UPC-A has
eleven, in fifty-one modules where UPC-A has ninety-five. Which zeros may be
squeezed out is a table, and it runs both ways - the manual has the field data
be the full ten-digit manufacturer-and-product number ("you must enter the full
10-character sequence. ZPL II calculates and prints the shortened version"),
and the symbol is what is left of it. A printer takes the shortened version
too.

There is no module width to spare for the check digit, so it is encoded the
way EAN-13 encodes its thirteenth digit: as the pattern of odd and even
parities across the six digits that are drawn.
"""

from . import code128
from . import ean13

# The ten digits the manual asks ^B9's field data for: five of manufacturer's
# code and five of product code.
LENGTH = 10

# Which of the two parity sets each of the six digits uses, keyed by the
# check digit - and then by the number system, which inverts it. This is the
# whole of UPC-E's error detection: the digits themselves are the odd (A)
# and even (B) shapes EAN-13 already has.
_PARITY = ("EEEOOO", "EEOEOO", "EEOOEO", "EEOOOE", "EOEEOO",
           "EOOEEO", "EOOOEE", "EOEOEO", "EOEOOE", "EOOEOE")

EDGE = "101"
# UPC-E ends on six modules of guard rather than three - there is no
# right-hand group for a centre guard to separate.
END = "010101"


def compress(digits: str) -> str:
    """The six digits UPC-E draws, from the ten UPC-A digits it is given.

    The four rules are the manual's own ("Rules for Proper Product Code
    Numbers"), read the other way round: a product code of 00000-00999
    against a manufacturer ending 000, 100 or 200 is the case that squeezes
    hardest, and a manufacturer not ending in zero at all is the case that
    barely squeezes.

    A number that fits none of them raises, and no symbol is drawn. A ^B9
    prints one all the same, out of whichever digits the rules would have
    kept: a perfectly scannable barcode for a different product code - the
    expansion is a fixed table, so six digits chosen freely expand to
    something that is not what was typed. A barcode that reads as the wrong
    thing is worse to be shown than one that is not there.
    """
    manufacturer, product = digits[:5], digits[5:]

    if manufacturer[2] in '012' and manufacturer[3:] == '00' and product[:2] == '00':
        # a manufacturer ending 000, 100 or 200, with a product code under 1000
        return manufacturer[:2] + product[2:] + manufacturer[2]
    if manufacturer[3:] == '00' and product[:3] == '000':
        # one ending in two zeros, with a product code under 100
        return manufacturer[:3] + product[3:] + '3'
    if manufacturer[4] == '0' and product[:4] == '0000':
        # ....0 with a product code under 10
        return manufacturer[:4] + product[4] + '4'
    if product[:4] == '0000' and product[4] in '56789':
        # a manufacturer not ending in zero, product 00005-00009
        return manufacturer + product[4]
    raise ValueError(
        f"{digits} is not a number UPC-E can shorten, and a printer draws "
        "another number's barcode for it, or none. A UPC-E product code "
        "must be 00000-00999 for a manufacturer ending 000, 100 or 200; "
        "00000-00099 for one ending in two zeros; 00000-00009 for one "
        "ending in one; or 00005-00009 otherwise.")


def expand(body: str) -> str:
    """The ten digits six stand for, which is compress() undone."""
    kept, last = body[:5], body[5]
    if last in '012':
        return kept[:2] + last + '0000' + kept[2:]
    if last == '3':
        return kept[:3] + '00000' + kept[3:]
    if last == '4':
        return kept[:4] + '00000' + kept[4:]
    return kept + '0000' + last


def _read(data: str) -> tuple:
    """(number system, the six digits) from ^B9's field data.

    The ten digits the manual asks for are number system 0. A ZT410 also takes
    the short form as it is: six digits, seven with the number system ahead of
    them, or eight with the check digit after, which it works out for itself.
    A number system of 1 is kept and any other is a 0. Fewer than six are
    padded on the left and nine on the right. Eleven are the first ten - so
    the number system must not be given with a full number - and more than
    that the last ten.
    """
    digits = ean13.digits(data)
    if len(digits) <= 6:
        return '0', digits.rjust(6, '0')
    if len(digits) <= 8:
        return '1' if digits[0] == '1' else '0', digits[1:7]
    if len(digits) <= 11:
        return '0', compress(digits[:LENGTH].ljust(LENGTH, '0'))
    return '0', compress(digits[-LENGTH:])


def normalize(data: str) -> str:
    """What the interpretation line shows: the number system, the six drawn
    digits, and the check digit - which is UPC-A's, computed on the long
    number, not on the short one. A printer leaves the number system out of it
    even when it is 1."""
    system, body = _read(data)
    return system + body + code128.ucc_check_digit(expand(body))


def encode(data: str) -> list:
    """Module widths for a UPC-E barcode, alternating bar/space."""
    return bars(normalize(data))


def bars(value: str) -> list:
    """Module widths for a number system, six digits and a check digit."""
    system, body, check = value[0], value[1:7], value[7]
    parity = _PARITY[int(check)]
    if system == '1':
        # Number system 1 is number system 0's parity inverted.
        parity = ''.join('O' if letter == 'E' else 'E' for letter in parity)

    bits = EDGE
    for letter, digit in zip(parity, body):
        # O is EAN's odd set, which it calls A; E is the even set, B.
        bits += ean13.CODES['A' if letter == 'O' else 'B'][int(digit)]
    bits += END
    return ean13.bits_to_modules(bits)
