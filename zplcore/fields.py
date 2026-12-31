"""
Numbered fields: the ^FN placeholders a stored format is built out of.

A ^DF format is a normal design in which some fields carry ^FN instead of ^FD -
the printer supplies their data at print time. Those fields used to vanish
entirely, and a ^FN barcode field was handed the string "123456789" by a
fallback meant for newly created barcodes, so the designer invented label
content and wrote it to disk.

Field numbers are document-scoped and shared. The manual is explicit: "if a
label format contains a field with ^FN and ^FD, the data in that field prints
for any other field containing the same ^FN value." So the values live in one
table on the document rather than on the elements, and an element only
remembers which number it is.

One reading of all that, used by the parser, the preview renderer and both
frontends, so none of them can hold a different opinion about what a field
shows - the arrangement ^FB, ^GB and ^GF already have.
"""

import re

from . import qr

# ^FN#"a" - the number, then an optional prompt in double quotes. The quotes are
# what make it a prompt rather than data, which is why they are required here.
# The (?!\d) matters: without it ^FN99999 matched its first four digits and
# came back as field 9999, inventing a number the file never wrote.
_FN = re.compile(r'\s*(\d{1,4})(?!\d)\s*(?:"([^"]*)")?')

# The most ZPL will number
MAX_NUMBER = 9999

# A placeholder is shown wrapped, so a variable field reads as one even in a
# frontend that draws no other marker.
OPEN, CLOSE = '«', '»'


def read(params: str):
    """^FN#"a" as (number, prompt), or None when it is not one.

    The prompt is None when the field gave none, which is different from an
    empty one: ^FN1"" names a field whose prompt is deliberately blank.
    """
    match = _FN.match(params or '')
    if not match:
        return None
    number = int(match.group(1))
    if number > MAX_NUMBER:
        return None
    return number, match.group(2)


# What a prompt cannot hold. ^FH serves field data only - ^FD, ^FV and ^SN -
# so ZPL has no escape for a prompt, whose characters the manual gives as
# alphanumeric: a ^ there ends the ^FN (Ship^To runs ^TO, Transfer Object), a
# ~ starts a command and a " closes the quotes early.
PROMPT_BREAKERS = ('^', '~', '"')


def prompt_text(prompt: str) -> str:
    """`prompt` as an ^FN prompt can carry it: each character it cannot
    hold is a space, as an element ID's carets are."""
    for ch in PROMPT_BREAKERS:
        prompt = prompt.replace(ch, ' ')
    return prompt


def placeholder(number, prompt=None) -> str:
    """What to show for a field whose data the printer will supply.

    The prompt when there is one, since that is what it is for - ZPL shows it
    on a keyboard display unit for exactly this purpose - and the number
    otherwise, because a field has to be identifiable even unnamed.
    """
    if prompt:
        return f"{OPEN}{prompt}{CLOSE}"
    return f"{OPEN}FN{int(number)}{CLOSE}"


# ^FC<a>,<b>,<c> - the characters that trigger a substitution in a later ^FD.
# Only the primary has a default: the manual gives b and c "Default: none -
# this value cannot be the same as a or c". Defaulting them to characters
# instead registered two indicators the file never asked for, so data
# containing them was clock-substituted rather than printed.
_CLOCK_DEFAULTS = ('%', None, None)


def read_serial(params: str):
    """^SN<start>,<increment>,<leading zeros> as (start, increment, leading
    zero).

    The start value and `increment` default to 1 and the leading-zero flag to
    False when the file leaves them out, matching how a printer treats an
    omitted ^SN parameter. Spaces in the start value print, as in a ^FD.
    """
    parts = (params or '').split(',')
    start = parts[0].strip('\r\n') or '1'
    try:
        increment = int(parts[1]) if len(parts) > 1 and parts[1].strip() else 1
    except ValueError:
        increment = 1
    leading_zero = len(parts) > 2 and parts[2].strip().upper() == 'Y'
    return start, increment, leading_zero


def read_clock_chars(params: str):
    """^FC<a>,<b>,<c> as a 3-tuple, None for a part the file left out."""
    parts = [p.strip() for p in (params or '').split(',')]
    parts += [''] * (3 - len(parts))
    return tuple(p or default for p, default in zip(parts, _CLOCK_DEFAULTS))


_HEX_DIGITS = frozenset('0123456789ABCDEFabcdef')


def read_hex_indicator(params: str) -> str:
    """^FHa's indicator character, or ZPL's own default '_' when a is omitted."""
    stripped = (params or '').strip()
    return stripped[0] if stripped else '_'


