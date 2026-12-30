"""
The ZPL document: label, elements, and the ZPL they serialise to.

Nothing here imports a GUI toolkit. The rules that decide whether a label
prints the way the canvas showed it - derived text width, derived barcode
width, the 1-bit bit order, the base64 wrapping of hidden elements - all live
in this module, so they can be exercised without a display.
"""

import base64 as _b64
import copy
import io as _io
import itertools
import math
import os
import re
from fractions import Fraction
from typing import Dict, List, NamedTuple, Optional

from PIL import Image as PILImage, ImageDraw as PILImageDraw

from . import code128
from . import code39
from . import ean13
from . import i2of5
from . import qr
from . import upca
from . import upce
from . import ean8
from . import code93
from . import codabar
from . import code11
from . import msi
from . import plessey
from . import twoof5
from . import postal
from . import datamatrix
from . import pdf417
from . import micropdf417
from . import tlc39
from . import aztec
from . import maxicode
from . import databar
from . import upcext
from . import fields as zpl_fields
from . import font0
from . import fonts as zpl_fonts
from . import graphic_store
from . import graphic_symbols
from . import graphics
from . import imagecrop
from . import pdfpage
from . import transforms as zpl_transforms
from . import geometry
from . import symbology as symbologies


# An ^FX comment of this form is the element's ID, which Label.fill finds it by.
ID_TAG = 'id:'


class DesignElement:
    """Base class for design elements.

    Every measurement on an element is in printer dots. No pixels, no points,
    no millimetres are stored anywhere: ZPL is dots, and a dot is only a
    physical size once a head resolution is chosen.
    """

    x: int
    y: int
    width: int
    height: int
    element_type: str  # 'text', 'frame', 'circle', 'ellipse', 'diagonal', 'graphic_symbol', 'barcode', 'image', 'stored_graphic'

    # Class attributes, so every element inherits the default without each
    # __init__ having to set it.
    print_enabled = True
    # Dots down this element to the ^FT baseline it was placed by - down a
    # text field's own frame, which turns with it (geometry.named_offset) -
    # or None when it was placed by ^FO. Kept rather than normalised away so
    # a file written with ^FT is written back with ^FT, at the same point.
    # Text's is kept up to date by Document.sync_text_width. Anything else's
    # only marks that an ^FT placed it: where its bars or its box end is
    # measured whenever it is asked for, since an edit moves it.
    typeset = None

    # ^FO/^FT's third parameter, or None when the field named none. An element
    # holds the left edge whatever the justification, so the canvas, dragging
    # and clamping never have to know this exists - the same arrangement
    # `typeset` has for ^FT's baseline.
    justify = None
    # Which of its ^FT's coordinates the file left out, as (x, y), or None
    # when it gave both: each one left out is where the field before it
    # ended, which is how ZPL strings fields along a line. Written back left
    # out, so the printer goes on following whatever that field becomes.
    follows = None
    # The absolute ^FT point the chain last put it at, per axis (None for an
    # axis not placed yet): an element found anywhere else has been moved, and
    # is written where it now is - see geometry.following.
    followed_to = None
    # Which field it follows: that field's `key`, LABEL_HOME for none, or
    # None until the chain first places it. Where it sits says whether the
    # user moved it; this says whether the field in front of it is still the
    # one it followed (Document.follow_chains).
    leader = None
    # This element's identity, for a follower's `leader`: given the first
    # time something follows it (element_key), carried by the shallow copies
    # undo keeps, and never by a copy the user makes.
    key = None
    # ^FR: this field prints in reverse - white where the label would
    # otherwise be black, and vice versa.
    reverse_print = False
    # The groups this element is in, as a tuple of ids from the outermost
    # in, or None for none: (3, 7) is "in group 7, which is inside group 3".
    # Ids are unique across the document at every depth. A tuple rather than
    # a reference to the other members, so a snapshot's shallow copy carries
    # it and undo cannot leave a group pointing at elements that were
    # replaced. A group itself is derived: every element whose path holds
    # its id.
    group = None
    # The author's own ^FX comments that sat in or ahead of this field, in
    # file order and without the ^FX. A tuple for the reason `group` is one;
    # written on their own lines ahead of the element, so they move, hide
    # and are deleted with it.
    comments = ()
    # Whether the handles can resize it. A MaxiCode is the one thing that
    # cannot be any other size, so it offers none.
    resizable = True

    def origin_zpl(self, offset=(0, 0)) -> str:
        """The ^FO or ^FT that places this element.

        One method rather than an ^FO formatted into each element's to_zpl, so
        a label that came in typeset cannot go out typeset in some of its
        fields and not others.

        `offset` is what ^LH and ^LS added on the way in. An element holds the
        absolute dot position - so the canvas, dragging and clamping need to
        know nothing about either command - and the offset comes back out here,
        which is what lets a file carrying one be written back unchanged.

        Justification comes back out the same way: a right justified field's
        ^FO names its right edge, so the width goes back on. The parameter is
        trimmed when it is left, which is ZPL's default and what every file
        written before this was read as - so nothing already on disk moves.
        A reversed (^FPR) text field names its first character rather than a
        corner, and an ^FT names a point on its baseline, turned with the
        field; geometry.named_offset is where every rule lives.

        A coordinate that still follows the field before it is left out, as
        the file left it: written in, it would pin the field wherever the
        designer's measure of that field's text says it ends.
        """
        dx, dy = geometry.named_offset(self)
        x = self.x - offset[0] + dx
        y = self.y - offset[1] + dy
        place = '' if self.justify in (None, geometry.JUSTIFY_LEFT) else f",{self.justify}"
        if self.typeset is None:
            return f"^FO{x},{y}{place}\n"
        if self.follows:
            follow_x, follow_y = geometry.following(self)
            given = ['' if follow_x else str(x),
                     '' if follow_y else str(y), place[1:]]
            while given and not given[-1]:
                given.pop()
            return "^FT" + ",".join(given) + "\n"
        return f"^FT{x},{y}{place}\n"

    def reverse_zpl(self) -> str:
        """^FR, if this field reverses its own print."""
        return "^FR\n" if self.reverse_print else ""

    # What a field's data is called on the subclasses that have any. ^FD and ^FN
    # are written the same way for text and for a barcode, so the rule lives
    # here rather than being spelled twice and drifting.
    data_attribute = None
    field_number = None
    _field_prompt = None

    @property
    def field_prompt(self):
        """^FN's quoted prompt, or None for a field that names none."""
        return self._field_prompt

    @field_prompt.setter
    def field_prompt(self, prompt):
        # Spaced where it is set, as element_id is, so whatever sets it - an
        # editor's Field Name, Label.set_prompt, a file - can only hold a
        # prompt the ^FN can write back and read again.
        self._field_prompt = (None if prompt is None
                              else zpl_fields.prompt_text(prompt))

    @property
    def element_id(self) -> str:
        """What Label.fill calls this element: the "id:..." ^FX comment, or
        ''. A comment, so a printer ignores it and a file keeps it."""
        for comment in self.comments:
            comment = comment.strip()
            if comment.startswith(ID_TAG) and comment[len(ID_TAG):].strip():
                return comment[len(ID_TAG):].strip()
        return ''

    @element_id.setter
    def element_id(self, ident: str):
        # A comment ends at the next caret, and an ID is one word of the
        # author's choosing, so carets and edge blanks are not part of it.
        ident = ident.replace('^', ' ').replace('~', ' ').strip()
        kept = tuple(c for c in self.comments
                     if not c.strip().startswith(ID_TAG))
        self.comments = kept + ((ID_TAG + ident,) if ident else ())

    # ^SN: the printer increments this field's value each time it prints.
    # `serial_start` is kept apart from the field's own literal because ^SN
    # can appear with no ^FD at all, in which case it is the only value the
    # file gives this field. Where there are both, it is what prints.
    serial_start = None
    serial_increment = None
    serial_leading_zero = False

    # ^FC: the printer splices its real-time clock into this field's literal
    # at print time. `clock_chars` is the (a, b, c) trigger-character triple
    # ^FC names, or None to mean the file left it at the ZPL default.
    clock_format = False
    clock_chars = None

    # ^FH: the character that marks a hex escape (indicatorXX) in this
    # field's literal, or None when the file gave none. The literal itself
    # stays raw - see data_literal() - so a save writes ^FH back unchanged;
    # only display_text()/encoded_value() decode it. A ^ or ~ in the literal
    # is the character itself, which field data cannot carry: data_zpl()
    # writes it as an escape, under a ^FH it supplies if there is none.
    hex_indicator = None

    # ^FV: this field's literal came from ^FV rather than ^FD. The manual:
    # "^FV fields are always cleared after the label is printed. ^FD fields
    # are not cleared." Writing it back as ^FD turned a field that clears
    # itself into one that persists, changing what the next label of a run
    # printed - so the spelling is kept, not normalised.
    variable_data = False

    # ^SF (deprecated): kept only as opaque, unparsed params so a file that
    # carries one round-trips unchanged - its mask-character semantics are
    # not modelled.
    serial_field_raw = None

    def data_literal(self) -> str:
        """The literal this field prints, as the file gave it."""
        if not self.data_attribute:
            return ''
        return getattr(self, self.data_attribute, '') or ''

    def own_data(self) -> str:
        """The field data this field prints, as the file gave it: a serial
        field's starting value, which a printer prints over any ^FD the field
        has as well, and any other's literal."""
        if self.serial_increment is not None and self.serial_start is not None:
            return self.serial_start
        return self.data_literal()

    def set_own_data(self, data: str) -> None:
        """Give the field other data to print. A serial field whose file has
        its number in a ^FD too has it changed in both."""
        if data == self.own_data():
            return
        serial = self.serial_increment is not None
        if self.data_attribute and (self.data_literal() or not serial):
            setattr(self, self.data_attribute, data)
        if serial:
            self.serial_start = data

    def printed_data(self) -> str:
        """own_data() as it prints on the first label: its escapes decoded,
        and a serial number's leading zeros as spaces unless they are asked
        for."""
        data = zpl_fields.decode_hex(self.own_data(), self.hex_indicator)
        if self.serial_increment is None:
            return data
        return zpl_fields.serial_printed(data, self.serial_leading_zero)

    def display_text(self, table=None) -> str:
        """What a canvas draws for this field.

        A numbered field with no literal of its own has nothing to draw and
        would be an invisible element on the design, so it shows its prompt or
        its number instead. The preview does not use this - it answers "what
        will print", and an unfilled ^FN prints nothing until the printer
        substitutes for it.

        ^SN and ^FC are different: the literal they carry is real content (a
        starting serial value, a clock-format string), not a stand-in, so it
        is shown with a marker rather than replaced by one.
        """
        literal = self.printed_data()
        if self.serial_increment is not None:
            return zpl_fields.serial_display(literal, self.serial_increment)
        if self.clock_format:
            return zpl_fields.clock_display(literal)
        if literal or self.field_number is None:
            return literal
        if table is not None:
            return table.display(self.field_number, self.field_prompt,
                                 self.hex_indicator)
        return zpl_fields.placeholder(self.field_number, self.field_prompt)

    def _sendable(self, text: str) -> str:
        """`text`, field data of this element, as a printer can be sent it."""
        return text

    def data_zpl(self) -> str:
        """^FC/^FD/^SN/^SF/^FN as this field carries them, then the closing ^FS.

        A plain field writes ^FD exactly as it always did, which is what keeps
        every existing file byte-identical. ^FC has to precede the ^FD it
        modifies; ^SN and ^SF follow it, matching how a printer-generated
        field is conventionally written. A numbered field's ^FN/^FD pairing is
        unchanged from before - ZPL allows both together, and means by it that
        this field's data also fills every other field sharing the number.

        A ^ or ~ in the literal, which would end the field or run as a
        command, goes out as a ^FH escape; the element itself is unchanged.
        So does one in ^SN's starting value, which is field data too - the
        manual names ^SN among the commands ^FH serves - under the same ^FH.
        """
        serial = self.serial_increment is not None
        texts = [self._sendable(text) for text in (
            [self.data_literal()] + ([self.own_data()] if serial else []))]
        escaped, indicator = zpl_fields.escape_texts(
            texts, zpl_fields.COMMAND_CHARACTERS, self.hex_indicator)
        literal = escaped[0]
        zpl = ''
        if self.clock_format:
            chars = self.clock_chars or zpl_fields._CLOCK_DEFAULTS
            zpl += f"^FC{zpl_fields.clock_chars_zpl(chars)}"
        if indicator:
            zpl += f"^FH{indicator}"
        verb = '^FV' if self.variable_data else '^FD'
        if self.field_number is None:
            zpl += f"{verb}{literal}"
        else:
            name = f'"{self.field_prompt}"' if self.field_prompt is not None else ''
            data = f"{verb}{literal}" if literal else ''
            zpl += f"^FN{self.field_number}{name}{data}"
        if serial:
            leading_zero = 'Y' if self.serial_leading_zero else 'N'
            zpl += f"^SN{escaped[1]},{self.serial_increment},{leading_zero}"
        if self.serial_field_raw is not None:
            zpl += f"^SF{self.serial_field_raw}"
        return f"{zpl}^FS\n"

    def contains_point(self, x: int, y: int) -> bool:
        """Check if point is within element bounds."""
        return (self.x <= x <= self.x + self.width and
                self.y <= y <= self.y + self.height)

    def blank_reason(self) -> Optional[str]:
        """Why the canvas draws a placeholder where this element's content
        goes, for the Properties panel and the canvas's tooltip to say; None
        when it draws. Only a barcode has a reason (BarcodeElement)."""
        return None


class Gap(int):
    """The dots a printer leaves after each character of a field, and
    `after_space`, those it leaves after a space: ^FP's go after a space only
    where noted (TextElement.cell)."""

    def __new__(cls, dots, after_space=None):
        gap = super().__new__(cls, dots)
        gap.after_space = int(dots if after_space is None else after_space)
        return gap


class TextCell(NamedTuple):
    """The character cell a text field is laid out in, in printed dots.

    The ^A sizes and ^FP's gap for a field with a font file or in the scalable
    font 0; for a resident bitmap font, the whole-number magnification the
    printer rounds them to, whose own fixed gap runs along a row with ^FP's
    and never down a column (fonts.bitmap_cell). `baseline` is the font's own
    depth to it in the cell, or None for 3/4 of the height.

    Fonts P to V are font 0 in sizes of their own, and `letters` holds the
    (height, width) each line is drawn at, the last one's for any after it:
    those of a ^FB get smaller (TextElement._as_font0). None in other fonts,
    whose letters are the cell's size.
    """
    height: int
    width: int
    row_gap: Gap
    column_gap: Gap
    baseline: Optional[int]
    letters: Optional[tuple] = None

    @property
    def is_bitmap(self) -> bool:
        """Whether this is a bitmap font's cell, whose frame is all of it."""
        return self.baseline is not None and self.letters is None

    @property
    def row(self) -> int:
        """Dots from one character down a column to the next, less the gap."""
        return self.letters[0][0] if self.letters else self.height

    def spacing(self, direction: str) -> Gap:
        """The gap between characters running in ^FP's `direction`."""
        return self.column_gap if direction == 'V' else self.row_gap


class FieldBlock:
    """^FB - the block a piece of text is wrapped into.

    Width is in dots. Lines past `max_lines` are dropped rather than
    overflowing, which is what the printer does with them.
    """

    KIND = 'FB'
    JUSTIFICATIONS = ('L', 'C', 'R', 'J')
    # The editors' ranges, from ^FB's own: a width up to 32000 dots (the
    # manual says "to the width of the label", which the label's own size
    # then holds it to), up to 9999 lines, spacing and indent within 9999.
    # A wrap width is shared with ^TB, whose own range is the same.
    MIN_WIDTH, MAX_WIDTH = 1, 32000
    MAX_LINES = 9999
    MIN_SPACING, MAX_SPACING = -9999, 9999
    MAX_INDENT = 9999

    def __init__(self, width: int, max_lines: int = 1, line_spacing: int = 0,
                 justification: str = 'L', indent: int = 0):
        self.width = max(1, int(width))
        self.max_lines = max(1, int(max_lines))
        self.line_spacing = int(line_spacing)
        self.justification = (justification or 'L').upper()
        if self.justification not in self.JUSTIFICATIONS:
            self.justification = 'L'
        self.indent = int(indent)
        # The Wrap Width the user set, while `width` - what ^FB prints - has
        # narrowed to the text below it (Document.hug_block). None when the
        # two are the same. The editors' only: ZPL has room for one width,
        # so a saved label reopens with the narrowed one as its Wrap Width.
        self.limit: Optional[int] = None

    @property
    def wrap_width(self) -> int:
        """The widest the block may be: the Wrap Width the lines break at."""
        return self.limit if self.limit is not None else self.width

    @classmethod
    def from_zpl(cls, params: str) -> 'FieldBlock':
        """^FB<width>,<max lines>,<line spacing>,<justification>,<indent>.

        Read here rather than in each caller: the parser and the preview
        renderer both meet ^FB, and two readings of it would eventually
        disagree about a label neither of them wrote.
        """
        parts = [p.strip() for p in params.split(',')]

        def number(index, fallback):
            try:
                return int(parts[index])
            except (IndexError, ValueError):
                return fallback

        justification = parts[3].upper() if len(parts) > 3 and parts[3] else 'L'
        return cls(number(0, 1), number(1, 1), number(2, 0),
                   justification, number(4, 0))

    def copy(self) -> 'FieldBlock':
        """An independent copy, for a snapshot that a later edit must not reach."""
        block = FieldBlock(self.width, self.max_lines, self.line_spacing,
                           self.justification, self.indent)
        block.limit = self.limit
        return block

    # What wrapping asks of a block (textraster.wrap_marked), which a ^TB
    # answers differently - see TextBlock.

    # \& breaks a line, and a word too long for the block is broken with a
    # hyphen
    forced_breaks = True
    breaks_words = False

    def pitch(self, font_height: int) -> int:
        """Dots from one line to the next: the font's height and the
        spacing ^FB adds."""
        return max(1, int(font_height) + self.line_spacing)

    def row_top(self, font_height: int, row: int) -> int:
        """Dots down to line `row`, counted from 0: every line past the last
        it has room for prints on top of that one, as the manual has it."""
        return min(row, self.max_lines - 1) * self.pitch(font_height)

    def line_limit(self, pitch: int) -> int:
        """The most lines it has room for, `pitch` dots apart."""
        return self.max_lines

    def depth(self, lines: int, pitch: int) -> int:
        """Dots it takes down the field, holding `lines` lines."""
        return max(1, min(lines, self.max_lines) * pitch)

    def needs(self, lines: int, pitch: int, font_height: int) -> int:
        """Dots down the field `lines` lines need to print whole: a pitch
        each, since that is how a ^FB's depth grows."""
        return lines * pitch

    # Whether text past its depth is cut off, which is what stands on the
    # point an ^FT names, rather than its last line
    cuts_off = False
    # and whether what is past its last line prints on that one instead
    overprints = True

    def lines_in(self, depth: int, pitch: int) -> int:
        """How many lines a block this deep holds."""
        return max(1, round(depth / max(1, pitch)))

    def scale(self, run: float, stack: float) -> None:
        """Scale by `run` along the lines and `stack` across them. A block
        keeps its line count: a scale is a scale, not a re-wrap."""
        self.width = max(1, int(round(self.width * run)))
        if self.limit is not None:
            self.limit = max(self.width, int(round(self.limit * run)))
        self.line_spacing = int(round(self.line_spacing * stack))
        self.indent = int(round(self.indent * run))

    def fit_cell(self, cell) -> None:
        """Take the character cell the text is printed in, which changes
        nothing about a ^FB (TextBlock.fit_cell)."""

    @staticmethod
    def words(paragraph: str) -> list:
        """The words a line may break between: at any white space, a run of
        spaces kept as written inside a line, as a ^TB's is."""
        return re.sub(r'[^\S ]+', ' ', paragraph).split(' ')

    # A backslash and what it takes with it from the field data. \# takes the
    # character after it and \( two and a ), which the manual does not have
    _ESCAPE = re.compile(r'\\(#.?|\(..\)|.?)', re.DOTALL)

    @classmethod
    def paragraphs(cls, text: str, soft: str = '') -> list:
        """The field data as it prints, in the pieces its \\& break it into:
        \\\\ as one backslash, and none for one before anything else. What
        is after that one stays, but for the codes above and a lone (.

        `soft` goes where such a backslash was, which is a soft hyphen: a
        place a word may break (textraster._wrap_field_block)."""
        # Every other piece is what one of the escapes had after its backslash
        pieces = cls._ESCAPE.split(text)
        found = [pieces[0]]
        for after, plain in zip(pieces[1::2], pieces[2::2]):
            if after == '&':
                found.append(plain)
            else:
                lost = after[:1] in ('#', '(', '\r', '\n')
                hyphen = '' if lost or after in ('', '\\', ' ') else soft
                found[-1] += ('' if lost else hyphen + after) + plain
        return found

    def to_zpl(self, orientation: Optional[str] = None) -> str:
        """^FB. It has no turn of its own - the field's ^A turns it - so
        `orientation` is only there to match TextBlock."""
        return (f"^FB{self.width},{self.max_lines},{self.line_spacing},"
                f"{self.justification},{self.indent}")

    def __eq__(self, other):
        return isinstance(other, FieldBlock) and vars(self) == vars(other)

    def __repr__(self):
        return f"FieldBlock({self.to_zpl()[3:]})"


