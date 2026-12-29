"""
Rasterising label text for the canvas.

Drawn with the same library that measures it. TextElement.printed_width() asks
PIL for the advance width, so drawing with anything else would let the glyphs
and the box that claims to contain them disagree - and the box is what the
printer honours. Both frontends blit the result; only the wrapping into a
toolkit image differs.
"""

import unicodedata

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


def layout(text, measure, direction='H', gap=0, font_height=0):
    """Where ^FP puts each character of a one-line field.

    Returns (places, size, ends): `places` is (character, x, y) in dots in the
    field's own upright frame, `size` that frame's (width, height), and `ends`
    the advances of the first and last characters, which is what a reversed
    field's origin is measured by (geometry.field_anchor).

    H runs the characters left to right with `gap` extra dots between them;
    R runs the same row right to left, the first character at the right end;
    V stacks them top to bottom, one to a row of font_height + gap, each
    centred on a column as wide as the widest. Arithmetic over `measure`
    alone, so the fixed-width estimate lays out the same way a real face does
    and every drawing path reads the one answer - as placements() is for a
    block.
    """
    pieces = clusters(text)
    advances = [measure(piece) for piece in pieces]
    gap = max(0, int(gap or 0))
    height = max(1, int(font_height))
    ends = ((int(round(advances[0])), int(round(advances[-1])))
            if pieces else (0, 0))

    if direction == 'V':
        column = max(advances, default=0.0)
        places = [(piece, (column - advance) / 2, row * (height + gap))
                  for row, (piece, advance) in enumerate(zip(pieces, advances))]
        rows = max(1, len(pieces))
        return (places, (max(1, int(round(column))),
                         rows * height + (rows - 1) * gap), ends)

    places = []
    x = 0.0
    for piece, advance in zip(pieces, advances):
        places.append((piece, x, 0))
        x += advance + gap
    run = x - gap if pieces else 0.0
    if direction == 'R':
        places = [(piece, run - px - advance, 0)
                  for (piece, px, _y), advance in zip(places, advances)]
    return places, (max(1, int(round(run))), height), ends


def raster_directed(text, font_path, font_height, font_width, direction,
                    gap, ink=(0, 0, 0, 255), measure=None, baseline=None):
    """A ^FP field as a PIL RGBA image, already at its printed size, or None.

    Like raster_block(), nothing further is scaled by the caller: the image is
    the field's frame with headroom() rows above it. Each character is drawn at
    em size, squeezed, and centred in the cell layout() gave it - so the glyphs
    cannot drift from the box the field was sized by.
    Every row stands on its own baseline, `baseline` dots down it: a bitmap
    font's own, or a scalable font's where none is given (baseline_offset).

    `measure` is the metrics to lay out by when they are not this face's
    own: the preview draws a field with no face at all in DejaVu Sans, but
    has to place its characters where the fixed-width estimate the canvas
    sized its box by puts them.

    Cached, as raster() is, when it is laid out by the face's own - which for
    font 0 are the printer's: every font 0 field is drawn here.
    """
    height = max(1, int(font_height))
    key = None
    if measure is None:
        key = (text, font_path, zpl_fonts.em_size(font_path, height), ink,
               int(font_width), direction, gap, baseline)
        hit = _cache.get(key)
        if hit is not None:
            return hit
    try:
        font = open_face(font_path, height)
    except Exception:
        return None
    if measure is None:
        measure, _font = measurer(font_path, font_height, font_width, gap)
    places, (width, tall), _ends = layout(text, measure, direction, gap,
                                          font_height)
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
    naturals = [advance(probe, piece, font) for piece, _x, _y in places]
    cells = [measure(piece) for piece, _x, _y in places]
    overall = (sum(cells) / sum(naturals) if sum(naturals) > 0
               else max(1, int(font_width)) / height)
    fitted = isinstance(font_path, zpl_fonts.ResidentFace)
    most = MOST_STRETCH * max(1, int(font_width)) / height
    for (piece, x, y), natural, cell in zip(places, naturals, cells):
        squeeze = (min(cell / natural, most)
                   if fitted and natural > 0 and cell > 0 else overall)
        x += (cell - natural * squeeze) / 2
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