def decode_hex(text, indicator):
    """A ^FD/^FV literal with `indicator`XX escapes replaced by that byte.

    Only a well-formed pair - the indicator followed by exactly two hex
    digits - is an escape; a lone indicator, or one followed by something
    that isn't hex, is left exactly as written, since there is no printer
    behaviour to fall back to for a malformed one.
    """
    if not text or not indicator:
        return text
    out = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if (ch == indicator and i + 2 < n
                and text[i + 1] in _HEX_DIGITS and text[i + 2] in _HEX_DIGITS):
            out.append(chr(int(text[i + 1:i + 3], 16)))
            i += 3
        else:
            out.append(ch)
            i += 1
    return ''.join(out)


def insert_escape(text: str, position: int, code: int, indicator=None) -> tuple:
    """Insert one ^FH escape for the character `code` at `position` in a
    field's literal, as (text, position after it, indicator).

    A field with no ^FH yet gets ZPL's own default indicator, and every one
    of that character already in the text is escaped first. The user typed
    those meaning the character itself, and switching ^FH on under them would
    otherwise make "A_1B" mean something else. The position moves with the
    text it was in.
    """
    if not indicator:
        indicator = '_'
        escaped = f"{indicator}{ord(indicator):02X}"
        position = len(text[:position].replace(indicator, escaped))
        text = text.replace(indicator, escaped)
    escape = f"{indicator}{code:02X}"
    return (text[:position] + escape + text[position:],
            position + len(escape), indicator)


# What field data cannot hold as itself: the format prefix ends the field and
# the control prefix starts a command even mid-^FD (~JR there resets the
# printer). The manual's way to carry either is ^FH, whose indicator may be
# "any character except current format and control prefix".
COMMAND_CHARACTERS = ('^', '~')


def escape_characters(text: str, characters, indicator=None) -> tuple:
    """`text` with each of `characters` it holds written as a ^FH escape, as
    (text, indicator).

    Under the field's own indicator if it has one. Otherwise ZPL's default
    `_` is taken, and every `_` already in the text is escaped too: the
    manual wants two hex digits after the indicator, so a bare one would be
    malformed and "A_1B" would mean something else - insert_escape's rule.
    The indicator itself is never escaped, since in the text it starts the
    escapes already there. With nothing to escape, the text and indicator
    come back as they were.
    """
    (text,), indicator = escape_texts((text,), characters, indicator)
    return text, indicator


def escape_texts(texts, characters, indicator=None) -> tuple:
    """Several texts one ^FH covers - a field's ^FD and its ^SN start - each
    escaped as escape_characters escapes one, as (list of texts, indicator).

    The indicator is decided once for all of them, so a ^FH_ that only the
    ^SN start needs still escapes the underscores in the ^FD.
    """
    texts = list(texts)
    wanted = {c for c in characters
              if c != indicator and any(c in (t or '') for t in texts)}
    if not wanted:
        return texts, indicator
    if not indicator:
        indicator = '_'
        wanted.add(indicator)
    return ([''.join(f"{indicator}{ord(c):02X}" if c in wanted else c
                     for c in (t or '')) for t in texts], indicator)


def without_unfinished_code(text: str, indicator=None) -> str:
    """`text`, a ^FB's data, less a backslash code at its end that is cut
    short: a backslash with nothing after it, or \\# without the character
    that is part of it.

    Neither prints anything, and either can stop a printer altogether: a
    ZT410 sent one did not answer again until it was restarted
    (FUNCTIONAL_SPEC.md section 18). The codes are read from the start, as a
    printer reads them, with any ^FH escape as the character it is for, and
    without the line endings, which a printer passes over.
    """
    text = text or ''
    any_one, backslash, number = r'[^\r\n]', r'\\', '#'
    if indicator:
        mark = re.escape(indicator)
        any_one = rf'(?:{mark}[0-9A-Fa-f]{{2}}|{any_one})'
        backslash = rf'(?:{backslash}|{mark}5[Cc])'
        number = rf'(?:{number}|{mark}23)'
    gap = r'[\r\n]*'
    finished = re.match(
        rf'(?:{backslash}{gap}(?:{number}{gap}|(?!{number})){any_one}'
        rf'|(?!{backslash}){any_one}|[\r\n])*', text).end()
    return text[:finished] + re.sub(r'[^\r\n]', '', text[finished:])


