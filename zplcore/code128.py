"""Code 128 barcode encoder - returns module widths for drawing."""

from .pdf417 import unescape

# Each entry: [bar1, space1, bar2, space2, bar3, space3] widths in modules.
# Indices 0-102 are data characters (Code 128B value = ASCII - 32).
# Indices 103-105 are Start A, Start B, Start C.
_TABLE = [
    [2,1,2,2,2,2],[2,2,2,1,2,2],[2,2,2,2,2,1],[1,2,1,2,2,3],  # 0-3
    [1,2,1,3,2,2],[1,3,1,2,2,2],[1,2,2,2,1,3],[1,2,2,3,1,2],  # 4-7
    [1,3,2,2,1,2],[2,2,1,2,1,3],[2,2,1,3,1,2],[2,3,1,2,1,2],  # 8-11
    [1,1,2,2,3,2],[1,2,2,1,3,2],[1,2,2,2,3,1],[1,1,3,2,2,2],  # 12-15
    [1,2,3,1,2,2],[1,2,3,2,2,1],[2,2,3,2,1,1],[2,2,1,1,3,2],  # 16-19
    [2,2,1,2,3,1],[2,1,3,2,1,2],[2,2,3,1,1,2],[3,1,2,1,3,1],  # 20-23
    [3,1,1,2,2,2],[3,2,1,1,2,2],[3,2,1,2,2,1],[3,1,2,2,1,2],  # 24-27
    [3,2,2,1,1,2],[3,2,2,2,1,1],[2,1,2,1,2,3],[2,1,2,3,2,1],  # 28-31
    [2,3,2,1,2,1],[1,1,1,3,2,3],[1,3,1,1,2,3],[1,3,1,3,2,1],  # 32-35
    [1,1,2,3,1,3],[1,3,2,1,1,3],[1,3,2,3,1,1],[2,1,1,3,1,3],  # 36-39
    [2,3,1,1,1,3],[2,3,1,3,1,1],[1,1,2,1,3,3],[1,1,2,3,3,1],  # 40-43
    [1,3,2,1,3,1],[1,1,3,1,2,3],[1,1,3,3,2,1],[1,3,3,1,2,1],  # 44-47
    [3,1,3,1,2,1],[2,1,1,3,3,1],[2,3,1,1,3,1],[2,1,3,1,1,3],  # 48-51
    [2,1,3,3,1,1],[2,1,3,1,3,1],[3,1,1,1,2,3],[3,1,1,3,2,1],  # 52-55
    [3,3,1,1,2,1],[3,1,2,1,1,3],[3,1,2,3,1,1],[3,3,2,1,1,1],  # 56-59
    [3,1,4,1,1,1],[2,2,1,4,1,1],[4,3,1,1,1,1],[1,1,1,2,2,4],  # 60-63
    [1,1,1,4,2,2],[1,2,1,1,2,4],[1,2,1,4,2,1],[1,4,1,1,2,2],  # 64-67
    [1,4,1,2,2,1],[1,1,2,2,1,4],[1,1,2,4,1,2],[1,2,2,1,1,4],  # 68-71
    [1,2,2,4,1,1],[1,4,2,1,1,2],[1,4,2,2,1,1],[2,4,1,2,1,1],  # 72-75
    [2,2,1,1,1,4],[4,1,3,1,1,1],[2,4,1,1,1,2],[1,3,4,1,1,1],  # 76-79
    [1,1,1,2,4,2],[1,2,1,1,4,2],[1,2,1,2,4,1],[1,1,4,2,1,2],  # 80-83
    [1,2,4,1,1,2],[1,2,4,2,1,1],[4,1,1,2,1,2],[4,2,1,1,1,2],  # 84-87
    [4,2,1,2,1,1],[2,1,2,1,4,1],[2,1,4,1,2,1],[4,1,2,1,2,1],  # 88-91
    [1,1,1,1,4,3],[1,1,1,3,4,1],[1,3,1,1,4,1],[1,1,4,1,1,3],  # 92-95
    [1,1,4,3,1,1],[4,1,1,1,1,3],[4,1,1,3,1,1],[1,1,3,1,4,1],  # 96-99
    [1,1,4,1,3,1],[3,1,1,1,4,1],[4,1,1,1,3,1],                 # 100-102
    [2,1,1,4,1,2],[2,1,1,2,1,4],[2,1,1,2,3,2],                 # 103 StartA, 104 StartB, 105 StartC
]
_STOP = [2,3,3,1,1,1,2]  # 7 elements, 13 modules