def to_editor(text: str) -> str:
    """Field data as it appears in a multi-line text box.

    ZPL has no newline: a break inside ^FD is the two characters \\&, and only
    inside a ^FB - or, taken to be the same, a ^TB - does the printer act on
    them. Here and in from_editor() is the only place the two spellings
    meet, so neither dialog has to know the rule.
    """
    return (text or "").replace(FORCED_BREAK, "\n")


def from_editor(text: str) -> str:
    """A multi-line text box's contents as ZPL field data."""
    return (text or "").replace("\r\n", "\n").replace(
        "\r", "\n").replace("\n", FORCED_BREAK)


def from_editor_unbroken(text: str) -> str:
    """A multi-line text box's contents as a ^TB's field data, which has no
    line break to write a typed one as: each is a space."""
    return " ".join((text or "").replace("\r\n", "\n").replace(
        "\r", "\n").split("\n"))


def join_lines(text: str) -> str:
    """The same text on one line, for when a block is switched off.

    Left in place, a forced break would print as the two characters it is
    written with, since nothing outside a block reads it as a break.
    """
    return " ".join(part.strip() for part in
                    (text or "").split(FORCED_BREAK) if part.strip())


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
    gap = max(0, int(gap or 0))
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
            gaps = max(0, len(clusters(text)) - 1)
            return len(text or "") * max(1, int(font_width)) + gap * gaps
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
            gaps = gap * max(0, len(clusters(text)) - 1) if gap else 0
            return sum(width(char) for char in text or "") + gaps
        return printed, font

    def measure(text):
        if not gap:
            return advance(draw, text, font) * scale
        pieces = clusters(text)
        return (sum(advance(draw, piece, font) for piece in pieces) * scale
                + gap * max(0, len(pieces) - 1))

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
    """The same for a field's own cell (model.TextCell): a resident bitmap
    font's magnified baseline, or a scalable font's."""
    return (cell.baseline if cell.baseline is not None
            else baseline_offset(cell.height))


def wrap_marked(text, font_path, font_height, font_width, block, gap=0,
                measure=None):
    """(line, ends_a_paragraph) for each line `text` breaks into in `block`.

    Greedy, like the printer: words are added until the next one would not
    fit. A single word too long for the block is left on its own line - or,
    in a ^TB, broken where it runs out of room, as a printer broke one - and
    lines past the block's limit are dropped - the printer discards them
    too, instead of overflowing the block. The block says where a line may
    break, what its data prints as, whether \\& breaks it and how many lines
    it holds: ^FB and ^TB differ in each (model.TextBlock).

    The flag is what justification needs: a line that ends a paragraph is
    short because the text ran out, not because the next word would not fit,
    so stretching it to both edges would be wrong.

    `gap` is ^FP's, which widens every line by its characters' gaps and so
    wraps it sooner. `measure` is the metrics to wrap by when they are not
    the face's own - see raster_directed().
    """
    if measure is None:
        measure, _font = measurer(font_path, font_height, font_width, gap)
    marked = _wrap_unlimited(text, measure, block)
    kept = marked[:block.line_limit(pitch(font_height, block))]
    if kept:
        # Whatever survives the truncation ends the text as printed, so it is
        # not stretched either.
        kept[-1] = (kept[-1][0], True)
    return kept


def _wrap_unlimited(text, measure, block):
    """wrap_marked's lines before the block's limit drops any of them."""
    marked = []
    printed = block.printed(text or "")
    paragraphs = (printed.split(FORCED_BREAK) if block.forced_breaks
                  else [printed])
    for paragraph in paragraphs:
        words = block.words(paragraph)
        if not words:
            marked.append(("", True))
            continue
        current = None
        for word in words:
            if current is None and not word:
                continue                # a space where a line broke
            candidate = word if current is None else f"{current} {word}"
            if measure(candidate) <= block.width:
                current = candidate
                continue
            if current is not None:
                # the spaces the line broke at go with the break
                marked.append((current.rstrip(' '), False))
            current = word or None
            if block.breaks_words and current:
                while measure(current) > block.width:
                    piece = _longest_fit(current, measure, block.width)
                    marked.append((piece, False))
                    current = current[len(piece):]
        marked.append(((current or "").rstrip(' '), True))
    return marked