def unescape_characters(text: str, characters, indicator) -> str:
    """`text` with each ^FH escape for one of `characters` turned back into
    that character, the reverse of escape_characters.

    Read left to right as decode_hex reads, so only a well-formed escape
    counts. Every other escape - the indicator's own included, since a bare
    indicator would start one - stays as written, and so does any for the
    indicator character itself.
    """
    if not text or not indicator:
        return text
    wanted = {f"{ord(c):02X}": c for c in characters if c != indicator}
    out = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if (ch == indicator and i + 2 < n
                and text[i + 1] in _HEX_DIGITS and text[i + 2] in _HEX_DIGITS):
            escape = text[i:i + 3]
            out.append(wanted.get(escape[1:].upper(), escape))
            i += 3
        else:
            out.append(ch)
            i += 1
    return ''.join(out)


def clock_chars_zpl(chars) -> str:
    """^FC's parameters, trimmed after the last one that is actually set.

    Positional, so a gap has to stay a gap: ('%', None, '#') is "%,,#", not
    "%,#". Only trailing absences come off.
    """
    given = list(chars)
    keep = 0
    for index, value in enumerate(given):
        if value is not None:
            keep = index + 1
    return ','.join('' if v is None else v for v in given[:keep])


def serial_printed(start: str, leading_zero: bool) -> str:
    """What a ^SN with this starting value, its escapes decoded, prints on the
    first label: without leading zeros asked for, those of the number that
    counts - the last run of digits in it - are spaces. A run of more than
    the 12 digits a printer counts keeps them."""
    start = start or '1'
    counts = re.search(r'([0-9]+)[^0-9]*\Z', start)
    if leading_zero or not counts or len(counts[1]) > 12:
        return start
    number = (counts[1].lstrip('0') or '0').rjust(len(counts[1]))
    return start[:counts.start()] + number + start[counts.end(1):]


def serial_display(base: str, increment) -> str:
    """What a canvas draws for a field the printer increments each label.

    The starting value is real content - unlike a bare ^FN, there is always
    something to show - so it is kept, with a marker appended rather than
    replacing it, the way ^FN's brackets mark a field the canvas would
    otherwise draw as if it were fixed text.
    """
    sign = '+' if increment >= 0 else ''
    return f"{base}{OPEN}{sign}{increment}{CLOSE}"


def clock_display(base: str) -> str:
    """What a canvas draws for a field the printer's clock fills in.

    The literal format codes (e.g. %m/%d/%y) are real content too, so they
    are wrapped rather than hidden - the same reasoning as `serial_display`.
    """
    return f"{OPEN}{base}{CLOSE}"


# What goes round a field a printer would leave some of the ASCII out of, or
# print another character for it, under the ^CI28 over the label. Under ^CI0
# every one is there and prints as it does under ^CI28, but for a backslash:
# the cent sign both have for it, at 92, gives way to the backslash that is at
# 31. The line of text under a bar code is out of ^CI0's characters whatever the
# label's ^CI, so this is what has it print one too. ^CI27 and ^CI13 have a
# backslash of their own, but not for that line; and ^CI27 prints another
# letter for the hyphen a ^FB breaks a word with, ^CI13 another 0 in some fonts.
# A printer goes on with what it is told here when the label is over, so it is
# always told to put it back.
_BACKSLASH = '^CI0,31,92\n'
_AS_IT_WAS = '^CI0,92,92\n'


def keep_characters(zpl: str, encoding: str) -> str:
    """`zpl`, one field's whose data is all ASCII, with what has a printer
    print every character of it as it is round it, and `encoding`, the
    label's own ^CI, after it for the fields that follow."""
    return _BACKSLASH + zpl + _AS_IT_WAS + encoding