# Symbol values that are not data
_START_A, _START_B, _START_C = 103, 104, 105
_FNC3, _FNC2, _SHIFT, _CODE_C, _CODE_B, _CODE_A = 96, 97, 98, 99, 100, 101
# FNC1, which is what makes a Code 128 symbol a GS1-128 one: as the first
# character after the start code it says the data is application identifiers
# rather than free text, and a reader reports it as such.
FNC1 = 102
_FNC4 = {'A': _CODE_A, 'B': _CODE_B}
_START = {'A': _START_A, 'B': _START_B, 'C': _START_C}
_CODE = {'A': _CODE_A, 'B': _CODE_B, 'C': _CODE_C}

# ^FD's invocation codes, a > and one character, in modes N and U: Table 7 of
# the manual, by the subset in force. One the subset has no meaning for is
# passed over, and so is a start code past the start.
_ESCAPES = {
    'A': {'0': 30, '<': 62, '=': 94, '1': 95, '2': _FNC3, '3': _FNC2,
          '4': _SHIFT, '5': _CODE_C, '6': _CODE_B, '7': _FNC4['A'], '8': FNC1},
    'B': {'0': 30, '<': 62, '=': 94, '1': 95, '2': _FNC3, '3': _FNC2,
          '4': _SHIFT, '5': _CODE_C, '6': _FNC4['B'], '7': _CODE_A, '8': FNC1},
    'C': {'6': _CODE_B, '7': _CODE_A, '8': FNC1},
}
_START_CODES = {'9': 'A', ':': 'B', ';': 'C'}
# What those modes leave out when it is written as it is, being the start of
# a ZPL command, and have the codes >= and >< for
_COMMANDS = '~^'

# How many digits ^BC's mode U takes, and pads fewer to
_UCC_DIGITS = 19
# The application identifiers whose last digit is a check digit mode D works
# out for itself, at the start of the data, and how long their data is
_CHECKED = {'00': 18, '01': 14, '02': 14}


def _is_digit(char) -> bool:
    return isinstance(char, str) and '0' <= char <= '9'


def _value(char: str, subset: str) -> int:
    """The symbol value of a character in subset A or B, which has it."""
    code = ord(char)
    return code + 64 if subset == 'A' and code < 32 else code - 32


def _char(value: int, subset: str) -> str:
    """The character a value of subset A or B prints as, where one shows."""
    if value > 94 or (subset == 'A' and value > 63):
        return ''
    return chr(value + 32)


def _by_hand(data: str, check_digit: bool = False) -> tuple:
    """Mode N, the subsets the data's own invocation codes choose.

    Data starts in subset B unless a start code says otherwise. In A and C the
    data is written two digits to a symbol: a character that is no digit is
    passed over where a pair would start, and takes the digit before it away
    with it where one would end. A last odd digit is dropped - unless
    `check_digit` is asked for, which completes it, in C, with the check digit
    of the digits it is the last of. A check digit does nothing else in this
    mode: one that would leave an odd digit is dropped as one. A ~ or a ^ is
    passed over in B too, and is written >= or ><.
    """
    subset = 'B'
    i = 0
    if data[:1] == '>' and data[1:2] in _START_CODES:
        subset = _START_CODES[data[1:2]]
        i = 2
    syms, text = [_START[subset]], []
    run = ''                    # the digits in a row before this one, in C
    shifted = False

    def put(value, drawn=''):
        syms.append(value)
        text.append(drawn)

    while i < len(data):
        char = data[i]
        # SHIFT has the one character after it read in the other of A and B,
        # or, where it is an escape, all that follows
        reading = {'A': 'B', 'B': 'A'}[subset] if shifted else subset
        if char == '>':
            value = _ESCAPES[reading].get(data[i + 1:i + 2])
            i += 2
            run = ''
            if value is None:
                shifted = False
                continue
            put(value, {'0': '>', '<': '^', '=': '~'}.get(data[i - 1], ''))
            # FNC4 is the code of the subset it is in, and so changes nothing
            subset = {code: name for name, code in _CODE.items()}.get(
                value, reading)
            shifted = value == _SHIFT
            continue
        if reading == 'B':
            i += 1
            if ' ' <= char <= '~' and char not in _COMMANDS:
                put(_value(char, 'B'), char)
                shifted = False
            continue
        if not _is_digit(char):
            i += 1
            run = ''
            continue
        second = data[i + 1:i + 2]
        if _is_digit(second):
            pair = char + second
            run += pair
            i += 2
        elif reading == 'C' and check_digit:
            pair = char + ucc_check_digit(run + char)
            run = ''
            i += 1
        else:
            # In C an escape is still read after an odd digit; in A it is only
            # the character that spoils the pair.
            i += 1 if reading == 'C' and second == '>' else 2
            shifted = False
            continue
        put(int(pair), pair if reading == 'C' else _char(int(pair), 'A'))
        shifted = False
    return syms, ''.join(text)


