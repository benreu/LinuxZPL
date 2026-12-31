"""
The commands that move or flip a whole label, rather than one field on it.

^LH and ^LS displace every field: a label carrying one was drawn where its ^FO
said and printed somewhere else, and a save dropped the command, so the label
then printed where the canvas had been showing it all along. ^PO, ^PM and ^LR
change how the finished label is laid down.

^LT is here too but is deliberately never applied. It is media registration -
a fine-tune for print creeping up or down the roll, which modern printers set at
the printer - and says nothing about where a field sits within the label.
Applying it would move the design on screen to describe a printer adjustment.
It is carried so that a save does not silently delete it.

Toolkit-free, and read by the parser, the preview renderer and both frontends,
so none of them can hold a different opinion about where a field lands - the
arrangement ^FB, ^GB, ^GF and ^FN already have.
"""


import re

# What a printer makes of each value of these commands: the number it starts
# with, whatever follows it. One left out, or that starts with no number, is
# no value, and leaves what was in force: after ^LH30,20 a ZT410 took ^LH as
# 30,20, ^LH,50 and ^LHx,50 as 30,50 and ^LH50 as 50,20. So a ^LH that is
# really prose - an ^FX comment runs only to the next caret - is no origin.
_WHOLE = re.compile(r'\s*\+?(\d+)')         # ^LH's range starts at 0
_SIGNED = re.compile(r'\s*([-+]?\d+)')


def _value(pattern, text):
    """The number `text` starts with, or None."""
    match = pattern.match(text or '')
    return int(match.group(1)) if match else None


def read_home(params, current=(0, 0)):
    """^LHx,y - the origin every later ^FO is measured from, or None.

    A coordinate it does not give stays as it is in `current`, the home in
    force. None when it gives neither, and so changes nothing.
    """
    parts = (params or '').split(',')
    given = [_value(_WHOLE, part) for part in (parts + [''])[:2]]
    if given == [None, None]:
        return None
    return tuple(now if new is None else new
                 for new, now in zip(given, current))


def read_shift(params):
    """^LSa - dots every field moves to the left, or None for no number, which
    changes nothing."""
    return _value(_SIGNED, params)


def read_top(params):
    """^LTx - dot rows the label moves down the media, or None for no number,
    which changes nothing."""
    return _value(_SIGNED, params)


def read_flag(params, on='Y', current=False):
    """^LRa / ^PMa / ^POa - a one-letter switch.

    `on` is the letter that means yes, which is Y for ^LR and ^PM and I - for
    invert - for ^PO. Any letter but that and N, or none, leaves the switch as
    it is in `current`: a ZT410 went on reversing after ^LRY^LR and ^LRY^LRX.
    """
    letter = (params or '').strip()[:1].upper()
    return letter == on.upper() or (letter != 'N' and current)


def field_offset(home, shift, invert=False) -> tuple:
    """What a ^LH origin and a ^LS shift add to every ^FO, as (dx, dy).

    Under ^POI the shift goes the other way: the format is turned end for end
    afterwards, and ^LS is to the left of the label as it prints. A ZT410 put
    a field at 75 rather than 25 under ^LS25 after ^POI, and at 25 again after
    a ^PON; ^PM, though it mirrors the label, makes no difference to it.

    A function as well as a method because the parser tracks a *running* home -
    ^LH affects only the fields after it - while the document keeps the first
    one to write back, so the two cannot share one stored value. They must share
    the arithmetic: spelled twice, a sign could be wrong in one of them and the
    round-trip would still look right, because the same mistake would be made
    folding in and taking back out. Re-breaking the method proved exactly that,
    and caught nothing.

    ^LT is not in it. It registers the label against the media rather than
    laying fields out on it - see the module docstring.
    """
    return (home[0] + (shift if invert else -shift), home[1])


