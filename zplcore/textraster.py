"""
Rasterising label text for the canvas.

Drawn with the same library that measures it. TextElement.printed_width() asks
PIL for the advance width, so drawing with anything else would let the glyphs
and the box that claims to contain them disagree - and the box is what the
printer honours. Both frontends blit the result; only the wrapping into a
toolkit image differs.
"""

import dataclasses
import unicodedata
from typing import NamedTuple

from PIL import (Image as PILImage, ImageDraw as PILImageDraw,
                 ImageFont as PILImageFont)

from . import font0
from . import fonts as zpl_fonts

# One entry per string at one size. It exists because the whole string is drawn
# rather than a truncated preview of it, and a drag can repaint many times a
# second - so it has to hold every string of a full label at once, or each
# repaint would draw them all again.
_CACHE_LIMIT = 256
_cache = {}

# Padding around the glyphs, so an overhanging edge is not clipped
MARGIN = 2

# How much wider than its own shape a stand-in's glyph is drawn to fill the
# width font 0 gives it. Past that it is centred instead: font 0 leaves a good
# deal of room around a |, + or <, and a | drawn right across it is a block.
MOST_STRETCH = 1.5


def open_face(font_path: str, font_height):
    """The face at the size that draws text font_height dots tall - the
    height itself, or for a face standing in for font 0 the size that gives it
    font 0's cap height (fonts.em_size). Every face opened to measure or draw a
    field comes from here, so the box and the glyphs cannot be sized apart."""
    size = zpl_fonts.em_size(font_path, font_height)
    try:
        return PILImageFont.truetype(font_path, size)
    except TypeError:
        # Pillow before 10.1 opens a face at a whole size only
        return PILImageFont.truetype(font_path, max(1, int(round(size))))


def advance(draw, text, font) -> float:
    """The advance width of `text` in `font`, less its line breaks.

    A line break in ^FD is not a character: the printer discards it - the
    manual says so of a block's, where only \\& breaks a line - and the
    preview never sees one, since it reads a file a line at a time. The
    parser keeps it, so a field written ^FDtext on one line and ^FS on the
    next ends in one, and PIL will not measure a string that has one.
    """
    return draw.textlength((text or "").replace('\r', '').replace('\n', ''),
                           font=font)


def headroom(font_height) -> int:
    """Rows every text raster here has above the field's own top.

    A printer stands text on its baseline and lets what is tall rise out of the
    cell: the accent on a capital goes well above the y an ^FO names. So a
    raster starts this far above the field's frame, and is drawn this far up.
    """
    return max(1, int(font_height)) // 2


def raster(text: str, font_path: str, font_height: int, ink=(0, 0, 0, 255)):
    """The text as a PIL RGBA image with transparent background, or None.

    It stands on its baseline (baseline_offset), headroom() rows further down
    the image, whatever letters it has: lined up by the top of its own ink
    instead, "ace" would stand as high as "ACE".

    Cached by (text, font, height, ink) - not by the element - so two elements
    sharing a string, a face and an ink colour share the raster. `ink` is what
    a ^FR field draws with, white instead of black.
    """
    # A line break is not a character - see advance()
    text = (text or "").replace('\r', '').replace('\n', '') or " "
    height = max(1, int(font_height))
    key = (text, font_path, zpl_fonts.em_size(font_path, height), ink)
    hit = _cache.get(key)
    if hit is not None:
        return hit

    try:
        font = open_face(font_path, height)
    except Exception:
        return None

    bbox = PILImageDraw.Draw(PILImage.new('RGBA', (1, 1))).textbbox(
        (0, 0), text, font=font, anchor='ls')
    width = max(1, bbox[2] - bbox[0])
    top, baseline = headroom(height), baseline_offset(height)
    tall = max(height, baseline + bbox[3] + MARGIN)

    image = PILImage.new('RGBA', (width + 2 * MARGIN, top + tall), (0, 0, 0, 0))
    PILImageDraw.Draw(image).text((MARGIN - bbox[0], top + baseline), text,
                                  fill=ink, font=font, anchor='ls')

    return _keep(key, image)


def _keep(key, image):
    """Cache `image`, starting over when the cache is full."""
    if len(_cache) >= _CACHE_LIMIT:
        _cache.clear()
    _cache[key] = image
    return image