def _only_in(char) -> str:
    """Which of subsets A and B has `char` when the other has not, or ''"""
    if char == FNC1:
        return ''
    return 'A' if ord(char) < 32 else 'B' if ord(char) > 95 else ''


def _automatic(chars: list, gs1: bool = False) -> list:
    """The symbols of `chars`, characters and FNC1s, in the subsets a printer
    changes between for itself in modes A and D.

    Four digits or more go into subset C, two to a symbol: an odd one before
    them where the symbol was in A or B, and after them where it began with
    them - or, in mode D (`gs1`), where it is in B for a character only B has,
    or from C, rather than for want of a reason to be in A. A has the control
    characters and B the lower case. A character the subset in force has not
    got is shifted to when the next one is only in that subset, or there is no
    next; otherwise the subset changes. It is not always the shortest symbol,
    but it is the one a ZT410 drew.
    """
    def run(at):
        """How many digits subset C could take from `at`: an FNC1 counts for
        two, and one after an odd digit is the end of them"""
        count = 0
        while at < len(chars):
            if chars[at] == FNC1:
                count += 2
                at += 1
            elif _is_digit(chars[at]):
                count += 1
                if at + 1 == len(chars) or not _is_digit(chars[at + 1]):
                    break
                count += 1
                at += 2
            else:
                break
        return count

    # The start code is the subset of the first character that needs one, as
    # far as the first digits for C
    subset = 'C' if run(0) >= 4 else ''
    at = 0
    while not subset and at < len(chars):
        if _is_digit(chars[at]):
            if run(at) >= 4:
                break
            at += run(at)
        else:
            subset = _only_in(chars[at])
            at += 1
    # B with nothing yet that A has not got, which counts for A below
    either = not subset
    before = 'B' if subset == 'C' else 'A'
    subset = subset or 'B'
    syms = [_START[subset]]
    kept = 0                        # how far a run too short for C goes
    i = 0
    while i < len(chars):
        char = chars[i]
        if char == FNC1:
            syms.append(FNC1)
            i += 1
        elif subset == 'C':
            if _is_digit(char) and i + 1 < len(chars) and _is_digit(chars[i + 1]):
                syms.append(int(char + chars[i + 1]))
                i += 2
                continue
            after = i + 1 if _is_digit(char) else i
            if after == len(chars) or chars[after] == FNC1:
                subset = before
            else:
                subset = _only_in(chars[after]) or 'B'
            either = False
            syms.append(_CODE[subset])
        elif _is_digit(char) and i >= kept and run(i) >= 4:
            before = 'A' if either else subset
            if run(i) % 2 and not (gs1 and subset == 'B' and not either):
                syms.append(_value(char, subset))
                i += 1
                if run(i) < 4:
                    # An FNC1 after an odd digit, and not enough before it
                    kept = i + run(i)
                    if either:
                        subset, either = 'A', False
                        syms[0] = _START_A
                    continue
            subset = 'C'
            syms.append(_CODE_C)
        elif _only_in(char) in ('', subset):
            either = either and not _only_in(char)
            syms.append(_value(char, subset))
            if _is_digit(char) and i >= kept:
                kept = i + run(i)
            i += 1
        elif i + 1 == len(chars) or _only_in(chars[i + 1]) == subset:
            syms += [_SHIFT, _value(char, _only_in(char))]
            i += 1
        else:
            subset, either = _only_in(char), False
            syms.append(_CODE[subset])
    return syms


def _ucc(data: str) -> tuple:
    """Mode U: an FNC1, 19 digits and the check digit over them. Whatever is
    not a digit is left out, and fewer than 19 are filled up with zeros on the
    left - not on the right, as the manual says. The line of text has every
    digit given, however many, and the check digit, and keeps the spaces and
    parentheses among them."""
    digits = ''.join(filter(_is_digit, data))
    carried = digits[:_UCC_DIGITS].rjust(_UCC_DIGITS, '0')
    check = ucc_check_digit(carried)
    carried += check
    return ([_START_C, FNC1] + [int(carried[i:i + 2])
                                for i in range(0, len(carried), 2)],
            ''.join(c for c in data if _is_digit(c) or c in '() ') + check)