class FieldTable:
    """The data and prompts belonging to a format's numbered fields.

    Keyed by number, because that is what ZPL shares them by. A value set once
    reaches every field carrying the same number, which is the whole mechanism
    behind recalling a stored format and filling it in.
    """

    def __init__(self):
        self._values = {}
        self._prompts = {}
        # Numbers whose value came from ^FV rather than ^FD, so a recall call
        # writes back the field the printer clears after printing.
        self._variable = set()
        # The ^FH indicator of the pair that gave a number its value, so its
        # escapes are read, drawn and written back under the one they were
        # written under. Kept apart from the value: data set later keeps it,
        # as an element keeps its own hex_indicator when its data changes.
        self._indicators = {}

    def __bool__(self):
        return bool(self._values or self._prompts)

    def __eq__(self, other):
        return (isinstance(other, FieldTable)
                and self._values == other._values
                and self._prompts == other._prompts
                and self._variable == other._variable
                and self._indicators == other._indicators)

    def set_value(self, number, value, variable=False) -> None:
        """Record the data a ^FN#^FD (or ^FN#^FV) pair gives field `number`."""
        if value is None:
            return
        self._values[int(number)] = value
        if variable:
            self._variable.add(int(number))
        else:
            self._variable.discard(int(number))

    def set_indicator(self, number, indicator) -> None:
        """Record the ^FH indicator of the pair that gave field `number` its
        value, or None for a pair with no ^FH."""
        if indicator:
            self._indicators[int(number)] = indicator
        else:
            self._indicators.pop(int(number), None)

    def indicator(self, number):
        """The ^FH indicator field `number`'s value was given under, or None."""
        return self._indicators.get(int(number))

    def set_prompt(self, number, prompt) -> None:
        """Record the quoted name a ^FN#"a" gives field `number`."""
        if prompt is None:
            return
        self._prompts[int(number)] = prompt

    def value(self, number):
        """The literal field `number` prints, or None if nothing gave one."""
        return self._values.get(int(number))

    def text(self, number, indicator=None):
        """What field `number`'s value prints: its escapes decoded under its
        pair's ^FH, or under `indicator` - the field's own - when the pair had
        none. None if nothing gave it a value."""
        number = int(number)
        value = self._values.get(number)
        if value is None:
            return None
        return decode_hex(value, self._indicators.get(number) or indicator)

    def prompt(self, number):
        """Field `number`'s prompt, or None."""
        return self._prompts.get(int(number))

    def display(self, number, prompt=None, indicator=None) -> str:
        """What a canvas draws for field `number`.

        The value when the file gave one, so the canvas resembles the label
        that will print; the prompt or the number when it did not, because the
        alternative is drawing nothing and leaving an invisible field on the
        design. `prompt` is the one the element itself carried, which wins over
        the table's - a field names itself where it is written. `indicator`
        is the element's own ^FH, which a value given under none is read by.
        """
        number = int(number)
        found = self.text(number, indicator)
        if found:
            return found
        return placeholder(number, prompt or self._prompts.get(number))

    def numbers(self) -> list:
        """Every number this table knows about, in order."""
        return sorted(set(self._values) | set(self._prompts))

    def pairs(self) -> list:
        """The (number, value) pairs that carry data, in number order.

        Only the ones with data: a prompt alone says what a field is called,
        not what it holds, and writing ^FN2^FD for it would claim it holds an
        empty string.
        """
        return [(n, self._values[n]) for n in sorted(self._values)]

    def to_zpl(self, encoding: str = '') -> str:
        """The ^FN#^FD pairs that fill in a recalled format.

        This is the whole body of a recall call - the geometry it fills lives on
        the printer - so it has to survive a load and a save intact or the file
        is destroyed by opening it. A pair's ^FH goes back with it, and a ^ or
        ~ in a value is written as an escape, as data_zpl() writes an
        element's, under a ^FH_ supplied for it if the pair had none.

        `encoding` is the ^CI they are written under, where that is ^CI28.
        What kind of field a pair fills is not known here, so one with a
        backslash in it has what gets it printed in any, and so does one that
        starts with a QR code's switches and would lose characters
        (keep_characters).
        """
        lines = []
        for n, value in self.pairs():
            literal, indicator = escape_characters(
                value, COMMAND_CHARACTERS, self._indicators.get(n))
            escapes = f"^FH{indicator}" if indicator else ''
            verb = 'FV' if n in self._variable else 'FD'
            pair = f"^FN{n}{escapes}^{verb}{literal}^FS\n"
            data = decode_hex(value, self._indicators.get(n))
            if encoding and data.isascii() and ('\\' in data or (
                    qr.read_switches(data)['ecc']
                    and qr.loses_characters(data))):
                pair = keep_characters(pair, encoding)
            lines.append(pair)
        return ''.join(lines)

    def copy(self) -> 'FieldTable':
        """A copy no later edit can reach back through.

        The undo stack holds whole documents, and a table shared between
        snapshots would rewrite every entry on it - the trap a text element's
        block already has to avoid.
        """
        clone = FieldTable()
        clone._values = dict(self._values)
        clone._prompts = dict(self._prompts)
        clone._variable = set(self._variable)
        clone._indicators = dict(self._indicators)
        return clone