def clear_cache():
    """Drop every cached raster. Used by the tests."""
    _cache.clear()


# --- field direction (^FP) -------------------------------------------------

def clusters(text):
    """The characters ^FP places one at a time.

    Each is a base character with the combining marks that follow it - what
    the manual calls combining semantic clusters. Placing a code point at a
    time would give an accent a cell of its own, a row below the letter it
    belongs on.
    """
    pieces = []
    for char in text or "":
        if pieces and unicodedata.combining(char):
            pieces[-1] += char
        else:
            pieces.append(char)
    return pieces


def after(piece, gap) -> int:
    """The dots that follow `piece`: a model.Gap has its own for a space, and
    a plain number goes after every character alike."""
    return getattr(gap, 'after_space', gap) if piece == ' ' else int(gap)


def gaps(pieces, gap) -> int:
    """The dots `gap` adds between these characters."""
    return sum(after(piece, gap) for piece in pieces[:-1])


def layout(text, measure, direction='H', gap=0, font_height=0, row=None):
    """Where ^FP puts each character of a one-line field.

    Returns (places, size, ends): `places` is (character, x, y) in dots in the
    field's own upright frame, `size` that frame's (width, height), and `ends`
    the advances of the first and last characters, which is what a reversed
    field's origin is measured by (geometry.field_anchor).

    H runs the characters left to right with `gap` extra dots after each;
    R runs right to left from the first character at the right end, each with
    its gap to the right of it still; V stacks them top to bottom, one to a
    row of font_height + gap - or of `row` + gap in a font whose rows are
    closer than it is high - each centred on a column as wide as the widest -
    except that a space, unless it comes first, goes down only by its own
    width and gap, as a printer had it. Arithmetic over `measure`
    alone, so the fixed-width estimate lays out the same way a real face does
    and every drawing path reads the one answer - as placements() is for a
    block.
    """
    pieces = clusters(text)
    advances = [measure(piece) for piece in pieces]
    gap = 0 if gap is None else gap
    height = max(1, int(font_height))
    row = height if row is None else row
    ends = ((int(round(advances[0])), int(round(advances[-1])))
            if pieces else (0, 0))

    if direction == 'V':
        column = max(advances, default=0.0)
        places = []
        y = 0.0
        for piece, advance in zip(pieces, advances):
            places.append((piece, (column - advance) / 2, y))
            y += (advance + after(piece, gap) if piece == ' ' and y
                  else row + int(gap))
        stack = y - int(gap) + height - row if pieces else height
        return places, (max(1, int(round(column))),
                        max(1, int(round(stack)))), ends

    places = []
    x = 0.0
    for piece, advance in zip(pieces, advances):
        places.append((piece, x, 0))
        x += advance + after(piece, gap)
    # The gap at the right end of the row is not part of the field's box
    run = (x - after(pieces[0 if direction == 'R' else -1], gap)
           if pieces else 0.0)
    if direction == 'R':
        places = [(piece, x - px - advance - after(piece, gap), 0)
                  for (piece, px, _y), advance in zip(places, advances)]
    return places, (max(1, int(round(run))), height), ends


# The hyphen font 0 breaks a long word with, which it has as this character:
# a third the width of its own -
SOFT_HYPHEN = '\u00ad'
# Where a ^FB's soft hyphen is, in the words it wraps: nothing typed can be it
SOFT_BREAK = '\x02'


def _glyph(piece):
    """The character a face draws for `piece`: few draw a soft hyphen."""
    return piece.replace(SOFT_HYPHEN, '-')