class TextBlock:
    """^TB - a text block: a box of fixed width and height the text wraps in.

    Where ^FB's height follows the lines the text wraps into, up to a count
    of them, ^TB's is a number of dots, and whatever does not fit in it is
    cut off - at the height itself, a line straddling it printed as far as
    it reaches. A printer put its lines 1.277 times the font's height apart,
    broke a word too long for the block where it ran out of room, and printed
    \\& as the characters it is rather than breaking the line
    (FUNCTIONAL_SPEC.md section 18).

    It has no justification of its own. The manual gives it the field's,
    ^FO or ^FT's z: right when that is right, left otherwise - auto
    included, which for the Latin scripts a designer here writes is left.
    The element holds that z, and `justification` is kept in step with it
    (for_field), so the drawing reads a block as it reads a ^FB's.

    Also from the manual, and as printed: data between < and > is an escape
    sequence - <<> prints <, and one it does not know prints nothing - and a
    soft hyphen neither prints nor breaks a line.
    """

    KIND = 'TB'
    # What a ^FB has and a ^TB does not, at the values that do nothing
    line_spacing = 0
    indent = 0
    # Which ^TB drops from what it prints
    SOFT_HYPHEN = '\u00ad'
    # Its lines' pitch as a multiple of the font's height: font 0 printed them
    # so far apart at 20 to 60 dots, and a bitmap font its own height apart
    LINE_PITCH = 1.26
    cuts_off = True
    overprints = False
    forced_breaks = False
    breaks_words = True

    def __init__(self, width: int = 1, height: int = 1,
                 justification: str = 'L'):
        self.width = max(1, int(width))
        self.height = max(1, int(height))
        self.justification = ('R' if (justification or 'L').upper() == 'R'
                              else 'L')
        # Whether its text is in a bitmap font (fit_cell)
        self.bitmap = False

    @classmethod
    def from_zpl(cls, params: str) -> 'TextBlock':
        """^TBa,b,c's width and height, 1 dot each when left out.

        The rotation, a, turns the whole field, so it is the element's
        orientation rather than the block's (parser.read_block_turn).
        """
        parts = [p.strip() for p in params.split(',')]

        def number(index):
            try:
                return int(parts[index])
            except (IndexError, ValueError):
                return 1

        return cls(number(1), number(2))

    def for_field(self, justify) -> 'TextBlock':
        """This block, its lines aligned by the field justification `justify`."""
        block = self.copy()
        block.justification = 'R' if justify == geometry.JUSTIFY_RIGHT else 'L'
        return block

    def copy(self) -> 'TextBlock':
        """An independent copy, for a snapshot that a later edit must not reach."""
        block = TextBlock(self.width, self.height, self.justification)
        block.bitmap = self.bitmap
        return block

    @property
    def wrap_width(self) -> int:
        """Its width: a ^TB never narrows to its text (FieldBlock.wrap_width)."""
        return self.width

    def pitch(self, font_height: int) -> int:
        """Dots from one line to the next, as a printer spaced them."""
        return max(1, self.row_top(font_height, 1))

    def row_top(self, font_height: int, row: int) -> int:
        """Dots down to line `row`, counted from 0: rounded once for each
        line, not once for all, as a printer's were."""
        return int(round(row * int(font_height) * (
            1 if self.bitmap else self.LINE_PITCH)))

    def fit_cell(self, cell) -> None:
        """Take the character cell the text is printed in, which says how far
        apart its lines are."""
        self.bitmap = cell.is_bitmap

    def line_limit(self, pitch: int) -> int:
        """Every line that starts inside it, `pitch` dots apart - the last
        cut off at its height."""
        return -(-self.height // max(1, pitch))

    def depth(self, lines: int, pitch: int) -> int:
        """Its own height, however many lines it holds."""
        return self.height

    def needs(self, lines: int, pitch: int, font_height: int) -> int:
        """Dots down it `lines` lines need to print whole: the last needs
        only its own height, the rest of its pitch being the gap to a line
        that is not there."""
        return (lines - 1) * pitch + font_height

    def scale(self, run: float, stack: float) -> None:
        """Scale by `run` along the lines and `stack` across them."""
        self.width = max(1, int(round(self.width * run)))
        self.height = max(1, int(round(self.height * stack)))

    @staticmethod
    def words(paragraph: str) -> list:
        """The words a line may break between: at a space only, so a
        no-break space holds its words together. Every space is its own, a
        run of them kept as written inside a line, as a printer kept the two
        either side of an escape it dropped - so an empty word is a space
        more, which the wrap drops where a line breaks.
        """
        return paragraph.split(' ')

    @classmethod
    def printed(cls, text: str) -> str:
        """The field data as it prints: <<> as <, any other <...> as
        nothing, and no soft hyphens."""
        return re.sub(r'<([^<>]*|<)>',
                      lambda escape: '<' if escape.group(1) == '<' else '',
                      text).replace(cls.SOFT_HYPHEN, '')

    @classmethod
    def paragraphs(cls, text: str, soft: str = '') -> list:
        """The one piece a ^TB's data is, as nothing in it breaks a line or a
        word, whatever `soft` a ^FB would have in it."""
        return [cls.printed(text)]

    def to_zpl(self, orientation: Optional[str] = None) -> str:
        """^TB, with the field's turn, since it has one of its own."""
        return f"^TB{orientation or 'N'},{self.width},{self.height}"

    def __eq__(self, other):
        # Not `bitmap`, which is the field's font and not the ^TB's own
        return (isinstance(other, TextBlock)
                and (self.width, self.height, self.justification)
                == (other.width, other.height, other.justification))

    def __repr__(self):
        return f"TextBlock({self.width},{self.height},{self.justification})"


def _comment_lines(comments) -> str:
    """The author's ^FX comments, one to a line. The text holds no caret -
    parser.canonicalise turned any into a space - so it needs no encoding."""
    return ''.join(f"^FX{text}\n" for text in comments)


def _trimmed_options(given, defaults) -> str:
    """Optional parameters as ",a,b", trimmed after the last one that is not
    its position's default - so an element written with ZPL's defaults is
    written without them."""
    keep = 0
    for index, value in enumerate(given):
        if value != defaults[index]:
            keep = index + 1
    return ''.join(f",{value}" for value in given[:keep])


# What a follower's `leader` is when no field comes before it, and its pen
# starts at the label's corner
LABEL_HOME = 0
_element_keys = itertools.count(LABEL_HOME + 1)


def element_key(element) -> int:
    """The element's identity for a follower's `leader`, given on first ask."""
    if element.key is None:
        element.key = next(_element_keys)
    return element.key


def _copy_element(element):
    """A copy of one element that a later edit cannot reach back through.

    Shallow, except for a text element's field block: that is an object rather
    than a scalar, and a drag resizes it in place, so sharing one between
    snapshots would rewrite every undo entry on the stack.
    """
    clone = copy.copy(element)
    block = getattr(clone, 'block', None)
    if block is not None:
        clone.block = block.copy()
    return clone


# The resident font new text is in, and text goes back to when its own is taken
# away
NEW_TEXT_FONT = 'F'


class TextElement(DesignElement):
    """Text element for the designer."""

    data_attribute = 'text'

    # Lines a block gets when wrapping is first switched on. The text is not
    # wrapping yet at that width, so this is only how much room it has to grow
    # into before the printer starts dropping lines.
    DEFAULT_MAX_LINES = 4

    # ^FP's directions, and the most extra dots it will put between characters
    DIRECTIONS = ('H', 'V', 'R')
    MAX_CHAR_GAP = 9999

    # The Font Height and Font Width rows: up to ^A's 32000. The minimum is
    # 8, under ^A's 10, so that no label which opens today is refused one of
    # its own sizes. A bitmap font rounds whatever is asked to its cell's
    # whole magnifications, 1 to 10, so a size past ten cells prints as ten.
    MIN_FONT_SIZE, MAX_FONT_SIZE = 8, 32000

    def __init__(self, x: int = 50, y: int = 50, text: str = "Label",
                 font_height: int = 26, font_width: int = 26,
                 font_code: str = NEW_TEXT_FONT, orientation: str = 'N',
                 field_number=None, field_prompt=None,
                 serial_start=None, serial_increment=None,
                 serial_leading_zero=False,
                 clock_format=False, clock_chars=None,
                 serial_field_raw=None, hex_indicator=None,
                 variable_data=False, direction: str = 'H',
                 char_gap: int = 0):
        self.x = x
        self.y = y
        self.text = text
        # ^FN: this field's data comes from the printer at print time, and
        # `text` holds only a literal the file actually gave. Keeping the
        # placeholder out of `text` is what stops a prompt being written back
        # as if it were data.
        self.field_number = field_number
        self.field_prompt = field_prompt
        # ^SN, ^FC, ^SF: the other ways a printer supplies this field's value
        # instead of the design - see DesignElement for what each one means.
        self.serial_start = serial_start
        self.serial_increment = serial_increment
        self.serial_leading_zero = serial_leading_zero
        self.clock_format = clock_format
        self.clock_chars = clock_chars
        self.serial_field_raw = serial_field_raw
        self.hex_indicator = hex_indicator
        self.variable_data = variable_data
        self.font_height = font_height
        self.font_width = font_width
        self.width = len(text) * font_width
        self.height = font_height
        self.element_type = 'text'
        self.font_path: Optional[str] = None
        self.font_family: Optional[str] = None
        self.printer_font_name: Optional[str] = None
        # ^A@'s path is d:f.x - drive, font name, extension - and a file that
        # named one is written back naming the same one. None means this
        # app's own font, which it uploads to E: as a .TTF; it does not mean
        # E:, since ZPL's own default drive for an omitted d is R:.
        self.printer_font_spec: Optional[str] = None
        # Built-in font designator: 'F' is what this designer has always
        # written, '0' the scalable font most other tools reach for.
        self.font_code = font_code
        # ^A's orientation, the letter before the sizes. `width` and `height`
        # are the element's footprint, transposed at a quarter turn, so the
        # shared geometry only ever sees an axis-aligned box - which is why
        # rotating text needs nothing from hit-testing or dragging.
        self.orientation = (orientation or 'N').upper()
        # ^FB or ^TB, when the text is a wrapped block rather than a single
        # line
        self.block = None
        # ^FP: which way the characters run inside the field's own frame -
        # left to right, top to bottom or right to left - and how many extra
        # dots go between them. The frame is then turned by `orientation` as
        # any text's is, which is all the manual's charts need of the two.
        self.direction = (direction or 'H').upper()
        if self.direction not in self.DIRECTIONS:
            self.direction = 'H'
        self.char_gap = max(0, min(int(char_gap or 0), self.MAX_CHAR_GAP))
        # Lock Ratio: the width is whatever "the standard matrix for that
        # font" gives the height (^A), so the characters keep the font's own
        # shape through every change of size. ZPL says it by leaving the
        # width out of the ^A, which is how it is written and read back.
        self.ratio_locked = False
        # The first and last characters' advances, in dots, which is what a
        # right to left field's ^FO is measured from (geometry.field_anchor).
        # Kept by Document.sync_text_width alongside the box, for the same
        # reason the box is: nothing else knows the font.
        self.ends = (0, 0)
        # Where the printer's own frame for the field lies against that box
        # (geometry.Placing), kept the same way; None until it is measured.
        self.placing = None

    def _measure(self, font_path: str, text=None) -> float:
        """Advance width of the text at em = font_height, or 0 if unmeasurable.

        `text` overrides the literal, so a ^FN placeholder is measured by what
        the canvas actually draws for it. Measuring the empty literal instead
        gave a one-dot box under a visible placeholder, which could not be
        clicked on the element it belonged to.
        """
        from . import textraster
        shown = self.text if text is None else text
        try:
            font = textraster.open_face(font_path, self.font_height)
            draw = PILImageDraw.Draw(PILImage.new('RGBA', (1, 1)))
            return textraster.advance(draw, shown or " ", font)
        except Exception:
            return 0.0

    def face(self, default_font_path: Optional[str] = None) -> Optional[str]:
        """The font file this field is measured and drawn in, or None for
        none: its own, else the document's - with either it is written ^A@ -
        else, sent as ^A0, the face that draws font 0 (fonts.resident_face) -
        or, sent as an ^A@ whose font is not installed here, the stand-in for
        that (fonts.missing_face).

        The one spelling of that rule, which every measure and every drawing
        path asks rather than choosing a face for itself. A stand-in is
        never put in font_path: that is a font this app uploads and reports
        missing, and font 0 is already in the printer.
        """
        return (self.font_path or default_font_path
                or zpl_fonts.resident_face(self.font_code)
                or (zpl_fonts.missing_face() if self.font_code == '@'
                    else None))

    def cell(self, default_font_path: Optional[str] = None,
             dpi: int = zpl_fonts.DEFAULT_DPI) -> TextCell:
        """The character cell this field prints in - see TextCell.

        A resident bitmap font only applies with no font file, since a field
        with one writes ^A@: the same test that used to fall back to the
        fixed-width estimate, which drew ^AFN,36,20 as 20 dots a character at
        36 tall where the printer prints 26 x 26 cells 32 dots apart.

        ^FP's gap follows every character but a space, as printed - except
        down a column, where the space is only as deep as it is wide
        (textraster.layout), and in a scalable font's ^TB.
        """
        code = self._matrix_code(default_font_path)
        fixed = zpl_fonts.fixed_size(code, self.font_height, self.font_width)
        if fixed is not None:
            return self._fixed_cell(fixed)
        bitmap = zpl_fonts.bitmap_cell(code, self.font_height,
                                       self.font_width, dpi)
        if bitmap is None:
            every = self.block is not None and self.block.cuts_off
            return TextCell(self.font_height, self.font_width,
                            Gap(self.char_gap, self.char_gap if every else 0),
                            Gap(self.char_gap), None)
        gap = self.char_gap + bitmap.gap
        return TextCell(bitmap.height, bitmap.width, Gap(gap, bitmap.gap),
                        Gap(self.char_gap, gap), bitmap.baseline)

    def _fixed_cell(self, fixed) -> TextCell:
        """cell() for one of fonts P to V, printing as `fixed`.

        In a ^FB it is font 0 at that size, line for line (_as_font0). A
        ^TB's lines are the font's own magnified height apart, and start down
        at its own baseline only where an ^FO places the block upright or at
        B, at font 0's everywhere else.
        """
        gap = self.char_gap
        if self.block is None:
            return TextCell(fixed.frame, fixed.width, Gap(gap), Gap(gap),
                            fixed.baseline, (fixed[:2],))
        if not self.block.cuts_off:
            return self._as_font0(fixed)
        from . import textraster
        down, _across = zpl_fonts.magnified(self.font_code, self.font_height,
                                            self.font_width)
        own = self.typeset is None and (self.orientation or 'N') in ('N', 'B')
        return TextCell(down, fixed.width, Gap(gap, gap), Gap(gap),
                        fixed.baseline if own
                        else textraster.baseline_offset(fixed.height),
                        (fixed[:2],))

    def _as_font0(self, fixed) -> TextCell:
        """The cell of font 0 at the size one of fonts P to V is there.

        Its letters have been through the rounding again: ^AP,60, three times
        P's 20, is 49 dots, and those are rounded to twice it, so the lines
        are 49 apart and wrap as 49 wide with letters 34 high. And every line
        is rounded once more than the one before, until it makes no
        difference: ten times P is 129, 97, 81, 64, 49 and then 34 high.
        """
        sizes = [fixed[:2]]
        while len(sizes) < 2 or sizes[-1] != sizes[-2]:
            sizes.append(zpl_fonts.fixed_size(self.font_code, *sizes[-1])[:2])
        return TextCell(fixed.height, fixed.width, Gap(self.char_gap, 0),
                        Gap(self.char_gap), None, tuple(sizes[1:]))

    def _matrix_code(self, default_font_path: Optional[str]) -> Optional[str]:
        """The font whose standard matrix this field's sizes go by, or None
        for a field with a font file, since that is written ^A@."""
        return (None if self.font_path or default_font_path
                else self.font_code)

    def natural_width(self, height: Optional[int] = None,
                      default_font_path: Optional[str] = None,
                      dpi: int = zpl_fonts.DEFAULT_DPI) -> int:
        """The width an ^A that gives only `height` (this field's own when
        None) prints at: the font's cell at the same magnification as the
        height for a font with a matrix, the height itself for a scalable
        one."""
        if height is None:
            height = self.font_height
        return zpl_fonts.other_size(self._matrix_code(default_font_path),
                                    height=height, dpi=dpi)[1]

    def natural_height(self, width: int,
                       default_font_path: Optional[str] = None,
                       dpi: int = zpl_fonts.DEFAULT_DPI) -> int:
        """The height whose natural_width is `width`, or for a font with a
        matrix the magnification nearest it."""
        return zpl_fonts.other_size(self._matrix_code(default_font_path),
                                    width=width, dpi=dpi)[0]

    def set_font_size(self, height: int, width: int, by: str = 'height',
                      default_font_path: Optional[str] = None,
                      dpi: int = zpl_fonts.DEFAULT_DPI) -> None:
        """Take a Font Height and Font Width as an editor gives them.

        Unlocked, both are taken as they are. Locked, the one `by` names -
        'height' or 'width', whichever the user changed - decides the other,
        and the width is then the height's natural one: a font with a matrix only
        prints whole magnifications of it, so a width typed between two is the
        nearest of them.
        """
        if not self.ratio_locked:
            self.font_height, self.font_width = height, width
            return
        if by == 'width':
            height = self.natural_height(width, default_font_path, dpi)
        self.font_height = height
        self.font_width = self.natural_width(height, default_font_path, dpi)

    def in_font0(self, default_font_path: Optional[str] = None) -> bool:
        """Whether this field prints in the printer's own font 0 - or fonts P
        to V, which are its letters - whose widths are known a character at a
        time (font0), whatever face draws it."""
        return isinstance(self.face(default_font_path), zpl_fonts.ResidentFace)

    def by_character(self, default_font_path: Optional[str] = None,
                     dpi: int = zpl_fonts.DEFAULT_DPI) -> bool:
        """Whether this field is laid out a character at a time: any ^FP
        direction but H, any gap between characters - which every bitmap
        font has - or font 0, and not only the whole string at once."""
        return (self.direction != 'H'
                or bool(self.cell(default_font_path, dpi).row_gap)
                or self.in_font0(default_font_path))

    def character_layout(self, default_font_path: Optional[str] = None,
                         dpi: int = zpl_fonts.DEFAULT_DPI, text=None):
        """(places, size, ends, measure, cell): where each character goes, in
        the field's own upright frame, from the one layout every drawing path
        and the box read (textraster.layout), and the measure and cell it was
        laid out with."""
        from . import textraster
        shown = self.text if text is None else text
        if not shown and self.in_font0(default_font_path):
            shown = " "         # a box to click on, as printed_width() gives
        cell = self.cell(default_font_path, dpi)
        gap = cell.spacing(self.direction)
        measure, _font = textraster.measurer(
            self.face(default_font_path), cell.height, cell.width, gap)
        places, size, ends = textraster.layout(shown, measure, self.direction,
                                               gap, cell.height, cell.row)
        return places, size, ends, measure, cell

    def baseline(self, default_font_path: Optional[str] = None,
                 dpi: int = zpl_fonts.DEFAULT_DPI) -> int:
        """Dots from the field's top down to its first baseline: its font's
        own, or 3/4 of a scalable font's height."""
        from . import textraster
        return textraster.cell_baseline(self.cell(default_font_path, dpi))

    def typeset_line(self, default_font_path: Optional[str] = None,
                     dpi: int = zpl_fonts.DEFAULT_DPI) -> int:
        """Dots from the field's top down to the line an ^FT names."""
        run, stack = geometry.frame_size(self)
        return self.placed_in(self.cell(default_font_path, dpi), run,
                              stack).line

    def placed_in(self, cell: TextCell, run: int, stack: int, text=None):
        """The geometry.Placing of this field in characters of `cell`, `run`
        by `stack` dots in its own upright frame, showing `text` where that is
        not its own.

        Read off a 203 dpi printer, upright and at every turn. ^FO names a
        corner of a frame that holds the gap after a bitmap font's last
        character as well as those between, and ^FP's after any font's; and
        that in font 0, and fonts P to V, is a dot short of the box along it
        and down it. A column's, and a right to left line's, is as wide as the
        font whatever is in it. A ^FB's is as deep as every line it has room
        for, printed or not, so ^FT names the last of those lines - "from
        bottom to top", as the manual has a block grow - and a ^TB's stands on
        its bottom edge.
        """
        from . import textraster
        bitmap = cell.is_bitmap
        short = 0 if bitmap else -1
        line = textraster.cell_baseline(cell)
        block = self.block
        if block is not None and block.cuts_off:
            return geometry.Placing(
                block.height, (short + 1, short), (block.width, 0), bitmap,
                (short, block.height), cell)
        if block is not None:
            pitch = block.pitch(cell.height)
            rise = (block.max_lines - 1) * pitch
            return geometry.Placing(
                line + rise, (short, rise + cell.height - stack + short),
                (block.width, 0), bitmap, (short - block.line_spacing, rise),
                cell)
        gap = cell.spacing(self.direction)
        if self.direction == 'V':
            over = (cell.width - run + short, gap + short)
            pen = (0, stack - cell.height)
        elif self.direction == 'R':
            over = (cell.width - self.ends[0] + short, short)
            pen = (self.ends[0] - run, 0)
        else:
            shown = self.text if text is None else text
            gap = textraster.after((shown or '')[-1:], gap)
            over = (gap + short, short)
            pen = (run + gap, 0)
        return geometry.Placing(line, over, pen, bitmap, cell=cell)

    def _within_reach(self) -> 'TextElement':
        """This field, or a copy that prints the same whose ^FO or ^FT is not
        off the label.

        Turned, the frame a printer places it by can start before the
        characters do, so a field near the edge may have no ^FO that puts it
        there. A block does when it has room for lines that are not in it,
        which are left out; and an ^FT names a point among the characters.
        """
        if self.placing is None or min(geometry.typeset_point(self)) >= 0:
            return self
        near = copy.copy(self)
        run, stack = geometry.frame_size(self)
        cell = self.placing.cell
        if self.block is not None and not self.block.cuts_off:
            near.block = self.block.copy()
            near.block.max_lines = min(
                near.block.max_lines,
                near.block.lines_in(stack, near.block.pitch(cell.height)))
            near.placing = near.placed_in(cell, run, stack)
            if near.typeset is not None:
                near.typeset = near.placing.line
        if (near.typeset is None and near.justify != geometry.JUSTIFY_RIGHT
                and min(geometry.typeset_point(near)) < 0):
            near.typeset = near.placing.line
        return near

    def printed_width(self, default_font_path: Optional[str] = None,
                      text=None, dpi: int = zpl_fonts.DEFAULT_DPI) -> int:
        """Width in dots this text will actually occupy on the printer, along
        its row.

        ^A@ selects a downloaded TrueType, which is proportional - every glyph
        has its own advance - so the string has to be measured. Assuming fixed
        width there is what made "IIII" print far narrower and "WWWW" far
        wider than the designer showed. ^A0 with no font file is the sum of
        font 0's own character widths, read off a printer (font0). A resident
        bitmap font is a row of its magnified cells with its own gap between
        them.
        """
        shown = self.text if text is None else text
        font_path = self.face(default_font_path)
        cell = self.cell(default_font_path, dpi)
        in_font0 = self.in_font0(default_font_path)
        if cell.row_gap or in_font0:
            # A gap goes between characters, so they are measured one at a
            # time, as the printer places them - the same arithmetic the
            # layout they are drawn from does. Font 0's widths are only known
            # a character at a time.
            from . import textraster
            measure, _font = textraster.measurer(
                font_path, cell.height, cell.width, cell.row_gap)
            return max(1, round(measure(shown or (" " if in_font0 else ""))))
        natural = self._measure(font_path, shown) if font_path else 0.0
        if natural <= 0:
            return max(1, len(shown) * self.font_width)
        # The printer scales the em square to font_width x font_height, so an
        # advance measured at font_height scales by font_width / font_height.
        return max(1, round(natural * self.font_width / max(1, self.font_height)))

    def font_width_for(self, target_width: int,
                       default_font_path: Optional[str] = None,
                       text=None, dpi: int = zpl_fonts.DEFAULT_DPI) -> int:
        """The font_width that makes this text print target_width dots wide.

        Top to bottom (^FPV) the width is the column's, which is its widest
        character; with a gap it is the characters' and the gaps between
        them, and only the characters scale with the font. A bitmap font, or
        one of fonts P to V, can only be a whole number of its base width, and
        font 0 rounds every character to a dot, so for those the nearest is
        chosen.
        """
        shown = self.text if text is None else text
        font_path = self.face(default_font_path)
        matrix = zpl_fonts.matrix(self._matrix_code(default_font_path), dpi)
        if matrix is not None:
            return self._matrix_width_for(target_width, shown, matrix[1], dpi)
        if self.in_font0(default_font_path):
            return self._font0_width_for(
                target_width, shown, font_path,
                self.cell(default_font_path, dpi).row_gap)
        if self.direction == 'V' or self.char_gap:
            from . import textraster
            pieces = textraster.clusters(shown) or [" "]
            if self.direction == 'V':
                natural = max(self._measure(font_path, piece)
                              for piece in pieces) if font_path else 0.0
                count = max(len(piece) for piece in pieces)
            else:
                target_width -= textraster.gaps(
                    pieces, self.cell(default_font_path, dpi).row_gap)
                natural = sum(self._measure(font_path, piece)
                              for piece in pieces) if font_path else 0.0
                count = len(shown)
            if natural <= 0:
                return max(1, round(target_width / max(1, count)))
            return max(1, round(target_width * max(1, self.font_height) / natural))
        natural = self._measure(font_path, shown) if font_path else 0.0
        if natural <= 0:
            # An empty literal - a ^FN placeholder has one - would divide by a
            # clamped 1 and ask for a font as wide as the whole box.
            return max(1, round(target_width / max(1, len(shown))))
        return max(1, round(target_width * max(1, self.font_height) / natural))

    def font_height_for(self, target_height: int,
                        default_font_path: Optional[str] = None,
                        text=None, dpi: int = zpl_fonts.DEFAULT_DPI) -> int:
        """The font_height that stacks this text (^FPV) target_height dots
        deep at the font width it has: a row each but for its spaces, which
        are as deep as they are wide."""
        from . import textraster
        shown = self.text if text is None else text
        pieces = textraster.clusters(shown) or [" "]
        cell = self.cell(default_font_path, dpi)
        measure, _font = textraster.measurer(
            self.face(default_font_path), cell.height, cell.width)
        spaces = pieces[1:].count(' ')
        rows = len(pieces) - spaces
        left = (target_height - (rows - 1) * cell.column_gap
                - spaces * (measure(' ') + cell.column_gap.after_space))
        code = self._matrix_code(default_font_path)
        if zpl_fonts.fixed_size(code, 1, 1) is not None:
            # Its rows are closer together than the height it is asked for in
            base = zpl_fonts.matrix(code, dpi)[0]

            def stack(times):
                size = zpl_fonts.fixed_size(code, base * times, 1)
                return (rows - 1) * size.height + size.frame

            return base * min(range(1, zpl_fonts.MAX_MAGNIFICATION + 1),
                              key=lambda times: abs(stack(times) - left))
        return max(1, int(round(left / rows)))

    def _font0_width_for(self, target_width: int, shown: str,
                         font_path: str, gap: Gap) -> int:
        """The font width whose font 0 characters, each a whole number of
        dots, come nearest `target_width` - and of those that tie, the one
        nearest where they would without the rounding."""
        from . import textraster
        pieces = textraster.clusters(shown) or [" "]
        vertical = self.direction == 'V'
        if not vertical:
            target_width -= textraster.gaps(pieces, gap)

        def run(font_width):
            measure, _font = textraster.measurer(font_path, self.font_height,
                                                 font_width)
            widths = [measure(piece) for piece in pieces]
            return max(widths) if vertical else sum(widths)

        # Wide enough that rounding to the dot is lost in it
        wide = 10000
        natural = run(wide)
        if natural <= 0:
            return max(1, round(target_width / len(pieces)))
        guess = target_width * wide / natural
        # Half a dot a character either way moves the width no further than
        # this, the narrowest character being 5/54 of it
        near = range(max(1, int(guess) - 6), max(1, int(guess) + 7) + 1)
        return min(near, key=lambda width: (abs(run(width) - target_width),
                                            abs(width - guess)))

    def _matrix_width_for(self, target_width: int, shown: str, base: int,
                          dpi: int) -> int:
        """The `base` width of this font's matrix times whichever
        magnification lays `shown` out nearest `target_width` - a column's
        width top to bottom, a row's otherwise. The smaller wins a tie."""
        from . import textraster
        pieces = textraster.clusters(shown) or [" "]
        sized = copy.copy(self)
        best = None
        for times in range(1, zpl_fonts.MAX_MAGNIFICATION + 1):
            sized.font_width = base * times
            cell = sized.cell(None, dpi)
            measure, _font = textraster.measurer(
                sized.face(None), cell.height, cell.width)
            if self.direction == 'V':
                run = max(measure(piece) for piece in pieces)
            else:
                run = measure(shown) + textraster.gaps(pieces, cell.row_gap)
            miss = abs(run - target_width)
            if best is None or miss < best[0]:
                best = (miss, base * times)
        return best[1]

    def rotated(self) -> bool:
        """Whether the text runs down or up the label rather than across it."""
        return self.orientation in ('R', 'B')

    def default_block(self, default_font_path: Optional[str] = None,
                      dpi: int = zpl_fonts.DEFAULT_DPI,
                      block: Optional['FieldBlock'] = None) -> 'FieldBlock':
        """A block that wraps this text where it already ends.

        Switching wrapping on should not move anything: the width is what the
        longest line prints at now, so what the user sees first is the text
        unchanged, ready to be narrowed. `block` is a ^FB the text has been
        written for already without being in one yet, where it has.
        """
        from . import textraster
        cell = self.cell(default_font_path, dpi)
        measure, _font = textraster.measurer(
            self.face(default_font_path), cell.height, cell.width,
            cell.row_gap)
        lines = textraster.to_editor(self.own_data(),
                                     block or self.block).split("\n")
        widest = max((textraster.line_need(line, measure, cell.row_gap)
                      for line in lines), default=0)
        # Rounded up, not to nearest: a block a fraction of a dot narrower than
        # the line it was measured from would wrap that line immediately.
        return FieldBlock(max(1, int(widest) + 1),
                          max(self.DEFAULT_MAX_LINES, len(lines)))

    def set_text_block(self, width: int, height: int,
                       justification: str) -> None:
        """Wrap the text into a ^TB, its lines aligned `justification`.

        That is the field's own z, which the element holds, so the block
        takes it from there: right makes the field right justified, and
        left makes a right justified one left - leaving a left or auto one
        as the file wrote it. That moves nothing by itself, since the box
        is held by its left edge whatever names it; it changes which edge
        the ^FO names, and so which one a change of size keeps still
        (Document.sync_text_width).
        """
        if justification == 'R':
            self.justify = geometry.JUSTIFY_RIGHT
        elif self.justify == geometry.JUSTIFY_RIGHT:
            self.justify = geometry.JUSTIFY_LEFT
        self.block = TextBlock(width, height).for_field(self.justify)

    def default_text_block(self, default_font_path: Optional[str] = None,
                           dpi: int = zpl_fonts.DEFAULT_DPI) -> 'TextBlock':
        """A ^TB block that holds this text as it is drawn now.

        As wide as the ^FB it wraps in, or as default_block when it has
        none, and as tall as the lines the text takes at that width in a
        ^TB - which breaks no line at \\&, so its breaks are joined - so
        switching to a ^TB drops no line. Any shorter would cut lines off,
        since a ^TB's height is fixed rather than following its text.
        """
        from . import textraster
        wrap = (self.block if isinstance(self.block, FieldBlock)
                else self.default_block(default_font_path, dpi))
        unbounded = TextBlock(wrap.width, 1 << 20)
        wrapped = copy.copy(self)
        wrapped.block = unbounded
        cell = wrapped.cell(default_font_path, dpi)
        unbounded.fit_cell(cell)
        lines = textraster.wrap(textraster.join_lines(self.own_data(),
                                                      self.block),
                                self.face(default_font_path), cell.height,
                                cell.width, unbounded, cell.row_gap)
        return TextBlock(wrap.width,
                         max(1, len(lines)) * unbounded.pitch(cell.height))

    def to_zpl(self, printer_font_name: Optional[str] = None,
               offset=(0, 0),
               font_device: str = zpl_fonts.DEFAULT_FONT_DEVICE) -> str:
        """Convert to ZPL commands."""
        placed = self._within_reach()
        effective_font = self.printer_font_name or printer_font_name
        turn = self.orientation or 'N'
        zpl = placed.origin_zpl(offset)
        # Locked, the width is left for the font's standard matrix to give
        # the height: "If you specify only the height or width value, the
        # standard matrix for that font automatically determines the other
        # value." That is the width the element holds (natural_width), and
        # reading it back is what locks the field again.
        width = "" if self.ratio_locked else self.font_width
        if effective_font:
            # The path the file named, when it named one. Only the font name
            # used to be read back, so a font on another drive, or a .FNT or
            # .TTE rather than a .TTF, was rewritten into a different object
            # - silently, and then saved. Guarded on this element having a
            # font of its own: the path belongs to that name, not to the
            # document-wide font this falls back to, which goes wherever
            # font_device says (Document.font_device, the Font memory
            # setting).
            path = (self.printer_font_spec if self.printer_font_name
                    else None) or f"{font_device}:{effective_font}.TTF"
            zpl += f"^A@{turn},{self.font_height},{width},{path}\n"
        elif self.ratio_locked:
            zpl += f"^A{self.font_code}{turn},{self.font_height}\n"
        else:
            zpl += f"^A{self.font_code}{turn},{self.font_height},{self.font_width}\n"
        if self.block is not None:
            zpl += placed.block.to_zpl(turn) + "\n"
        zpl += self.parameter_zpl()
        # ^FR immediately before the data it reverses, not right after ^FO -
        # the working convention, and the one place this differed from it.
        zpl += self.reverse_zpl()
        zpl += self.data_zpl()
        return zpl

    def _sendable(self, text: str) -> str:
        """In a ^FB, without what in its data can stop a printer
        (fields.without_unfinished_code)."""
        if not isinstance(self.block, FieldBlock):
            return text
        return zpl_fields.without_unfinished_code(text, self.hex_indicator)

    def prints_backslash(self) -> bool:
        """Whether a backslash is in this field, and what
        fields.keep_characters puts round it would have it print as one. It
        would not in a serial number or in the clock's text, which have a cent
        sign whatever is done, nor with anything outside ASCII beside it. A
        ^FB has \\\\ for one, and drops one before anything else."""
        if self.serial_increment is not None or self.clock_format:
            return False
        shown = zpl_fields.decode_hex(self.data_literal(), self.hex_indicator)
        if isinstance(self.block, FieldBlock):
            shown = ''.join(self.block.paragraphs(shown))
        return '\\' in shown and shown.isascii()

    def parameter_zpl(self) -> str:
        """^FP, or nothing for ZPL's own default of left to right with no gap
        - so a label that never used it is written exactly as it always was."""
        options = _trimmed_options((self.direction, self.char_gap), ('H', 0))
        return f"^FP{options[1:]}\n" if options else ""


class FrameElement(DesignElement):
    """Frame element for the designer.

    ^GB carries a colour and a corner rounding after the thickness. Dropping
    them turned a white box black and squared off every rounded corner, without
    saying so.
    """

    # ZPL's defaults for the parameters after the thickness, in order. A frame
    # written with these is written without them, so a label this designer
    # created serialises exactly as it always did.
    DEFAULTS = ('B', 0)
    COLOURS = ('B', 'W')
    MAX_ROUNDING = 8
    # ^GB's own range for a side, "value of t to 32000": the thickness is
    # held to fit the sides rather than the sides to fit it.
    MIN_SIDE, MAX_SIDE = 1, 32000

    def __init__(self, x: int = 100, y: int = 100, width: int = 200,
                 height: int = 150, thickness: int = 2,
                 colour: str = 'B', rounding: int = 0):
        self.x = x
        self.y = y
        self.width = width
        self.height = height
        self.thickness = thickness
        self.colour = (colour or 'B').upper()
        if self.colour not in self.COLOURS:
            self.colour = 'B'
        self.rounding = max(0, min(int(rounding or 0), self.MAX_ROUNDING))
        self.element_type = 'frame'

    @staticmethod
    def thickness_limit(width: int, height: int) -> int:
        """Thickest useful border for a box this size: half the shorter side,
        rounded up, where the border meets in the middle and fills solid.
        Rounded up, not down, so a side of an odd number of dots can be
        filled: ^GB400,3,3 is a solid 3 dot rule, and half of 3 rounded down
        would leave a white row through the middle of it."""
        return max(1, (min(width, height) + 1) // 2)

    def max_thickness(self) -> int:
        return self.thickness_limit(self.width, self.height)

    def corner_radius(self) -> float:
        """The corner radius in dots, from ^GB's 0-8 rounding index.

        8 is the most ZPL will round, which is half the shorter side - at which
        point the ends are semicircles.
        """
        if not self.rounding:
            return 0.0
        return (self.rounding / self.MAX_ROUNDING) * min(self.width, self.height) / 2

    def _options_zpl(self) -> str:
        """The colour and rounding, trimmed after the last non-default one."""
        return _trimmed_options((self.colour, self.rounding), self.DEFAULTS)

    def to_zpl(self, offset=(0, 0)) -> str:
        """Convert to ZPL commands."""
        return (self.origin_zpl(offset) + self.reverse_zpl() +
                f"^GB{self.width},{self.height},{self.thickness}"
                f"{self._options_zpl()}\n^FS\n")


class CircleElement(DesignElement):
    """A ^GC circle.

    The same shape as a ^GB square rounded by half its side, which is how both
    canvases and the preview draw it - through the frame's own drawing, so the
    colour, the fill once the border meets in the middle, and ^FR cannot be
    handled differently for the two. Its own class all the same, because a
    circle has one size where a box has two, and nothing may stretch it into
    an oval: ^GE is the command for that.

    `diameter` is what the element is; `width` and `height` are its box and
    are kept equal to it by sync_box(), the arrangement a barcode's box has
    with its metrics.
    """

    # ^GC's own range: "larger values are replaced with 4095"
    MIN_DIAMETER = 3
    MAX_DIAMETER = 4095
    COLOURS = FrameElement.COLOURS

    def __init__(self, x: int = 100, y: int = 100, diameter: int = 150,
                 thickness: int = 2, colour: str = 'B'):
        self.x = x
        self.y = y
        self.diameter = max(self.MIN_DIAMETER,
                            min(int(diameter), self.MAX_DIAMETER))
        self.thickness = max(1, int(thickness))
        self.colour = (colour or 'B').upper()
        if self.colour not in self.COLOURS:
            self.colour = 'B'
        self.element_type = 'circle'
        self.sync_box()

    def sync_box(self) -> None:
        """Make the box the circle's, after the diameter has changed."""
        self.width = self.height = self.diameter

    def fit(self, width: int, height: int) -> None:
        """Become the largest circle that fits a box of this size.

        What every clamp that treats the two sides separately comes back
        through, so a label shrunk narrower than a circle leaves a smaller
        circle rather than a box that claims to be an oval.
        """
        self.diameter = max(1, min(width, height))
        self.sync_box()
        self.thickness = max(1, min(self.thickness, self.max_thickness()))

    @staticmethod
    def thickness_limit(diameter: int) -> int:
        """Thickest useful border: the radius, rounded up so an odd diameter
        can be filled, where the circle is a solid disc."""
        return max(1, (diameter + 1) // 2)

    def max_thickness(self) -> int:
        return self.thickness_limit(self.diameter)

    def corner_radius(self) -> float:
        """Half the side, which is what makes the frame's drawing a circle."""
        return self.diameter / 2

    def to_zpl(self, offset=(0, 0)) -> str:
        """Convert to ZPL commands.

        The colour is written only when it is not black, as ^GB's is.
        """
        colour = '' if self.colour == 'B' else f",{self.colour}"
        return (self.origin_zpl(offset) + self.reverse_zpl() +
                f"^GC{self.diameter},{self.thickness}{colour}\n^FS\n")


class EllipseElement(DesignElement):
    """^GE - an ellipse filling its w x h box.

    A ^GC circle given two sizes, and a ^GB frame's border rule: the thickness
    is drawn inward from the outline, and once it reaches half the shorter side
    the ellipse is solid. Its own class rather than a kind of frame, since it
    has no rounding, and rather than a kind of circle, since nothing may stop
    it being an oval.
    """

    # ^GE's own range for each side: "3 to 4095 (larger values are replaced
    # with 4095)"
    MIN_SIDE = 3
    MAX_SIDE = 4095
    # ZPL's default for the colour, so an ellipse written with it is written
    # without it - as a frame's is.
    DEFAULTS = ('B',)
    COLOURS = FrameElement.COLOURS

    def __init__(self, x: int = 100, y: int = 100, width: int = 200,
                 height: int = 150, thickness: int = 2, colour: str = 'B'):
        self.x = x
        self.y = y
        self.width = width
        self.height = height
        self.thickness = thickness
        self.colour = (colour or 'B').upper()
        if self.colour not in self.COLOURS:
            self.colour = 'B'
        self.element_type = 'ellipse'

    @staticmethod
    def thickness_limit(width: int, height: int) -> int:
        """Thickest useful border: half the shorter side, rounded up as a
        frame's is, where the ellipse is solid."""
        return max(1, (min(width, height) + 1) // 2)

    def max_thickness(self) -> int:
        return self.thickness_limit(self.width, self.height)

    def to_zpl(self, offset=(0, 0)) -> str:
        """Convert to ZPL commands."""
        options = _trimmed_options((self.colour,), self.DEFAULTS)
        return (self.origin_zpl(offset) + self.reverse_zpl() +
                f"^GE{self.width},{self.height},{self.thickness}{options}\n^FS\n")


class DiagonalLineElement(DesignElement):
    """^GD - a straight line from one corner of its box to the opposite one.

    The thickness is measured across the label, not square to the line: each
    row of dots gets a run `thickness` long, so the ends are horizontal cuts.
    A shallow line is therefore thinner on paper than a steep one of the same
    thickness. The box holds the run's left end, and the run reaches past its
    right edge (geometry.diagonal_points).
    """

    # ^GD's own range for the box, "3 to 32000" on each side
    MIN_SIDE = 3
    MAX_SIDE = 32000
    # ZPL's defaults for the colour and the direction, in order, so a line
    # written with them is written without them - as a frame's are.
    DEFAULTS = ('B', 'R')
    COLOURS = FrameElement.COLOURS
    # R leans right, bottom-left to top-right (ZPL also spells it '/'); L
    # leans left, top-left to bottom-right ('\').
    DIRECTIONS = ('R', 'L')

    def __init__(self, x: int = 100, y: int = 100, width: int = 200,
                 height: int = 150, thickness: int = 4,
                 colour: str = 'B', direction: str = 'R'):
        self.x = x
        self.y = y
        self.width = width
        self.height = height
        self.thickness = thickness
        self.colour = (colour or 'B').upper()
        if self.colour not in self.COLOURS:
            self.colour = 'B'
        self.direction = (direction or 'R').upper()
        if self.direction not in self.DIRECTIONS:
            self.direction = 'R'
        self.element_type = 'diagonal'

    @staticmethod
    def thickness_limit(width: int) -> int:
        """The thickest an editor offers: as long a run as the box is wide."""
        return max(1, width)

    def max_thickness(self) -> int:
        return self.thickness_limit(self.width)

    def to_zpl(self, offset=(0, 0)) -> str:
        """Convert to ZPL commands."""
        options = _trimmed_options((self.colour, self.direction), self.DEFAULTS)
        return (self.origin_zpl(offset) + self.reverse_zpl() +
                f"^GD{self.width},{self.height},{self.thickness}{options}\n^FS\n")


class GraphicSymbolElement(DesignElement):
    """^GS - the registered trademark, copyright, trademark, UL and CSA marks.

    The symbol is chosen by the field data, A to E, so the data goes through
    the same ^FD/^FV/^FH/^FN writing every other field's does. `font_height`
    and `font_width` are ^GS's h and w, kept as written: each character prints
    in the GS font's 24 dot cell at the whole magnification they round to
    (graphic_symbols.cell), drawn by zplcore.graphic_symbols. Its own element
    rather than text in a font called GS, because ^GS is not an ^A - it has no
    font file, no ^FB, and nothing the font chooser could offer.

    `width` and `height` are the footprint, transposed at a quarter turn, as a
    text element's are - so the shared geometry only ever sees an upright box.
    """

    data_attribute = 'text'

    # ^GS's own range for h and w, "0 to 32000"; a symbol 0 dots high prints
    # nothing, so 1 is the least kept.
    MIN_SIZE = 1
    MAX_SIZE = 32000

    # A new symbol's h and w: the cell doubled, a size it prints at exactly.
    DEFAULT_SIZE = 2 * graphic_symbols.GRID

    def __init__(self, x: int = 50, y: int = 50, text: str = 'A',
                 font_height: int = DEFAULT_SIZE, font_width: int = DEFAULT_SIZE,
                 orientation: str = 'N',
                 field_number=None, field_prompt=None,
                 serial_start=None, serial_increment=None,
                 serial_leading_zero=False,
                 clock_format=False, clock_chars=None,
                 serial_field_raw=None, hex_indicator=None,
                 variable_data=False):
        self.x = x
        self.y = y
        self.text = text
        self.font_height = self._size(font_height)
        self.font_width = self._size(font_width)
        self.orientation = (orientation or 'N').upper()
        # The ways a printer supplies a field's value rather than the design,
        # carried so they round-trip - see DesignElement for each.
        self.field_number = field_number
        self.field_prompt = field_prompt
        self.serial_start = serial_start
        self.serial_increment = serial_increment
        self.serial_leading_zero = serial_leading_zero
        self.clock_format = clock_format
        self.clock_chars = clock_chars
        self.serial_field_raw = serial_field_raw
        self.hex_indicator = hex_indicator
        self.variable_data = variable_data
        self.element_type = 'graphic_symbol'
        self.width = self.height = 0
        self.sync_box()

    @classmethod
    def _size(cls, value) -> int:
        return max(cls.MIN_SIZE, min(int(value or 0), cls.MAX_SIZE))

    def rotated(self) -> bool:
        """Whether the symbols run down or up the label rather than across."""
        return self.orientation in ('R', 'B')

    def glyphs(self) -> str:
        """The letters the symbols are drawn from: the literal, with any ^FH
        escapes decoded, as the printer reads it."""
        return zpl_fields.decode_hex(self.data_literal(), self.hex_indicator)

    def run(self) -> int:
        """Dots along the symbols: a magnified cell per character, with the
        font's gap between them (graphic_symbols.run)."""
        return graphic_symbols.run(self.glyphs(), self.font_height,
                                   self.font_width)

    def baseline_offset(self) -> int:
        """Dots from the top down to the baseline an ^FT names."""
        return graphic_symbols.baseline_offset(self.font_height)

    def advance(self) -> int:
        """Dots the printer's pen moves on along the symbols, the gap after
        the last one included (graphic_symbols.advance)."""
        return graphic_symbols.advance(self.glyphs(), self.font_height,
                                       self.font_width)

    @property
    def placing(self):
        """The frame a printer places the symbols by (geometry.Placing): a
        bitmap font's, which holds the gap after the last one."""
        return geometry.Placing(self.baseline_offset(),
                                (self.advance() - self.run(), 0),
                                (self.advance(), 0), True)

    def sync_box(self) -> None:
        """Resize the footprint to the symbols it holds, turned as they are."""
        was = self.width
        run = self.run()
        stack = graphic_symbols.cell(self.font_height, self.font_width).height
        self.width, self.height = (stack, run) if self.rotated() else (run, stack)
        # A right justified field is pinned by its right edge, as text is in
        # Document.sync_text_width, so a symbol added to the data grows
        # leftward rather than moving the ^FO the file named.
        if self.justify == geometry.JUSTIFY_RIGHT and was:
            self.x = max(0, self.x - (self.width - was))

    def fit(self, width: int, height: int) -> None:
        """Take a box as the size the symbols are to be drawn at.

        The stack asks for h and the run, shared among the cells and the gaps
        between them, w - the two swapping at a quarter turn, as they do for
        text. Each takes the largest whole magnification of the cell that
        fits, from 1 to 10, written as that many cells' worth so the file
        names the size it prints at. The largest that fits, not the nearest,
        because every clamp that treats the two sides separately comes back
        through here too, and a box rounded up would run off the label.
        """
        run, stack = (height, width) if self.rotated() else (width, height)
        count = graphic_symbols.cells(self.glyphs())
        grid, gap = graphic_symbols.GRID, graphic_symbols.GAP
        self.font_height = grid * self._times(stack, grid)
        self.font_width = grid * self._times(run, count * grid + (count - 1) * gap)
        self.sync_box()

    @staticmethod
    def _times(room: int, per: int) -> int:
        """How many times `per` dots fit in `room`: 1 to 10."""
        return max(1, min(zpl_fonts.MAX_MAGNIFICATION, int(room) // per))

    def to_zpl(self, offset=(0, 0)) -> str:
        """Convert to ZPL commands. All three of ^GS's parameters are always
        written: an omitted h or w is whatever ^CF last set, which the parser
        has already folded in and a save does not write."""
        near = self
        if self.typeset is None and min(geometry.typeset_point(self)) < 0:
            # Turned, and nearer the edge than the gap after the last symbol
            near = copy.copy(self)
            near.typeset = self.baseline_offset()
        return (near.origin_zpl(offset) +
                f"^GS{self.orientation or 'N'},{self.font_height},{self.font_width}\n" +
                self.reverse_zpl() + self.data_zpl())


# What a barcode falls back to when nothing has given it a height: ZPL's own
# power-up default is 10 dots, which would make such a symbol a hairline.
# Recorded as a deviation in FUNCTIONAL_SPEC.md section 18.
DESIGNER_BAR_HEIGHT = 100


class BarcodeText(TextElement):
    """A run of a bar code's line of text, as the line of text it prints as:
    drawn by whatever draws a text field, from (x, y) in the bar code's own
    upright frame (BarcodeElement.text_pieces).

    It is in the font the bar code gives it and no other. A font set for the
    whole label is the text fields', which are written ^A@ with it.
    """

    def face(self, default_font_path: Optional[str] = None) -> Optional[str]:
        return super().face(None)

    def _matrix_code(self, default_font_path: Optional[str]) -> Optional[str]:
        return super()._matrix_code(None)

    def _fixed_cell(self, fixed) -> TextCell:
        """In fonts P to V a line is font 0's, as a ^FB's are."""
        return self._as_font0(fixed)


class BarcodeElement(DesignElement):
    """Barcode element for the designer, whichever symbology `symbology`
    names.

    Each symbology has its own encoder module (code128.py, code39.py, ...),
    matching this element's own job of holding what ^BC and its siblings
    carry by name rather than as a tail of strings, so the canvas can draw
    what each parameter will actually do. The parameters themselves differ
    per symbology - EAN-13 has no check-digit flag because its own is not
    optional, Code 39 spells its check digit before the height instead of
    after - so the shape of every command is read from one table,
    zplcore.symbology, that the parser and both editors read too.

    `bar_height` is the bars themselves. `width` and `height` are the
    element's footprint: the symbol plus the interpretation line, transposed
    when the barcode is rotated. The shared geometry only ever sees the
    footprint, which is why rotating one needs nothing from it.
    """

    # Kept as class attributes because the frontends and the tests reach for
    # them, but sourced from the one catalogue so they cannot drift from the
    # parser's idea of the same thing.
    SYMBOLOGIES = tuple(symbologies.SYMBOLOGIES)
    COMMANDS = {key: cmd[1:] for key, cmd in symbologies.COMMAND.items()}
    ORIENTATIONS = ('', 'N', 'R', 'I', 'B')
    MODES = ('N', 'U', 'A', 'D')

    # ^BY's wide-to-narrow ratio. Carried but not modelled for the
    # fixed-ratio symbologies - the manual is explicit that it "has no effect
    # on fixed-ratio bar codes" - and applied to the rest, whose own wide
    # elements are drawn at this many narrow modules, rounded to a whole one
    # the same way a module width itself always is (see `modules`).
    DEFAULT_RATIO = 3.0

    data_attribute = 'barcode_value'

    # Dots between the bars and the interpretation line's cell, under the bars
    # and over them. Read off a 203 dpi printer, which kept to both whatever
    # the font, its size, the module width and the symbology, but for the two
    # below.
    TEXT_GAP_BELOW, TEXT_GAP_ABOVE = 6, 8
    # Between a UPC or EAN's bars and the digits set among its guard bars, and
    # how far those reach past the rest
    TEXT_GAP_GUARDED, GUARD_DROP = 4, 13
    # Between the feet of the digits over a UPC/EAN extension and its bars
    TEXT_GAP_EXTENSION = 4
    # The font used for the interpretation line when the line is switched on
    # and the file named none
    DEFAULT_FONT = ('0', 20, 20)

    def __init__(self, x: int = 50, y: int = 200, height: int = 100,
                 barcode_value: str = "123456789", module_width: int = 2,
                 orientation: str = '', options: tuple = (),
                 font: Optional[tuple] = None,
                 ratio: float = DEFAULT_RATIO,
                 symbology: str = 'code128',
                 params: Optional[dict] = None,
                 total_height: Optional[int] = None,
                 field_number=None, field_prompt=None,
                 serial_start=None, serial_increment=None,
                 serial_leading_zero=False,
                 clock_format=False, clock_chars=None,
                 serial_field_raw=None, hex_indicator=None,
                 variable_data=False, dpi: int = zpl_fonts.DEFAULT_DPI,
                 origins=None):
        self.x = x
        self.y = y
        # ^FM's origins, one for each symbol of a series, as (dx, dy) from
        # this element's top-left - or None for a symbol ^FM excludes - or
        # None altogether for a field placed by ^FO or ^FT. Offsets rather
        # than label positions, so a drag, a nudge, a paste or a group move
        # carries the whole series without knowing it is one; sync_box keeps
        # the element's box round every symbol that prints.
        self.origins = tuple(origins) if origins else None
        # The head resolution this barcode is drawn for. Only a symbology
        # printed at a fixed physical size needs it - its size in dots is the
        # resolution's - and the document keeps it current (see
        # Document.sync_to_dpi).
        self.dpi = dpi
        self.bar_height = height
        self.barcode_value = barcode_value
        self.field_number = field_number
        self.field_prompt = field_prompt
        self.serial_start = serial_start
        self.serial_increment = serial_increment
        self.serial_leading_zero = serial_leading_zero
        self.clock_format = clock_format
        self.clock_chars = clock_chars
        self.serial_field_raw = serial_field_raw
        self.hex_indicator = hex_indicator
        self.variable_data = variable_data
        self.module_width = module_width
        self.ratio = float(ratio)
        self.orientation = orientation
        self.symbology = (symbology if symbology in symbologies.SYMBOLOGIES
                          else 'code128')
        # The ^BY height in force where this barcode was read, for the
        # symbologies whose own h is optional and whose size comes from the
        # whole symbol's height rather than one row of it. None until one is
        # needed, so a barcode that never asks carries nothing.
        self.total_height = total_height
        # The font a ^A before the barcode command selected, as
        # (code, height, width). It sets the interpretation line, so losing
        # it would change the label even though no text element uses it.
        self.font = tuple(font) if font else None
        # When that font is a downloaded one (code '@'): its printer name, the
        # path ^A@ gave it, written back as it came, and its file on this
        # machine if there is one. Named as TextElement names them, so what
        # asks an element for its font - the check before printing, the names
        # a new font may not take - is answered alike.
        self.printer_font_name: Optional[str] = None
        self.printer_font_spec: Optional[str] = None
        self.font_path: Optional[str] = None
        self.element_type = 'barcode'

        # The trailing options, by name, in the canonical (show, above,
        # check, mode) order every symbology's constructor call uses
        # regardless of how its own ZPL command spells them. Each missing
        # one falls back to *that position's* default - padding with the
        # defaults as a suffix would slide them along, so ^BC,100,N would
        # read as "no line, printed above". The UPC/EAN extension is the one
        # symbology whose own default for "above" is Y, not N.
        defaults = self.DEFAULTS
        given = list(options)
        show, above, check, mode = [
            given[i] if i < len(given) and given[i] != '' else defaults[i]
            for i in range(4)]
        self.show_text = str(show).upper() != 'N'
        self.text_above = str(above).upper() == 'Y'
        self.check_digit = str(check).upper() == 'Y'
        self.mode = str(mode).upper() if str(mode).upper() in self.MODES else 'N'
        if self.symbology in symbologies.NO_TEXT:
            # A symbology with no interpretation line has no f parameter to
            # switch one on with either. Leaving show_text at its own default
            # would draw the raw field data - a QR code's `MM,A` switches and
            # all - in a line under a symbol that never has one.
            self.show_text = self.text_above = False

        # Everything past the six parameters the whole family shares, held
        # by name the same way. An omitted one takes the symbology's own
        # default rather than a blank, so nothing downstream has to know
        # which parameters a file happened to spell.
        self._read_params(params or {})

        self.sync_box()

    def _read_params(self, given: dict) -> None:
        """The symbology's own parameters, read from their ZPL spellings."""
        for name, spec in symbologies.PARAMETERS.items():
            raw = given.get(name, '')
            setattr(self, name, spec.read(raw, self.symbology))

    @property
    def resizable(self) -> bool:
        """A MaxiCode is the size the printer fixes, and a TLC39 and an ^FM
        series are two or more symbols whose sizes come from the editor;
        everything else can be asked for another module width or height."""
        return (self.symbology not in symbologies.DRAWN_IN_DOTS
                and not self.in_series())

    def in_series(self) -> bool:
        """Whether ^FM places this barcode as a series of symbols."""
        return bool(self.origins) and self.symbology in symbologies.SERIES

    @property
    def DEFAULTS(self) -> tuple:
        """What an omitted f, g, e or m means for this symbology.

        A property rather than a value fixed at construction because both
        editors change `symbology` on the element in place: a barcode
        switched to the UPC/EAN extension, whose line prints above the bars
        by default, would otherwise go on being trimmed against the
        defaults of whatever it used to be.
        """
        return symbologies.flag_defaults(self.symbology)

    # --- what the printer will make of it -----------------------------------

    def _raw_value(self) -> str:
        """The field data, hex-decoded, before any symbology processing."""
        return self.printed_data()

    def loses_characters(self) -> bool:
        """Whether a printer would leave characters out of this one under
        ^CI28, which a QR code alone does (qr.loses_characters)."""
        return self.symbology == 'qr' and qr.loses_characters(
            self._raw_value())

    def line_has_backslash(self) -> bool:
        """Whether there is a backslash in the line of text, which only a
        Code 128's data can put there, and nothing outside ASCII in the data."""
        return (self.symbology == 'code128' and self.show_text
                and self._raw_value().isascii()
                and '\\' in self.text_line())

    def encoded_value(self) -> str:
        """The value as the interpretation line gives it, less any start and
        stop characters the line has round it (text_line).

        Usually the data the symbol carries, but not always: several
        symbologies carry a check digit whether or not one is asked for, and
        their own e parameter says whether to *print* it rather than whether
        to add it. The UPC/EAN family and Code 93 are the cases - a UPC-A
        with `check_digit` off still carries its twelfth digit, and a reader
        still returns it.
        """
        value = self._raw_value()
        symbology = self.symbology

        if symbology == 'code128':
            return code128.symbol(value, self.mode, self.check_digit)[1]
        if symbology == 'ean13':
            return ean13.normalize(value)
        if symbology == 'upcean_extension':
            return upcext.normalize(value)
        if symbology == 'ean8':
            return ean8.normalize(value)
        if symbology == 'upca':
            full = upca.normalize(value)
            return full if self.check_digit else full[:-1]
        if symbology == 'upce':
            try:
                full = upce.normalize(value)
            except ValueError:
                return value
            return full if self.check_digit else full[:-1]
        if symbology == 'code93':
            kept = code93.normalize(value)
            return kept + (code93.check_characters(kept) if self.check_digit else '')
        if symbology == 'codabar':
            return codabar.normalize(value)
        if symbology == 'code11':
            return code11.normalize(value, self._code11_count())
        if symbology == 'msi':
            full = msi.normalize(value, self.msi_check)
            if self.msi_show_check == 'Y':
                return full
            return full[:len(full) - len(msi.check_digits(
                ''.join(c for c in value if c.isdigit()), self.msi_check))]
        if symbology == 'plessey':
            kept = plessey.normalize(value)
            if not self.check_digit:
                return kept
            return kept + plessey.check_digits(kept)
        if symbology in ('industrial2of5', 'standard2of5'):
            return twoof5.normalize(value)
        if symbology == 'interleaved2of5':
            if self.check_digit:
                value += code128.ucc_check_digit(value)
            return i2of5.normalize(value)
        if symbology == 'databar':
            return databar.split(value)[0]      # there is no line to show it in
        if symbology in symbologies.POSTAL:
            return postal.normalize(self._raw_value(), self._postal_kind())
        if symbology == 'logmars':
            # LOGMARS is Code 39 with a check digit that is not optional and
            # lower case folded up, which is what the manual means by
            # "lowercase letters in the ^FD string are converted".
            value = code39.normalize(value)
            return value + code39.mod43_check_digit(value)
        if symbology == 'code39':
            value = code39.normalize(value)
            if self.check_digit:
                value += code39.mod43_check_digit(value)
        return value

    def _code11_count(self) -> int:
        """How many check characters Code 11 carries: one when ^B1's own e
        says Y, two when it says N - which is the manual's default, and the
        opposite way round from every other e in ZPL."""
        return 1 if self.code11_check == 'Y' else 2

    def symbol(self) -> tuple:
        """What the printer will actually lay down, as (kind, payload).

        `('linear', modules)` is the bar and space widths of a
        one-dimensional symbol, alternating, starting with a bar.
        `('grid', rows)` is a matrix symbology, a list of rows of booleans,
        dark where True. `('stacked', rows)` is rows of booleans too, but each
        row is `bar_height` dots tall rather than one module: PDF417's and
        MicroPDF417's h is a height in dots, which a grid of square modules
        cannot draw unless it happens to divide by the module width. `('dots', (width,
        height, runs))` is a symbol drawn
        at the head's own resolution because it is not squares at all - a
        MaxiCode's hexagons and rings - as runs of dark dots, (x, y, length).
        Every drawing path goes through
        `geometry.barcode_layout`, which turns whichever kind this is into
        plain rectangles, so no canvas has to know the difference.

        An encoder that cannot produce a symbol - data too long for any
        version, or its package not installed on this machine - leaves the
        element its footprint and draws nothing, with the reason on
        `symbol_error`: the canvases draw a placeholder there, and the
        Properties panel and the canvas's tooltip say why (blank_reason). A
        printer prints no symbol in the same case; refusing to open the
        label instead would lose every other field on it.
        """
        self.symbol_error = None
        kind = self._kind()
        if self.in_series():
            # The first symbol of the series stands for the whole of it
            # wherever one symbol is asked for; series() has every one.
            symbols = self.series_symbols()
            return symbols[0] if symbols else (kind, [])
        try:
            if kind == 'dots' and self.symbology == 'tlc39':
                return ('dots', tlc39.symbol(
                    self._raw_value(), self.module_width, self.ratio,
                    self.bar_height, self.micro_width, self.micro_height))
            if kind == 'dots':
                return ('dots', maxicode.symbol(
                    self._raw_value(), self.maxi_mode, self.symbol_number,
                    self.symbol_count, self.dpi))
            if kind == 'grid':
                return ('grid', self._grid())
            if kind == 'stacked':
                return ('stacked', self._stacked_rows(
                    pdf417.unescape(self._raw_value())))
            if kind == 'postal':
                return ('postal', postal.encode(self._raw_value(),
                                                self._postal_kind()))
            return ('linear', self.modules())
        except ImportError as exc:
            self.symbol_error = (
                f"{symbologies.SYMBOLOGIES[self.symbology]} needs a Python "
                f"package this machine does not have: {exc.name}.")
        except Exception as exc:                        # noqa: BLE001
            self.symbol_error = (
                f"{symbologies.SYMBOLOGIES[self.symbology]}: {exc}")
        return (kind, [])

    def blank_reason(self) -> Optional[str]:
        """Why there is no symbol to draw - symbol_error, from a build made
        here rather than whichever one last ran, so the answer does not
        depend on a paint having come first. A series is built whole, so
        more pieces than origins is a reason too. None when it draws."""
        self.symbol()
        return self.symbol_error

    def _kind(self) -> str:
        """Which kind of symbol this symbology is drawn as (symbol())."""
        if self.symbology in symbologies.DRAWN_IN_DOTS:
            return 'dots'
        if self.symbology in symbologies.POSTAL:
            return 'postal'
        if self.symbology in symbologies.ROWS_IN_DOTS:
            return 'stacked'
        if self.symbology in symbologies.MATRIX:
            return 'grid'
        return 'linear'

    def series_symbols(self) -> list:
        """Every symbol of an ^FM series, in order, as (kind, payload).

        The field data is cut into as many pieces as it needs, each filling
        one symbol of the size the command asks for, and each symbol carries
        a control block saying which piece it is and of how many - one of
        one too, as a printed one did. Empty when a piece cannot be drawn,
        with the reason on `symbol_error`, which also says when there are
        more pieces than origins for them (series()).
        """
        self.symbol_error = None
        value = pdf417.unescape(self._raw_value())
        try:
            if self.symbology == 'pdf417':
                pieces = pdf417.series(value, self.columns, self.rows,
                                       self.security)
            else:
                pieces = micropdf417.series(value, self.micro_mode)
            count = len(pieces)
            symbols = [('stacked', self._stacked_rows(
                piece, pdf417.control_block(index, count)))
                for index, piece in enumerate(pieces)]
            if count > len(self.origins):
                self.symbol_error = (
                    f"{symbologies.SYMBOLOGIES[self.symbology]}: the data "
                    f"needs {count} symbols, more than the "
                    f"{len(self.origins)} origins ^FM gives - so none prints")
            return symbols
        except ValueError as exc:
            self.symbol_error = (
                f"{symbologies.SYMBOLOGIES[self.symbology]}: {exc}")
            return []

    def series(self) -> list:
        """Where each symbol of an ^FM series prints, as (dx, dy, kind,
        payload) from the element's top-left: every piece the data is cut
        into, at its own origin, less those excluded. Empty for a field ^FM
        does not place - and when the pieces outnumber the origins, since
        then none prints: the manual says "if too few are designated, no
        symbols print", and a printer printed none of a PDF417 cut into
        more pieces than its three origins."""
        if not self.in_series():
            return []
        symbols = self.series_symbols()
        if len(symbols) > len(self.origins):
            return []
        return [(position[0], position[1], kind, payload)
                for position, (kind, payload) in zip(self.origins, symbols)
                if position is not None]

    def _aztec_shape(self) -> tuple:
        """What ^B0's own d parameter asks for, as (layers, compact, percent).

        One number carries two different things: 1 to 99 is how much error
        correction to spend, and 101 upward is a symbol size outright - 101
        to 104 a compact symbol of that many layers, 201 to 232 a full-range
        one. Zero is neither, and means the manual's own default.
        """
        value = self.aztec_size
        if value == 300:
            raise ValueError(
                "an Aztec Rune carries a number rather than a message, and "
                "is not drawn")
        if 101 <= value <= 104:
            return value - 100, True, aztec.DEFAULT_PERCENT
        if 201 <= value <= 232:
            return value - 200, False, aztec.DEFAULT_PERCENT
        if 1 <= value <= 99:
            return 0, None, value
        return 0, None, aztec.DEFAULT_PERCENT

    def _postal_kind(self) -> str:
        """Which postal code this is: ^BZ names one and ^B5 is always
        PLANET."""
        if self.symbology == 'planet':
            return 'planet'
        return postal.TYPES.get(self.postal_type, self.postal_type)

    def _grid(self) -> list:
        """The matrix symbology's own modules, as rows of booleans."""
        if self.symbology == 'qr':
            value = self._raw_value()
            return qr.encode(value, qr.error_correction(value, self.quality),
                             self.qr_mask)
        if self.symbology == 'datamatrix':
            return datamatrix.encode(self._raw_value(),
                                     rectangular=self.aspect == 2,
                                     rows=self.rows, columns=self.columns,
                                     escape=self.escape_char)
        if self.symbology == 'aztec':
            layers, compact, percent = self._aztec_shape()
            return aztec.encode(self._raw_value(), layers=layers,
                                compact=compact, percent=percent)
        raise ValueError(f"no encoder for {self.symbology!r}")

    def _stacked_rows(self, value: str, macro: tuple = ()) -> tuple:
        """A PDF417 or MicroPDF417 carrying `value` - and `macro`, the
        control block of one symbol of an ^FM series - as its rows of
        modules, each drawn bar_height dots tall."""
        if self.symbology == 'micropdf417':
            rows = micropdf417.encode(value, self.micro_mode, macro)
        else:
            rows = pdf417.encode(value, columns=self.columns, rows=self.rows,
                                 security=self.security,
                                 truncate=self.truncate == 'Y', macro=macro)
        # With no height of their own, ^B7 and ^BF divide ^BY's whole-symbol
        # height by however many rows the symbol has, rounded down as a
        # printer rounds it - which is not known until here, so it is worked
        # out now and kept.
        if self.bar_height < 1:
            height = self.total_height or symbologies.UNSET_HEIGHT.get(
                self.symbology, DESIGNER_BAR_HEIGHT)
            self.bar_height = max(1, height // len(rows))
        return rows

    def modules(self) -> list:
        """The bar and space widths of the symbol, in modules. A wide one can
        be a fraction, of as many parts as the module has dots.

        EAN-13 and the UPC/EAN extension always fit and checksum their own
        way (see their `normalize`), which `encoded_value` also calls for the
        interpretation line - encoding straight from the raw value here
        rather than from that result avoids re-fitting an already-fitted
        string, which would corrupt it.
        """
        raw = self._raw_value()
        symbology = self.symbology

        # The symbologies that fit and checksum their own way encode straight
        # from the raw value: encoding from `encoded_value` instead would
        # re-fit an already-fitted string, and for the several whose own e
        # only hides a digit from the line it would drop it from the symbol.
        if symbology == 'ean13':
            return ean13.encode(raw)
        if symbology == 'upcean_extension':
            return upcext.encode(raw)
        if symbology == 'upca':
            return upca.encode(raw)
        if symbology == 'upce':
            return upce.encode(raw)
        if symbology == 'ean8':
            return ean8.encode(raw)
        if symbology == 'code93':
            return code93.encode(raw)
        if symbology == 'codabar':
            return self._ratio_scaled(
                codabar.encode(raw, self.start_char, self.stop_char))
        if symbology == 'code11':
            return self._ratio_scaled(
                code11.encode(raw, self._code11_count()),
                code11.wider(max(1, self.module_width), self.ratio))
        if symbology == 'msi':
            return self._ratio_scaled(msi.encode(raw, self.msi_check))
        if symbology == 'plessey':
            return self._ratio_scaled(
                plessey.encode(raw), self.wide_dots() + max(1, self.module_width))
        if symbology in ('industrial2of5', 'standard2of5'):
            return self._ratio_scaled(twoof5.encode(raw, symbology))
        if symbology == 'databar':
            return databar.encode(raw, databar.kind(self.databar_type))

        if symbology == 'code128':
            return code128.encode(raw, self.mode, self.check_digit)
        value = self.encoded_value()
        if symbology in ('code39', 'logmars'):
            return self._ratio_scaled(code39.encode(value))
        return self._ratio_scaled(i2of5.encode(value))  # interleaved2of5

    def wide_dots(self) -> int:
        """How many dots a wide element is: the module width by ^BY's ratio,
        rounded down. A 203 dpi printer rounded every one of 66 combinations
        down, as the manual's Table 12 has them, though its example under ^BY
        rounds 21.6 up."""
        return int(max(1, self.module_width) * self.ratio + 1e-9)

    def _ratio_scaled(self, mods: list, wider: int = 0) -> list:
        """An encoder that does not know this barcode's ratio gives a wide
        element as 2, and one of a width all its own as 3, `wider` dots. This
        is where they become modules: as fractions, since either is a whole
        number of dots and need not be one of modules.
        """
        module = max(1, self.module_width)
        dots = {2: self.wide_dots(), 3: wider}
        return [Fraction(dots[m], module) if m in dots else m for m in mods]

    def symbol_size(self) -> tuple:
        """(run, stack) in dots: the symbol alone, before the line under it.

        The run is along the bars' length and the stack across them, in the
        barcode's own unrotated frame. A matrix symbology's stack is its own
        grid rather than `bar_height`, which is why this and not the height
        itself is what the footprint and every layout are measured from.
        """
        return self.payload_size(*self.symbol())

    def payload_size(self, kind: str, payload) -> tuple:
        """(run, stack) in dots of one symbol this barcode draws - the
        symbol, or one symbol of an ^FM series (series())."""
        module = max(1, self.module_width)
        if kind == 'linear':
            # A symbol that could not be built keeps a footprint, so the
            # element stays somewhere the user can select it and read why.
            modules = sum(payload) or self._placeholder_modules()
            if self.symbology == 'databar':
                fixed = databar.height(self.databar_type, self.separator)
                return ((modules + 2 * self.quiet_modules()) * module,
                        fixed * module if fixed else self.bar_height)
            return (int(modules * module), max(1, self.bar_height))
        if kind == 'grid':
            # A symbol that could not be built keeps the footprint of the
            # smallest one its symbology has, so the element stays somewhere
            # the user can select it and read why.
            rows = len(payload) or symbologies.PLACEHOLDER_GRID
            columns = len(payload[0]) if payload else symbologies.PLACEHOLDER_GRID
            if self.module_width < 1:
                # ^BX with its module size left out means "fit the symbol
                # into the height ^BY gives": that height divided by however
                # many rows the data turned out to need, which is not known
                # until the data has been encoded. Kept once it is worked
                # out, so a save writes the size being drawn.
                self.module_width = max(
                    1, (self.total_height or DESIGNER_BAR_HEIGHT) // rows)
            module = max(1, self.module_width)
            return (columns * module, rows * module)
        if kind == 'stacked':
            # A symbol that could not be built keeps the footprint of the size
            # its command names - a MicroPDF417's mode, a PDF417's columns
            # and rows, or the least it can have of either - which is the
            # size it will be once the data fits.
            if payload:
                modules, rows = len(payload[0]), len(payload)
            elif self.symbology == 'micropdf417':
                modules, rows = micropdf417.dimensions(self.micro_mode)
            else:
                modules = pdf417.width(max(1, self.columns or 1),
                                       self.truncate == 'Y')
                rows = max(pdf417.MIN_ROWS, self.rows or 0)
            return (modules * module, rows * max(1, self.bar_height))
        if kind == 'postal':
            # The gap after the last bar is part of the symbol: a printer
            # centres its text and turns it with that counted in
            bars = len(payload) or symbologies.PLACEHOLDER_MODULES
            return bars * postal.pitch(module), max(1, self.bar_height)
        if kind == 'dots' and self.symbology == 'tlc39':
            # A TLC39 that could not be built keeps its Code 39's ground.
            if payload:
                return payload[0], payload[1]
            return tlc39.placeholder(self.module_width, self.ratio,
                                     self.bar_height)
        if kind == 'dots':
            # The one size a MaxiCode prints at, whether or not this data
            # made one - so a symbol that could not be built still covers
            # exactly the ground it will take up once it can.
            return maxicode.size(self.dpi)
        raise ValueError(f"unknown symbol kind {kind!r}")

    def quiet_modules(self) -> int:
        """Blank modules inside the box at either end of the bars: what a
        printer keeps beside a ^BR's UPC, EAN or GS1-128. Every other symbol's
        box is its ink."""
        if self.symbology != 'databar':
            return 0
        return databar.QUIET.get(databar.kind(self.databar_type), 0)

    def _placeholder_modules(self) -> int:
        """How many modules wide a one-dimensional symbol that could not be
        built is taken to be."""
        if self.symbology == 'databar':
            return databar.WIDTH.get(databar.kind(self.databar_type),
                                     symbologies.PLACEHOLDER_MODULES)
        return symbologies.PLACEHOLDER_MODULES

    def printed_width(self) -> int:
        """The symbol, end to end, in dots.

        Summed from the symbol rather than from a character count, because no
        formula covers subset C - there two digits share one symbol, and a
        numeric barcode is about two thirds the width the count would predict.
        """
        return self.symbol_size()[0]

    def by_height(self) -> int:
        """The ^BY height a QR code is placed by (geometry.named_offset): the
        one in force where it was read, or 1, which moves it nowhere."""
        return max(1, self.total_height or 1)

    def takes_font(self) -> bool:
        """Whether an ^A sets the font of the interpretation line. A 203 dpi
        printer let it for Code 128 alone, and set every other symbology's in
        a font of its own whatever ^A came before."""
        return symbologies.BARCODE_FEATURES[self.symbology]['text_font']

    def text_font(self) -> tuple:
        """The font the interpretation line prints in, as (code, height,
        width): the ^A's, or the printer's own - font A magnified by the
        module width, font E for the UPC/EAN family's digits when their
        modules are wide enough, font 0 at 40 dots for an Intelligent Mail
        barcode, or font 0 at a size that fills the bars for a Code 128 in
        UCC/EAN mode."""
        module = max(1, self.module_width)
        if self.takes_font():
            if self.mode == 'D':
                size = self._fitted_size()
                return ('0', size, size)
            if self.font:
                return self.font
        if (self.symbology == 'postal'
                and self._postal_kind() == 'intelligent_mail'):
            return ('0', 40, max(10, 8 * module))
        code, times = 'A', module
        if self._ocr_times():
            code, times = 'E', self._ocr_times()
        base_h, base_w = zpl_fonts.bitmap_size(code, self.dpi)
        return (code, base_h * times, base_w * times)

    def _fitted_size(self) -> int:
        """The size of font 0 a Code 128's line is in, in UCC/EAN mode,
        whatever ^A it has: one that fills the bars.

        A printer starts at the size that would fill them were every character
        half as wide as it is high. It goes down from one too wide until the
        line fits, exactly or not; from any other it goes up for as long as
        the next leaves something over.
        """
        text = self.encoded_value()
        bars = self.printed_width()

        def width(size):
            return sum(font0.char_width(char, size) or 0 for char in text)

        if not width(font0.EM):
            return 1
        size = max(1, 2 * bars // len(text))
        if width(size) > bars:
            while size > 1 and width(size) > bars:
                size -= 1
        else:
            while width(size + 1) < bars:
                size += 1
        return size

    def _ocr_times(self) -> int:
        """How many times over font E is magnified for a UPC/EAN symbol's
        digits, or 0 where they are in font A, as every digit on the other
        side of the bars from its own is."""
        times = (max(1, self.module_width)
                 // symbologies.OCR_MODULE.get(self.dpi, 3))
        if self.symbology == 'upcean_extension':
            return min(2, times) if self.text_above else 0
        if self.symbology in symbologies.GUARD_BARS:
            return 0 if self.text_above else times
        return 0

    def text_from_left(self) -> bool:
        """Whether the interpretation line starts at the bars' left edge,
        rather than being centred on them.

        A 203 dpi printer started a Code 128's there, however long it was,
        once an ^A had named its font, and an Intelligent Mail barcode's. It
        centred the line of a Code 128 with no ^A, and of one in UCC/EAN mode,
        and every other symbology's.
        """
        if self.symbology == 'postal':
            return self._postal_kind() == 'intelligent_mail'
        return self.takes_font() and bool(self.font) and self.mode != 'D'

    def text_line(self) -> str:
        """What the interpretation line says, as it prints.

        Four symbologies have the start and stop characters of their bars round
        it: a Code 39 but not a LOGMARS, a Codabar, and a Code 93 and a Code 11
        whose own have no letter, and print as a box and a triangle.
        """
        value = self.encoded_value()
        if self.symbology == 'code39':
            return f"*{value}*"
        if self.symbology == 'code93':
            line = code93.shown(self._raw_value(), self.check_digit)
            return f"\u25a1{line}\u25a1"
        if self.symbology == 'code11':
            return f"\u25b3{value}\u25b3"
        if self.symbology == 'codabar':
            start, stop = codabar.ends(self.start_char, self.stop_char)
            return start + value + stop
        if self.symbology in symbologies.POSTAL:
            return postal.printed(self._raw_value(), self._postal_kind())
        return value

    def _text_piece(self, text: str = '') -> BarcodeText:
        code, height, width = self.text_font()
        piece = BarcodeText(0, 0, text, int(height), int(width),
                            font_code=code)
        piece.font_family = "monospace"
        if self.takes_font() and self.font:
            piece.font_path = self.font_path
        return piece

    def text_space(self) -> tuple:
        """(above, below): dots the element's box holds over and under the
        bars, for the interpretation line and its gap and for guard bars that
        reach past the rest. A TLC39 has no line, but may reach up past the
        point it is put at."""
        if self.symbology == 'tlc39':
            _kind, payload = self.symbol()
            return (payload.above if payload else 0), 0
        guarded = self.symbology in symbologies.GUARD_BARS
        drop = self.GUARD_DROP if guarded else 0
        if not self.show_text:
            return 0, drop
        cell = self._text_piece().cell(None, self.dpi)
        if not self.text_above:
            gap = self.TEXT_GAP_GUARDED if guarded else self.TEXT_GAP_BELOW
            return 0, max(drop, cell.height + gap)
        if self.symbology == 'upcean_extension':
            return cell.baseline + self.TEXT_GAP_EXTENSION, drop
        return cell.height + self.TEXT_GAP_ABOVE, drop

    def below_line(self) -> int:
        """Dots of the box under the last row of bars, the row an ^FT names:
        what text_space holds there, or what a TLC39's T hangs past its Code
        39."""
        if self.symbology == 'tlc39':
            _kind, payload = self.symbol()
            return payload.height - payload.line if payload else 0
        return self.text_space()[1]

    def text_height(self) -> int:
        """Dots of the box that are not the bars."""
        return sum(self.text_space())

    def text_pieces(self) -> list:
        """The interpretation line as BarcodeText, each placed in the bar
        code's own upright frame, whose top is the box's."""
        if not self.show_text or self.in_series():
            return []
        run, stack = self.symbol_size()
        line = self.text_line()
        guarded = symbologies.GUARDED_DIGITS.get(self.symbology)
        if guarded and not self.text_above and not self.symbol_error:
            return self._guarded_pieces(line, guarded,
                                        stack + self.TEXT_GAP_GUARDED)
        piece = self._text_piece(line)
        if not self.text_from_left():
            piece.x = max(0, (run - self._text_run(piece)) // 2)
        if not self.text_above:
            piece.y = stack + self.TEXT_GAP_BELOW
        return [piece]

    def _guarded_pieces(self, line: str, runs: tuple, y: int) -> list:
        """A UPC or EAN's digits, each run of them where the printer has it
        among the guard bars (symbologies.GUARDED_DIGITS). Those that stand
        outside the bars are outside the box as well, as a Code 128's line that
        runs on past them is: ^FO and ^FT name the bars."""
        module = max(1, self.module_width)
        pieces = []
        for first, last, placed, halves in runs:
            if not line[first:last]:
                continue        # the check digit, not shown
            piece = self._text_piece(line[first:last])
            piece.y = y
            width = self._text_run(piece)
            if placed == 'centre':
                piece.x = (halves * module - width) // 2
            else:
                piece.x = halves * module // 2 - (
                    width if placed == 'end' else 0)
            pieces.append(piece)
        return pieces

    def _text_run(self, piece) -> int:
        """A piece's width as the printer reckons it when centring one: each
        character's cell with the gap after it, the last one's too."""
        cell = piece.cell(None, self.dpi)
        if cell.row_gap:
            return len(piece.text) * (cell.width + cell.row_gap)
        return piece.printed_width(dpi=self.dpi)

    def rotated(self) -> bool:
        """Whether the barcode is turned on its side."""
        return self.orientation.upper() in ('R', 'B')

    def sync_box(self) -> None:
        """Set the footprint from what the barcode will actually print.

        What the symbology cannot carry is dropped first. Both editors change
        `symbology` in place and write every row back, shown or not, so a
        rotated Code 128 made into a MaxiCode would otherwise stay turned -
        which ^BD has no parameter to say - and a line would go on printing
        under a QR code that has none.
        """
        if not symbologies.varies(self.symbology, 'o'):
            self.orientation = ''
        if self.symbology in symbologies.NO_TEXT:
            self.show_text = self.text_above = False
        if self.origins and self.symbology not in symbologies.SERIES:
            # ^FM places a PDF417 or a MicroPDF417 and nothing else; the
            # printer ignores it for any other symbology, so one switched to
            # another is placed where its box already is.
            self.origins = None
        if self.symbology == 'databar':
            # ^BR's height is a number of modules, not of dots
            self.bar_height = self._modules_high() * max(1, self.module_width)
        if self.origins:
            self._sync_series_box()
            return
        run, stack = self.symbol_size()
        stack += self.text_height()
        self.width, self.height = (stack, run) if self.rotated() else (run, stack)

    def _modules_high(self) -> int:
        """The bars' height in modules, which is how ^BR gives it."""
        return max(1, round(self.bar_height / max(1, self.module_width)))

    def _sync_series_box(self) -> None:
        """The box of an ^FM series: round every symbol that prints, each
        the size one symbol is, turned about its own origin as ^FO turns any
        field.

        The box's top-left moves to wherever the printed symbols start, and
        the origins move the other way, so each symbol stays exactly where it
        was on the label. A series that prints nothing - every origin
        excluded, or none given for the pieces - keeps one symbol's box at
        its first origin, so it stays somewhere the user can select it.
        """
        boxes = []
        for dx, dy, kind, payload in self.series():
            run, stack = self.payload_size(kind, payload)
            boxes.append((dx, dy) + ((stack, run) if self.rotated()
                                     else (run, stack)))
        if not boxes:
            run, stack = self.symbol_size()
            first = next((p for p in self.origins if p is not None), (0, 0))
            boxes = [first + ((stack, run) if self.rotated() else (run, stack))]
        left = min(box[0] for box in boxes)
        top = min(box[1] for box in boxes)
        if left or top:
            self.x += left
            self.y += top
            self.origins = tuple(None if p is None else (p[0] - left, p[1] - top)
                                 for p in self.origins)
        self.width = max(box[0] + box[2] for box in boxes) - left
        self.height = max(box[1] + box[3] for box in boxes) - top

    # A symbol's gap to the next when the editors add an origin below it.
    SERIES_GAP = 20

    def series_positions(self) -> list:
        """The ^FM origins as the editors show them, one row per symbol:
        (x, y, prints) on the label - an excluded symbol at 0, 0, not
        printing."""
        return [(0, 0, False) if p is None
                else (self.x + p[0], self.y + p[1], True)
                for p in self.origins or ()]

    def set_series_positions(self, rows) -> None:
        """Take the editors' rows back - (x, y, prints) on the label, at most
        ^FM's sixty. None at all places the barcode by ^FO again, where its
        box already is. The box itself is set by sync_box."""
        rows = list(rows)[:MAX_SERIES_ORIGINS]
        self.origins = tuple((x - self.x, y - self.y) if prints else None
                             for x, y, prints in rows) or None

    def next_series_position(self, rows) -> tuple:
        """Where the editors put an origin they add: under the last one given
        by one symbol's height and a gap, or the barcode's own top-left for
        the first."""
        given = [(x, y) for x, y, prints in rows if prints]
        if not given:
            return (self.x, self.y)
        run, stack = self.symbol_size()
        down = run if self.rotated() else stack
        return (given[-1][0], given[-1][1] + down + self.SERIES_GAP)

    def series_zpl(self, offset=(0, 0)) -> str:
        """The ^FM that places an ^FM series, in place of ^FO: each symbol's
        origin as the file names it, ^LH and ^LS taken back out as
        origin_zpl takes them, and e,e for a symbol excluded."""
        pairs = ['e,e' if p is None else
                 f"{self.x + p[0] - offset[0]},{self.y + p[1] - offset[1]}"
                 for p in self.origins]
        return "^FM" + ",".join(pairs) + "\n"

    # --- serialisation ------------------------------------------------------

    def _param_zpl(self, name: str) -> str:
        """One parameter of this barcode's own command, as ZPL spells it."""
        if name == 'o':
            return self.orientation
        if name == 'h':
            return str(self._modules_high() if self.symbology == 'databar'
                       else self.bar_height)
        if name == 'w':
            # A matrix symbology spells its module width in its own command,
            # as a magnification, rather than deferring to ^BY.
            return str(max(1, self.module_width))
        if name == 'r':
            # One decimal place, as ZPL spells a ratio: 2.0 to 3.0.
            return f"{self.ratio:.1f}"
        if name == 'f':
            return 'Y' if self.show_text else 'N'
        if name == 'g':
            return 'Y' if self.text_above else 'N'
        if name == 'e':
            return 'Y' if self.check_digit else 'N'
        if name == 'm':
            return self.mode
        return symbologies.PARAMETERS[name].write(getattr(self, name))

    def _param_default(self, name: str) -> str:
        """What that parameter means when the command leaves it out."""
        if name == 'o':
            return ''
        if name == 'r':
            return f"{symbologies.OWN_RATIO_DEFAULT:.1f}"
        if name in symbologies.FLAG_PARAMS:
            return self.DEFAULTS[symbologies.FLAG_PARAMS.index(name)]
        return symbologies.PARAMETERS[name].default_zpl(self.symbology)

    def _command_zpl(self) -> str:
        """The barcode command itself, trimmed after the last parameter that
        is not that position's default.

        Every command's parameters are read from the one catalogue, in the
        order that command spells them, so ^B3 - whose check digit comes
        before its height rather than after - needs no special case here or
        in the parser. A parameter the printer would otherwise resolve for
        itself is always written (see symbology.ALWAYS_WRITTEN), so a file
        this designer saves never comes back a different size on a printer
        with different defaults.
        """
        command = symbologies.COMMAND[self.symbology]
        names = symbologies.COMMAND_PARAMS[command]
        values = [self._param_zpl(name) for name in names]
        while values:
            last = names[len(values) - 1]
            if last in symbologies.ALWAYS_WRITTEN:
                break
            if values[-1] != self._param_default(last):
                break
            values.pop()
        return command + ",".join(values) + "\n"

    def _font_zpl(self) -> str:
        """The interpretation line's font, if one was chosen."""
        if not self.font:
            return ""
        code, height, width = self.font
        # Without its path, ^A@ is whatever font the last one named
        path = (f",{self.printer_font_spec}"
                if code == '@' and self.printer_font_spec else "")
        return f"^A{code}N,{height},{width}{path}\n"

    def _by_zpl(self) -> str:
        """^BY, with the ratio only when it is not ZPL's default.

        Trimmed the way _options_zpl trims ^BC's tail, so a barcode this
        designer created serialises exactly as it always did and only a file
        that actually carried a ratio gets one written back.

        Written only for the symbologies that read it. A matrix code carries
        its own magnification in its own command and ignores ^BY's w
        entirely, so writing one would state a module width that is not the
        one being drawn.
        """
        if self.symbology == 'qr' and self.typeset is None:
            # What an ^FO's QR code is placed by, and nothing else of ^BY's:
            # left out, it would be whatever the last label sent set it to
            return f"^BY,,{self.by_height()}\n"
        if self.symbology not in symbologies.READS_BY:
            return ""
        width = max(1, self.module_width)
        if abs(self.ratio - self.DEFAULT_RATIO) < 1e-9:
            return f"^BY{width}\n"
        # One decimal place is how ZPL spells it: 2.0 to 3.0 in 0.1 increments.
        return f"^BY{width},{self.ratio:.1f}\n"

    def to_zpl(self, offset=(0, 0)) -> str:
        """Convert to ZPL commands."""
        # ^BY sets the module width. Without it the printer uses its own default
        # of 2 dots, which pins the barcode's physical size to the head
        # resolution and makes it the one element that cannot be rescaled.
        #
        # The height goes on the barcode command itself, which is why ^BY's
        # own h is read but not written: there is nowhere for it to disagree.
        # A QR code is the exception, being placed by it.
        if (self.symbology == 'qr' and self.typeset is None
                and self.by_height() > 1
                and min(geometry.typeset_point(self)) < 0):
            # Dragged nearer the edge than the file's height leaves room for
            nearer = copy.copy(self)
            nearer.total_height = 1
            return nearer.to_zpl(offset)
        if (self.symbology == 'micropdf417' and self.typeset is None
                and not self.in_series()
                and min(geometry.typeset_point(self)) < 0):
            # One ^BF gives no mode is narrower than the box a printer places
            # it by, so turned round and near the edge its ^FO would have to
            # be off the label. An ^FT names the end that is on it.
            nearer = copy.copy(self)
            nearer.typeset, nearer.justify = self.height, None
            return nearer.to_zpl(offset)
        placed = (self.series_zpl(offset) if self.in_series()
                  else self.origin_zpl(offset))
        preamble = placed + self._by_zpl() + self._font_zpl()
        # ^FR immediately before the data it reverses, not right after ^FO -
        # the working convention, and the one place this differed from it.
        return (preamble + self._command_zpl() + self.reverse_zpl()
                + self.data_zpl())


# The most origins ^FM may give a series, as the manual says
# (parser.read_multiple_origins).
MAX_SERIES_ORIGINS = 60

# The choices both frontends offer for a barcode, as (label, value). Here
# rather than in either toolkit's dialog code, because a frontend offering a
# different set would produce a different label from the same design.
ORIENTATIONS = (("Normal", 'N'), ("Rotated 90°", 'R'),
                ("Upside down", 'I'), ("Rotated 270°", 'B'))
# Text and barcodes turn by the same four quarter turns and ^A and ^BC spell
# them with the same letters, so they offer one list rather than two that could
# drift apart.
BARCODE_ORIENTATIONS = ORIENTATIONS

# The interpretation line, as one choice rather than two flags
BARCODE_TEXT_CHOICES = (("Below the bars", (True, False)),
                        ("Above the bars", (True, True)),
                        ("Not printed", (False, False)))

BARCODE_MODES = (("None", 'N'),
                 ("Automatic (uses subset C for digits)", 'A'),
                 ("UCC case", 'U'),
                 ("UCC/EAN", 'D'))

BARCODE_CHECK_DIGIT = (("No", False), ("Yes", True))

# Which symbologies the editors offer, which of their own rows apply to each,
# and the extra rows a symbology's own parameters need. All three come from
# the catalogue every other reader of it uses; see zplcore/symbology.py.
BARCODE_SYMBOLOGIES = symbologies.BARCODE_SYMBOLOGIES
BARCODE_FEATURES = symbologies.BARCODE_FEATURES
barcode_features = symbologies.features
BARCODE_PARAMETERS = symbologies.BARCODE_PARAMETERS
BARCODE_CONTROL_CHARACTERS = symbologies.CONTROL_CHARACTERS
# The symbologies whose editor offers ^FM's origins
BARCODE_SERIES = symbologies.SERIES
# An extra row that is a spin button rather than a choice
BarcodeSpin = symbologies.Spin
# Where the module width's row stops: for any of them, and for one symbology
WIDEST_MODULE = symbologies.WIDEST_MODULE
largest_module = symbologies.largest_module

FRAME_COLOURS = (("Black", 'B'), ("White", 'W'))

# ^GD's direction. Its colour is the same B/W parameter as ^GB's, so the
# editors offer FRAME_COLOURS for it rather than a second copy.
DIAGONAL_DIRECTIONS = (("Right-leaning ( / )", 'R'), ("Left-leaning ( \\ )", 'L'))

# ^GS's five symbols, as (label, the letter the field data holds), for the
# editors' lists, which have no pictures - the label leads with the character
# the symbol prints, or the initials of the mark. From the graphic_symbols
# table rather than spelled here, so the "+ Symbol" menus, which show the
# picture beside the name, and the editors list the same symbols the raster
# draws.
GRAPHIC_SYMBOLS = tuple((f"{shown}  {name}", code)
                        for code, shown, name in graphic_symbols.SYMBOLS)


def graphic_symbol_choices(current: str) -> tuple:
    """What an editor offers for a ^GS field holding `current`.

    The five, plus the data itself first when it is not one of them - ^GS^FDAB
    prints two symbols, and a file may hold that - so accepting an editor it
    was only looked at in does not rewrite it.
    """
    if current in {code for _label, code in GRAPHIC_SYMBOLS}:
        return GRAPHIC_SYMBOLS
    return ((f"As written: {current or '(nothing)'}", current),) + GRAPHIC_SYMBOLS

# ^FB's justification, for the same reason: the wrap a user picks in one
# frontend has to be a wrap the other can pick too.
TEXT_JUSTIFICATIONS = (("Left", 'L'), ("Centred", 'C'),
                       ("Right", 'R'), ("Justified", 'J'))

# The two blocks text wraps into, and the justifications a ^TB's lines can
# have - the field's own z, which has no centre and no justified
TEXT_BLOCKS = (("Field block (^FB)", 'FB'), ("Text block (^TB)", 'TB'))
TEXT_BLOCK_JUSTIFICATIONS = (("Left", 'L'), ("Right", 'R'))

# ^FP's direction, for the same reason
TEXT_DIRECTIONS = (("Left to right", 'H'), ("Top to bottom", 'V'),
                   ("Right to left", 'R'))

# ^XG/^IM name a stored image as d:o.x - device, object name, extension - and
# both editors offer the same choices for the same reason every list above
# does.
STORED_GRAPHIC_COMMANDS = (("Recall Graphic (^XG)", 'XG'),
                           ("Image Move (^IM)", 'IM'))
# The device half of that spec, labelled from the one letter->name map the
# Printer Objects list also reads, so a memory type is named the same wherever
# it is shown. graphic_store.DEVICES is the right tuple to iterate: it is
# already the set that excludes Z:, for exactly the reason a user's own
# graphic should never be offered that destination.
STORED_GRAPHIC_DEVICES = tuple(
    (f"{d}: ({graphic_store.DEVICE_NAMES[d]})", d)
    for d in graphic_store.DEVICES)


class UnreadableImage(RuntimeError):
    """A file given as an image's picture can't be drawn: missing, damaged,
    locked with a password, or not a picture. Its message names the file and
    says why, to show the person as it is (Document.image_problem)."""


def _unreadable_reason(path: str, page: int) -> str:
    """Why a file an image can't draw has no picture, as a sentence."""
    name = os.path.basename(path) or path
    if not os.path.isfile(path):
        return f"There is no file {path}."
    if pdfpage.is_pdf(path):
        count = pdfpage.page_count(path)
        if count and page > count:
            return f"{name} has no page {page}."
        return (f"{name} isn't a PDF LinuxZPL can read: it may be damaged, "
                "or locked with a password.")
    return f"{name} isn't a picture LinuxZPL can read, or it is damaged."


class ImageElement(DesignElement):
    """Image element for the designer: a JPEG or PNG, or a page of a PDF.

    A PDF page is drawn afresh from the page at every size it is given
    (zplcore/pdfpage.py), rather than from a picture of it scaled."""

    FULL_CROP = imagecrop.FULL
    # What the Width and Height rows offer: ^GF sets no limit of its own, so
    # the one ^GB gives a side, which no label comes near
    MIN_SIDE, MAX_SIDE = 1, 32000

    def __init__(self, x: int = 50, y: int = 50, width: int = 200, height: int = 200,
                 image_path: str = "", _pil_image=None, crop=imagecrop.FULL,
                 page: int = 1, ratio_locked: bool = False):
        self.x = x
        self.y = y
        self.width = width
        self.height = height
        self.image_path = image_path
        self.element_type = 'image'
        # The part of the source the box shows: (left, top, right, bottom),
        # fractions of the whole source (zplcore/imagecrop.py). A tuple, so
        # the shallow copy a snapshot takes is already independent.
        self.crop = imagecrop.normalise(crop)
        # Which page of a PDF, from 1; ignored for any other file
        self.page = max(1, int(page))
        # Whether every change of size keeps the picture's own proportions
        # (shape()). Off for an element made here; an image the user adds
        # starts locked (Document.add_image_element), and a reopened one is
        # locked if it is in its own shape (parser), so no key is saved.
        self.ratio_locked = bool(ratio_locked)
        self._pil_image = _pil_image  # set when element is decoded from ZPL data
        self._pdf_check = None        # (path, whether it is a PDF)
        self._source_image = None     # cached decode of the original
        self._sized_cache = None      # ((w, h), resized image)
        self._render_cache = None     # ((w, h), frontend image)
        # The 1-bit dots a label opened from a file already sends, kept as
        # what prints until the image is resized or replaced: dithering the
        # saved preview again - a JPEG, and lossy - would change the dots of
        # a label that was only opened and saved.
        self._print_raster = None

    def reload(self):
        """Drop the cached renderings after the source image changes."""
        self._source_image = None
        self._sized_cache = None
        self._render_cache = None
        self._print_raster = None

    @property
    def cropped(self) -> bool:
        return self.crop != imagecrop.FULL

    @property
    def is_pdf(self) -> bool:
        """Whether the file is a PDF, by what it holds, not its name."""
        path = self.image_path
        if not path:
            return False
        if self._pdf_check is None or self._pdf_check[0] != path:
            self._pdf_check = (path, pdfpage.is_pdf(path))
        return self._pdf_check[1]

    def file_label(self) -> str:
        """The file's name as the panel shows it, with the page for a PDF
        that has more than one; "(no file)" without one."""
        if not self.image_path:
            return "(no file)"
        name = os.path.basename(self.image_path)
        if self.is_pdf and pdfpage.several_pages(self.image_path):
            return f"{name}, page {self.page}"
        return name

    def shape(self) -> Optional[float]:
        """The kept part's own width over its height: the picture's pixels,
        or the PDF page's points, that the crop keeps. None without a
        picture, when there is no shape to keep."""
        left, top, right, bottom = self.crop
        if self.is_pdf:
            shown = pdfpage.page(self.image_path, self.page)
            if shown is None:
                return None
            across, down = shown.width, shown.height
        else:
            src = self._get_source_image()
            if src is None:
                return None
            across, down = src.size
        return (right - left) * across / ((bottom - top) * down)

    def natural_height(self, width: int) -> int:
        """The height that keeps the picture's own shape at `width`; the
        height it has, without a picture."""
        ratio = self.shape()
        return self.height if ratio is None else max(1, int(round(width / ratio)))

    def natural_width(self, height: int) -> int:
        """The width that keeps the picture's own shape at `height`."""
        ratio = self.shape()
        return self.width if ratio is None else max(1, int(round(height * ratio)))

    def in_shape(self) -> bool:
        """Whether the box has the picture's own proportions, give or take
        the dot either side can round by."""
        return (abs(self.height - self.natural_height(self.width)) <= 1
                or abs(self.width - self.natural_width(self.height)) <= 1)

    def actual_size(self, dpi: int):
        """(width, height) in dots of the part kept of a PDF page at its
        true size, an inch of page to an inch of label; None for anything
        else - a picture has no size in inches, and a reopened PDF image is
        a picture."""
        if not self.is_pdf:
            return None
        size = pdfpage.size_in_dots(self.image_path, self.page, dpi, self.crop)
        if size is None:
            return None
        return max(1, int(round(size[0]))), max(1, int(round(size[1])))

    def replace(self, image_path: str, page: int = 1) -> None:
        """Show another file, or another page, in the same box: all of it,
        since a crop is of the picture it was made on."""
        self.image_path = image_path
        self.page = max(1, int(page))
        self._pil_image = None
        self.crop = imagecrop.FULL
        self.reload()

    def uncropped_size(self):
        """The whole source's printed size in dots, at the scale the image
        prints its kept part: what the box would be with nothing cropped.
        Floats, (width, height)."""
        left, top, right, bottom = self.crop
        return (self.width / (right - left), self.height / (bottom - top))

    def has_picture(self) -> bool:
        """Whether there is a source to show and crop: a broken or missing
        file has none, and draws as a placeholder."""
        if self.is_pdf:
            return pdfpage.page(self.image_path, self.page) is not None
        return self._get_source_image() is not None

    def crop_picture(self, max_px: Optional[int] = None):
        """The whole source, uncropped, as RGB, for the Crop window to show;
        shrunk to fit `max_px` each way if given. None without a source.
        A PDF page is drawn to fit `max_px`, or imagecrop.PICTURE_PX."""
        if self.is_pdf:
            picture = pdfpage.preview(self.image_path, self.page,
                                      max_px or imagecrop.PICTURE_PX)
            return picture.convert('RGB') if picture is not None else None
        src = self._get_source_image()
        if src is None:
            return None
        picture = src.convert('RGB')
        if max_px and max(picture.size) > max_px:
            picture = picture.copy()
            picture.thumbnail((max_px, max_px), PILImage.LANCZOS)
        return picture

    def _cache_key(self):
        """What a rendering depends on, so a cached one is never shown for
        another size, crop or page - undo hands an element's caches to the
        copy it restores."""
        return (self.width, self.height, self.crop, self.page)

    def _get_source_image(self):
        """Decoded source image, cached so redraws do not re-read the file.
        None for a PDF, which has no one picture: each size is drawn."""
        if self._source_image is None:
            try:
                if self.image_path:
                    img = PILImage.open(self.image_path)
                    img.load()
                elif self._pil_image is not None:
                    img = self._pil_image
                else:
                    return None
                if img.mode not in ('RGB', 'L'):
                    img = img.convert('RGB')
            except Exception:
                return None
            self._source_image = img
        return self._source_image

    def _get_sized_image(self):
        """Source resized to the element size - the resolution the printer gets.

        Always from the original source, never from the previous rendering: a
        re-dither of an already dithered bitmap compounds its error. A PDF
        page is drawn at this size, already 1-bit: the dots it prints.
        """
        key = self._cache_key()
        if self._sized_cache is not None and self._sized_cache[0] == key:
            return self._sized_cache[1]
        size = (max(1, self.width), max(1, self.height))
        if self.is_pdf:
            sized = pdfpage.render(self.image_path, self.page, *size, self.crop)
            if sized is None:
                return None
            self._sized_cache = (key, sized)
            return sized
        src = self._get_source_image()
        if src is None:
            return None
        if self.cropped:
            left, top, right, bottom = self.crop
            sized = src.resize(size, PILImage.LANCZOS,
                               box=(left * src.width, top * src.height,
                                    right * src.width, bottom * src.height))
        else:
            sized = src.resize(size, PILImage.LANCZOS)
        self._sized_cache = (key, sized)
        return sized

    def get_print_bitmap(self):
        """The exact 1-bit bitmap the printer receives (Floyd-Steinberg dithered)."""
        raster = self._print_raster
        if raster is not None and raster.size == (self.width, self.height):
            return raster
        sized = self._get_sized_image()
        if sized is None:
            return None
        return sized.convert('1')

    def print_rgba(self, reverse=None):
        """The printed bitmap as graphics.ink_rgba gives it, for each
        frontend to wrap in its own toolkit's image type. `reverse` is what
        Document.reverses says of it, and its own ^FR where that is not
        given."""
        bitmap = self.get_print_bitmap()
        reverse = self.reverse_print if reverse is None else reverse
        return None if bitmap is None else graphics.ink_rgba(bitmap, reverse)

    def get_print_render(self, convert, reverse=None):
        """print_rgba() passed through a frontend's `convert`, cached by size.

        The conversion belongs to the frontend - GdkPixbuf for GTK, QImage for
        Qt - but the cache belongs here, keyed by the size and crop the bitmap
        was dithered at, and by whether it is reversed, because that is what
        makes it stale.
        """
        reverse = self.reverse_print if reverse is None else reverse
        key = (*self._cache_key(), reverse)
        if self._render_cache is not None and self._render_cache[0] == key:
            return self._render_cache[1]
        rgba = self.print_rgba(reverse)
        if rgba is None:
            return None
        try:
            rendered = convert(rgba)
        except Exception:
            return None
        self._render_cache = (key, rendered)
        return rendered

    def peek_print_render(self):
        """Last converted image, whatever size it was, without recomputing.

        Used to keep resize drags responsive on large sources; it may be stale,
        so the caller must scale it into the element's current bounds.
        """
        return self._render_cache[1] if self._render_cache is not None else None

    def to_zpl(self, offset=(0, 0)) -> str:
        if not self.image_path and self._pil_image is None:
            return ""

        img_sized = self._get_sized_image()
        if img_sized is None:
            return ""

        # 1-bit encoding for the ZPL printer (^GF only supports 1-bit)
        img_1bit = self.get_print_bitmap()
        bytes_per_row = (self.width + 7) // 8
        total_bytes = bytes_per_row * self.height
        data = graphics.encode(img_1bit, bytes_per_row)

        # Embed full-colour JPEG preview in a ^FX comment so the designer can
        # restore the original image quality when the ZPL file is reopened.
        # Printers ignore ^FX fields entirely.
        preview_bio = _io.BytesIO()
        img_sized.convert('RGB').save(preview_bio, format='JPEG', quality=85, optimize=True)
        b64_preview = _b64.b64encode(preview_bio.getvalue()).decode('ascii')

        zpl = self.origin_zpl(offset)
        zpl += f"^FXDESIGNER_PREVIEW:{b64_preview}\n"
        # Not for a cropped image: a reopened file loads the path's whole
        # picture into the box, and nothing in the file says what was cut
        # off. The preview is the kept part already. Nor for a PDF, which
        # a reopened file couldn't load at all, nor say which page.
        if self.image_path and not self.cropped and not self.is_pdf:
            zpl += f"^FXDESIGNER_PATH:{self.image_path}\n"
        # ^FR immediately before ^GF, not right after ^FO - the comment
        # lines above carry no ink and must not sit between the two.
        zpl += self.reverse_zpl()
        zpl += f"^GFA,{total_bytes},{total_bytes},{bytes_per_row},{data}\n"
        zpl += f"^FS\n"
        return zpl


class StoredGraphicElement(DesignElement):
    """^XG (Recall Graphic) or ^IM (Image Move) - a field that places a
    graphic held in printer storage rather than one embedded in this file.

    This app has no printer to ask, but it does keep its own in-session
    memory of anything a `^IS` it has parsed this run saved - see
    zplcore/graphic_store.py. `resolve()` is looked up live, on every draw,
    rather than cached at parse time: if that memory is empty when this
    element is created, a later file's `^IS` can still fill it in without
    this element needing to be reparsed.

    Whatever `resolve()` returns, `to_zpl()` always writes back the command
    this field named, never the resolved pixels - the whole point of ^XG and
    ^IM is that the printer, not this file, owns the image data. Baking the
    resolved bitmap into a ^GF here would turn a small reference into a large
    embedded image the next time the file was saved, and would drop the
    device path a real printer still needs to look the object up by.
    """

    def __init__(self, x: int = 50, y: int = 50, width: int = 200, height: int = 200,
                 command: str = 'XG', device_spec: str = 'R:UNKNOWN.GRF',
                 mag_x: int = 1, mag_y: int = 1):
        self.x = x
        self.y = y
        self.width = width
        self.height = height
        self.command = command if command in ('IM', 'XG') else 'XG'
        self.device_spec = device_spec or 'R:UNKNOWN.GRF'
        self.mag_x = mag_x or 1
        self.mag_y = mag_y or 1
        self.element_type = 'stored_graphic'

    # ^XG's magnification on each axis, 1 to 10
    MAX_MAGNIFICATION = 10

    def resolve(self):
        """The real image this reference names, if this session has it."""
        return graphic_store.recall(self.device_spec)

    def print_rgba(self, reverse=None):
        """That image as graphics.ink_rgba gives it, or None without it.
        `reverse` as ImageElement.print_rgba has it."""
        image = self.resolve()
        reverse = self.reverse_print if reverse is None else reverse
        return None if image is None else graphics.ink_rgba(image, reverse)

    def magnification(self):
        """What the printer multiplies the graphic by: ^XG's two factors, and
        1 by 1 for ^IM, which has none."""
        return (self.mag_x, self.mag_y) if self.command == 'XG' else (1, 1)

    def sync_box(self) -> None:
        """Make the box the size the printer prints: the graphic's own size
        in dots times the magnification, once this session has the graphic.
        Until then nothing says how big it is, and the box is a placeholder
        that stands in for it while the label is laid out."""
        image = self.resolve()
        if image is None:
            return
        mag_x, mag_y = self.magnification()
        self.width, self.height = image.width * mag_x, image.height * mag_y

    @property
    def resizable(self) -> bool:
        """An ^IM of a graphic this session has is the one size the printer
        prints it at, so it offers no handles, as a MaxiCode offers none. An
        ^XG's handles ask for a magnification; a placeholder's resize it."""
        return not (self.command == 'IM' and self.resolve() is not None)

    def fit(self, width: int, height: int) -> None:
        """Take a dragged box as a request for ^XG's magnifications: the
        nearest whole one on each axis, 1 to 10, of the graphic's own size;
        the box then snaps to what that prints. A placeholder keeps the box
        it was given."""
        image = self.resolve()
        if image is None:
            return
        if self.command == 'XG':
            self.mag_x = self._nearest(width, image.width)
            self.mag_y = self._nearest(height, image.height)
        self.sync_box()

    @classmethod
    def _nearest(cls, wanted: int, size: int) -> int:
        return max(1, min(cls.MAX_MAGNIFICATION,
                          int(round(wanted / max(1, size)))))

    def to_zpl(self, offset=(0, 0)) -> str:
        zpl = self.origin_zpl(offset) + self.reverse_zpl()
        if self.command == 'XG':
            zpl += f"^XG{self.device_spec},{self.mag_x},{self.mag_y}\n"
        else:
            zpl += f"^IM{self.device_spec}\n"
        zpl += "^FS\n"
        return zpl


# How far a paste or a duplicate steps down and right from a spot that is
# already taken, in inches rather than dots, so it is the same distance on
# paper at every head resolution: 20 dots at 203 dpi, 30 at 300, 60 at 600.
PASTE_STEP_INCHES = 0.1


class Pasted(NamedTuple):
    """What Document.paste_zpl did, for the status bar to say.

    `drawn_at` is the resolution the pasted text was scaled from, or None.
    `fonts_kept` are the ^CW letters a pasted field calls that print as this
    label has them rather than as the pasted text had them, and
    `fields_shared` the ^FN numbers a pasted field shares with a different
    field already here - both in order, and both nothing a paste can put
    right without changing a field that is not its own.
    """
    count: int
    drawn_at: Optional[int] = None
    fonts_kept: tuple = ()
    fields_shared: tuple = ()


def _font_letter(element):
    """The ^A letter a field calls, upper case, or None for an element that
    calls none."""
    code = getattr(element, 'font_code', None)
    return code.upper() if code else None


def _cw_for(table, letter):
    """The ^CW a font table gives `letter`, or None for the built-in font."""
    return next((params for key, params in table.items()
                 if key.upper() == letter), None)


def _field_sense(element):
    """What a numbered field means by its number: its name and its data."""
    return element.field_prompt, element.data_literal()


class Document:
    """The label being designed: its size, its elements, and its z-order.

    Element list order is z-order: index 0 is the bottom, the last element is
    the top. Holds no widget, so a document can be parsed, edited and
    serialised with no display attached.
    """

    def __init__(self, label_width: int = 812, label_height: int = 1218,
                 dpi: int = zpl_fonts.DEFAULT_DPI):
        self.elements: List[DesignElement] = []
        self.selection: List[DesignElement] = []
        self.label_width = label_width
        self.label_height = label_height
        self.dpi = dpi
        # Which printer memory a font *this app assigns* is written to and
        # uploaded to - the Font memory printer setting, which the frontends
        # put here. Deliberately not serialised into the .zpl: it is a
        # property of the printer being deployed to, not of the label, and a
        # saved file already records the answer concretely in each ^A@. An
        # element that came from a file carries its own path
        # (TextElement.printer_font_spec) and that wins over this.
        self.font_device = zpl_fonts.DEFAULT_FONT_DEVICE

        # A stored format (^DF) names where the printer keeps it; a recall
        # (^XF) names one to merge data into. A file can be either, and the
        # values its numbered fields carry are shared by number, so they live
        # here rather than on the elements.
        self.stored_format: Optional[str] = None
        self.recalls: List[str] = []
        self.fields = zpl_fields.FieldTable()

        # ^IL names a stored image to load at ^FO0,0, ahead of the fields
        # that overlay it - the graphic counterpart of a recall, so it lives
        # here rather than as an element for the same reason ^XF's data does.
        # ^IS instead saves everything drawn before it as a named image; a
        # format can do that more than once, so it is a list like `recalls`,
        # not a single value like `stored_format`.
        self.image_load: Optional[str] = None
        self.image_saves: List[str] = []

        # ^LH, ^LS, ^LT, ^PO, ^PM and ^LR - what the format says about the
        # label as a whole rather than about any one field on it.
        self.transform = zpl_transforms.LabelTransform()

        # ^PQ - how many copies to print, and the pause/RFID/cutter options
        # that ride along with it. print_settings.PrintSettings reads and
        # writes all five, for the Print window, so all five are in the undo
        # snapshot.
        self.print_quantity = 1
        self.print_pause_count = 0
        self.print_replicates = 0
        self.print_override_pause = False
        self.print_cut_on_error = True

        # ^CV - whether the printer checks each barcode's data as it prints
        # and prints INVALID - X in place of a bad one. A print-time check
        # with nothing to draw. Edited in the Print window (print_settings),
        # so it is in the undo snapshot.
        self.code_validation = False

        # ^PR, ^MD, ^MM, ^MN and ^MT - the printer's speed, darkness, print
        # mode, media tracking and media type. Nothing to draw, and carried
        # verbatim so a save does not silently drop them: command -> its
        # parameters, in the order first seen, a repeated command taking the
        # last value. print_settings parses them for the Print window and
        # writes back a changed one, so they are in the undo snapshot.
        self.media_settings: Dict[str, str] = {}

        # ^CI, ^CW and ^FL - the encoding the field data is in, and the
        # printer's font table: which letter names which downloaded font, and
        # which font supplies the glyphs another lacks. Nothing to draw, and
        # carried verbatim so a save does not silently drop them. ^CI is the
        # first one the file gave, remap pairs and all ('28', '0,21,36'), or
        # None; but see _encoding_zpl - a label holding non-ASCII is written
        # as ^CI28 whatever the file said, since what is written is UTF-8.
        # ^CW is letter -> its parameters, in file order, a re-assigned
        # letter replacing its entry; ^FL is every command in order, since
        # a link and an unlink are both actions. No editors, so none of the
        # three is in the undo snapshot.
        # The author's own ^FX comments that belong to no element: those
        # ahead of every field, about the label as a whole, and those after
        # the last one. Printers ignore them, but they are what someone wrote,
        # so a save keeps them. No editor, so not in the undo snapshot.
        self.comments: List[str] = []
        self.trailing_comments: List[str] = []

        self.encoding: Optional[str] = None
        self.font_identifiers: Dict[str, str] = {}
        self.font_links: List[str] = []

        # Document-wide font, used by any text element that has none of its own
        self.font_path: Optional[str] = None
        self.font_family: Optional[str] = None
        self.printer_font_name: Optional[str] = None

    # --- selection -----------------------------------------------------------
    #
    # More than one element can be selected at once, so that a group of them
    # can be aligned against each other. `selection` is the truth; the singular
    # `selected_element` is the last one picked - the primary, which carries
    # the resize handles and is what the z-order commands move. Keeping the
    # singular name as a property over the list means everything that only ever
    # wants one element - the editors, the context menu, the parser - is
    # unchanged by there being more than one.
    #
    # A grouped element (see `group_selected`) is never selected on its own
    # except by a direct pick: every other way into the selection widens a
    # pick of one member to its whole outermost group, here rather than in
    # the canvases, so a click, a rubber band and a test's assignment all
    # agree on it and neither frontend can forget. A direct pick - Ctrl-click
    # - is the way to one element inside a group without ungrouping it.

    @property
    def selected_element(self) -> Optional[DesignElement]:
        return self.selection[-1] if self.selection else None

    @selected_element.setter
    def selected_element(self, element: Optional[DesignElement]):
        self.selection = self._expand([element]) if element is not None else []

    def select(self, element: Optional[DesignElement], additive: bool = False,
               direct: bool = False):
        """Pick an element, or add one to the selection and take it out again.

        A plain pick of an element already in the selection keeps the whole
        selection, so a group can be dragged by any of its members; an additive
        pick of one takes it out, which is how a member is dropped.

        Picking a grouped element picks its outermost group, with the element
        pointed at as the primary; dropping one drops its group. A direct pick
        is exactly the element and nothing else - it narrows a selected group
        down to the one member, and an additive direct pick adds or drops that
        one member alone.
        """
        if element is None:
            if not additive:
                self.clear_selection()
            return
        members = [element] if direct else self.group_members(element)
        if not additive:
            if direct or element not in self.selection:
                self.selection = members
            # The picked element becomes the primary even though the group
            # survives, so the commands that act on one element - the z-order
            # four, reached by right-clicking a member - act on the element
            # the user actually pointed at.
            self.make_primary(element)
            return
        if element in self.selection:
            for member in members:
                if member in self.selection:
                    self.selection.remove(member)
        else:
            self.selection.extend(m for m in members if m not in self.selection)
            self.make_primary(element)

    def make_primary(self, element) -> None:
        """Move a selected element to the end, making it the primary."""
        if element in self.selection and self.selection[-1] is not element:
            self.selection.remove(element)
            self.selection.append(element)

    def select_many(self, elements, direct: bool = False) -> None:
        """Select exactly these, ignoring any that are not in the document."""
        self.selection = self._expand(elements, direct)

    def extend_selection(self, elements, direct: bool = False) -> None:
        """Add these to the selection, leaving what is already in it alone.

        Adding rather than toggling, which is what an additive rubber band
        wants: a band dragged over a group to pick up one more element should
        not drop every element it passed on the way.
        """
        for element in self._expand(elements, direct):
            if element not in self.selection:
                self.selection.append(element)

    def clear_selection(self) -> None:
        self.selection = []

    def select_all(self) -> bool:
        """Select every element; returns whether that changed anything."""
        if len(self.selection) == len(self.elements):
            return False
        self.select_many(self.elements)
        return True

    def invert_selection(self) -> bool:
        """Select what is not selected, whole groups included - a member
        picked directly comes back with the rest of its group. Returns
        whether there was anything to invert."""
        if not self.elements:
            return False
        self.select_many([el for el in self.elements if el not in self.selection])
        return True

    def is_selected(self, element) -> bool:
        return element in self.selection

    def reverses(self, element) -> bool:
        """Whether a field prints in reverse: by its own ^FR, or by the
        label's ^LR, which is one on every field and turns nothing over a
        second time."""
        return element.reverse_print or self.transform.reverse

    def _expand(self, elements, direct: bool = False) -> List[DesignElement]:
        """These elements, each grouped one widened to its outermost group.

        In the order given, each group where its first member was, with no
        element twice; anything not in the document is left out. A direct
        expansion widens nothing - it is the same filtering, and no more.
        """
        picked = [el for el in elements if el is not None and el in self.elements]
        expanded: List[DesignElement] = []
        for element in picked:
            for member in ([element] if direct else self.group_members(element)):
                if member not in expanded:
                    expanded.append(member)
        return expanded

    # --- groups --------------------------------------------------------------
    #
    # A group is a set of elements that select, move and change depth as one.
    # It is nothing more than the same id in each member's `group` path: the
    # members stay ordinary elements in the one flat z-ordered list, so the
    # ZPL, the painting and the editors know nothing about it. Groups nest by
    # wrapping - grouping a selection that holds a group puts a new id in
    # front of every member's path, and ungrouping takes the outermost id
    # off again, so what was inside comes back out as a group of its own.

    def group_members(self, element) -> List[DesignElement]:
        """Every element in this element's outermost group, in z-order - or
        just it."""
        top = geometry.top_group(element)
        if top is None:
            return [element]
        return [el for el in self.elements if geometry.top_group(el) == top]

    def units(self, elements=None) -> List[List[DesignElement]]:
        """The document (or these elements) as the units that move together."""
        return geometry.units_of(self.elements if elements is None else elements)

    def group_outlines(self):
        """The boxes to draw around the selected groups (geometry.group_outlines)."""
        return geometry.group_outlines(self.elements, self.selection)

    def can_group(self) -> bool:
        """Two or more units are selected: something to join to something."""
        return len(self.units(self.selection)) >= 2

    def can_ungroup(self) -> bool:
        return any(el.group for el in self.selection)

    def _fresh_group_id(self) -> int:
        """One more than any id in use at any depth."""
        used = [gid for el in self.elements for gid in (el.group or ())]
        return max(used, default=0) + 1

    def group_selected(self) -> bool:
        """Wrap the selection in a new group, and make it one run in the
        z-order.

        Whole top-level groups go in, even where the selection holds only a
        directly picked member of one: a group cannot be split by grouping.
        Contiguous so that the group has one depth for the z-order commands
        to move. The run lands where the topmost member was, so the group
        stays above everything that member was above; the members keep their
        order within it, and so any group already among them keeps its run.
        """
        if not self.can_group():
            return False
        primary = self.selected_element
        chosen = self._expand(self.selection)
        members = [el for el in self.elements if el in chosen]
        top = self.elements.index(members[-1])
        for element in members:
            self.elements.remove(element)
        self.elements[top - len(members) + 1:top - len(members) + 1] = members
        fresh = self._fresh_group_id()
        for element in members:
            element.group = (fresh,) + (element.group or ())
        # The selection is now the whole new group, which it was not if a
        # member had been picked directly.
        self.selection = members
        self.make_primary(primary)
        return True

    def ungroup_selected(self) -> bool:
        """Dissolve the outermost group of every selected element; the
        selection stays.

        Of every member of that group, not only the selected ones - Ungroup
        is a command on a group, and a directly picked member names its group
        as well as any. What was nested inside comes out as a group of its
        own; another Ungroup peels that.
        """
        tops = {geometry.top_group(el) for el in self.selection if el.group}
        if not tops:
            return False
        for element in self.elements:
            if geometry.top_group(element) in tops:
                element.group = element.group[1:] or None
        return True

    def _members_of(self, gid) -> List[DesignElement]:
        return geometry.members_of(self.elements, gid)

    def _lifts(self) -> list:
        """(element, id of the group it would leave) for every selected
        element that Remove from Group would move.

        What is lifted is the selected unit - the thing the outline says is
        selected: an element picked on its own, or a whole group every
        member of which is picked - and it goes one level up, out of the
        group just outside it. Walking the path from the outside in, the
        first group wholly in the selection is that unit; none means the
        element is; one at the top means the whole top-level group is
        selected, and there is nothing to lift it out of.
        """
        picked = {id(el) for el in self.selection}
        lifts = []
        for element in self.selection:
            path = element.group or ()
            unit = len(path)
            for depth, gid in enumerate(path):
                if all(id(m) in picked for m in self._members_of(gid)):
                    unit = depth
                    break
            if unit > 0:
                lifts.append((element, path[unit - 1]))
        return lifts

    def can_remove_from_group(self) -> bool:
        return bool(self._lifts())

    def remove_from_group(self) -> bool:
        """Take the selected unit out of the group around it; the selection
        stays.

        What is lifted lands just above the last member it leaves behind, so
        every group's run stays one run and the lifted element stays on top
        of what it left, where it was. Lifts are done from the top of the
        z-order down, so several keep their order among themselves. A group
        left with one member is no group and is dissolved.
        """
        lifts = self._lifts()
        if not lifts:
            return False
        for element, gid in sorted(lifts, key=lambda lift: self.elements.index(lift[0]),
                                   reverse=True):
            element.group = tuple(g for g in element.group if g != gid) or None
            remaining = [m for m in self._members_of(gid) if m is not element]
            self.elements.remove(element)
            self.elements.insert(self.elements.index(remaining[-1]) + 1, element)
        self._dissolve_singletons({gid for _, gid in lifts})
        return True

    def _dissolve_singletons(self, ids) -> None:
        """Strip any of these group ids that only one element is left in."""
        for gid in ids:
            members = self._members_of(gid)
            if len(members) == 1:
                members[0].group = tuple(g for g in members[0].group if g != gid) or None

    def resize_target(self):
        """What the resize handles belong to: the one selected element, a
        whole selected group - the selection being exactly every member of
        some group, at whatever depth - or None for a selection that is
        neither, which gets no handles.

        From the inside out, so that every member of a nested pair picked
        directly resizes the pair and not the group around it; a plain click
        on the nest, which selects all of it, resizes the outer group.

        An element that cannot be resized at all - a MaxiCode - has no
        handles to belong to. In a group it simply moves with the rest.
        """
        if len(self.selection) == 1:
            element = self.selection[0]
            return element if element.resizable else None
        if not self.selection:
            return None
        picked = {id(el) for el in self.selection}
        for gid in reversed(self.selection[0].group or ()):
            members = self._members_of(gid)
            if len(members) >= 2 and {id(el) for el in members} == picked:
                return geometry.GroupBox(members)
        return None

    # --- adding and removing -------------------------------------------------

    def _stagger(self, step: int) -> int:
        """Offset for a new element, so successive additions do not stack.
        Only a click uses it: a dropped element goes where it was dropped.

        None while new elements snap to the grid, where _append steps a whole
        grid space per element instead: a 10-dot step on a 20-dot grid would
        round two clicks in a row onto the same line, which is the stack the
        stagger is there to prevent.
        """
        grid = self.snap_grid
        if grid is not None and grid.snap:
            return 0
        return len(self.elements) * step

    def add_text_element(self, text: str = "New Text", at=None) -> TextElement:
        offset = self._stagger(10)
        element = TextElement(50 + offset, 50 + offset, text)
        self.sync_text_width(element)
        return self._append(element, at)

    def add_time_element(self, text: str = "%m/%d/%y", at=None) -> TextElement:
        """A field the printer's real-time clock fills in (^FC).

        Its own creation button and element state rather than a mode of a
        plain text field - see qtui/dialogs.py's edit_time_dialog for why.
        `sync_text_width` runs after `clock_format` is set, so the box is
        measured against the wrapped marker it will actually show.
        """
        offset = self._stagger(10)
        element = TextElement(50 + offset, 50 + offset, text)
        element.clock_format = True
        self.sync_text_width(element)
        return self._append(element, at)

    def add_serial_element(self, text: str = "1", at=None) -> TextElement:
        """A field the printer increments or decrements each label (^SN).

        Its own creation button and element state rather than a mode of a
        plain text field - see qtui/dialogs.py's edit_serial_dialog. The
        starting value doubles as ^SN's own first parameter (`serial_start`),
        matching how `_field_source_rows.apply_to` already keeps the two in
        sync whenever a field switches into serial mode.
        """
        offset = self._stagger(10)
        element = TextElement(50 + offset, 50 + offset, text)
        element.serial_start = text
        element.serial_increment = 1
        element.serial_leading_zero = False
        self.sync_text_width(element)
        return self._append(element, at)

    def add_numbered_element(self, number: int = 1, prompt=None, at=None) -> TextElement:
        """A field a stored format recalls by number at print time (^FN).

        Its own creation button and element state rather than a mode of a
        plain text field - see qtui/dialogs.py's edit_numbered_dialog. No
        literal by default: a numbered field's data comes from the printer,
        and handing it one here would be inventing content the design never
        gave, the same trap a newly-created ^FN barcode used to fall into.
        """
        offset = self._stagger(10)
        element = TextElement(50 + offset, 50 + offset, '')
        element.field_number = number
        element.field_prompt = prompt
        self.sync_text_width(element)
        return self._append(element, at)

    def add_frame_element(self, at=None) -> FrameElement:
        offset = self._stagger(20)
        return self._append(FrameElement(100 + offset, 100 + offset), at)

    def add_circle_element(self, at=None) -> CircleElement:
        offset = self._stagger(20)
        return self._append(CircleElement(100 + offset, 100 + offset), at)

    def add_ellipse_element(self, at=None) -> EllipseElement:
        offset = self._stagger(20)
        return self._append(EllipseElement(100 + offset, 100 + offset), at)

    def add_graphic_symbol_element(self, code: str = 'A', at=None) -> GraphicSymbolElement:
        """A ^GS symbol - `code` is its letter, A to E (graphic_symbols.SYMBOLS)."""
        offset = self._stagger(10)
        return self._append(GraphicSymbolElement(50 + offset, 50 + offset, code), at)

    def add_diagonal_element(self, at=None) -> DiagonalLineElement:
        offset = self._stagger(20)
        return self._append(DiagonalLineElement(100 + offset, 100 + offset), at)

    def add_barcode_element(self, at=None) -> BarcodeElement:
        offset = self._stagger(20)
        element = BarcodeElement(50 + offset, 250 + offset)
        # Name the font its value prints in, so that it prints at a size the
        # editor can set. Left unnamed, the printer sets the value in font A,
        # at a size that goes by the module width.
        if element.show_text and element.font is None:
            element.font = element.DEFAULT_FONT
            element.sync_box()
        return self._append(element, at)

    def add_image_element(self, image_path: str, at=None, page: int = 1,
                          crop=imagecrop.FULL) -> ImageElement:
        """An image of a file: a JPEG or PNG in a 200-dot box, or the part
        `crop` keeps of page `page` of a PDF at its actual size - an inch of
        the page an inch of label - shrunk, its shape kept, only if it is
        bigger than the label.

        A file it can't draw adds nothing and raises, saying why: a PDF
        with nothing to draw it - by default, poppler-utils not installed -
        pdfpage.PopplerMissing, and any other UnreadableImage
        (image_problem). Both are RuntimeErrors."""
        element = ImageElement(50, 50, 200, 200, image_path,
                               crop=crop, page=page, ratio_locked=True)
        # The element is its own check, so the picture it decodes stays
        # decoded for drawing
        self._require_picture(image_path, page, element)
        offset = self._stagger(20)
        element.x = element.y = 50 + offset
        size = element.actual_size(self.dpi)
        if size is not None:
            element.width, element.height = size
        else:
            # A picture: its own shape, 200 dots on its longer side
            ratio = element.shape()
            if ratio is not None and ratio >= 1:
                element.height = element.natural_height(200)
            elif ratio is not None:
                element.width = element.natural_width(200)
        self.fit_keeping_shape(element)
        return self._append(element, at)

    def set_image_locked(self, element: ImageElement, locked: bool) -> bool:
        """Lock or unlock an image's proportions. Locking one that has been
        stretched puts its height back in proportion to its width, and
        shrinks it, its shape kept, if that leaves it bigger than the label.
        False when nothing changed."""
        before = (element.ratio_locked, element.x, element.y, element.width, element.height)
        element.ratio_locked = bool(locked)
        if element.ratio_locked and not element.in_shape():
            element.height = element.natural_height(element.width)
            self.fit_keeping_shape(element)
        return before != (element.ratio_locked, element.x, element.y,
                          element.width, element.height)

    def size_image(self, element: ImageElement, width: int = None,
                   height: int = None) -> None:
        """Give an image a width or a height, as the Width and Height rows
        do; a locked image's other side follows, keeping its shape."""
        if width is not None:
            element.width = max(element.MIN_SIDE, int(width))
            if element.ratio_locked:
                element.height = element.natural_height(element.width)
        if height is not None:
            element.height = max(element.MIN_SIDE, int(height))
            if element.ratio_locked:
                element.width = element.natural_width(element.height)

    def actual_size_image(self, element: ImageElement) -> bool:
        """Put an image of a PDF page back to the page's true size, the
        part kept an inch of page to an inch of label, where it is - moved
        and shrunk with its shape kept only as far as the label needs.
        False when it already is, or has no true size (ImageElement
        .actual_size)."""
        size = element.actual_size(self.dpi)
        if size is None:
            return False
        before = (element.x, element.y, element.width, element.height)
        element.width, element.height = size
        self.fit_keeping_shape(element)
        return before != (element.x, element.y, element.width, element.height)

    def image_problem(self, path: str, page: int = 1) -> Optional[str]:
        """Why `path` - page `page` of a PDF - can't be an image's picture,
        as a sentence to show; None when it can. + Image and Replace Image
        ask before anything else, so a file they can't use is refused before
        the Crop window opens on it; add_image_element and replace_image
        raise with the same sentence."""
        try:
            self._require_picture(path, page)
        except (pdfpage.PopplerMissing, UnreadableImage) as error:
            return str(error)
        return None

    @staticmethod
    def _require_picture(path: str, page: int = 1, element=None) -> None:
        """Raise pdfpage.PopplerMissing for a PDF with no engine there to
        draw it, or UnreadableImage for any file with no picture to draw:
        what ImageElement.has_picture decides, so a file is refused exactly
        when it would draw as a broken image. `element`, if given, is an
        image of that file to ask."""
        pdfpage.require(path)
        if element is None:
            element = ImageElement(image_path=path, page=page)
        if not element.has_picture():
            raise UnreadableImage(_unreadable_reason(path, page))

    def pdf_crop_first(self, path: str) -> bool:
        """Whether adding a PDF opens the Crop window first: to choose one
        of its pages, or to choose what to keep of a page bigger than the
        label rather than have all of it shrunk to fit."""
        first = pdfpage.page(path, 1)
        if first is None:
            return False
        width, height = pdfpage.size_in_dots(path, 1, self.dpi)
        return (first.count > 1 or round(width) > self.label_width
                or round(height) > self.label_height)

    def pdf_pages(self, path: str, page: int = 1, into=None) -> pdfpage.Pages:
        """A PDF's pages as the Crop window's Page row offers them, each
        measured at its actual size on this label - or, given `into`, the
        image Replace Image puts the PDF into, measured in its box: stretched
        to fill it, or, with its proportions locked, as wide as the box and
        as tall as that page's shape makes it."""
        if into is None:
            def full(number):
                return pdfpage.size_in_dots(path, number, self.dpi)
        else:
            width, height = into.width, into.height
            locked = into.ratio_locked

            def full(number):
                shown = pdfpage.page(path, number)
                if not locked or shown is None:
                    return (float(width), float(height))
                return (float(width), width * shown.height / shown.width)
        return pdfpage.Pages(path, page, full)

    def replace_image(self, element: ImageElement, path: str, page: int = 1,
                      crop=imagecrop.FULL) -> None:
        """Put another file, or another page, into an image's box, then keep
        only `crop` of it as cropping does: at the scale the box gives it.
        Into the box as it is, stretched to fill it - or, with the image's
        proportions locked, as wide as the box and as tall as the new
        picture's shape makes it, shrunk if that is bigger than the label.

        A file it can't draw changes nothing and raises, as
        add_image_element does."""
        self._require_picture(path, page)
        element.replace(path, page)
        if element.ratio_locked:
            element.height = element.natural_height(element.width)
            self.fit_keeping_shape(element)
        self.crop_image(element, crop)

    def crop_image(self, element: ImageElement, crop) -> bool:
        """Keep only `crop` of an image's source, at the scale it prints now.

        The part kept neither grows nor shrinks and stays where it was on the
        label; the box closes in around it. Widening the crop again grows the
        box back out the same way, so a crop undone by hand lands where it
        started. Whatever then hangs off the label is brought back onto it,
        and shrunk with its shape kept only if it is bigger than the label.
        False, changing nothing, when the crop is the one it already has.
        """
        crop = imagecrop.normalise(crop)
        if crop == element.crop:
            return False
        full_width, full_height = element.uncropped_size()
        # Where the whole source's top-left corner would print
        origin_x = element.x - element.crop[0] * full_width
        origin_y = element.y - element.crop[1] * full_height
        left, top, right, bottom = crop
        x0, x1 = round(origin_x + left * full_width), round(origin_x + right * full_width)
        y0, y1 = round(origin_y + top * full_height), round(origin_y + bottom * full_height)
        element.x, element.width = x0, max(1, x1 - x0)
        element.y, element.height = y0, max(1, y1 - y0)
        element.crop = crop
        element.reload()
        self.fit_keeping_shape(element)
        return True

    def fit_keeping_shape(self, element) -> None:
        """Bring an element onto the label by moving it, and shrink it, with
        its proportions kept, only as far as it is bigger than the label."""
        scale = min(1.0, self.label_width / max(1, element.width),
                    self.label_height / max(1, element.height))
        if scale < 1.0:
            element.width = max(1, min(self.label_width, int(element.width * scale)))
            element.height = max(1, min(self.label_height, int(element.height * scale)))
        element.x = max(0, min(element.x, self.label_width - element.width))
        element.y = max(0, min(element.y, self.label_height - element.height))

    def add_stored_graphic_element(self, command: str = 'XG',
                                   device_spec: str = 'R:UNKNOWN.GRF',
                                   at=None) -> StoredGraphicElement:
        offset = self._stagger(20)
        element = StoredGraphicElement(50 + offset, 50 + offset, 200, 200,
                                       command=command, device_spec=device_spec)
        element.sync_box()
        return self._append(element, at)

    def sync_stored_graphics(self) -> bool:
        """Re-size every stored graphic to the graphic this session now has
        under its name, after one is stored, retrieved or forgotten. The box
        is not written to the file, so this is no change to the label: no
        undo entry and nothing unsaved. True if any box changed."""
        changed = False
        for element in self.elements:
            if element.element_type == 'stored_graphic':
                before = (element.width, element.height)
                element.sync_box()
                changed |= (element.width, element.height) != before
        return changed

    def _append(self, element: DesignElement, at=None) -> DesignElement:
        """Add a new element and select it.

        `at` is the point, in dots, the element was dropped at from the
        palette; the element is centred on it. Without one it stays at its
        staggered offset. Either way it is then brought fully onto the label,
        so a drop near an edge lands against that edge at full size.
        """
        self._stamp_dpi(element)
        if at is not None:
            element.x = at[0] - element.width // 2
            element.y = at[1] - element.height // 2
        # With Snap to Grid on its top-left corner goes to the nearest line, as
        # a dragged one would - and a click's, with no stagger of its own, one
        # line further down and right for every element already there. Not a
        # drag's picture, which is held by its centre whatever the grid.
        grid = self.snap_grid
        if grid is not None and grid.snap and not self._previewing:
            steps = len(self.elements) if at is None else 0
            element.x = grid.line_at(grid.nearest_line(element.x, self.dpi) + steps,
                                     self.dpi)
            element.y = grid.line_at(grid.nearest_line(element.y, self.dpi) + steps,
                                     self.dpi)
        self._fit_new_element_to_bounds(element)
        if self._previewing:
            return element
        self.elements.append(element)
        self.selected_element = element
        return element

    # Set only inside drop_preview, where _append builds without adding
    _previewing = False

    # The window's grid (zplcore.grid.Grid) while the canvas showing this
    # document has one, so a new element from the palette lands on it. A view
    # setting, not part of the label: never written, never in a snapshot, and
    # None for a document no canvas shows - a paste's fragment, a test's.
    snap_grid = None

    def drop_preview(self, kind: str, at) -> DesignElement:
        """The element a palette drop of `kind` at `at` would add, without
        adding it - what a drag shows under the pointer on its way to the
        canvas.

        Built by the very add_<kind>_element the drop calls, so its size, its
        measured text and its barcode's dpi are the dropped element's; only
        the last step, adding it and selecting it, is skipped. The document,
        its selection and its history are left as they were.
        """
        self._previewing = True
        try:
            return getattr(self, f'add_{kind}_element')(at=at)
        finally:
            self._previewing = False

    def _fit_new_element_to_bounds(self, element) -> None:
        """Bring a freshly placed element fully onto the label.

        Repositioned first and only shrunk if it is bigger than the label
        itself, so an element whose default offset overshot the label - the
        common case on a small label - is moved back onto it at full size
        rather than trimmed down to a sliver at the edge, which the
        resize-driven `_clamp_element_to_bounds` would do instead.
        """
        element.width = min(element.width, self.label_width)
        element.height = min(element.height, self.label_height)
        if element.element_type in ('circle', 'graphic_symbol'):
            element.fit(element.width, element.height)
        element.x = max(0, min(element.x, self.label_width - element.width))
        element.y = max(0, min(element.y, self.label_height - element.height))
        block = getattr(element, 'block', None)
        if block is not None:
            block.width = max(1, element.width)
            self.sync_text_width(element)

    def remove_selected(self) -> bool:
        """Delete every selected element.

        The whole selection goes, not just the primary: a user who picked three
        elements and pressed Delete meant all three.
        """
        doomed = [el for el in self.selection if el in self.elements]
        if not doomed:
            return False
        for element in doomed:
            self.elements.remove(element)
        self.clear_selection()
        # A member picked directly and deleted can leave its group with one
        # element, which is no group - and would keep Ungroup lit on what
        # looks like a loose element.
        self._dissolve_singletons({gid for el in doomed for gid in (el.group or ())})
        return True

    def clear(self):
        """Clear all elements."""
        self.elements.clear()
        self.selected_element = None

    # --- copy, paste and duplicate -------------------------------------------
    #
    # What goes on the clipboard is ZPL: the copied elements written out as a
    # label of their own. So a copy reaches another window of this program,
    # the other frontend, or a text editor, and ZPL from anywhere can be
    # pasted in - read by the same parser Open uses, so a file and a
    # clipboard have one way in between them. Duplicate never leaves the
    # document, so it copies the elements directly and loses nothing on the
    # way through ZPL.

    def paste_step(self) -> int:
        """PASTE_STEP_INCHES, in this label's dots."""
        return max(1, int(round(self.dpi * PASTE_STEP_INCHES)))

    def _detached(self, elements) -> List[DesignElement]:
        """Copies of these elements, in z-order, in only the groups they are
        wholly inside.

        What is copied is what the outline says is selected: a group every
        member of which is here comes along as a group, and one only partly
        here - the group around a directly picked member - does not, since
        its other members are not there to be grouped with. A path runs from
        the outside in, so what is kept is always the inner end of it.
        """
        chosen = [el for el in self.elements if el in elements]
        picked = {id(el) for el in chosen}
        copies = []
        for element in chosen:
            clone = _copy_element(element)
            path = element.group or ()
            keep = len(path)
            for depth, gid in enumerate(path):
                if all(id(m) in picked for m in self._members_of(gid)):
                    keep = depth
                    break
            clone.group = path[keep:] or None
            # A copy lands where it is shown. It goes on top of the label,
            # after fields it never followed, so following would move it -
            # and it is not the field it was copied from, for anything that
            # follows that one.
            clone.follows = clone.followed_to = clone.leader = None
            clone.key = None
            copies.append(clone)
        return copies

    def copy_zpl(self) -> str:
        """The selection as ZPL for the clipboard, or '' for no selection.

        Written as a label of its own at this label's size, resolution and
        fonts, so ^FXDESIGNER_DPI says what the dots were drawn for and a
        field in the document's font still names it. The label's transforms
        stay behind - an element holds its absolute position, and a copy
        written against an ^LH would land every paste off by it - and so does
        everything else that belongs to the label rather than to an element
        on it: ^PQ, the printer's settings, a stored format. ^CW and ^FL go
        along, since a field may call a letter only they define.
        """
        copies = self._detached(self.selection)
        if not copies:
            return ''
        fragment = Document(self.label_width, self.label_height, self.dpi)
        fragment.font_device = self.font_device
        fragment.font_path = self.font_path
        fragment.font_family = self.font_family
        fragment.printer_font_name = self.printer_font_name
        fragment.encoding = self.encoding
        fragment.font_identifiers = dict(self.font_identifiers)
        fragment.font_links = list(self.font_links)
        fragment.elements = copies
        return fragment.to_zpl()

    def paste_zpl(self, text: str, renderer=None) -> Pasted:
        """Add the elements a piece of ZPL describes, on top, and select them.

        Returns how many were added, and the resolution the text was drawn
        for when it was not this label's - it has then been scaled to keep
        its physical size, the answer Rescale gives for a file, without
        asking: a prompt on every paste is a nuisance, and the dots of the
        wrong head are never what a paste means. Text that records no
        resolution is taken dot for dot, unlike a file, whose missing record
        is assumed to be 203: whoever pastes it knows what they are pasting
        into. Nothing but the elements and the font table is taken; the
        label's own settings stay this label's. And the fonts and field
        numbers a pasted field meets here in a different sense, which it
        takes on - see Pasted.
        """
        from . import parser as zpl_parser
        source, drawn_at = zpl_parser.parse_zpl(text or '', renderer)
        pasted = source.elements
        if not pasted:
            return Pasted(0)
        rescaled = None
        if drawn_at and drawn_at != self.dpi:
            # About the label's origin, as a rescale is, so a field an inch
            # in from the edge is still an inch in.
            factor = self.dpi / drawn_at
            for element in pasted:
                geometry.scale_element(self, element, 0, 0, factor, factor)
                if element.element_type == 'image':
                    element.reload()
            rescaled = drawn_at
        # A pasted field may call a ^CW letter or lean on an ^FL link. The
        # table is written once, at the top, so a letter reaches every field
        # on the label: one this label assigns keeps its own assignment, and
        # one its fields call as a built-in font is not taken over either -
        # the label's other fields are printing with it. Only a letter a
        # pasted field calls is brought: any other could reach nothing but
        # this label's own fields, as a copy of a box from a label with
        # ^CWA once turned every ^AA field here into that font.
        mine = {_font_letter(el) for el in self.elements}
        kept = []
        for letter in sorted({_font_letter(el) for el in pasted} - {None}):
            theirs = _cw_for(source.font_identifiers, letter)
            ours = _cw_for(self.font_identifiers, letter)
            if theirs == ours:
                continue
            if ours is None and letter not in mine:
                self.font_identifiers[letter] = theirs
            else:
                kept.append(letter)
        self.font_links += [link for link in source.font_links
                            if link not in self.font_links]
        # A field number is shared by every field carrying it - that is how a
        # recall fills a format in - so a pasted ^FN that means something
        # else here, by its name or its data, now prints what they print.
        # It is not renumbered: the number is what the program recalling the
        # format sends data to, and a copy within one label shares it on
        # purpose.
        shared = sorted({el.field_number for el in pasted
                         if el.field_number is not None
                         and any(other.field_number == el.field_number
                                 and _field_sense(other) != _field_sense(el)
                                 for other in self.elements)})
        self._place(pasted, first_step=0)
        return Pasted(len(pasted), rescaled, tuple(kept), tuple(shared))

    def duplicate_selected(self) -> int:
        """Copy the selection in place, a step down and right, and select the
        copies. Returns how many were made."""
        copies = self._detached(self.selection)
        if copies:
            self._place(copies, first_step=1)
        return len(copies)

    def _place(self, copies, first_step: int) -> None:
        """Put copies on top of the design and make them the selection.

        Their groups get ids of their own, so a copy never joins the group it
        was copied from. The set is then stepped down and right, `first_step`
        steps to begin with and one more while it would land exactly on
        elements already there: a cut pasted back lands where it was, a paste
        of something still there lands beside it, and each paste after that
        beside the last. It moves as one box, held inside the label the way a
        drag holds a group; only a member still hanging over the edge after
        that - a copy from a larger label - is cut down, as a label shrunk
        under it would cut it.
        """
        renumbered = {}
        fresh = self._fresh_group_id()
        for clone in copies:
            if clone.group:
                for gid in clone.group:
                    if gid not in renumbered:
                        renumbered[gid] = fresh
                        fresh += 1
                clone.group = tuple(renumbered[gid] for gid in clone.group)
            # Measured against this label's font, which a pasted field with
            # none of its own now prints in - and a MaxiCode drawn for this
            # label's head, which a paste from another resolution, or from
            # text that names none, did not come in drawn for.
            self.sync_text_width(clone)
            self._stamp_dpi(clone)

        x, y, width, height = geometry.selection_bounds(copies)

        def held(step):
            dx = dy = step * self.paste_step()
            return (max(-x, min(dx, self.label_width - width - x)),
                    max(-y, min(dy, self.label_height - height - y)))

        taken = {(el.element_type, el.x, el.y, el.width, el.height)
                 for el in self.elements}

        def lands_on_another(dx, dy):
            return any((c.element_type, c.x + dx, c.y + dy, c.width, c.height)
                       in taken for c in copies)

        step = first_step
        dx, dy = held(step)
        while lands_on_another(dx, dy):
            step += 1
            further = held(step)
            if further == (dx, dy):
                break           # held against the edge; stepping moves nothing
            dx, dy = further

        for clone in copies:
            clone.x += dx
            clone.y += dy
            if (clone.x + clone.width > self.label_width
                    or clone.y + clone.height > self.label_height):
                self._clamp_element_to_bounds(clone)
        self.elements.extend(copies)
        self.select_many(copies)

    # --- z-order -------------------------------------------------------------
    #
    # These move the unit holding the primary element: the primary alone, or
    # its whole group as one run. Not the rest of a loose multi-selection -
    # what "bring forward" should mean for three elements at different depths
    # is a question of its own, and answering it badly is worse than leaving
    # it. A group is different: it has one depth by construction.
    #
    # Rebuilding the list from its units also mends a group whose members a
    # hand-edited file left scattered, the first time its depth is changed.

    def _primary_unit(self):
        """(units, index of the one holding the primary), or (units, None)."""
        units = self.units()
        primary = self.selected_element
        for i, unit in enumerate(units):
            if primary in unit:
                return units, i
        return units, None

    def can_raise(self) -> bool:
        units, i = self._primary_unit()
        return i is not None and i < len(units) - 1

    def can_lower(self) -> bool:
        units, i = self._primary_unit()
        return i is not None and i > 0

    def _reorder_units(self, units) -> None:
        self.elements = [el for unit in units for el in unit]

    def bring_forward(self) -> bool:
        if not self.can_raise():
            return False
        units, i = self._primary_unit()
        units[i], units[i + 1] = units[i + 1], units[i]
        self._reorder_units(units)
        return True

    def send_backward(self) -> bool:
        if not self.can_lower():
            return False
        units, i = self._primary_unit()
        units[i], units[i - 1] = units[i - 1], units[i]
        self._reorder_units(units)
        return True

    def bring_to_front(self) -> bool:
        if not self.can_raise():
            return False
        units, i = self._primary_unit()
        units.append(units.pop(i))
        self._reorder_units(units)
        return True

    def send_to_back(self) -> bool:
        if not self.can_lower():
            return False
        units, i = self._primary_unit()
        units.insert(0, units.pop(i))
        self._reorder_units(units)
        return True

    def element_at(self, x: int, y: int) -> Optional[DesignElement]:
        """The topmost element containing the point, or None."""
        for element in reversed(self.elements):
            if element.contains_point(x, y):
                return element
        return None

    # --- history -------------------------------------------------------------

    def snapshot(self):
        """A restorable record of the whole design.

        A shallow copy per element is enough to be independent: everything an
        edit touches is a scalar field, bar the one exception _copy_element
        handles. ImageElement's heavy attributes are either immutable (the
        decoded source) or caches keyed by (width, height, crop) and replaced
        wholesale, so sharing them between snapshots is safe and saves
        deep-copying decoded images and rendered bitmaps.

        The selection is recorded as indices rather than elements, since undo
        replaces every element object - a group selection has to come back as
        the group, not as a set of detached copies.
        """
        selected = [self.elements.index(el) for el in self.selection
                    if el in self.elements]
        # The field table is an object, so it is copied like a text element's
        # block: shared between snapshots, one edit would rewrite every undo
        # entry holding it.
        # The print settings are plain values, bar the media settings' dict,
        # which is copied for the same reason.
        printing = (self.print_quantity, self.print_pause_count,
                    self.print_replicates, self.print_override_pause,
                    self.print_cut_on_error, self.code_validation)
        return (self.label_width, self.label_height,
                [_copy_element(el) for el in self.elements], selected,
                self.fields.copy(), self.transform.copy(), printing,
                dict(self.media_settings))

    def restore(self, snap):
        """Put the design back to a snapshot taken earlier."""
        (label_width, label_height, elements, selected, table, transform,
         printing, media_settings) = snap
        # assigned directly rather than through set_label_size, which would
        # clamp elements that were already valid at this size
        self.label_width = label_width
        self.label_height = label_height
        # copied again on the way out, or the next edit would rewrite the
        # snapshot still sitting on the undo stack
        self.elements = [_copy_element(el) for el in elements]
        self.selection = [self.elements[i] for i in selected]
        self.fields = table.copy()
        self.transform = transform.copy()
        (self.print_quantity, self.print_pause_count, self.print_replicates,
         self.print_override_pause, self.print_cut_on_error,
         self.code_validation) = printing
        self.media_settings = dict(media_settings)
        # The resolution is not part of the snapshot, so an undo across a
        # change of printer would otherwise bring back a MaxiCode drawn for
        # the old one. Nor is what this session has stored, so a graphic
        # learned since the snapshot is sized from it again.
        for element in self.elements:
            self._stamp_dpi(element)
        self.sync_stored_graphics()

    # --- geometry ------------------------------------------------------------

    def align_selected(self, edge: str) -> bool:
        """Line the selection up on one edge, or centre it on one axis.

        Two or more elements line up against each other; one on its own lines
        up against the label. Returns whether anything actually moved, so an
        align that changes nothing records no undo entry - the same contract
        the z-order commands keep.
        """
        return geometry.align_elements(self, self.selection, edge)

    def set_label_size(self, width: int, height: int):
        """Set the label size and clamp elements to the new bounds."""
        self.label_width = width
        self.label_height = height
        self._clamp_elements_to_bounds()

    def _clamp_elements_to_bounds(self):
        """Ensure all elements stay within label bounds."""
        for element in self.elements:
            self._clamp_element_to_bounds(element)

    def _clamp_element_to_bounds(self, element) -> None:
        element.x = max(0, min(element.x, self.label_width - 1))
        element.y = max(0, min(element.y, self.label_height - 1))
        if getattr(element, 'ratio_locked', False) and element.element_type == 'image':
            # Shrunk into the room left, both sides by one factor, so a
            # locked image keeps its shape on a smaller label
            scale = min(1.0, (self.label_width - element.x) / max(1, element.width),
                        (self.label_height - element.y) / max(1, element.height))
            if scale < 1.0:
                element.width = max(1, int(element.width * scale))
                element.height = max(1, int(element.height * scale))
        element.width = min(element.width, self.label_width - element.x)
        element.height = min(element.height, self.label_height - element.y)
        if element.element_type in ('circle', 'graphic_symbol'):
            # Each side clamped on its own is an oval's box; a circle is the
            # largest that still fits it. A symbol's box is its h and w, so
            # a clamped box is smaller symbols rather than a box that merely
            # claims to be smaller.
            element.fit(element.width, element.height)
        block = getattr(element, 'block', None)
        if block is not None:
            # A wrapped element's box is its block, so a box clamped to the
            # label is a narrower wrap - not a box that merely claims to be
            # narrower while the text still runs to the old width - and a
            # ^TB's a shorter one. Along the lines and across them, which a
            # quarter turn swaps: the box's width is a turned block's stack
            # of lines, which this once made its wrap width on every paste
            # and every change of label size.
            run, stack = ((element.height, element.width) if element.rotated()
                          else (element.width, element.height))
            block.width = max(1, run)
            if isinstance(block, TextBlock):
                block.height = max(1, stack)
            self.sync_text_width(element)

    def rescale(self, factor: float) -> None:
        """Scale the whole design by `factor`, keeping its physical size.

        Used when a label drawn for one head resolution is opened for another:
        ZPL is in dots, so 812 dots is 4in at 203dpi but 2.7in at 300dpi.
        What each element does with the factor is geometry.scale_element's -
        the same rule a group resize applies - about the label's origin.
        """
        if factor <= 0 or factor == 1.0:
            return

        def s(v):
            return max(1, int(round(v * factor)))

        self.label_width = s(self.label_width)
        self.label_height = s(self.label_height)

        # Settled first, so a field moved off its chain since the last paint
        # is known to be before the scale moves everything.
        self.follow_chains()
        for el in self.elements:
            point = geometry.typeset_point(el)
            geometry.scale_element(self, el, 0, 0, factor, factor)
            if el.typeset is not None:
                # The point its ^FT names scales outright, as an ^FO's does.
                # Found from a corner and a size that each came out in whole
                # dots, it could be a dot off the fields it was level with.
                here = geometry.typeset_point(el)
                el.x += int(round(point[0] * factor)) - here[0]
                el.y += int(round(point[1] * factor)) - here[1]
            if el.element_type == 'image':
                # the bitmap re-dithers from the source at the new size
                el.reload()
            if el.follows:
                # Still following the field before it: the scale moved both,
                # and a dot of rounding between the two must not read as the
                # user having moved it.
                here = geometry.typeset_point(el)
                el.followed_to = tuple(here[axis] if el.follows[axis] else None
                                       for axis in (0, 1))
        self.follow_chains()

    def follow_chains(self) -> None:
        """Put every field whose ^FT left a coordinate out where the field
        before it now leaves the pen (geometry.pen_after): where a line of
        text ends, or where anything else was put.

        Such a field is written back without the coordinate (origin_zpl), so
        the printer goes on placing it after that field whatever it becomes,
        and the design has to follow too: an edit that lengthens a line moves
        the fields strung after it, as it will on the label. The field before
        is the last one that prints and moves the pen (geometry.moves_pen) -
        a hidden one is never sent - and before the first, the pen is at the
        label's corner.

        A coordinate goes on following while the field sits where the chain
        last put it, or where it puts it now - so a field dragged along with
        the one before it still follows - and one moved anywhere else stays
        where it was put, written with the coordinate from then on. Nothing
        written changes for a field that still follows, so this runs as often
        as the canvases paint.

        It follows one field, not whichever comes before it. Once the field
        it followed stops coming right before it - brought to front, deleted,
        hidden, or another put between them - it stays where it is and is
        written there: following the new one moved it, and after a first
        field brought to front the rest went to the label's corner, above the top
        edge. Undo puts the chain back with the field.
        """
        before = None
        for element in self.elements:
            if element.follows and element.typeset is not None:
                self._follow(element, before)
            if element.print_enabled and geometry.moves_pen(element):
                before = element

    def _pen_after(self, element) -> tuple:
        """Where the printer's pen stops after `element`, or the label's own
        corner for None, whatever its ^LH, as on a ZT410. Asked only of a
        field something follows, since a text field placed by ^FO has its
        baseline measured from its face."""
        if element is None:
            return (0, 0)
        depth = geometry.typeset_depth(element, self.font_path, self.dpi)
        return geometry.pen_after(element, depth,
                                  geometry.typeset_point(element))

    def _follow(self, element, before) -> None:
        """Move one follower's following coordinates to where `before` ends,
        or stop an axis following once the element has been moved off it -
        or stop it following at all where `before` is not its leader."""
        leader = element_key(before) if before is not None else LABEL_HOME
        if element.leader is not None and element.leader != leader:
            element.follows = element.followed_to = element.leader = None
            return
        pen = self._pen_after(before)
        still = geometry.following(element)
        here = geometry.typeset_point(element)
        follows = list(element.follows)
        placed = list(element.followed_to or (None, None))
        shift = [0, 0]
        for axis in (0, 1):
            if not follows[axis]:
                continue
            if still[axis] or here[axis] == pen[axis]:
                shift[axis] = pen[axis] - here[axis]
                placed[axis] = pen[axis]
            else:
                follows[axis], placed[axis] = False, None
        element.x += shift[0]
        element.y += shift[1]
        element.follows = tuple(follows) if any(follows) else None
        element.followed_to = tuple(placed) if element.follows else None
        element.leader = leader if element.follows else None

    # --- fonts ---------------------------------------------------------------

    def sync_text_width(self, element) -> None:
        """Resize a text element's box to the size it will print at."""
        if getattr(element, 'element_type', None) != 'text':
            return
        from . import textraster
        if element.ratio_locked:
            # Every change of size ends here - an editor's, a scale's, a new
            # face's, a new resolution's - so this is where a locked field's
            # width goes back to the one its height has in its font now.
            element.font_width = element.natural_width(None, self.font_path,
                                                       self.dpi)
        block = getattr(element, 'block', None)
        font_path = element.face(self.font_path)
        shown = self.display_text(element)
        pinned = geometry.field_anchor(element)
        by_character = element.by_character(self.font_path, self.dpi)
        if block is not None:
            # A block is sized by ^FB, not by the string: its width is fixed
            # and its height follows however many lines the text wraps into.
            cell = element.cell(self.font_path, self.dpi)
            block.fit_cell(cell)
            run, stack = textraster.block_size(
                shown, font_path, cell.height, cell.width, block, cell.row_gap)
        elif by_character:
            # Laid out a character at a time - by ^FP, or in a bitmap font's
            # cells - its frame is whatever they fill: a column top to bottom,
            # a row otherwise.
            _places, (run, stack), element.ends, _measure, _cell = \
                element.character_layout(self.font_path, self.dpi, shown)
        else:
            run, stack = (element.printed_width(self.font_path, shown,
                                                self.dpi),
                          element.font_height)
        if block is None and not by_character:
            # Kept whatever the direction, so switching one to right to left
            # measures the anchor from where the characters already are.
            measure, _font = textraster.measurer(
                font_path, element.font_height, element.font_width)
            pieces = textraster.clusters(shown)
            element.ends = ((int(round(measure(pieces[0]))),
                             int(round(measure(pieces[-1]))))
                            if pieces else (0, 0))
        # The run is along the text, so a quarter turn swaps it with the stack.
        element.width, element.height = ((stack, run) if element.rotated()
                                         else (run, stack))
        # The point the ^FO names stays where it is - that is what the
        # justification means - so a right justified string that grows grows
        # leftward, and so does a right to left one, whose ^FO names its
        # first character. Leaving the top-left fixed instead would move the
        # ^FO the file named, which reads as the designer having shifted the
        # field. Clamped at the label edge like every other move: a string
        # long enough to push the left edge off the label would otherwise
        # take the ^FO negative, which ZPL has no room for. A field placed by
        # ^FT keeps the same corner rather than its baseline point, which at
        # I and B moves with the run: both editors set the box's height
        # before this runs, and a turn changes where the point is, so the box
        # as it was cannot say where its ^FT was. The point is written from
        # wherever the corner puts it, which prints what the canvas shows.
        placing = element.placed_in(element.cell(self.font_path, self.dpi),
                                    run, stack, shown)
        if element.placing is not None:
            element.placing = placing
        anchor = geometry.field_anchor(element)
        # The first time, there was no frame to have pinned the corner of
        element.placing = placing
        if element.typeset is not None:
            element.typeset = placing.line
        if anchor != pinned:
            element.x = max(0, element.x + pinned[0] - anchor[0])
            element.y = max(0, element.y + pinned[1] - anchor[1])

    def shrink_to_block(self, element, smallest: int = 1) -> bool:
        """Make a wrapped text's font smaller until every line of it prints
        inside its block, rather than the printer dropping the lines past
        the bottom. Whether it changed.

        The block keeps its size in dots: a ^TB's height, and a ^FB's
        max_lines at the font it has now, which the smaller font then fills
        with more lines. Height and width shrink by the same factor, so the
        letters keep their shape, and only ever shrink - text that already
        fits is left at the size it was given. Neither goes below `smallest`,
        an editor's own floor, which a font that fits at no larger size is
        left at. Through the field's cell, so a bitmap font lands on one of
        its magnifications.
        """
        block = getattr(element, 'block', None)
        if getattr(element, 'element_type', None) != 'text' or block is None:
            return False
        from . import textraster
        shown = self.display_text(element)
        face = element.face(self.font_path)
        height, width = element.font_height, element.font_width
        before = element.cell(self.font_path, self.dpi)
        # The block at its fullest: every line it holds, at the font it has
        pitch = block.pitch(before.height)
        depth = block.depth(block.line_limit(pitch), pitch)

        def fits(font_height):
            element.font_height = font_height
            # Locked, the width is the height's own rather than the old one
            # scaled, which rounding would carry off the font's shape
            element.font_width = (
                element.natural_width(None, self.font_path, self.dpi)
                if element.ratio_locked
                else max(smallest, int(round(width * font_height / max(1, height)))))
            cell = element.cell(self.font_path, self.dpi)
            return textraster.fits_block(shown, face, cell.height, cell.width,
                                         block, depth, cell.row_gap)

        smallest = max(1, smallest)
        if height <= smallest or fits(height):
            element.font_height, element.font_width = height, width
            return False
        # The largest height that fits, or the floor when none does
        low, high = smallest, height - 1
        while low < high:
            middle = (low + high + 1) // 2
            if fits(middle):
                low = middle
            else:
                high = middle - 1
        fits(low)
        cell = element.cell(self.font_path, self.dpi)
        if cell[:2] == before[:2]:
            # A font with a matrix already at its smallest: nothing smaller
            # prints, so only the numbers would change
            element.font_height, element.font_width = height, width
            return False
        prints = zpl_fonts.magnified(element._matrix_code(self.font_path),
                                     element.font_height, element.font_width,
                                     self.dpi)
        if prints is not None:
            # A font with a matrix, written as the magnification of it that
            # prints rather than as whichever height in that the search
            # ended on
            element.font_height, element.font_width = prints
        if isinstance(block, FieldBlock):
            # Assigned rather than mutated: an undo snapshot may hold it
            element.block = block.copy()
            element.block.max_lines = max(1, depth // block.pitch(cell.height))
        self.sync_text_width(element)
        return True

    def sync_to_dpi(self) -> None:
        """Re-size everything whose size in dots is the resolution's, after
        the resolution changes: text in a bitmap font, whose cell is the
        resolution's (fonts.bitmap_cell), and a MaxiCode, which prints the
        same size on paper at every resolution."""
        for element in self.elements:
            self.sync_text_width(element)
            self._stamp_dpi(element)

    def _stamp_dpi(self, element) -> None:
        """Give a barcode this document's resolution, re-sizing it if that
        changes what it draws."""
        if element.element_type == 'barcode' and element.dpi != self.dpi:
            element.dpi = self.dpi
            element.sync_box()

    def set_font(self, font_path: str, font_family: str, printer_font_name: str):
        """Set the document-wide font."""
        self.font_path = font_path
        self.font_family = font_family
        self.printer_font_name = printer_font_name
        zpl_fonts.register_app_font(font_path)
        for el in self.elements:
            self.sync_text_width(el)

    def set_element_font(self, element: TextElement,
                         font_path: Optional[str], font_family: Optional[str],
                         printer_font_name: Optional[str]):
        """Set one text element's own font, or with None go back to the
        document's.

        The font size stays as it was, as it does for a single line, so a
        wrapped block's width follows the new face instead (_refit_block).
        """
        lines = self.block_lines(element)
        widest = self._widest_line(element, lines)
        element.font_path = font_path
        element.font_family = font_family
        element.printer_font_name = printer_font_name
        # The one place an element keeps a printer font name while changing
        # which font it is: a path carried in from the file would otherwise
        # be written against the new name. This font is one this app will
        # upload, so it goes to E: like any other.
        element.printer_font_spec = None
        if not printer_font_name and element.font_code == '@':
            # Read from an ^A@, and now naming no font: written as one, it
            # would print in whichever font the last ^A@ named.
            element.font_code = NEW_TEXT_FONT
        if font_path:
            zpl_fonts.register_app_font(font_path)
        self._refit_block(element, lines, widest)
        self.sync_text_width(element)

    # --- a wrapped block's lines --------------------------------------------

    def _line_need(self, element):
        """How wide a block has to be for a line of a wrapped text to print
        whole, in dots, in the face and cell it has now."""
        from . import textraster
        cell = element.cell(self.font_path, self.dpi)
        measure, _font = textraster.measurer(element.face(self.font_path),
                                             cell.height, cell.width,
                                             cell.row_gap)
        return lambda line: textraster.line_need(line, measure, cell.row_gap)

    def block_lines(self, element) -> list:
        """The lines a wrapped text breaks into now that fit its block - not
        a word a ^FB keeps whole however far past its edge it runs. Nothing
        for text that is not wrapped."""
        block = getattr(element, 'block', None)
        if getattr(element, 'element_type', None) != 'text' or block is None:
            return []
        from . import textraster
        cell = element.cell(self.font_path, self.dpi)
        need = self._line_need(element)
        return [line for line in textraster.wrap(
                    self.display_text(element), element.face(self.font_path),
                    cell.height, cell.width, block, cell.row_gap)
                if need(line) <= block.width]

    def _widest_line(self, element, lines) -> float:
        """How wide a block the widest of `lines` needs in the element's face
        now."""
        if not lines:
            return 0
        need = self._line_need(element)
        return max(need(line) for line in lines)

    def keep_breaks(self, element, lines) -> None:
        """Widen a block to the widest of the lines it broke into before, so
        they break in the same places.

        A block scaled with its font rounds the font width and the wrap width
        each on its own, and a line that filled the block can come out a dot
        wider than it: it would break a word early and every line after it
        move along, which reads as the drag having re-wrapped the text.
        """
        widest = self._widest_line(element, lines)
        if widest > element.block.width:
            element.block.width = int(math.ceil(widest))
            limit = getattr(element.block, 'limit', None)
            if limit is not None and limit < element.block.width:
                element.block.limit = element.block.width
            self.sync_text_width(element)

    def _refit_block(self, element, lines, widest) -> None:
        """Scale a wrapped block's width by how much wider or narrower
        `lines` - those it broke into before its face changed, `widest` dots
        across at their widest then - print in the face it has now.

        A new face keeps the font size, as a single line's does, so the
        block follows the text rather than the text the block: text that
        filled it still fills it, one with room to spare keeps the same
        share of it, and the lines break where they did. Left as it was, a
        narrower face left the box empty on the right, and a wider one
        re-wrapped the text into more lines than a ^FB's maximum, which the
        printer then dropped. Only the width: the font size, a ^FB's lines,
        spacing and indent and a ^TB's height are the user's.
        """
        block = getattr(element, 'block', None)
        if block is None or widest <= 0:
            return
        now = self._widest_line(element, lines)
        if now <= 0:
            return
        # Assigned rather than mutated: an undo snapshot may hold it
        element.block = block.copy()
        # The Wrap Width row's range, which a ^TB's width shares
        element.block.width = max(FieldBlock.MIN_WIDTH, min(
            FieldBlock.MAX_WIDTH, int(round(block.width * now / widest))))
        if getattr(block, 'limit', None) is not None:
            # The Wrap Width a hugging block may grow back to, in proportion
            # - but no wider than the label, which a ^FB may not be
            length = (self.label_height if element.rotated()
                      else self.label_width)
            element.block.limit = max(element.block.width, min(
                length, int(round(block.limit * now / widest))))
        self.keep_breaks(element, lines)

    # --- a field block that hugs its text -----------------------------------

    def hugs(self, element) -> bool:
        """Whether a wrapped text's block narrows to its text (hug_block):
        a ^FB holding the text it prints.

        Not text filled in when printing - an element Label.fill finds by
        its ID, a ^FN field, a serial number or the printer's clock - since
        what prints may be longer than what the canvas shows, and a block
        narrowed to the placeholder would squeeze the real data. Nor a ^TB,
        a box of fixed size by definition.
        """
        return (getattr(element, 'element_type', None) == 'text'
                and isinstance(getattr(element, 'block', None), FieldBlock)
                and not element.element_id
                and element.field_number is None
                and element.serial_increment is None
                and not element.clock_format)

    @staticmethod
    def block_place(element):
        """What hug_block keeps an edit from moving, taken before it:
        (block width, x, y, orientation), or None for text that is not in a
        field block."""
        block = getattr(element, 'block', None)
        if not isinstance(block, FieldBlock):
            return None
        return (block.width, element.x, element.y, element.orientation)

    def hug_block(self, element, before=None) -> None:
        """Narrow a field block to its widest line, or widen it back up to
        its Wrap Width, so the box holds the text with no blank strip at the
        side; `before` is block_place from ahead of the edit.

        The lines break at the Wrap Width (FieldBlock.wrap_width), which
        becomes the block's limit - or at the edge of the label, should that
        come first (wrap_room) - and the block is the widest of them, with
        the indent it hangs by and, centred, room for the space a printer
        centres it with (textraster.widest_line), so every line still fits
        and none can take the next word, which did not fit the wider width:
        ^FB breaks them where the canvas did. Never narrower
        than the font, below which a printer prints nothing of a ^FB. The
        point the lines are justified to stays where it was - their start,
        their end for right, their middle for centred - so the text does not
        move; a centred block keeps the parity of its width, so the move is
        a whole number of dots and edits do not creep.

        A block that does not hug (hugs) is left as the editor built it.
        """
        block = getattr(element, 'block', None)
        if not self.hugs(element):
            return
        from . import textraster
        if before is not None and before[3] != element.orientation:
            # Turned by this edit: where it was says nothing about where
            # its lines now run
            before = None
        limit = block.wrap_width
        cell = element.cell(self.font_path, self.dpi)
        # Never held narrower than a character, which would stack the text
        # a letter to a line
        wrap = min(limit, max(cell.width, self.wrap_room(
            element, before if before is not None
            else self.block_place(element))))
        wrapped = block.copy()
        wrapped.width, wrapped.limit = wrap, None
        printed = (self.display_text(element), element.face(self.font_path),
                   cell.height, cell.width)
        widest = textraster.widest_line(*printed, wrapped, cell.row_gap)
        width = min(wrap, max(FieldBlock.MIN_WIDTH, cell.width,
                              int(math.ceil(widest))))
        # A line that ends in a hyphen, or in a space before a \&, wants a
        # little more room than it fills to break where it did
        breaks = textraster.breaks(*printed, wrapped, cell.row_gap)
        narrowed = wrapped.copy()
        while width < wrap:
            narrowed.width = width
            if textraster.breaks(*printed, narrowed, cell.row_gap) == breaks:
                break
            width += 1
        if (block.justification == 'C' and before is not None
                and (before[0] - width) % 2 and width < wrap):
            width += 1
        hugged = block.copy()
        hugged.width = width
        hugged.limit = limit if limit != width else None
        if hugged != block:
            # Assigned rather than mutated: an undo snapshot may hold it
            element.block = hugged
            self.sync_text_width(element)
        if before is not None:
            self._keep_block_place(element, before)

    def cap_block(self, element, place) -> None:
        """Hold a field block an editor just built at its Wrap Width to the
        room the label leaves it (wrap_room), keeping the Wrap Width as its
        limit; `place` is block_place from before the edit.

        Before the font is shrunk for typing that overflows: text that would
        run off the label wraps at its edge instead, and that is the width
        the overflow is measured against. hug_block narrows it from there.
        """
        if place is None or not self.hugs(element):
            return
        block = element.block
        cell = element.cell(self.font_path, self.dpi)
        room = max(cell.width, self.wrap_room(element, place))
        if room >= block.width:
            return
        capped = block.copy()
        capped.width, capped.limit = room, block.wrap_width
        element.block = capped

    @staticmethod
    def _block_share(element) -> float:
        """How far along a field block's lines the point they are justified
        to lies, from where the block starts on the label: 0 for the start
        of left and justified lines, 1 for the end of right ones, half way
        for centred. Along the lines, which a quarter turn runs down the
        label and a half turn runs right to left: the start of an inverted
        block's lines is its right edge."""
        share = {'C': 0.5, 'R': 1.0}.get(element.block.justification, 0.0)
        return 1.0 - share if element.orientation in ('I', 'B') else share

    def wrap_room(self, element, place) -> int:
        """The widest a field block can be without running off the label,
        growing from the point its lines are justified to as it was at
        `place` (block_place): to the far edge from the start of its lines,
        to the near one from their end, and as far each way from their
        middle. A ^FB is "0 to the width of the label", the manual says.
        A block whose point is off the label already has no room the label
        can say, and is not held to any.
        """
        width, x, y, _turn = place
        share = self._block_share(element)
        down = element.rotated()
        length = self.label_height if down else self.label_width
        point = (y if down else x) + share * width
        room = float(FieldBlock.MAX_WIDTH)
        if not 0 <= point <= length:
            return int(room)
        if share > 0:
            room = min(room, point / share)
        if share < 1:
            room = min(room, (length - point) / (1 - share))
        return max(FieldBlock.MIN_WIDTH, int(room))

    @classmethod
    def _keep_block_place(cls, element, before) -> None:
        """Move a field block whose width just changed so the point its
        lines are justified to is where it was before (block_place)."""
        old_width, old_x, old_y, _turn = before
        share = cls._block_share(element)
        down = element.rotated()

        def point(x, y, width):
            return (y if down else x) + share * width

        shift = int(round(point(old_x, old_y, old_width)
                          - point(element.x, element.y, element.block.width)))
        if down:
            element.y = max(0, element.y + shift)
        else:
            element.x = max(0, element.x + shift)

    def printer_font_names(self, exclude=None, same_file=None) -> set:
        """Printer font names already used by the label's text elements.

        `same_file` leaves out the names held by elements already using that
        font file: those are not taken *from* it, they are its own name, and
        counting them would give one font a second, suffixed name that no
        later session can resolve.
        """
        return {el.printer_font_name for el in self.elements
                if el is not exclude and getattr(el, 'printer_font_name', None)
                and not (same_file
                         and getattr(el, 'font_path', None) == same_file)}

    def font_sources(self) -> dict:
        """Printer font spec ('d:NAME.TTF') -> local .ttf path, for fonts
        this label uses.

        Keyed on the whole spec rather than the bare name: the same name on
        two devices is two objects, and only the one a ^A@ actually names
        will be used - so a check keyed on the name alone would call a font
        present when it is sitting on the wrong drive, and let the print fall
        back to a substitute.

        A font loaded from a .zpl has no local file, so its value is None and it
        cannot be uploaded - only reported as missing.

        A barcode that prints no line under it uses no font, whatever the ^A
        before it names, and nor does one whose line the printer sets in a
        font of its own (BarcodeElement.takes_font).
        """
        def spec_for(element, name):
            return (getattr(element, 'printer_font_spec', None)
                    or f"{self.font_device}:{name}{zpl_fonts.FONT_EXTENSION}")

        sources = {}
        for el in self.elements:
            name = getattr(el, 'printer_font_name', None)
            if (name and getattr(el, 'show_text', True)
                    and (el.element_type != 'barcode' or el.takes_font())):
                sources.setdefault(spec_for(el, name),
                                   getattr(el, 'font_path', None))
        if self.printer_font_name:
            sources.setdefault(
                f"{self.font_device}:{self.printer_font_name}"
                f"{zpl_fonts.FONT_EXTENSION}", self.font_path)
        return sources

    # --- serialisation -------------------------------------------------------

    def _group_numbers(self) -> dict:
        """Group id -> the number it is written as: 1, 2, 3 in order of first
        appearance, walking the elements in z-order and each path from the
        outside in, so a saved file does not carry whatever ids a session's
        grouping and ungrouping left behind. A group of one is not a group
        and gets no number, at whatever depth it sits."""
        counts: dict = {}
        for element in self.elements:
            for gid in set(element.group or ()):
                counts[gid] = counts.get(gid, 0) + 1
        numbers: dict = {}
        for element in self.elements:
            for gid in element.group or ():
                if counts[gid] > 1 and gid not in numbers:
                    numbers[gid] = len(numbers) + 1
        return numbers

    @staticmethod
    def _group_marker(element, numbers: dict) -> str:
        """The ^FXDESIGNER_GROUP line for this element, or '' for none: its
        path as written numbers, outermost first, the levels that are not
        groups left out."""
        path = [numbers[gid] for gid in element.group or () if gid in numbers]
        if not path:
            return ''
        return "^FXDESIGNER_GROUP:" + ",".join(str(n) for n in path) + "\n"

    def to_zpl(self, *, explicit_flips: bool = False) -> str:
        """Generate ZPL code from the elements, with the label size settings.

        explicit_flips is passed through to the label transform (see
        LabelTransform.to_zpl), which states ^LH and ^LS by it as well, and
        exists for the print path, not for saving a file. ^CV and ^CI ride on
        it too, being sticky at the printer the same way.
        """
        # A field dragged along with the one it follows, and not painted since,
        # is still following it - which only the chain can say.
        self.follow_chains()
        # Before the fields, because ^LH is the reference point every ^FO after
        # it is measured from. Fitted to the elements first, so the offset it
        # declares is one none of them has to be written above - the commands
        # and the coordinates are then consistent by construction rather than
        # by two places agreeing.
        placed = self.transform.fitted(self._lowest_element())
        # The body first: whether it holds a byte outside ASCII decides the
        # ^CI written ahead of it.
        body = self._body_zpl(placed.field_offset())
        encoding = self._encoding_zpl(explicit=explicit_flips,
                                      unicode=not body.isascii())
        if self._some_print_otherwise(encoding):
            body = self._body_zpl(placed.field_offset(), encoding)

        zpl = "^XA\n"
        # ZPL requires ^DF immediately after ^XA: everything following it is
        # stored as text rather than printed, so anything written in between
        # would be left out of the format being saved.
        if self.stored_format:
            zpl += f"^DF{self.stored_format}^FS\n"
        # ^IL belongs at the start of the format too - it names an image to
        # load at ^FO0,0, underneath the fields that follow it.
        if self.image_load:
            zpl += f"^IL{self.image_load}\n"
        # The author's own heading, as near the top as ^DF and ^IL allow.
        zpl += _comment_lines(self.comments)
        # The encoding and the font table next: the manual wants ^CI "at the
        # beginning of each ZPL script", and a ^CW has to precede any ^A that
        # calls the letter it assigns.
        zpl += encoding
        zpl += self._font_identity_zpl()
        zpl += placed.to_zpl(explicit_flips=explicit_flips)
        # The printer's own settings, with the label transforms: both are
        # set-up for the media rather than anything on it.
        zpl += self._media_settings_zpl()
        zpl += f"^PW{self.label_width}\n"
        zpl += f"^LL{self.label_height}\n"
        # ZPL carries no resolution, so record what the dots were drawn for.
        # Printers ignore ^FX, and the value has no caret to end the comment early.
        zpl += f"^FXDESIGNER_DPI:{self.dpi}\n"
        # Before the fields, because it is a switch over the barcodes after it.
        zpl += self._code_validation_zpl(explicit=explicit_flips)
        zpl += body
        zpl += "^XZ"
        return zpl

    def _some_print_otherwise(self, encoding: str) -> bool:
        """Whether `encoding`, the ^CI this label is written under, is ^CI28
        and there may be a field here that would not print as it is under
        that."""
        return (re.match(r'\^CI28\b', encoding) is not None
                and (not self.elements
                     or any(map(self._prints_otherwise, self.elements))))

    def _prints_otherwise(self, element) -> bool:
        """Whether a printer would print `element` with other characters than
        its own under ^CI28, and what fields.keep_characters puts round it
        helps: a QR code loses some, and a backslash prints as a cent sign in
        text and in a bar code's line of text."""
        def has_cent(code):
            """Whether that font has a cent sign for it: all but two do,
            unless a ^CW has put another in the place of one of those."""
            return (code not in zpl_fonts.WITH_BACKSLASH
                    or code in self.font_identifiers)

        if element.element_type == 'text':
            return element.prints_backslash() and bool(
                element.printer_font_name or self.printer_font_name
                or has_cent(element.font_code))
        if element.element_type == 'barcode':
            return element.loses_characters() or (
                element.line_has_backslash()
                and has_cent(element.text_font()[0]))
        return False

    def _body_zpl(self, offset, encoding: str = '') -> str:
        """Everything between the format's header and its ^XZ: the elements
        in z-order, then the recalls, the ^IS saves, ^PQ and, for a format
        with no elements, the field table.

        `encoding` is the ^CI over it all where some of it would not print as
        it is under that one: such a field has what it needs round it, and
        `encoding` is stated again after it for the fields that follow.
        """
        zpl = ""
        groups = self._group_numbers()
        # Comments whose element wrote nothing, handed on to the next one
        # that does rather than lost with it.
        orphaned = []
        for element in self.elements:
            if element.element_type == 'text':
                # By keyword throughout: a text element's first parameter is
                # its printer font name, and a positional offset landed there
                # instead. The document-wide font name is only passed when
                # there is one; the device always is, since an element with a
                # font of its own still needs somewhere to put it.
                body = element.to_zpl(printer_font_name=self.printer_font_name,
                                      offset=offset,
                                      font_device=self.font_device)
            else:
                body = element.to_zpl(offset=offset)
            before = ""
            # The marker flags the next field the parser builds, so it goes
            # only in front of a field that will be there - an element with
            # nothing to write would hand its group to whatever came next.
            if body:
                # Ahead of the group marker, which has to sit directly in
                # front of the field it flags.
                before = (_comment_lines(orphaned + list(element.comments))
                          + self._group_marker(element, groups))
                orphaned = []
            else:
                orphaned += element.comments
            if element.print_enabled:
                kept = encoding and body and self._prints_otherwise(element)
                body = before + body
                zpl += (zpl_fields.keep_characters(body, encoding) if kept
                        else body)
            elif body:
                # ^FX comments only until the NEXT CARET, so the body has to be
                # base64'd - inlining it raw would leave its ^FO/^FD to execute
                # and print anyway, which is the whole point of hiding it.
                blob = _b64.b64encode(body.encode('utf-8')).decode('ascii')
                zpl += f"{before}^FXDESIGNER_NOPRINT:{blob}\n"
        # A recall call is data, not geometry: the design it fills lives on
        # the printer. Re-emitting the ^XF and the pairs is the whole of it, and
        # is what stops opening such a file and saving it from emptying it.
        for recalled in self.recalls:
            zpl += f"^XF{recalled}^FS\n"
        # ^IS saves everything drawn before it as a named image; re-emitting
        # it here, after the elements it captured, is what a save has to do
        # to keep meaning "save this design" rather than losing the request.
        for saved in self.image_saves:
            zpl += f"^IS{saved}^FS\n"
        zpl += self._print_quantity_zpl()
        if not self.elements:
            zpl += self.fields.to_zpl(encoding)
        zpl += _comment_lines(orphaned + self.trailing_comments)
        return zpl

    def _print_quantity_zpl(self) -> str:
        """^PQ, trimmed after the last parameter still worth writing.

        q, p, r, o and e are positional, so anything before the last non-default
        one has to be spelled even when it is itself still the default.
        """
        given = [self.print_quantity, self.print_pause_count,
                 self.print_replicates,
                 'Y' if self.print_override_pause else 'N',
                 'Y' if self.print_cut_on_error else 'N']
        defaults = [1, 0, 0, 'N', 'Y']
        keep = 0
        for index, value in enumerate(given):
            if value != defaults[index]:
                keep = index + 1
        if keep == 0:
            return ''
        return '^PQ' + ','.join(str(v) for v in given[:keep]) + '\n'

    def _code_validation_zpl(self, *, explicit: bool) -> str:
        """^CV, sticky at the printer like ^PO/^PM/^LR: "remains active from
        format to format until turned off by another ^CV command". A save
        writes it only when on; the print path (explicit) states it either
        way, or a job that left it on would go on validating this one.
        """
        if self.code_validation:
            return '^CVY\n'
        return '^CVN\n' if explicit else ''

    def _encoding_zpl(self, *, explicit: bool, unicode: bool) -> str:
        """^CI. What a save writes and a print sends is UTF-8, so a label with
        any byte outside ASCII is declared ^CI28 whatever the file said - a
        file that opened under a single-byte ^CI held only ASCII, so any
        non-ASCII in it now is the user's own edit. An ASCII-only label goes
        on carrying the ^CI it had, national replacements and remap pairs
        included, since under them ASCII is not always ASCII (^CI6 prints [
        as Ä). Sticky at the printer like ^CV - "we recommend that a ^CI
        command is included at the beginning of each ZPL script" - so the
        print path (explicit) states ^CI28 for a label that carried none,
        while a save writes nothing and every ASCII-only file stays as it was.
        """
        if unicode:
            return '^CI28\n'
        if self.encoding is not None:
            return f'^CI{self.encoding}\n'
        return '^CI28\n' if explicit else ''

    def _font_identity_zpl(self) -> str:
        """^CW and ^FL, verbatim, one line each - the ^FL with the ^FS the
        manual's own example gives it."""
        return (''.join(f'^CW{p}\n' for p in self.font_identifiers.values())
                + ''.join(f'^FL{p}^FS\n' for p in self.font_links))

    def _media_settings_zpl(self) -> str:
        """^PR, ^MD, ^MM, ^MN and ^MT, verbatim, one line each. Sticky at the
        printer like ^CV, but the same on the print path: none has an "off",
        and the settings a label does not carry are the operator's."""
        return ''.join(f'{cmd}{p}\n' for cmd, p in self.media_settings.items())

    def _lowest_element(self):
        """The smallest (x, y) any element is written at, or None if there
        are none.

        A coordinate that follows the field before it is not written, so it
        asks nothing of ^LH: the printer finds it after that field whatever
        the home is. Fitting the home to one - a first field that follows
        nothing sits right on it, its box above - moved the home, and with it
        where the next open found that field.
        """
        if not self.elements:
            return None
        home = self.transform.field_offset()
        written = ([], [])
        for el in self.elements:
            follows = geometry.following(el) if el.follows else (False, False)
            for axis, at in enumerate((el.x, el.y)):
                if not follows[axis]:
                    written[axis].append(at)
        return (min(written[0], default=home[0]),
                min(written[1], default=home[1]))

    def display_text(self, element) -> str:
        """What a canvas draws for an element, its ^FN placeholder included.

        Here rather than in each frontend because a placeholder shown two
        different ways in two canvases is a divergence nothing would raise an
        error about - the reason ^FB's wrapping and ^GB's rounding live in the
        core too.
        """
        getter = getattr(element, 'display_text', None)
        if getter is None:
            return getattr(element, 'text', '') or ''
        return getter(self.fields)

    def is_empty(self) -> bool:
        """True when the ZPL carries no fields, only the format wrapper.

        Tested on the emitted ZPL rather than on len(self.elements), so an
        element that serialises to nothing - an image whose source has gone
        away - counts as no content too.
        """
        body = self.to_zpl()
        for header in ('^XA', '^XZ', f'^PW{self.label_width}',
                       f'^LL{self.label_height}', f'^FXDESIGNER_DPI:{self.dpi}'):
            body = body.replace(header, '')
        # The author's comments print nothing either: a label that is only a
        # note is still an empty label.
        comments = self.comments + self.trailing_comments + [
            text for element in self.elements for text in element.comments]
        for line in _comment_lines(comments).splitlines(keepends=True):
            body = body.replace(line, '', 1)
        return not body.strip()