def _gs1(data: str) -> tuple:
    """Mode D: an FNC1, then the data in the subsets _automatic picks.

    Parentheses and spaces are only for the line of text. A >8 or a GS is
    another FNC1, unless it is the last thing there, and any other > ends the
    data. An SSCC (00) or a GTIN (01, 02) at the start is the next 18 or 14
    digits, less whatever else stands among them, and the last of those is its
    check digit, whatever was written there. A control character leaves a
    space in the line.
    """
    chars = [(at, char) for at, char in enumerate(data)
             if char < '\x80' and char not in '() ']
    text = {at: char if char >= ' ' else ' ' for at, char in enumerate(data)
            if char <= '~' and char != '\x1d'}
    out = []
    start = ''.join(char for _at, char in chars[:2])
    size = _CHECKED.get(start, 0)
    if size:
        field = []
        chars = chars[2:]
        while chars and len(field) < size:
            at, char = chars.pop(0)
            if _is_digit(char):
                field.append((at, char))
            else:
                text[at] = ''
        if len(field) == size:
            digit = ucc_check_digit(''.join(char for _at, char in field[:-1]))
            field[-1] = (field[-1][0], digit)
            text[field[-1][0]] = digit
        out = list(start) + [char for _at, char in field]
    while chars:
        at, char = chars.pop(0)
        if char == '>' and chars:
            if chars.pop(0)[1] != '8':
                text = {k: v for k, v in text.items() if k < at}
                break
            text[at] = text[at + 1] = ''
            char = '\x1d'
            if at + 2 == len(data):
                break
        out.append(FNC1 if char == '\x1d' else char)
    syms = _automatic(out, gs1=True)
    return ([syms[0], FNC1] + syms[1:],
            ''.join(text[at] for at in sorted(text)))


def symbol(data: str, mode: str = 'N', check_digit: bool = False) -> tuple:
    """`data` as ^BC puts it in a symbol: its values, from the start code to
    the last before the check character, and what its line of text says.

    All of it was read back from a ZT410's own bars, mode by mode.
    """
    mode = (mode or 'N').upper()
    if mode == 'U':
        return _ucc(data)
    if mode == 'D':
        return _gs1(data)
    if mode == 'A':
        # A backslash is an escape here, as it is in a PDF417, and in no other
        # mode
        data = ''.join(c for c in unescape(data) if '\0' < c < '\x80')
        return _automatic(list(data)), ''.join(c for c in data if ' ' <= c <= '~')
    return _by_hand(data, check_digit)


def encode_symbol(syms: list) -> list:
    """Symbol values, from the start code on, to the bar and space widths that
    draw them, with the check character and the stop."""
    check = syms[0]
    for i, value in enumerate(syms[1:], start=1):
        check += i * value
    mods = []
    for value in syms + [check % 103]:
        mods.extend(_TABLE[value])
    mods.extend(_STOP)
    return mods


def encode(data: str, mode: str = 'N', check_digit: bool = False) -> list:
    """Module widths for a Code 128 barcode, alternating bar/space.

    The width of a barcode is the sum of these, so nothing else needs a formula
    for it - which matters because no formula covers subset C, where two digits
    share one symbol.
    """
    return encode_symbol(symbol(data or "", mode, check_digit)[0])


def databar_symbol(data: str) -> list:
    """The symbol values of ^BR's GS1-128, types 11 and 12: an FNC1 straight
    after the start code, so a reader takes the data as application
    identifiers, though none of what mode D does to it is done here.

    A ZT410 picks its subsets otherwise than it does for ^BC. Four digits or
    more go into C, an odd one before them unless the data starts with them,
    and so do two that are all there is. A and B are changed between, never
    shifted, for the next character anywhere in the data that only one of them
    has, and it is A where there is none.
    """
    data = ''.join(c for c in data if '\0' < c < '\x80')

    def digits(at):
        return next((i for i in range(at, len(data))
                     if not _is_digit(data[i])), len(data)) - at

    def letters(at):
        return next(filter(None, map(_only_in, data[at:])), 'A')

    subset = ('C' if digits(0) >= 4 or digits(0) == len(data) == 2
              else letters(0))
    syms = [_START[subset], FNC1]
    i = 0
    while i < len(data):
        if subset == 'C' and digits(i) >= 2:
            syms.append(int(data[i:i + 2]))
            i += 2
            continue
        change = subset
        if subset == 'C' or _only_in(data[i]) not in ('', subset):
            change = letters(i)
        elif digits(i) >= 4 and not (i and _is_digit(data[i - 1])):
            if digits(i) % 2:
                syms.append(_value(data[i], subset))
                i += 1
            change = 'C'
        if change != subset:
            subset = change
            syms.append(_CODE[subset])
            continue
        syms.append(_value(data[i], subset))
        i += 1
    return syms


def ucc_check_digit(data: str) -> str:
    """The UCC/EAN mod-10 check digit for a numeric string.

    Odd positions counted from the right weigh three, even ones weigh one, and
    the digit is whatever takes the total to a multiple of ten.
    """
    digits = [int(c) for c in data if c.isdigit()]
    total = sum(d * (3 if i % 2 == 0 else 1)
                for i, d in enumerate(reversed(digits)))
    return str((10 - total % 10) % 10)