def raster_directed(text, font_path, font_height, font_width, direction,
                    gap, ink=(0, 0, 0, 255), measure=None, baseline=None,
                    letters=None):
    """A ^FP field as a PIL RGBA image, already at its printed size, or None.

    Like raster_block(), nothing further is scaled by the caller: the image is
    the field's frame with headroom() rows above it. Each character is drawn at
    em size, squeezed, and centred in the cell layout() gave it - so the glyphs
    cannot drift from the box the field was sized by.
    Every row stands on its own baseline, `baseline` dots down it: the
    font's own, or a scalable font's where none is given (baseline_offset).
    `letters` is the font height the characters are drawn at, and the rows of
    a column are apart, where that is not the frame's, `font_height`
    (model.TextCell).

    `measure` is the metrics to lay out by when they are not this face's
    own: the preview draws a field with no face at all in DejaVu Sans, but
    has to place its characters where the fixed-width estimate the canvas
    sized its box by puts them.

    Cached, as raster() is, when it is laid out by the face's own - which for
    font 0 are the printer's: every font 0 field is drawn here.
    """
    height = max(1, int(font_height))
    letters = height if letters is None else letters
    key = None
    if measure is None:
        key = (text, font_path, zpl_fonts.em_size(font_path, letters), ink,
               int(font_width), direction, gap, after(' ', gap), baseline,
               height)
        hit = _cache.get(key)
        if hit is not None:
            return hit
    try:
        font = open_face(font_path, letters)
    except Exception:
        return None
    if measure is None:
        measure, _font = measurer(font_path, font_height, font_width, gap)
    places, (width, tall), _ends = layout(text, measure, direction, gap,
                                          font_height, letters)
    probe = PILImageDraw.Draw(PILImage.new('RGBA', (1, 1)))
    top = headroom(height)
    stands = top + (baseline_offset(height) if baseline is None else baseline)
    # Room below the last row for its descenders, and to the right for an
    # overhanging last glyph, as raster() pads its own
    image = PILImage.new('RGBA', (width + 2 * MARGIN,
                                  top + tall + height // 2), (0, 0, 0, 0))
    # One squeeze for every character, as the whole-string raster has: laid
    # out by the face's own metrics it is font_width / font_height and each
    # glyph fills its cell exactly; laid out by the fixed-width estimate a
    # narrow glyph is centred in its cell rather than stretched to fill it.
    # Font 0's cells are the printer's own widths for letters another face
    # draws, so there each letter is fitted to its cell by itself, as far as
    # MOST_STRETCH.
    naturals = [advance(probe, _glyph(piece), font) for piece, _x, _y in places]
    cells = [measure(piece) for piece, _x, _y in places]
    overall = (sum(cells) / sum(naturals) if sum(naturals) > 0
               else max(1, int(font_width)) / letters)
    fitted = isinstance(font_path, zpl_fonts.ResidentFace)
    most = MOST_STRETCH * max(1, int(font_width)) / letters
    for (piece, x, y), natural, cell in zip(places, naturals, cells):
        squeeze = (min(cell / natural, most)
                   if fitted and natural > 0 and cell > 0 else overall)
        x += (cell - natural * squeeze) / 2
        piece = _glyph(piece)
        box = font.getbbox(piece, anchor='ls')
        glyph = PILImage.new('RGBA', (max(1, max(box[2], int(natural)))
                                      + 2 * MARGIN,
                                      stands + max(0, box[3]) + MARGIN),
                             (0, 0, 0, 0))
        PILImageDraw.Draw(glyph).text((MARGIN, stands), piece, fill=ink,
                                      font=font, anchor='ls')
        if abs(squeeze - 1.0) > 1e-6:
            glyph = glyph.resize((max(1, int(round(glyph.width * squeeze))),
                                  glyph.height), PILImage.LANCZOS)
        # The glyph's own margin sits left of where the character starts,
        # and the first character starts at the frame's edge: what would
        # land left of the image is only that blank margin, so it is cut.
        left = int(round(x - MARGIN * squeeze))
        image.alpha_composite(glyph, (max(0, left), int(round(y))),
                              (max(0, -left), 0))
    return _keep(key, image) if key is not None else image


# --- field blocks (^FB) and text blocks (^TB) ---------------------------------

# A forced line break inside ^FD, which is how ZPL splits a block by hand
FORCED_BREAK = '\\&'


def to_editor(text: str, block=None) -> str:
    """Field data as it appears in a multi-line text box: as it prints, but
    for a ^TB's, which is shown as it is written.

    ZPL has no newline: a break inside ^FD is the two characters \\&, and only
    inside a ^FB does the printer act on them, or on the two that are a
    backslash there. `block` is the one the text is in, which knows how its
    data reads. Here and in from_editor() is the only place the two spellings
    meet, so neither dialog has to know the rule. A break in text with no
    block shows as one too, since editing it gets it a block.
    """
    if block is None:
        return (text or "").replace(FORCED_BREAK, "\n")
    if not block.forced_breaks:
        return text or ""
    return "\n".join(block.paragraphs(text or ""))


def from_editor(text: str) -> str:
    """A multi-line text box's contents as a ^FB's field data."""
    return (text or "").replace("\\", "\\\\").replace("\r\n", "\n").replace(
        "\r", "\n").replace("\n", FORCED_BREAK)


def from_editor_unbroken(text: str) -> str:
    """A multi-line text box's contents as a ^TB's field data, which has no
    line break to write a typed one as: each is a space."""
    return " ".join((text or "").replace("\r\n", "\n").replace(
        "\r", "\n").split("\n"))


def typed_data(typed: str, element, kind) -> str:
    """The field data for `typed`, what the text box of `element` holds, when
    its rows ask for a `kind` of block, 'FB' or 'TB', or None for none.

    A box that says what the field did already leaves it as it is spelled: a
    file may have a backslash in a ^FB that a printer drops, which the box
    does not show. With no block asked for it is still in the one the element
    has, which join_lines() takes it out of, or in the ^FB that a line break
    in it is about to get it.
    """
    now = getattr(element.block, 'KIND', None)
    kind = kind or now
    if kind == now and typed == to_editor(element.text, element.block):
        return element.text
    if kind == 'TB':
        return from_editor_unbroken(typed)
    return from_editor(typed) if kind or "\n" in typed else typed


def join_lines(text: str, block=None) -> str:
    """The data of a field in `block` on one line, for when that is switched
    off.

    Left in place, a forced break would print as the two characters it is
    written with, since nothing outside a block reads it as a break, and a
    backslash as the two it is.
    """
    return " ".join(part.strip() for part in
                    to_editor(text, block).split("\n") if part.strip())


def measurer(font_path, font_height, font_width, gap=0):
    """Advance width of a string in printed dots, however little is known.

    The printer scales the em square to font_width x font_height, so a width
    measured at font_height scales by font_width / font_height - the same rule
    TextElement.printed_width() uses, so a wrap and the box that holds it
    cannot disagree. Font 0's widths are the printer's own, whatever face
    draws it (font0). With no face there are no metrics, and the built-in
    fixed-width estimate is all there is.

    `gap` is ^FP's extra dots between characters. With one, the string is
    measured a character at a time, as the printer places it - so a single
    character measures the same with a gap as without.
    """
    height = max(1, int(font_height))
    gap = 0 if gap is None else gap
    font = None
    if font_path:
        try:
            font = open_face(font_path, height)
        except Exception:
            font = None
    if font is None:
        if not gap:
            return lambda text: len(text) * max(1, int(font_width)), None

        def fixed(text):
            return (len(text or "") * max(1, int(font_width))
                    + gaps(clusters(text), gap))
        return fixed, None

    draw = PILImageDraw.Draw(PILImage.new('RGBA', (1, 1)))
    scale = max(1, int(font_width)) / height

    if isinstance(font_path, zpl_fonts.ResidentFace):
        def width(char):
            dots = font0.char_width(char, font_width)
            # One the printer was not measured for is as wide as the face
            # that draws it has it, in whole dots as the rest are
            return (dots if dots is not None
                    else int(round(advance(draw, char, font) * scale)))

        def printed(text):
            return (sum(width(char) for char in text or "")
                    + (gaps(clusters(text), gap) if gap else 0))
        return printed, font

    def measure(text):
        if not gap:
            return advance(draw, text, font) * scale
        pieces = clusters(text)
        return (sum(advance(draw, piece, font) for piece in pieces) * scale
                + gaps(pieces, gap))

    return measure, font


def baseline_offset(font_height) -> int:
    """Dots from the top of a scalable font's cell down to the baseline.

    ^FT names the baseline where ^FO names the top, so converting one into the
    other needs this, and it is where every letter is drawn. The manual:
    "The baselines for all scalable fonts are calculated against the dot size
    of the cell. The baseline is 3/4 down from the top of the cell." So it is
    not the font file's ascent: Liberation Sans, Carlito, FreeSerif and font 0
    all printed on it alike. Rounded down, as they printed.
    """
    return (3 * max(1, int(font_height))) // 4


def cell_baseline(cell) -> int:
    """The same for a field's own cell (model.TextCell): a baseline of the
    font's own, or a scalable font's."""
    return (cell.baseline if cell.baseline is not None
            else baseline_offset(cell.height))


@dataclasses.dataclass(frozen=True)
class Ending:
    """How a line of a block came to end, and to begin: what placing it
    needs. True where the line ends its paragraph."""
    last: bool = False
    # Ended at a \& with no space before it, or in the middle of a word: any
    # other line has the space it broke at after it, which a printer counts
    # when it centres one
    closed: bool = False
    # Carries on the line above, so ^FB's indent moves it along
    hangs: bool = False
    # In the middle of a word too long for the block
    split: bool = False

    def __bool__(self):
        return self.last


def line_need(line, measure, gap=0) -> float:
    """The block a line needs to print unbroken. A printer counts the gap
    after its last character - a bitmap font's, or ^FP's - with the others."""
    return measure(line) + (after(line[-1], gap) if line else 0)


def wrap_marked(text, font_path, font_height, font_width, block, gap=0,
                measure=None):
    """(line, Ending) for each line `text` breaks into in `block`.

    Greedy, like the printer: words are added until the next one would not
    fit. A word too long for any line of the block is broken where it runs out
    of room, by a ^FB with a hyphen. Lines past the block's limit are dropped
    from a ^TB, and in a ^FB print over its last one. The block says where a line may
    break, what its data prints as, whether \\& breaks it and how many lines
    it holds: ^FB and ^TB differ in each (model.TextBlock).

    The Ending is true for a line that ends a paragraph, which justification
    needs: such a line is short because the text ran out, not because the next
    word would not fit, so stretching it to both edges would be wrong.

    `gap` is ^FP's, which widens every line by its characters' gaps and so
    wraps it sooner. `measure` is the metrics to wrap by when they are not
    the face's own - see raster_directed().
    """
    if measure is None:
        measure, _font = measurer(font_path, font_height, font_width, gap)
    marked = _wrap_unlimited(text, measure, block, gap, _hyphen(font_path))
    most = block.line_limit(pitch(font_height, block))
    if len(marked) <= most or not block.overprints:
        return marked[:most]
    # The rest print on the last line there is room for (row_top), none of
    # them justified
    return marked[:most - 1] + [
        (line, dataclasses.replace(ending, last=True))
        for line, ending in marked[most - 1:]]


def _hyphen(font_path) -> str:
    """The hyphen a printer breaks a long word with: font 0 has one a third
    the width of its own -, and a bitmap font the same one."""
    return (SOFT_HYPHEN if isinstance(font_path, zpl_fonts.ResidentFace)
            else '-')


def _wrap_unlimited(text, measure, block, gap=0, hyphen='-'):
    """wrap_marked's lines before the block's limit drops any of them."""
    printed = block.paragraphs(text or "", SOFT_BREAK)
    if block.breaks_words:
        lines = _wrap_text_block(block.words(printed[0]), measure,
                                 block.width, gap)
        return [(line, Ending(row == len(lines) - 1, split, row > 0, split))
                for row, (line, split) in enumerate(lines)]
    laid = []
    paragraphs = [block.words(part) for part in printed]
    while paragraphs:
        words = paragraphs.pop(0)
        part = _wrap_field_block(words, measure, block, gap, hyphen)
        while part.broken and paragraphs:
            # A \& straight after a word that took a hyphen prints as a space
            words = words + paragraphs.pop(0)
            part = _wrap_field_block(words, measure, block, gap, hyphen)
        laid.append((part, words[-1] != ''))
    marked = []
    for number, (part, solid) in enumerate(laid):
        lines = part.lines
        returned = number < len(laid) - 1
        closed = returned and solid
        # A last word that did not fit and has its \& straight after it stands
        # on a line of its own, as one the \& started: with no indent, and
        # the line it did not fit on not justified
        alone = closed and part.pushed
        # Full to the edge with the space after it, it ends as any other line
        full = part.full and not closed
        for row, (line, split) in enumerate(lines):
            left = len(lines) - 1 - row
            marked.append((line, Ending(
                left <= alone and not (full and not left),
                bool(split) or closed and not left,
                row > 0 and not (alone and not left), split is True)))
        if full and returned:
            # ... and the \& then ends the empty one after it
            marked.append(('', Ending(True)))
    return marked


def _wrap_text_block(words, measure, width, gap):
    """One paragraph of a ^TB as (line, whether it broke a word)."""
    lines = []
    current = None
    for word in words:
        if current is None and not word:
            continue                # a space where a line broke
        candidate = word if current is None else f"{current} {word}"
        if line_need(candidate, measure, gap) <= width:
            current = candidate
            continue
        if current is not None:
            # the spaces the line broke at go with the break
            lines.append((current.rstrip(' '), False))
        current = word or None
        while current and line_need(current, measure, gap) > width:
            piece = _longest_fit(current, measure, width - gap)
            lines.append((piece, True))
            current = current[len(piece):]
    lines.append(((current or "").rstrip(' '), False))
    return lines


class _Paragraph(NamedTuple):
    """A paragraph of a ^FB, wrapped."""
    lines: list         # (line, whether it broke a word) for each, or
                        # SOFT_BREAK where it did at a soft hyphen
    broken: bool        # whether it ends in what is left of a broken word
    pushed: bool        # whether its last line is a word the last had no room
                        # for, though it had for the space before it
    full: bool          # whether the space after it reaches the block's edge


def _wrap_field_block(words, measure, block, gap, hyphen) -> _Paragraph:
    """One paragraph of a ^FB in lines, as a printer broke them.

    One space is lost where a line breaks, and any more stay with it if there
    is room for all of them. A line that carries on another has the indent
    less to print in. A word longer than the block starts where the line has
    got to, a hyphen after as much of it as leaves a dot to spare, rather than
    on a line of its own, and what is left of it goes on breaking until there
    is room for a hyphen after that too, though none prints there. A word that
    fits the block but not beside its indent is only broken after another
    was, or on a line the space before it started: otherwise the rest of the
    paragraph runs on after it, past the edge.

    A soft hyphen, a SOFT_BREAK in the word, divides it into parts. As many
    as fit go on the line with a hyphen after them, but for one that has its
    own, and the next starts another line. One with no room for the hyphen
    prints without, and where it is the first, on a line after the one it
    would have started, however empty that is. A part too long for a line is
    broken as a word is, from where the parts before it end, and the soft
    hyphen straight after what is left of it is a character like any other:
    a hyphen in font 0 and a blank in a bitmap font, though none is printed
    where the line ends there.
    """
    lines = []
    current = None
    broken = split = pushed = overruns = False
    spaces = 0
    indent = max(0, block.indent)

    def need(line):
        return line_need(line, measure, gap)

    def room():
        return block.width - (indent if lines else 0)

    def ended():
        """The line so far, with the spaces after it that stay with it"""
        whole = current + ' ' * spaces
        return whole[:-1] if spaces and need(whole) <= room() else current

    def full():
        """Whether the line ends at the spaces after it, whatever follows:
        there has to be room for one more than there are, or for the one"""
        return (not overruns and need(
            current + ' ' * (spaces + (spaces != 1))) >= room())

    def with_hyphen(line):
        return line if line.endswith('-') else line + hyphen

    def place(word, start, parts):
        """Put a word on the line after `start`, or as much of it as fits and
        the rest on lines of its own. `parts` are what soft hyphens leave to
        come after it."""
        nonlocal current, spaces, broken, split, pushed, overruns
        rest = joined and broken
        broken = pushed = False
        if rest:
            start += hyphen if hyphen == SOFT_HYPHEN else ' '
        if overruns or need(start + word + ''.join(parts)) <= room():
            current, spaces = start + word + ''.join(parts), 0
            return True
        if parts and need(with_hyphen(start + word)) <= room():
            current, spaces = start + word, 0
            return False
        short = (need(word) <= block.width - indent
                 or need(word) <= block.width and not split)
        if start and joined and short:
            # The soft hyphen before it is where the line ends
            overruns = need(word) > block.width - indent
            line = with_hyphen(start)
            lines.append((line if not rest and need(line) <= room()
                          else current, SOFT_BREAK))
            current, spaces = word, 0
            return False
        if start and not joined and full():
            lines.append((ended(), False))
            return place(word, '', parts)
        if start and not joined and short or parts and not start and (
                need(word) <= room()):
            overruns = need(word) > block.width - indent
            pushed = bool(start)
            lines.append((ended() if start else '', False))
            current, spaces = word, 0
            return False
        while (need(start + word + hyphen) >= room() if broken
               else need(start + word) > room()):
            pieces = clusters(word)
            count = 0
            while (count < len(pieces) - 1
                   and need(start + ''.join(pieces[:count + 1]) + hyphen)
                   < room()):
                count += 1
            if not count and start:
                # Not so much as a letter of it: the line ends before it
                lines.append((ended(), False))
            else:
                if len(pieces) == 1:
                    break           # one character, wider than the block
                # At least a letter to a line, and a hyphen if that fits
                count = max(1, count)
                piece = start + ''.join(pieces[:count])
                lines.append((piece + hyphen if need(piece + hyphen) <= room()
                              else piece, True))
                word = ''.join(pieces[count:])
                broken = split = True
            start = ''
        current, spaces = start + word, 0
        return False

    for number, word in enumerate(words):
        spaces += number > 0
        parts = [part for part in word.split(SOFT_BREAK) if part]
        if not parts:
            continue                # a space more
        if current is None:
            spaces = 0              # which a paragraph does not start with
        joined = False              # to the part of the word before it
        while parts:
            part = parts.pop(0)
            if place(part, '' if current is None else current + ' ' * spaces,
                     parts):
                break               # and all the rest of the word with it
            joined = True
    if current is None:
        return _Paragraph([("", False)], False, False, False)
    filled = full()
    lines.append((ended(), False))
    return _Paragraph(lines, broken and not spaces, pushed, filled)


def fits_block(text, font_path, font_height, font_width, block, depth,
               gap=0) -> bool:
    """Whether every line of `text` prints inside `block`, nothing dropped,
    nothing past its sides and no word broken, `depth` dots down it.

    How much depth the lines need is the block's to say (model.FieldBlock
    .needs). A ^FB breaks a word too long for it with a hyphen, which prints
    but is not what was typed, so it does not count as holding it.
    """
    measure, _font = measurer(font_path, font_height, font_width, gap)
    lines = _wrap_unlimited(text, measure, block, gap, _hyphen(font_path))
    if any(line_need(line, measure, gap)
           + (max(0, block.indent) if ending.hangs else 0) > block.width
           or ending.split and not block.breaks_words
           for line, ending in lines):
        return False
    return block.needs(len(lines), pitch(font_height, block),
                       font_height) <= depth


def breaks(text, font_path, font_height, font_width, block, gap=0) -> list:
    """Every line `text` breaks into in `block` and whether it hangs by the
    indent, however many the block has room for: what is the same for two
    widths it reads the same in."""
    measure, _font = measurer(font_path, font_height, font_width, gap)
    return [(line, ending.hangs) for line, ending in _wrap_unlimited(
        text, measure, block, gap, _hyphen(font_path))]


def widest_line(text, font_path, font_height, font_width, block,
                gap=0) -> float:
    """The narrowest `block` can be with every line `text` breaks into in it
    still breaking there and lying where it does against the others, in dots,
    0 for no text: every line counted, those past the block's limit too
    (model.Document.hug_block).

    That is the widest line, with the indent it hangs by - and, centred, more
    than the space after it, which a printer only counts where there is room
    for it to spare."""
    measure, _font = measurer(font_path, font_height, font_width, gap)
    widest = 0
    for line, ending in _wrap_unlimited(text, measure, block, gap,
                                        _hyphen(font_path)):
        if not line:
            continue
        need = line_need(line, measure, gap)
        if ending.hangs:
            need += max(0, block.indent)
        if block.justification == 'C' and not ending.closed:
            need += line_need(' ', measure, gap) + 1
        widest = max(widest, need)
    return widest


def _longest_fit(word, measure, width):
    """The longest start of `word` that fits `width` - a character at the
    least, so a block narrower than one still moves on."""
    pieces = clusters(word)
    fitting = pieces[0]
    for count in range(2, len(pieces)):
        start = ''.join(pieces[:count])
        if measure(start) > width:
            break
        fitting = start
    return fitting


def wrap(text, font_path, font_height, font_width, block, gap=0,
         measure=None):
    """The lines `text` breaks into inside `block`."""
    return [line for line, _ending in
            wrap_marked(text, font_path, font_height, font_width, block, gap,
                        measure)]


def block_size(text, font_path, font_height, font_width, block, gap=0):
    """The dots a wrapped block occupies: the block's width by its lines -
    or, for a ^TB, by its own height."""
    lines = wrap(text, font_path, font_height, font_width, block, gap)
    return block.width, block.depth(len(lines), pitch(font_height, block))


def pitch(font_height, block) -> int:
    """Dots from one baseline to the next inside a block - which the block
    says, since a ^TB spaces its lines as a printer does and a ^FB by its
    own spacing."""
    return block.pitch(font_height)


def raster_block(text, font_path, font_height, font_width, block,
                 ink=(0, 0, 0, 255), gap=0, measure=None, baseline=None,
                 letters=None):
    """A wrapped block as a PIL RGBA image, already at its printed size, with
    headroom() rows above it.

    Unlike raster(), nothing further is scaled by the caller: the block width
    is in final dots, so the horizontal squeeze from font_width is applied
    here, per line. With ^FP's gap each piece is laid out a character at a
    time instead, since squeezing a whole piece to its gapped width would
    widen the glyphs rather than the spaces between them - and so is font 0,
    each of whose letters has a width of its own to fit. `measure`, as for
    raster_directed(), lays the block out by other metrics than the face's,
    and `baseline` is how far down its line each one stands. `letters` holds
    the (height, width) each line's characters are drawn at where it is not
    the one they are laid out at (model.TextCell).
    """
    own, font = measurer(font_path, font_height, font_width, gap)
    if font is None:
        return None
    resident = isinstance(font_path, zpl_fonts.ResidentFace)
    measure = measure or own

    marked = wrap_marked(text, font_path, font_height, font_width, block, gap,
                         measure)
    step = pitch(font_height, block)
    # The block's own depth: a ^FB's lines, or a ^TB's height, which cuts
    # off the line that runs past it
    height = headroom(font_height) + block.depth(len(marked), step)
    image = PILImage.new('RGBA', (max(1, block.width), height), (0, 0, 0, 0))

    for row, (line, last) in enumerate(marked):
        if not line:
            continue
        top = block.row_top(font_height, row)
        tall, wide = (letters[min(row, len(letters) - 1)] if letters
                      else (None, font_width))
        for piece, x in placements(line, measure, block, last, gap):
            if gap or resident:
                spaced = raster_directed(piece, font_path, font_height,
                                         wide, 'H', gap, ink,
                                         None if resident else measure,
                                         baseline, tall)
                if spaced is not None:
                    image.alpha_composite(spaced, (x, top))
                continue
            drawn = raster(piece, font_path, max(1, int(font_height)), ink)
            if drawn is None:
                continue
            printed = max(1, int(round(measure(piece))))
            squeezed = drawn.resize(
                (max(1, int(round(printed + 2 * MARGIN * max(1, int(font_width))
                                  / max(1, int(font_height))))), drawn.height),
                PILImage.LANCZOS)
            image.alpha_composite(squeezed, (x, top))
    return image


def placements(line, measure, block, last, gap=0):
    """(piece, x) pairs placing one line inside the block, x in dots.

    One piece for the ordinary justifications. For `J` the line is placed word
    by word, with the slack shared out among the spaces so it meets both edges
    - which is the whole of justified text, and cannot be expressed as a
    single starting x. The odd dots go to the first of them, and the line that
    ends a paragraph is placed like a left-aligned one, as a printer does.

    `last` is the line's Ending, or only whether it ends a paragraph; `gap`
    the one between the characters, which a printer counts after the last of
    a line, or of a word, as well.
    """
    hang = max(0, block.indent) if getattr(last, 'hangs', False) else 0
    room = block.width - hang
    run = int(round(line_need(line, measure, gap)))
    if block.justification == 'J' and not last:
        words = line.split(' ')
        widths = [int(round(line_need(word, measure, gap))) for word in words]
        slack = room - sum(widths)
        if len(words) > 1 and slack >= 0:
            each, odd = divmod(slack, len(words) - 1)
            places = []
            x = hang
            for number, (word, advance) in enumerate(zip(words, widths)):
                if word:
                    places.append((word, x))
                x += advance + each + (number < odd)
            return places
    if block.justification == 'C':
        # Centred with the space it broke at, where there is room to spare for
        # one: only a line ended by \& has none, the manual's way to centre
        # the last
        space = (0 if getattr(last, 'closed', True)
                 else int(round(line_need(' ', measure, gap))))
        if run + space >= room and not line.endswith(' '):
            space = 0
        return [(line, hang + max(0, (room - run - space) // 2))]
    if block.justification == 'R':
        return [(line, max(0, block.width - run))]
    return [(line, hang)]