def fits_block(text, font_path, font_height, font_width, block, depth,
               gap=0) -> bool:
    """Whether every line of `text` prints inside `block`, nothing dropped
    and nothing past its sides, `depth` dots down it.

    How much depth the lines need is the block's to say (model.FieldBlock
    .needs). A ^FB keeps a word too long for it whole, so a line can run
    past its width as well as past its foot.
    """
    measure, _font = measurer(font_path, font_height, font_width, gap)
    lines = _wrap_unlimited(text, measure, block)
    if any(measure(line) > block.width for line, _last in lines):
        return False
    return block.needs(len(lines), pitch(font_height, block),
                       font_height) <= depth


def widest_line(text, font_path, font_height, font_width, block,
                gap=0) -> float:
    """How wide the widest line `text` breaks into inside `block` prints, in
    dots, 0 for no text: every line, those past the block's limit and a word
    a ^FB keeps whole past its edge included, so a block narrowed to it
    breaks every line where this one does (model.Document.hug_block)."""
    measure, _font = measurer(font_path, font_height, font_width, gap)
    return max((measure(line) for line, _last
                in _wrap_unlimited(text, measure, block)), default=0)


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
    return [line for line, _last in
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
                 ink=(0, 0, 0, 255), gap=0, measure=None, baseline=None):
    """A wrapped block as a PIL RGBA image, already at its printed size, with
    headroom() rows above it.

    Unlike raster(), nothing further is scaled by the caller: the block width
    is in final dots, so the horizontal squeeze from font_width is applied
    here, per line. With ^FP's gap each piece is laid out a character at a
    time instead, since squeezing a whole piece to its gapped width would
    widen the glyphs rather than the spaces between them - and so is font 0,
    each of whose letters has a width of its own to fit. `measure`, as for
    raster_directed(), lays the block out by other metrics than the face's,
    and `baseline` is how far down its line each one stands.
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
        for piece, x in placements(line, measure, block, last):
            if gap or resident:
                spaced = raster_directed(piece, font_path, font_height,
                                         font_width, 'H', gap, ink,
                                         None if resident else measure,
                                         baseline)
                if spaced is not None:
                    image.alpha_composite(spaced, (x, row * step))
                continue
            drawn = raster(piece, font_path, max(1, int(font_height)), ink)
            if drawn is None:
                continue
            printed = max(1, int(round(measure(piece))))
            squeezed = drawn.resize(
                (max(1, int(round(printed + 2 * MARGIN * max(1, int(font_width))
                                  / max(1, int(font_height))))), drawn.height),
                PILImage.LANCZOS)
            image.alpha_composite(squeezed, (x, row * step))
    return image


def placements(line, measure, block, last):
    """(piece, x) pairs placing one line inside the block, x in dots.

    One piece for the ordinary justifications. For `J` the line is placed word
    by word, with the slack shared out among the gaps so it meets both edges -
    which is the whole of justified text, and cannot be expressed as a single
    starting x. The line that ends a paragraph is placed like a left-aligned
    one, as the printer leaves it.
    """
    width = int(round(measure(line)))
    if block.justification != 'J' or last:
        return [(line, _justified_x(width, block))]

    words = line.split()
    widths = [measure(word) for word in words]
    slack = block.width - sum(widths)
    if len(words) < 2 or slack < 0:
        return [(line, _justified_x(width, block))]

    gap = slack / (len(words) - 1)
    places = []
    x = 0.0
    for word, advance in zip(words, widths):
        places.append((word, int(round(x))))
        x += advance + gap
    return places


def _justified_x(line_width, block):
    """Where a line of `line_width` dots starts inside the block."""
    if block.justification == 'C':
        return max(0, (block.width - line_width) // 2)
    if block.justification == 'R':
        return max(0, block.width - line_width)
    return max(0, block.indent)