class LabelTransform:
    """What a format says about the label as a whole.

    Defaults are ZPL's own, and to_zpl writes nothing for a value still at its
    default, so a label this designer created serialises exactly as it always
    did. Printing is different: real printers keep all but ^LT after the job
    that set them, so the print path asks to_zpl for explicit ^LH0,0, ^LS0,
    ^PON, ^PMN and ^LRN too - see to_zpl's explicit_flips.
    """

    def __init__(self):
        self.home = (0, 0)      # ^LH
        self.shift = 0          # ^LS, leftward
        self.top = 0            # ^LT, carried only
        self.invert = False     # ^PO I
        self.mirror = False     # ^PM Y
        self.reverse = False    # ^LR Y

    def __eq__(self, other):
        return isinstance(other, LabelTransform) and vars(self) == vars(other)

    def __repr__(self):
        return f"LabelTransform({self.to_zpl()!r})"

    def field_offset(self):
        """What this transform's ^LH and ^LS add to every ^FO, as (dx, dy)."""
        return field_offset(self.home, self.shift, self.invert)

    def moves_fields(self) -> bool:
        """Whether anything here displaces a field at all."""
        return self.field_offset() != (0, 0)

    def to_zpl(self, *, explicit_flips: bool = False) -> str:
        """The commands, omitting any still at ZPL's default.

        ^LH goes first: it is the reference point for everything after it, and
        the manual recommends it as one of the first commands in a format.

        explicit_flips is for the print path only. ^LH, ^LS, ^PO, ^PM and ^LR
        are sticky on the printer itself and survive past ^XA...^XZ, so a
        label that does not use them still has to say so, or one a previous
        job left in effect (from this app or elsewhere) keeps being applied
        silently: after another job's ^LH30,20 a ZT410 put every field of a
        label that gave no home 30 dots right and 20 down. A save has no such
        printer state to correct, so it goes on omitting them at default.
        ^LT is never stated for a label without one: it is the printer's own
        adjustment, set at the printer.
        """
        out = ''
        if self.home != (0, 0) or explicit_flips:
            out += f"^LH{self.home[0]},{self.home[1]}\n"
        if self.shift or explicit_flips:
            out += f"^LS{self.shift}\n"
        if self.top:
            out += f"^LT{self.top}\n"
        if self.invert:
            out += "^POI\n"
        elif explicit_flips:
            out += "^PON\n"
        if self.mirror:
            out += "^PMY\n"
        elif explicit_flips:
            out += "^PMN\n"
        if self.reverse:
            out += "^LRY\n"
        elif explicit_flips:
            out += "^LRN\n"
        return out

    def fitted(self, lowest) -> 'LabelTransform':
        """A copy whose offset no element can be written above.

        ^FO's range starts at 0, so an offset larger than the smallest element
        position would be written back as a negative coordinate - which happens
        when a format moves its home part-way through, leaving the fields before
        it behind the new origin. Reducing the home instead is free: printed
        position is home + ^FO, so re-splitting the same absolute coordinate a
        different way lands in exactly the same place.

        `lowest` is the smallest (x, y) any element occupies, or None when there
        are none.
        """
        if lowest is None:
            return self.copy()
        dx, dy = self.field_offset()
        fit = self.copy()
        # ^LS feeds the x offset alongside ^LH, so the home absorbs the change
        # and the shift is left as the file gave it - unless it moves fields
        # right by more than there is room for, and only it can give way.
        shifted = field_offset((0, 0), self.shift, self.invert)[0]
        if shifted > max(0, lowest[0]):
            shifted = max(0, lowest[0])
            fit.shift = shifted if self.invert else -shifted
        # Never below zero: ^LH's range starts there, and an element that has
        # somehow been placed at a negative x would otherwise be described by
        # a home outside the range instead of an ^FO outside it.
        fit.home = (max(0, min(dx, lowest[0]) - shifted),
                    max(0, min(dy, lowest[1])))
        return fit

    def copy(self) -> 'LabelTransform':
        """A copy no later edit can reach back through.

        The undo stack holds whole documents, and one shared between snapshots
        would rewrite every entry on it - the trap the field table and a text
        element's block already avoid.
        """
        clone = LabelTransform()
        clone.__dict__.update(self.__dict__)
        return clone
