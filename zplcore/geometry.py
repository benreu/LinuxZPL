"""
The geometry of editing: handles, hit-testing, dragging and resizing.

All of it in label coordinates - dots - and none of it aware of a toolkit, so
both frontends resize an element the same way. That matters more than it looks:
the resize rules decide whether the outline a user drags is the outline that
comes out of the printer, and two copies of these rules would eventually
disagree about it without ever raising an error.
"""

from typing import NamedTuple

from . import maxicode, micropdf417, postal, symbology

# Handles are squares this many dots across, and a click within this distance
# of a handle's centre counts as grabbing it.
HANDLE_SIZE = 8
HANDLE_HALF = HANDLE_SIZE // 2

# Smallest an element may be dragged down to
MIN_SIZE = 20

# Corner and edge-midpoint handles, in the order they are drawn
HANDLE_NAMES = ('tl', 'tm', 'tr', 'ml', 'mr', 'bl', 'bm', 'br')

# ^FO/^FT's third parameter: which edge of the field its x names. Left is
# ZPL's default and the only one this designer used to read, so a right
# justified field was drawn - and then saved - a whole field width to the
# right of where it prints. Auto is script dependent; for the Latin scripts a
# label designer here writes it resolves to left, and is carried unchanged.
JUSTIFY_LEFT, JUSTIFY_RIGHT, JUSTIFY_AUTO = 0, 1, 2


class Placing(NamedTuple):
    """How the frame a printer places a field's characters by differs from
    the box they print in. All in dots of the field's own upright frame, as a
    203 dpi printer placed them; FUNCTIONAL_SPEC.md section 8 has the rules.
    """
    # Down to the line an ^FT names
    line: int = 0
    # How far the frame reaches past the box, along it and down it: the point
    # an ^FO names is that frame's corner, wherever a turn has put it
    over: tuple = (0, 0)
    # From the point an ^FT names to where the pen stops, along and down
    pen: tuple = (0, 0)
    # Whether the dot an ^FT names is the last one before the line, and in the
    # characters, rather than the first one after
    inside: bool = False
    # Down to the point a right justified block's ^FO names at R, and at B
    right: tuple = (0, 0)
    # The character cell all this was worked out from (model.TextCell)
    cell: object = None


def placing(element) -> Placing:
    """A text field's or a ^GS symbol's Placing: as it was when its box was
    last measured, or as if the frame were the box where it never was."""
    return getattr(element, 'placing', None) or Placing()


def justified_origin(x: int, width: int, justify) -> int:
    """The left edge of a field whose ^FO names `x`.

    The manual's Field Interactions chart (Table 45) is the authority: with
    ^FPH, the field-direction default, the origin crosshair sits at the top
    left of a left justified field and at the top right of a right justified
    one, which extends leftward from it. What a text field's ^FP adds to that
    is field_anchor's.
    """
    return x - width if justify == JUSTIFY_RIGHT else x


def field_anchor(element) -> tuple:
    """Where the point a field's ^FO names sits in its footprint, as (dx, dy)
    from the footprint's top-left. An ^FT names a point on the field's
    baseline instead, which named_offset finds by the same justification and
    direction.

    A bar code's is measured from its bars (symbol_box), never from the line of
    text with them: a 203 dpi printer put the bars' corner on the ^FO at every
    turn, with the line above them or below, and let the line hang outside. The
    footprint holds both, so its own corner is not the one to name. Right
    justified, upright and at I and B the bars ended just left of the point;
    at R they ended on it (symbology.RIGHT_EDGE_INSIDE).

    The manual's Field Interactions charts (Tables 45-48) are the authority.
    Left to right (^FPH) and top to bottom (^FPV) the point is the footprint's
    top-left, or its top-right when right justified, at every orientation -
    which is all justified_origin() knows. Right to left (^FPR) it follows the
    characters instead:

    - left justified, the top-left of the first character's cell, wherever
      the turn has put that character: the right end upright, the bottom at
      R, and about the footprint's own top-left at I and B, where the first
      character lands there anyway
    - right justified, the top-right of the cell at the footprint's left end
      (N, I) or bottom (R, B) - the last character upright and at B, the
      first at I and R

    The right justified ^FPR cells are read off the charts' drawings and are
    not tested on a printer; FUNCTIONAL_SPEC.md section 18 says so. `ends` -
    the first and last characters' advances - is kept on a text element by
    Document.sync_text_width. A block is placed as ^FPH: the manual does not
    say what ^FB does with the direction.

    The corner is that of the frame the printer places the characters by,
    which is not quite their footprint (Placing): it holds the gap after a
    bitmap font's last character, every line a ^FB has room for, printed or
    not, and in a scalable font is a dot short. Upright and left justified the
    corner is the same one.

    The parser takes this off the point the file named and origin_zpl puts it
    back, both through named_offset, so the two are inverses by construction
    rather than by two places agreeing about a sign - which is how ^LH's
    offset went wrong, fold and unfold each doing their own arithmetic.
    """
    width, height = element.width, element.height
    right = getattr(element, 'justify', None) == JUSTIFY_RIGHT
    if getattr(element, 'element_type', None) == 'barcode':
        x, y, w, _h = symbol_box(element)
        inside = symbology.RIGHT_EDGE_INSIDE.get(element.symbology, (90,))
        if (right and not element.in_series()
                and turn(element)['angle'] in inside):
            # The dot named is the bars' last one, not the one after it
            w -= 1
        return (x + w if right else x, y)
    if getattr(element, 'element_type', None) not in ('text',
                                                      'graphic_symbol'):
        return (width if right else 0, 0)
    block = getattr(element, 'block', None)
    reversed_ = (getattr(element, 'direction', 'H') == 'R' and block is None)
    orientation = (getattr(element, 'orientation', 'N') or 'N').upper()
    placed = placing(element)
    along, down = placed.over
    if right and block is not None:
        run, _stack = frame_size(element)
        if orientation == 'R':
            return frame_point(element, 0, placed.right[0])
        if orientation == 'I':
            return (width - placed.inside, -down)
        if orientation == 'B':
            return (placed.right[1], -along)
        return (run, 0)
    if right and not reversed_:
        return (width, 0)

    first, last = getattr(element, 'ends', None) or (0, 0)
    if orientation == 'R':          # reads downward, first character at the bottom
        if right:
            return (width, max(0, height - first))
        return (-down, max(0, height - first) if reversed_ else 0)
    if orientation == 'B':          # reads upward, first character at the top
        return (width, max(0, height - last)) if right else (0, -along)
    if orientation == 'I':          # upside down, first character at the left
        return (first, 0) if right else (-along, -down)
    if right:
        return (last, 0)
    return (max(0, width - first) if reversed_ else 0, 0)


def typeset_depth(element, font_path, dpi) -> int:
    """Dots down an element to the line an ^FT names for it: the baseline of
    text, a block's last line's (TextElement.typeset_line) - down its own
    frame, which turns with it (named_offset) - the bottom of a ^GS symbol's
    cell, the bottom of a bar
    code's bars, and the bottom of everything else - the bottom-left corner
    the manual gives ^FT for boxes, bar codes and images.

    What a field placed by ^FT keeps as `typeset`, and what one placed by ^FO
    is asked for when the field after it follows it: the printer's pen stops
    on a field's baseline however the field was placed.
    """
    kind = getattr(element, 'element_type', None)
    if kind == 'text':
        return element.typeset_line(font_path, dpi)
    if kind == 'graphic_symbol':
        return element.baseline_offset()
    if kind == 'barcode' and not element.in_series():
        # Down the bars' own frame, past a line of text above them
        return frame_size(element)[1] - element.below_line()
    return element.height


def placed_run(element) -> int:
    """Dots along a bar code that a printer places it by: how far its bars
    run, but for a MicroPDF417, which one places by a width of its own
    whatever the symbol's (micropdf417.placed_width), and a MaxiCode, which
    has blank modules either side."""
    if element.symbology == 'maxicode':
        return maxicode.placed_width(element.dpi)
    if element.symbology == 'micropdf417' and not element.in_series():
        return (micropdf417.placed_width(element.micro_mode)
                * max(1, element.module_width))
    return frame_size(element)[0]


def symbol_box(element) -> tuple:
    """The box a bar code is placed by, as (x, y, width, height) from its
    footprint's top-left: all of the footprint but the line of text, which a
    turn carries round to any side. Its bars fill it, but for a
    MicroPDF417's (placed_run)."""
    run, stack = frame_size(element)
    above, below = element.text_space()
    return _turned_rects([(0, above, placed_run(element),
                           stack - above - below)], run, stack,
                         (element.orientation or 'N').upper())[0]


def typeset_point(element) -> tuple:
    """The point an element's ^FO or ^FT names, in absolute dots
    (named_offset)."""
    dx, dy = named_offset(element)
    return (element.x + dx, element.y + dy)


# What each of ^A's turns does to a way across a field's own upright frame: a
# quarter turn clockwise at R, so a line that ran right runs down.
_TURNS = {'N': lambda u, v: (u, v), 'R': lambda u, v: (-v, u),
          'I': lambda u, v: (-u, -v), 'B': lambda u, v: (v, -u)}


def frame_size(element) -> tuple:
    """(run, stack) of an element's own upright frame: its footprint, turned
    back upright at a quarter turn."""
    if element.rotated():
        return element.height, element.width
    return element.width, element.height


def frame_point(element, u, v) -> tuple:
    """Where the point (u, v) of an element's own upright frame lands in its
    footprint, as (dx, dy) from the footprint's top-left.

    Through the turn both canvases and the preview draw the frame with
    (text_layout), so a point placed by this and the glyphs drawn there
    cannot part company at a quarter turn.
    """
    facing = turn(element)
    orientation = (getattr(element, 'orientation', None) or 'N').upper()
    du, dv = _TURNS.get(orientation, _TURNS['N'])(u, v)
    return (facing['offset'][0] + du, facing['offset'][1] + dv)


def named_offset(element) -> tuple:
    """Where the point a field's ^FO or ^FT names sits in its footprint, as
    (dx, dy) from the footprint's top-left.

    ^FO names field_anchor's corner. ^FT names a line typeset_depth() down
    the field - the baseline of text, a block's last one, the bottom of a box,
    bar code or image - and for text that line is in the field's own frame, turning with
    it, as the manual's Field Interactions charts (Tables 45-48) draw it: ^FT
    names where the first baseline starts, which is its left end upright, its
    top at R, its right end at I and its bottom at B; where it ends when
    right justified; and where the first character's cell starts on it when
    right to left. A 203 dpi printer agrees at R: ^FT100,500^A0R,40,40 put
    its baseline down the label at x = 100, its first character from y =
    502.5, where taking the offset down the label had drawn it 30 dots
    higher. A ^GS symbol is characters in a font, and turns the same way:
    ^FT250,150^GSR,48,48 printed its cell from x = 249.6 and y = 149.6 down,
    and at I and B the cell hung below the line and stood left of it, where
    keeping the offset down the label had drawn each 48 dots away. Upright
    this is field_anchor's corner with the baseline under it.

    A bar code's line is the last row of its bars, wherever its line of text
    is, and turns with them too: a printer put the bars of ^FT with ^BC at R
    from the point right and down, at I left of it and down, and at B left of
    it and up - every kind of bar code the same, matrix codes included. The
    dot named is in that row and not under it, so upright the bars' bottom
    edge is a dot below y. An Aztec's or a ^BR's is in the last column as well,
    where the point is at that end of it (symbology.END_NAMED). It is measured from the box each time
    rather than from `typeset`: an edit to the bars' height or to the line
    moves it.

    A QR code is placed by a rule of its own (_qr_offset).

    Anything else keeps its offset down the label. The dot named is in the
    last row of a box, circle, ellipse, diagonal line or stored image, as a
    bar code's is, but a ^GF's last row is two above it: a printer put the
    bottom of ^FT100,300^GB50,30,3 at y = 300 and that of a ^GF at 298.
    """
    if getattr(element, 'symbology', None) == 'qr':
        return _qr_offset(element)
    dx, dy = field_anchor(element)
    if element.typeset is None:
        return dx, dy
    kind = getattr(element, 'element_type', None)
    if kind == 'barcode' and not element.in_series():
        run = placed_run(element)
        right = getattr(element, 'justify', None) == JUSTIFY_RIGHT
        dx, dy = frame_point(element, run if right else 0,
                             typeset_depth(element, None, None))
        # An edge at the right or bottom of a box is the dot after its last
        # row, which is the one the ^FT names; at the left or top it is it.
        angle = turn(element)['angle']
        if angle == 270:
            dx -= 1
        elif angle == 0:
            dy -= 1
        if element.symbology in symbology.END_NAMED:
            if angle == 180:
                dx -= 1
            elif angle == 270 or angle == 90 and right:
                dy -= 1
        return dx, dy
    # Measured from the element as it is now, as a bar code's is above: an
    # edit to a box's height or a symbol's font height moves the line. Text's
    # needs its cell, so Document.sync_text_width keeps `typeset` up to date
    # with that.
    depth = (element.typeset if kind == 'text'
             else typeset_depth(element, None, None))
    if kind not in ('text', 'graphic_symbol'):
        if kind == 'image':
            return dx, dy + depth + 1
        return dx, dy + depth - (kind != 'barcode')
    run, _stack = frame_size(element)
    right = getattr(element, 'justify', None) == JUSTIFY_RIGHT
    if kind == 'text' and element.direction == 'R' and element.block is None:
        first, last = getattr(element, 'ends', None) or (0, 0)
        along = last if right else max(0, run - first)
    else:
        along = run if right else 0
    return _on_line(element, along, depth)


def _on_line(element, along: int, depth: int) -> tuple:
    """Where an ^FT naming the point `along` the line `depth` down a text
    field's or a ^GS symbol's frame puts it in the footprint. In a bitmap font
    the dot named is one of the characters', the last above the line and, at
    I and B, the one at that end of the run - as the dot an ^FT names is in a
    bar code's last row. A ^TB is named by the bottom of its block, which no
    dot of it is in."""
    dx, dy = frame_point(element, along, depth)
    placed = placing(element)
    angle = turn(element)['angle']
    block = getattr(element, 'block', None)
    cut = block is not None and block.cuts_off
    if cut and angle == 90:
        dx -= placed.over[1]
    elif cut and angle == 180:
        dy -= placed.over[1]
    if placed.inside:
        if angle in (180, 270):         # the end of the run
            if angle == 180:
                dx -= 1
            else:
                dy -= 1
        if not cut and angle in (0, 270):       # the row above the line
            if angle == 0:
                dy -= 1
            else:
                dx -= 1
    return dx, dy


def _qr_margin(element) -> int:
    """The dots a printer leaves right of a QR code, and below one by ^FT:
    what fills it out to a multiple of 8 modules."""
    module = max(1, element.module_width)
    return -(element.width // module) % 8 * module


def _qr_offset(element) -> tuple:
    """named_offset for a QR code, which a printer does not put at its point.

    A 203 dpi one put an ^FO's `by_height` less one dots down from it, and
    left it a margin on its right that fills it out to a multiple of 8
    modules, 3 or 7 of them, so a right justified point is past that. The way
    down turns with the letter ^BQ gives - rightward at B, and
    away from the point at R and I, where nothing shows of it but at R right
    justified - though the code itself is always upright. An ^FT's stood on
    the same margin at every turn, whatever ^BY said. Read at 1 to 7 dots a
    module, 21 to 77 modules, and ^BY heights of 1 to 100.
    """
    margin = _qr_margin(element)
    right = getattr(element, 'justify', None) == JUSTIFY_RIGHT
    across = element.width + margin if right else 0
    if element.typeset is not None:
        return across, element.height + margin - 1
    drop = element.by_height() - 1
    orientation = (element.orientation or 'N').upper()
    if orientation == 'R':
        return (across + drop if right else 0), 0
    if orientation == 'I':
        return across, 0
    if orientation == 'B':
        return (across if right else -drop), 0
    return across, -drop


def pen_after(element, depth, named) -> tuple:
    """Where the printer's pen stops after a field, which is where a field
    whose ^FT leaves a coordinate out takes it from.

    The manual (page 200): "When a coordinate is missing, the position
    following the last formatted field is assumed." For an upright line that
    is its right end, on its baseline - `depth` dots below its top - whatever
    its justification, since the characters end there either way; the
    manual's own example strings five fields along one baseline that way.
    Every other line of text continues the same rule along the way its
    characters run, turned with it, from the point an ^FT would name for it
    (Placing.pen): past the gap after a bitmap font's last character, and a
    block's width along the line an ^FT names, or back along it when right
    justified. A column or a right to left
    line does not go on: a 203 dpi printer started the next field on the last
    character's own cell, over it.

    A bar code leaves it at the other end of its bars from the point it was
    placed by, on the line an ^FT names or on the bars' last row, and an image
    the same (_past_bars). `named` is the point the field's own ^FO or ^FT
    named, in absolute dots, and is where a box, circle, ellipse or diagonal
    line leaves it by ^FO; by ^FT, one of those leaves it at its other end
    too. Page 199's table says only a text field moves it on, but this is what
    a ZT410 did at every turn. FUNCTIONAL_SPEC.md section 8.3 has the table.
    """
    kind = getattr(element, 'element_type', None)
    if kind == 'barcode' and element.in_series():
        # An ^FM series names no one point but one for each symbol; the pen
        # stays at the first that is not excluded - where a printer left it
        # after a series that printed nothing at all.
        first = next((p for p in element.origins if p is not None), None)
        if first is not None:
            return (element.x + first[0], element.y + first[1])
    if kind == 'barcode':
        return _past_bars(element, named)
    if kind not in ('text', 'graphic_symbol'):
        return _past_box(element, kind, named)
    start = 0
    block = element.block if kind == 'text' else None
    if kind == 'text' and element.direction == 'R' and block is None:
        start = max(0, frame_size(element)[0] - element.ends[0])
    dx, dy = _on_line(element, start, depth)
    facing = (element.orientation or 'N').upper()
    du, dv = _TURNS.get(facing, _TURNS['N'])(*placing(element).pen)
    if block is None:
        return element.x + dx + du, element.y + dy + dv
    right = element.justify == JUSTIFY_RIGHT
    if right:
        # The other end of a block from the point: where its line starts
        du = dv = 0
    x, y = element.x + dx + du, element.y + dy + dv
    if element.typeset is None and facing == 'I':
        return named
    if element.typeset is None and facing == 'B':
        return (named[0], y) if right else (x, named[1])
    return x, y


def moves_pen(element) -> bool:
    """Whether a field moves the printer's pen at all. A ^GF placed by ^FO
    does not: on a ZT410 the next one started where the field before the ^GF
    had left it, as if the ^GF were not there."""
    return not (getattr(element, 'element_type', None) == 'image'
                and element.typeset is None)


def _past_box(element, kind, named) -> tuple:
    """pen_after for an image, or a box, circle, ellipse or diagonal line."""
    right = element.justify == JUSTIFY_RIGHT
    if element.typeset is None and kind != 'stored_graphic':
        return named
    along = -element.width if right else element.width
    if kind == 'image':
        # On its own last row, two above the point its ^FT names
        return named[0] + along, named[1] - 2
    if kind == 'diagonal':
        # A run of dots past its corner: the line's own thickness
        along += _diagonal_run(element) - 1
    if element.typeset is None:
        return named[0] + along, named[1] + element.height - 1
    return named[0] + along, named[1]


def _past_bars(element, named) -> tuple:
    """pen_after for a bar code: the other end of its bars from the one it was
    placed by."""
    right = element.justify == JUSTIFY_RIGHT
    if element.symbology == 'qr':
        # Past the margin that fills it out, and by ^FO on a row counted from
        # the top of the label, whatever its ^FO's y
        filled = element.width + _qr_margin(element)
        if element.typeset is not None:
            return named[0] + (-filled if right else filled), named[1]
        return element.x + filled, filled - 1
    if (element.symbology == 'maxicode' and (right or element.typeset is None)
            or element.symbology == 'tlc39' and element.typeset is None):
        return named
    facing = (element.orientation or 'N').upper()
    # Two whose last dot along is the one named, a dot of it still in the way
    inside = element.symbology in symbology.END_NAMED
    if element.typeset is not None:
        along, down = placed_run(element), 0
        if right:
            along = inside * (facing == 'R') - along
        if element.symbology == 'tlc39':
            # Up at its MicroPDF417, which a printer reckons 35 modules wide
            narrow, micro = element.module_width, 35 * element.micro_width
            along = -micro - 89 * narrow if right else micro + narrow
            down = -element.bar_height - narrow
        du, dv = _TURNS.get(facing, _TURNS['N'])(along, down)
        return named[0] + du, named[1] + dv
    x, y, w, h = symbol_box(element)
    x, y = element.x + x, element.y + y
    if facing == 'R':
        return x, y if right else y + h
    if facing == 'I':
        return x + w if right else x, y
    if facing == 'B':
        return (x + w, y + h) if right else (x + w - 1, y)
    return x + inside if right else x + w, y + h - 1


def following(element) -> tuple:
    """Whether each of an element's ^FT coordinates still follows the field
    before it, as (x, y).

    One does while the file left it out and the element still sits where the
    chain last put it on that axis (Document.follow_chains), or has not been
    put anywhere yet. Moved off it by anything else, it is where the user put
    it, and is written as such.
    """
    follows = getattr(element, 'follows', None) or (False, False)
    placed = getattr(element, 'followed_to', None) or (None, None)
    point = typeset_point(element)
    return tuple(bool(follow) and (at is None or at == here)
                 for follow, at, here in zip(follows, placed, point))


# The alignments, in menu order: the three horizontal, then the three vertical
ALIGNMENTS = ('left', 'center', 'right', 'top', 'middle', 'bottom')

# How far outside its members' joint box a selected group's outline is drawn,
# in dots, so it clears the members' own selection rectangles
GROUP_OUTLINE_PAD = 2


def handles(element) -> dict:
    """Positions of the resize handles for any element type."""
    x, y, w, h = element.x, element.y, element.width, element.height
    return {
        'tl': (x, y),          'tm': (x + w // 2, y),     'tr': (x + w, y),
        'ml': (x, y + h // 2),                            'mr': (x + w, y + h // 2),
        'bl': (x, y + h),      'bm': (x + w // 2, y + h), 'br': (x + w, y + h),
    }


def handle_size(scale: float = 1.0) -> float:
    """A handle's side in dots, so it is a constant size on screen.

    The handles are drawn and hit-tested in label coordinates, which was the
    same thing as screen pixels while the canvas only ever fitted the width.
    Under zoom it is not: at a quarter scale an 8-dot handle is two pixels and
    cannot be grabbed, and at four times it is a 32-pixel blob covering the
    element it is meant to resize.
    """
    return HANDLE_SIZE / max(1e-6, scale)


def handle_at_point(x: int, y: int, element, scale: float = 1.0):
    """Which handle, if any, the point grabs: the nearest one within reach.

    The hit radius is deliberately wider than the drawn square, so a handle can
    still be grabbed zoomed out. On a short element that makes neighbouring hit
    squares overlap, and a text element is short by nature - its height is its
    font height. Answering with the first handle in order then hands back one
    the pointer is further from: at a quarter scale the bottom corners of a text
    element were answering 'ml' and 'mr', so the user grabbed the bottom edge
    and the side moved. The nearest centre wins instead, a tie going to the
    earlier handle.
    """
    radius = handle_size(scale)
    nearest, shortest = None, None
    for name, (hx, hy) in handles(element).items():
        if abs(x - hx) <= radius and abs(y - hy) <= radius:
            distance = (x - hx) ** 2 + (y - hy) ** 2
            if shortest is None or distance < shortest:
                nearest, shortest = name, distance
    return nearest


def scale_factor(view_width: int, label_width: int) -> float:
    """Display pixels per label dot, so the label width fills the view."""
    if view_width > 0 and label_width > 0:
        return view_width / label_width
    return 1.0


def screen_to_label(x: float, y: float, scale: float):
    """A pointer position in display pixels, as label dots."""
    if scale <= 0:
        scale = 1.0
    return int(x / scale), int(y / scale)


def move_element(document, element, dx: int, dy: int) -> None:
    """Drag an element, keeping it inside the label."""
    element.x += dx
    element.y += dy
    element.x = max(0, min(element.x, document.label_width - element.width))
    element.y = max(0, min(element.y, document.label_height - element.height))


def selection_bounds(elements):
    """The box around a group of elements, as (x, y, width, height).

    None for an empty group, so a caller cannot mistake "nothing selected" for
    a zero-sized box at the origin.
    """
    elements = [el for el in elements if el is not None]
    if not elements:
        return None
    left = min(el.x for el in elements)
    top = min(el.y for el in elements)
    right = max(el.x + el.width for el in elements)
    bottom = max(el.y + el.height for el in elements)
    return (left, top, right - left, bottom - top)


def top_group(element):
    """The id of the outermost group the element is in, or None.

    Written once, because it is the one rule everything about groups keys
    off: what a click selects, what moves together, what the z-order
    commands move. A group inside another is reached only by a direct pick
    (Document.select) or by ungrouping the outer one.
    """
    return element.group[0] if element.group else None


def units_of(elements):
    """Partition elements into the units they move as: whole top-level groups
    and loners.

    A grouped element brings every other element in the same outermost group
    along the first time one of them is met, in the order they were given, so
    a unit is a list whose order is the order of its input. An ungrouped
    element is a unit of one. Each element appears in exactly one unit, and
    the units come out in the order their first member did - which is z-order
    when given the document's elements, and pick order when given a selection.
    """
    elements = [el for el in elements if el is not None]
    units = []
    placed = set()
    for element in elements:
        if id(element) in placed:
            continue
        top = top_group(element)
        if top is None:
            unit = [element]
        else:
            unit = [el for el in elements if top_group(el) == top]
        units.append(unit)
        placed.update(id(el) for el in unit)
    return units


def members_of(elements, gid):
    """Every element under group `gid`, at whatever depth, in the order given."""
    return [el for el in elements if el.group and gid in el.group]


class GroupBox:
    """A whole selected group, as the one thing the resize handles belong to.

    Nothing more than the members' joint box with the four fields handles(),
    handle_at_point() and resize_by_handle() read, plus the members so the
    resize can reach them. Never an element: it is not in the document, is
    not drawn, and lives only as long as the selection it describes.
    """
    element_type = 'group'

    def __init__(self, members):
        self.members = list(members)
        self.x, self.y, self.width, self.height = selection_bounds(self.members)


def group_outlines(elements, selected):
    """The boxes to draw around the selected groups, outermost first.

    One box per group, at every depth, whose members are all selected and
    number two or more: a group only some of whose members are picked has
    no outline, since a box around the picked ones would say the group is
    those, and a group of one is not a group. Each box is already padded:
    the innermost level GROUP_OUTLINE_PAD outside its members' joint box,
    each level enclosing it that much further out again, so a nested box
    always sits inside its parent's and never on top of it.
    """
    selected = [el for el in selected if el is not None]
    picked = set(id(el) for el in selected)
    # id -> (depth, members), for every id any selected element is under
    groups = {}
    for element in selected:
        for depth, gid in enumerate(element.group or ()):
            if gid not in groups:
                groups[gid] = (depth, members_of(elements, gid))
    drawn = {gid: (depth, members) for gid, (depth, members) in groups.items()
             if len(members) >= 2 and all(id(el) in picked for el in members)}
    if not drawn:
        return []
    # Pad by how many drawn levels sit inside this one, so the pad is the
    # same 2 dots for a plain pair as it was before groups could nest.
    deepest = {}
    for gid, (depth, members) in drawn.items():
        inner = max(d for d, m in drawn.values()
                    if set(id(el) for el in m) <= set(id(el) for el in members))
        deepest[gid] = inner
    boxes = []
    for gid, (depth, members) in sorted(drawn.items(), key=lambda kv: kv[1][0]):
        pad = GROUP_OUTLINE_PAD * (deepest[gid] - depth + 1)
        x, y, w, h = selection_bounds(members)
        boxes.append((x - pad, y - pad, w + 2 * pad, h + 2 * pad))
    return boxes


def move_selection(document, elements, dx: int, dy: int) -> None:
    """Drag a group, keeping its shape and keeping all of it inside the label.

    The delta is clamped against the group's own box and then applied to every
    member. Clamping each element separately instead - a move_element per
    element - would let the ones still inside carry on while the one against
    the edge stopped, and the group would come apart in the user's hand.
    """
    elements = [el for el in elements if el is not None]
    if not elements:
        return
    if len(elements) == 1:
        move_element(document, elements[0], dx, dy)
        return

    x, y, width, height = selection_bounds(elements)
    dx = max(-x, min(dx, document.label_width - width - x))
    dy = max(-y, min(dy, document.label_height - height - y))
    for element in elements:
        element.x += dx
        element.y += dy


# An arrow key moves the selection one dot, the finest step a printer can
# place; Shift+arrow moves it ten, the 10x most drawing programs use.
NUDGE_STEP = 1
NUDGE_BIG_STEP = 10


def nudge_selection(document, elements, dx_sign: int, dy_sign: int,
                    big: bool = False) -> bool:
    """Move the selection one arrow-key step; whether anything moved.

    The signs say which way (-1, 0 or 1 on each axis). The move is a
    move_selection, so a group against the edge of the label stays put as one
    box, and the answer is False then - a press that moved nothing is not an
    undo entry.
    """
    elements = [el for el in elements if el is not None]
    if not elements:
        return False
    step = NUDGE_BIG_STEP if big else NUDGE_STEP
    before = [(el.x, el.y) for el in elements]
    move_selection(document, elements, dx_sign * step, dy_sign * step)
    return before != [(el.x, el.y) for el in elements]


def elements_in_box(elements, x0: int, y0: int, x1: int, y1: int):
    """Every element a rubber band has caught, in the order it was given.

    Overlapping the band is enough - the band does not have to swallow an
    element whole. Containment would mean zooming out far enough to draw around
    a barcode that runs to the edge of the label before it could be picked up,
    which is the opposite of what the gesture is for.

    The corners may be given in any order, since a band is dragged in whichever
    direction the user pleases. A band of no area catches nothing, so a plain
    click on empty canvas still clears the selection.
    """
    left, right = sorted((x0, x1))
    top, bottom = sorted((y0, y1))
    return [el for el in elements
            if el.x < right and el.x + el.width > left
            and el.y < bottom and el.y + el.height > top]


def align_elements(document, elements, edge: str) -> bool:
    """Line a group up on one edge, or centre it on one axis.

    Each alignment moves one axis and leaves the other alone. What is lined up
    is each unit (see units_of): a grouped set moves as one rigid box, so
    aligning left does not stack its members at the same x and undo the very
    arrangement grouping was meant to keep. What the units are lined up
    against depends on how many there are: two or more line up against their
    joint bounding box, and a single unit - one element, or one whole group,
    which has nothing else to line up with - against the label.

    Returns whether anything actually moved, so an align that changes nothing
    records no undo entry.
    """
    units = units_of(elements)
    if not units or edge not in ALIGNMENTS:
        return False

    if len(units) > 1:
        box = selection_bounds([el for unit in units for el in unit])
    else:
        box = (0, 0, document.label_width, document.label_height)
    bx, by, bw, bh = box

    moved = False
    for unit in units:
        ux, uy, uw, uh = selection_bounds(unit)
        x, y = ux, uy
        if edge == 'left':
            x = bx
        elif edge == 'center':
            x = bx + (bw - uw) // 2
        elif edge == 'right':
            x = bx + bw - uw
        elif edge == 'top':
            y = by
        elif edge == 'middle':
            y = by + (bh - uh) // 2
        elif edge == 'bottom':
            y = by + bh - uh

        # Clamped the way a drag is, so a unit larger than the label lands
        # against the edge rather than at a negative coordinate.
        x = max(0, min(x, document.label_width - uw))
        y = max(0, min(y, document.label_height - uh))
        dx, dy = x - ux, y - uy
        if dx or dy:
            for element in unit:
                element.x += dx
                element.y += dy
            moved = True
    return moved


def resize_origin(element) -> dict:
    """The box a resize is measured from: the element as the drag started.

    A resize does not keep the rectangle it is handed. It reads a font width, a
    line count or a module width out of it and then snaps the box back to what
    that will actually print, so the outline on the canvas is the printed one.
    Measured from the previous motion event, that snap eats the drag: an event
    smaller than one unit of the derived property - and a unit of font_width is
    several dots, a line a whole pitch - is computed, snapped away and
    forgotten, so a slow drag moves nothing while a fast one jumps. Measured
    from the press the same snap is harmless, because the next event starts from
    this box again rather than from the snapped one.
    """
    origin = {'x': element.x, 'y': element.y,
              'width': element.width, 'height': element.height}
    if isinstance(element, GroupBox):
        # Every member as it was, for the same reason: each event scales
        # the members from here, not from where the last event left them.
        origin['members'] = [(el, scale_state(el)) for el in element.members]
    elif getattr(element, 'block', None) is not None:
        # A wrapped text is scaled rather than re-wrapped, from its font and
        # block as they were, for the same reason.
        origin['state'] = scale_state(element)
    return origin


# --- scaling -------------------------------------------------------------
#
# What changes when an element is made bigger or smaller by a factor: the
# one list, used both to rescale a whole design for another head resolution
# and to resize a group by a handle. Written once so the two cannot drift.

# The attributes a scale touches, on whichever element types have them.
SCALED_ATTRIBUTES = ('x', 'y', 'width', 'height', 'typeset', 'font_height',
                     'font_width', 'thickness', 'diameter', 'module_width',
                     'bar_height', 'font', 'origins', 'char_gap', 'ends',
                     'placing')


def scale_state(element) -> dict:
    """What a scale would change on this element, as it is now."""
    state = {name: getattr(element, name) for name in SCALED_ATTRIBUTES
             if hasattr(element, name)}
    block = getattr(element, 'block', None)
    if block is not None:
        # An object the resize mutates in place, so a copy - or the state
        # would follow the element it is meant to put back.
        state['block'] = block.copy()
    return state


def restore_state(element, state: dict) -> None:
    """Put an element back to a scale_state() taken earlier."""
    for name, value in state.items():
        if name == 'block':
            element.block = value.copy()
        else:
            setattr(element, name, value)


def _scaled(value, factor) -> int:
    """A size scaled and rounded to whole dots, never below one."""
    return max(1, int(round(value * factor)))


def scale_element(document, element, ax: int, ay: int, sx: float, sy: float) -> None:
    """Scale one element by `sx` across and `sy` down, about the point
    (ax, ay).

    Positions and box scale outright; what is derived is re-derived. A text
    element's font height goes with the stack of its lines and its font width
    with the run, which is what ZPL's independent font sizes are for, and a
    barcode's module width with its run and bar height with its stack - the
    two swapping axes at a quarter turn. Their boxes then come back from the
    metrics, so the outline is the one that prints. A block keeps its line
    count: a scale is a scale, not a re-wrap. An image is not re-read here;
    its bitmap is keyed by size and re-dithers on the next paint.
    """
    element.x = ax + int(round((element.x - ax) * sx))
    element.y = ay + int(round((element.y - ay) * sy))
    element.width = _scaled(element.width, sx)
    element.height = _scaled(element.height, sy)
    if element.element_type == 'image' and element.ratio_locked:
        # Its height scales and its width follows its shape, as a locked
        # text's font height does and its width follows the font
        element.width = element.natural_width(element.height)

    kind = element.element_type
    if kind in ('text', 'barcode', 'graphic_symbol'):
        run, stack = (sy, sx) if element.rotated() else (sx, sy)
    if kind == 'text':
        element.font_height = _scaled(element.font_height, stack)
        element.font_width = _scaled(element.font_width, run)
        # ^FP's gap is in dots along the characters: down the column top to
        # bottom, along the row otherwise
        if element.char_gap:
            element.char_gap = int(round(element.char_gap * (
                stack if element.direction == 'V' else run)))
        # The characters' advances a reversed field's ^FO is measured from
        # scale with the box they sit in, or the re-derived box below would
        # be pinned by the old ones and move the field by the difference
        element.ends = tuple(int(round(end * run)) for end in element.ends)
        if element.block is not None:
            # The wrap width is in dots like everything else, so a block
            # left unscaled would re-wrap at the old physical width -
            # narrower text in a box the same size on paper.
            element.block.scale(run, stack)
        # text width is derived from font metrics, not scaled directly, and
        # so is the gap down to its ^FT baseline
        document.sync_text_width(element)
    elif kind == 'graphic_symbol':
        # ^GS's h and w, which are independent as ^A's are
        element.font_height = _scaled(element.font_height, stack)
        element.font_width = _scaled(element.font_width, run)
        element.sync_box()
    elif kind in ('frame', 'ellipse'):
        element.thickness = _scaled(element.thickness, min(sx, sy))
    elif kind == 'circle':
        # One size, so one factor: the smaller, which keeps the circle inside
        # the box it was scaled with. Two would make an oval, and that is ^GE.
        factor = min(sx, sy)
        element.diameter = _scaled(element.diameter, factor)
        element.thickness = _scaled(element.thickness, factor)
        element.sync_box()
    elif kind == 'diagonal':
        # Its thickness is a run of dots along each row, so it scales with
        # the width - which keeps the line the same shape at any factor.
        element.thickness = _scaled(element.thickness, sx)
    elif kind == 'stored_graphic' and element.resolve() is not None:
        # Printed at its own size times ^XG's whole magnifications, so those
        # scale, 1 to 10, and the box comes back from them. An ^IM has none
        # and is moved without resizing.
        if element.command == 'XG':
            element.mag_x = element._nearest(element.mag_x * sx, 1)
            element.mag_y = element._nearest(element.mag_y * sy, 1)
        element.sync_box()
    elif kind == 'barcode' and element.symbology in symbology.FIXED_SIZE:
        # The one size the printer fixes. A group scaled round it moves it;
        # a change of resolution re-draws it at the same size on paper, which
        # is the document's business (Document.sync_to_dpi), not a factor's.
        element.sync_box()
    elif kind == 'barcode':
        # A module is a whole number of dots, so 2 becomes 3 rather than
        # 2.96 going 203 -> 300 dpi. Positions and heights scale exactly; a
        # barcode's width cannot.
        if element.origins:
            # An ^FM series' origins are positions, and scale as the
            # element's own does.
            element.origins = tuple(
                None if p is None
                else (int(round(p[0] * sx)), int(round(p[1] * sy)))
                for p in element.origins)
        element.module_width = min(_scaled(element.module_width, run),
                                   symbology.largest_module(element.symbology))
        element.bar_height = _scaled(element.bar_height, stack)
        # Any other length a command carries in dots - a TLC39's
        # MicroPDF417 module and row height - goes the same way.
        for name, along in symbology.SCALED_PARAMETERS.get(
                element.symbology, ()):
            setattr(element, name, _scaled(getattr(element, name),
                                           run if along == 'run' else stack))
        if element.font:
            code, fh, fw = element.font
            element.font = (code, _scaled(fh, stack), _scaled(fw, run))
        element.sync_box()


def _resize_group(document, handle: str, dx: int, dy: int, origin: dict) -> None:
    """Resize a whole group by one of its handles: scale every member.

    The handle's untouched corner or edge is the anchor, and the moving
    edge may go as far as the room its fixed edge leaves, so the anchor
    never has to move. The members are put back to the press and scaled
    from there, so the result depends only on how far the pointer has come.
    Their boxes then snap to what will print, which moves the joint box a
    little off the one dragged; the group is shifted back so the anchored
    edge stays put, then held inside the label as one, the way a drag is.
    """
    ox, oy, ow, oh = origin['x'], origin['y'], origin['width'], origin['height']
    left, right = handle in ('tl', 'ml', 'bl'), handle in ('tr', 'mr', 'br')
    top, bottom = handle in ('tl', 'tm', 'tr'), handle in ('bl', 'bm', 'br')

    width, height = ow, oh
    if left:
        width = max(_floor(ow), min(ow - dx, ox + ow))
    elif right:
        width = max(_floor(ow), min(ow + dx, document.label_width - ox))
    if top:
        height = max(_floor(oh), min(oh - dy, oy + oh))
    elif bottom:
        height = max(_floor(oh), min(oh + dy, document.label_height - oy))
    sx, sy = width / max(1, ow), height / max(1, oh)
    ax = ox + ow if left else ox
    ay = oy + oh if top else oy

    for element, state in origin['members']:
        restore_state(element, state)
        scale_element(document, element, ax, ay, sx, sy)
        _wrap_to_box(element)
        if element.element_type in ('frame', 'circle', 'ellipse', 'diagonal'):
            element.thickness = max(1, min(element.thickness, element.max_thickness()))

    members = [el for el, _ in origin['members']]
    bx, by, bw, bh = selection_bounds(members)
    ddx = (ox + ow) - (bx + bw) if left else ox - bx
    ddy = (oy + oh) - (by + bh) if top else oy - by
    bx, by = bx + ddx, by + ddy
    # The same clamp a group drag gets: one delta, the left and top edges
    # winning when the group is larger than the label.
    ddx += max(-bx, min(0, document.label_width - bw - bx))
    ddy += max(-by, min(0, document.label_height - bh - by))
    for element in members:
        element.x += ddx
        element.y += ddy


def _floor(pressed: int) -> int:
    """The least a handle may leave a side it moves: MIN_SIZE, or the side's
    size at the press when that was already less. A 3 dot rule's bottom
    handle grows it from 3 rather than jumping to 20, and its end handle,
    which moves only the other side, leaves its height alone."""
    return max(1, min(MIN_SIZE, pressed))


def _clamp_resized(document, element, handle=None, box=None) -> None:
    """Hold a resized element to the minimum size and inside the label.

    The minimum is held only on a side the handle moves (`handle`, with the
    box at the press, `box`), never on one it leaves alone.

    The origin comes first, then the size against the room left beyond it, then
    the origin again now that the size is known. Clamping the origin against a
    size larger than the label - which is what a drag of a few thousand dots
    asks for - works out as a large negative x, and an element that starts far
    off the left edge satisfies "ends inside the label" without ever having been
    cut down. It was the drag being one event long that hid it.
    """
    element.x = max(0, element.x)
    element.y = max(0, element.y)

    moves_x = handle is None or handle[1] in 'lr'
    moves_y = handle is None or handle[0] in 'tb'
    least_w = _floor(box['width']) if moves_x and box else MIN_SIZE if moves_x else 1
    least_h = _floor(box['height']) if moves_y and box else MIN_SIZE if moves_y else 1
    element.width = max(least_w,
                        min(element.width, document.label_width - element.x))
    element.height = max(least_h,
                         min(element.height, document.label_height - element.y))

    element.x = min(element.x, document.label_width - element.width)
    element.y = min(element.y, document.label_height - element.height)


def _resize_locked_image(document, element, handle: str, dx: int, dy: int,
                         box: dict) -> None:
    """Resize an image whose proportions are locked: one side decides and
    the other follows its shape. A side handle's side decides; at a corner,
    the side the pointer has moved further, for its size. The edges the
    handle leaves stay put - a side handle keeps the top or the left - and
    the image grows only as far as the label lets both sides grow, and
    shrinks no further than MIN_SIZE on the side that decides."""
    bx, by, bw, bh = box['x'], box['y'], box['width'], box['height']
    left, right = handle in ('tl', 'ml', 'bl'), handle in ('tr', 'mr', 'br')
    top, bottom = handle in ('tl', 'tm', 'tr'), handle in ('bl', 'bm', 'br')
    width = bw - dx if left else bw + dx if right else bw
    height = bh - dy if top else bh + dy if bottom else bh
    across = (left or right) and (not (top or bottom)
                                  or abs(width / max(1, bw) - 1)
                                  >= abs(height / max(1, bh) - 1))
    # The room beyond the edges that stay put
    room_w = bx + bw if left else document.label_width - bx
    room_h = by + bh if top else document.label_height - by
    ratio = element.shape() or (bw / max(1, bh))
    if across:
        width = max(_floor(bw), width)
        width = max(1, min(width, room_w, int(room_h * ratio)))
        height = min(room_h, element.natural_height(width))
    else:
        height = max(_floor(bh), height)
        height = max(1, min(height, room_h, int(room_w / ratio)))
        width = min(room_w, element.natural_width(height))
    element.width, element.height = width, height
    element.x = bx + bw - width if left else bx
    element.y = by + bh - height if top else by


def resize_by_handle(document, element, handle: str, dx: int, dy: int,
                     origin: dict = None) -> None:
    """Resize an element by dragging one of its handles.

    `dx` and `dy` are measured from `origin` - the box the element had when the
    button went down, from resize_origin(). Given none they are measured from
    where the element is now, which is what a single scripted resize wants.
    """
    box = origin if origin is not None else resize_origin(element)
    if isinstance(element, GroupBox):
        _resize_group(document, handle, dx, dy, box)
        return
    if element.element_type == 'image' and element.ratio_locked:
        _resize_locked_image(document, element, handle, dx, dy, box)
        return
    x, y = box['x'], box['y']
    width, height = box['width'], box['height']
    state = box.get('state')
    if state is None and getattr(element, 'block', None) is not None:
        # An origin taken by hand, without the font: the element is still
        # as it was, apart from the box the origin names.
        state = dict(scale_state(element), x=x, y=y, width=width,
                     height=height)

    if handle in ('tl', 'tm', 'tr'):    # Top handles - adjust y and height
        y += dy
        height -= dy
    if handle in ('bl', 'bm', 'br'):    # Bottom handles - adjust height
        height += dy
    if handle in ('tl', 'ml', 'bl'):    # Left handles - adjust x and width
        x += dx
        width -= dx
    if handle in ('tr', 'mr', 'br'):    # Right handles - adjust width
        width += dx

    element.x, element.y = x, y
    element.width, element.height = width, height
    _clamp_resized(document, element, handle, box)

    if element.element_type in ('frame', 'ellipse', 'diagonal'):
        element.thickness = max(1, min(element.thickness, element.max_thickness()))

    if element.element_type == 'circle':
        _resize_circle(document, element, handle)

    if element.element_type == 'graphic_symbol':
        # The dragged box asks for an h and a w; the box then snaps to the
        # whole cells they make, turned as the symbols are.
        element.fit(element.width, element.height)

    if element.element_type == 'stored_graphic':
        # A graphic this session has is printed at its own size times ^XG's
        # magnifications, so the drag asks for those and the box snaps to
        # them; a placeholder, standing in until it is known, takes the box.
        element.fit(element.width, element.height)

    if element.element_type == 'text':
        if getattr(element, 'block', None) is not None:
            # A wrapped element is scaled, not re-wrapped: the dragged box
            # asks for bigger or smaller text, as it does of a single line,
            # and the block scales with it so the lines break where they did.
            # Re-wrapping took a narrower or shorter box as fewer lines, which
            # the printer then dropped - text vanished under the handle. Only
            # the axes the handle moves are read, and the wrap width, line
            # count and block height stay the editor's business. Scaled from
            # the press, like a group, so the rounding of one event is not the
            # starting point of the next.
            across, down = handle[1] in 'lr', handle[0] in 'tb'
            sx = element.width / max(1, box['width']) if across else 1.0
            sy = element.height / max(1, box['height']) if down else 1.0
            if element.ratio_locked:
                # One factor for both, so the block scales with the font and
                # its lines still break where they did: the stack's when the
                # handle moves it - top, bottom or a corner, turned with the
                # text - and the run's from a side handle.
                run, stack = (sy, sx) if element.rotated() else (sx, sy)
                moves_stack = across if element.rotated() else down
                sx = sy = stack if moves_stack else run
            restore_state(element, state)
            lines = document.block_lines(element)
            scale_element(document, element, box['x'], box['y'], sx, sy)
            document.keep_breaks(element, lines)
            # Rounding can still leave a line a dot too wide for the block,
            # and a ^FB would drop the one it pushed past the bottom.
            document.shrink_to_block(element)
            _wrap_to_box(element)
        else:
            # The run is along the text and the stack across it, so a quarter
            # turn swaps which side of the box is the font height - the same
            # transposition the barcode below makes. Reading the height as a
            # font height at every orientation set the font to the length of
            # the string as soon as a rotated element was dragged.
            run, stack = ((element.height, element.width) if element.rotated()
                          else (element.width, element.height))
            # Which of the two the handle moves, along the text and across it
            across, down = handle[1] in 'lr', handle[0] in 'tb'
            if element.rotated():
                across, down = down, across
            if element.ratio_locked and not down:
                # Locked, a side handle asks for a width, and the size is
                # the height whose natural width that is: the run's own for
                # a scalable font, the nearest magnification for a bitmap
                # one. Any handle that moves the stack sizes from the height
                # below, and sync_text_width gives the width.
                shown = (document.display_text(element)
                         if element.direction == 'V' else None)
                element.font_height = element.natural_height(
                    element.font_width_for(run, document.font_path, shown,
                                           document.dpi),
                    document.font_path, document.dpi)
            elif element.direction == 'V':
                # Top to bottom the stack is every row, and the gaps between
                # them, so the font is the height of one row; the run is the
                # column, as wide as its widest character. Only the side the
                # handle moves is read: a column is one character wide, often
                # under MIN_SIZE, so the clamped width of a drag down it is
                # not a width anyone asked for.
                shown = document.display_text(element)
                if across:
                    element.font_width = element.font_width_for(
                        run, document.font_path, shown, document.dpi)
                if down:
                    element.font_height = element.font_height_for(
                        stack, document.font_path, shown, document.dpi)
            else:
                element.font_height = stack
                element.font_width = element.font_width_for(
                    run, document.font_path, dpi=document.dpi)
            # Snap the box to what will actually print, so the outline the user
            # drags is the outline that comes out of the printer.
            document.sync_text_width(element)

    if element.element_type == 'barcode':
        # A barcode is not free to be any size: its width is a whole number of
        # modules and its height is the symbol plus the interpretation line.
        # Take the drag as a request for those two, then snap the box back to
        # what they produce, rather than stretching the symbol to fill a
        # rectangle.
        run, stack = ((element.height, element.width) if element.rotated()
                      else (element.width, element.height))
        _resize_barcode(element, run, stack - element.text_height())
        element.sync_box()

    # A box that snapped back to a derived size is rarely the one that was
    # dragged, so it has to grow from somewhere: the edge opposite the handle,
    # which is the one the user left alone. Growing from the origin instead let
    # a top handle walk a wrapped block up the label a line at a time, its
    # height snapping back after every event while the y it had moved stayed.
    if handle in ('tl', 'tm', 'tr'):
        element.y = box['y'] + box['height'] - element.height
    if handle in ('tl', 'ml', 'bl'):
        element.x = box['x'] + box['width'] - element.width
    element.x = max(0, min(element.x, document.label_width - element.width))
    element.y = max(0, min(element.y, document.label_height - element.height))


def _wrap_to_box(element) -> None:
    """Make a dragged field block's Wrap Width the box it was dragged to.

    A block narrowed to its text (Document.hug_block) keeps a wider Wrap
    Width to grow back to, which a scale would scale with it - by the box's
    own factor, so a 218-dot block dragged across a 4" label took a Wrap
    Width of 733 to 2663, which typing then grew the box towards, off the
    label. The box dragged to is the width asked for. A rescale to another
    resolution, through scale_element too, still scales it.
    """
    block = getattr(element, 'block', None)
    if getattr(block, 'limit', None) is not None:
        # Assigned rather than mutated: an undo snapshot may hold it
        element.block = block.copy()
        element.block.limit = None


def _resize_circle(document, element, handle: str) -> None:
    """Take a dragged box as a request for the one size a circle has.

    A side handle means its own axis, the only one the pointer moved. A corner
    means the smaller of the two, which keeps the circle inside the box the
    pointer drew - as a matrix symbology's one magnification does. The box
    then snaps to the circle, and grows from the edge the drag left alone like
    any other box that snaps back.
    """
    if handle in ('ml', 'mr'):
        diameter = element.width
    elif handle in ('tm', 'bm'):
        diameter = element.height
    else:
        diameter = min(element.width, element.height)
    diameter = min(diameter, document.label_width, document.label_height)
    element.fit(diameter, diameter)


def _resize_barcode(element, run: int, stack: int) -> None:
    """Take a dragged (run, stack), in dots, as a request for the two sizes a
    barcode is actually free to choose: its module width and its height.

    A one-dimensional symbol's run is a whole number of modules and its stack
    is simply the bars' height, so the two are independent. A matrix symbology
    has no such freedom - its grid is square-ish and fixed by the data, so one
    magnification has to satisfy both axes, and it is the smaller of the two
    that keeps the symbol inside the box the pointer drew.
    """
    kind, payload = element.symbol()
    if kind in ('linear', 'postal'):
        _take_module_width(element, run, kind, payload)
        if symbology.features(element.symbology,
                              element.databar_type)['height'] is not None:
            element.bar_height = max(MIN_SIZE, stack)
        return
    if kind == 'grid':
        # The grid is fixed by the data, so the only thing a drag can ask for
        # is how many dots a module is - and one number has to satisfy both
        # axes. The smaller of the two wins, so the symbol stays inside the
        # box the pointer drew rather than spilling out of the side that was
        # dragged less.
        rows = len(payload) or 1
        columns = len(payload[0]) if payload else 1
        element.module_width = min(
            max(1, round(min(run / columns, stack / rows))),
            symbology.largest_module(element.symbology))
        return
    if kind == 'stacked':
        # Rows of modules each its own height in dots, so the two axes are
        # free of each other as a linear symbol's are: the run asks for a
        # module width and the stack for a row height.
        columns = len(payload[0]) if payload else 1
        rows = len(payload) or 1
        element.module_width = max(1, round(run / columns))
        element.bar_height = max(1, round(stack / rows))
        return
    if kind == 'dots':
        # A MaxiCode is the one size the printer fixes; there is nothing a
        # drag could ask it for.
        return
    raise ValueError(f"unknown symbol kind {kind!r}")


def _take_module_width(element, run: int, kind: str, payload) -> None:
    """The module width whose symbol is nearest `run` dots long. Not quite in
    proportion to it: a wide bar and a postal code's pitch are whole dots,
    rounded down, so the widths either side are measured too."""
    module = max(1, element.module_width)
    most = symbology.largest_module(element.symbology)
    nearest = min(most, max(1, round(
        run * module / element.payload_size(kind, payload)[0])))
    lengths = {}
    for width in range(max(1, nearest - 1), min(most, nearest + 1) + 1):
        element.module_width = width
        lengths[width] = element.symbol_size()[0]
    element.module_width = min(lengths, key=lambda w: (abs(lengths[w] - run),
                                                       w != nearest))


def turn(element) -> dict:
    """The rotation that places an element's own frame inside its footprint.

    `angle` and `offset` together are a rotation about the element's origin
    after a translation that brings the rotated content back onto it. Every
    quarter turn leaves the footprint axis-aligned, which is why handles,
    hit-testing, dragging and clamping never have to know about rotation.
    """
    orientation = (getattr(element, 'orientation', 'N') or 'N').upper()
    if getattr(element, 'symbology', None) == 'qr':
        orientation = 'N'           # its letter only places it (_qr_offset)
    if orientation == 'R':          # 90 degrees, reading downward
        return {'angle': 90, 'offset': (element.width, 0)}
    if orientation == 'I':          # upside down
        return {'angle': 180, 'offset': (element.width, element.height)}
    if orientation == 'B':          # 270 degrees, reading upward
        return {'angle': 270, 'offset': (0, element.height)}
    return {'angle': 0, 'offset': (0, 0)}


def _diagonal_run(element) -> int:
    """The dots a ^GD puts on each row: its thickness, and never under 2."""
    return max(2, element.thickness)


def diagonal_points(element) -> list:
    """The four corners of a ^GD line, as (x, y) in dots, in the element's
    own frame with the box's top-left at 0,0.

    The line is a run of dots on every row, so its ends are horizontal cuts
    along the top and bottom of the box. The left end of the run goes from one
    corner of the box to the opposite one, and the run lies to its right, so
    the line reaches past the box's right edge by its own thickness - as a
    ZT410 drew it, dot for dot. Both canvases draw from this, and the preview
    from the rows it stands for (diagonal_rows), so none of them can hold a
    different opinion about which way it leans or how thick it is - the same
    reason barcode_rects exists.

    In order: the left and right ends of the run on one edge of the box, then
    the right and left ends of the run on the other - so the second and third
    are the two right ends.
    """
    w, h = element.width, element.height
    t = _diagonal_run(element)
    if element.direction == 'L':        # top-left to bottom-right
        return [(0, 0), (t, 0), (w + t, h), (w, h)]
    return [(0, h), (t, h), (w + t, 0), (w, 0)]


def diagonal_rows(element) -> list:
    """A ^GD line's rows from the top, as (x, length) in dots from its box's
    left edge: the dots a printer puts down. It counts the slope in parts of
    a dot, rounded down, so a run that would start on a whole dot after
    others that did not starts one before it."""
    slope = (element.width << 16) // max(1, element.height)
    leans_left = element.direction == 'L'
    rows = []
    for row in range(1, element.height + 1):
        across = row * slope >> 16
        rows.append((across if leans_left else element.width - across,
                     _diagonal_run(element)))
    return rows


def printed_border(element) -> int:
    """How thick the border of a box, circle or ellipse prints, in dots. A
    ZT410 at 203 and at 300 dpi made a circle's or an ellipse's a dot thicker
    than asked and never under 3, and a rounded box's never under 2; only a
    square cornered box's is the thickness it is given."""
    thickness = max(1, element.thickness)
    if element.element_type in ('circle', 'ellipse'):
        return max(3, thickness + 1)
    return max(2, thickness) if element.corner_radius() > 0 else thickness


def ellipse_hole(element):
    """The box of a ^GE's inner ellipse, as (x, y, width, height) in the
    element's own frame with the box's top-left at 0,0 - or None when the
    border meets in the middle and the ellipse is solid.

    The ring is the outer ellipse less this one: the outer box inset by the
    border on every side, which is how a printer cut it. Both canvases and
    the preview cut the ring with this, so none of them can draw a different
    border - the same reason diagonal_points exists.
    """
    w, h = element.width, element.height
    t = printed_border(element)
    if 2 * t >= min(w, h):
        return None
    return (t, t, w - 2 * t, h - 2 * t)


def text_layout(element) -> dict:
    """Which way a text element faces, and where its own frame sits.

    Both frontends and the preview draw from this, so none of them can hold a
    different opinion about it - the same reason barcode_layout exists.
    """
    return turn(element)


def barcode_rects(element) -> list:
    """Every dark rectangle the symbol is made of, as (x, y, w, h) in dots,
    in the barcode's own unrotated frame with the symbol's top-left at 0,0.

    One kind of drawing instruction for every symbology: a bar of a Code 128,
    a run of dark modules in a QR row, a short bar of a Postnet code. The
    three drawing paths - the preview and both canvases - each used to walk
    the bar and space widths themselves, which only a one-dimensional symbol
    has. Turning the symbol into rectangles here is what lets a matrix
    symbology reach all three without any of them learning a second shape.
    """
    return symbol_rects(element, *element.symbol())


def symbol_rects(element, kind: str, payload) -> list:
    """barcode_rects for one symbol this barcode draws - the symbol, or one
    symbol of an ^FM series."""
    run, stack = element.payload_size(kind, payload)

    if kind == 'linear':
        # Bars are at the even indices, spaces at the odd ones, and every
        # width is in modules. A UPC or EAN's guard bars reach past the rest.
        module = max(1, element.module_width)
        guards = symbology.GUARD_BARS.get(element.symbology, ())
        rects = []
        x = element.quiet_modules() * module
        for index, width in enumerate(payload):
            dots = int(width * module)
            if index % 2 == 0 and width:
                drop = element.GUARD_DROP if index // 2 in guards else 0
                rects.append((x, 0, dots, stack + drop))
            x += dots
        return rects

    if kind == 'grid':
        # One rectangle per run of dark modules along a row, rather than one
        # per module: a QR code is a few hundred rectangles that way instead
        # of a few thousand, which is the difference between a canvas that
        # redraws while a label is dragged and one that does not.
        module = max(1, element.module_width)
        rects = []
        for index, row in enumerate(payload):
            start = None
            for column, dark in enumerate(row):
                if dark and start is None:
                    start = column
                elif not dark and start is not None:
                    rects.append((start * module, index * module,
                                  (column - start) * module, module))
                    start = None
            if start is not None:
                rects.append((start * module, index * module,
                              (len(row) - start) * module, module))
        return rects

    if kind == 'stacked':
        # As a grid, but each row is the barcode's own height in dots rather
        # than one module - PDF417's and MicroPDF417's h, which need not
        # divide by the module width.
        module = max(1, element.module_width)
        pitch = max(1, element.bar_height)
        rects = []
        for index, row in enumerate(payload):
            start = None
            for column, dark in enumerate(tuple(row) + (False,)):
                if dark and start is None:
                    start = column
                elif not dark and start is not None:
                    rects.append((start * module, index * pitch,
                                  (column - start) * module, pitch))
                    start = None
        return rects

    if kind == 'postal':
        # Every bar is one module wide and as far from the next; what differs
        # is how tall each is and where it sits, which is what the encoder
        # returns as a fraction of the symbol's height.
        module = max(1, element.module_width)
        pitch = postal.pitch(module)
        rects = []
        for index, extent in enumerate(payload):
            y, height = postal.bar_span(extent, stack)
            rects.append((index * pitch, y, module, height))
        return rects

    if kind == 'dots':
        # Already at the head's resolution: each run is one dot tall.
        return [(x, y, length, 1)
                for x, y, length in (payload[2] if payload else ())]

    raise ValueError(f"unknown symbol kind {kind!r}")


# What a canvas draws over a barcode's symbol when there is none to draw
# (barcode_layout's `error`): a pale red box crossed in red, as RGB. Red is
# never ink on a label, so the placeholder cannot be read as something that
# prints. Only the canvases draw it: the preview stands for the printed
# label, and leaves the symbol out.
PLACEHOLDER_FILL = (255, 228, 228)
PLACEHOLDER_LINE = (204, 0, 0)


def barcode_layout(element) -> dict:
    """Where a barcode's parts go, in its own unrotated frame.

    Both frontends and the preview renderer draw from this, so none of them
    can hold a different opinion about where the interpretation line sits or
    which way the symbol faces.

    `angle` and `offset` place that frame inside the element's footprint: a
    rotation about the element's origin, after a translation that brings the
    rotated content back onto it. The footprint stays axis-aligned at every
    quarter turn, which is why nothing else here has to know about rotation.

    `texts` is the line of text, as elements a canvas draws as it draws any
    text field, in this frame.

    `rects` is the symbol itself, already offset to sit where the
    interpretation line leaves room for it - the one thing a canvas has to
    draw, whatever the symbology.

    `error` is why there is no symbol to draw - data it cannot carry, or an
    encoder's package missing from this machine (BarcodeElement.symbol) -
    and None when there is one. A canvas draws a placeholder over `bars`
    when it is set (PLACEHOLDER_FILL, PLACEHOLDER_LINE), so a symbol that
    will not print is not mistaken for blank label.
    """
    if element.in_series():
        return _series_layout(element)
    run, stack = element.symbol_size()

    facing = turn(element)
    angle, offset = facing['angle'], facing['offset']

    # The line goes above the symbol or below it, and the symbol moves down
    # to make room when it is above.
    bars_y, _below = element.text_space()
    # Built before the error is read, so the error is this build's
    rects = [(x, y + bars_y, w, h) for x, y, w, h in barcode_rects(element)]

    return {
        'angle': angle,
        'offset': offset,
        'run': run,
        'stack': stack,
        'bars': (0, bars_y, run, stack),
        'rects': rects,
        'error': element.symbol_error,
        'texts': element.text_pieces(),
    }


def _turned_rects(rects, run: int, stack: int, orientation: str) -> list:
    """Rectangles in a symbol's upright run x stack frame, turned into its
    footprint the way turn() turns a whole element's frame."""
    if orientation == 'R':
        return [(stack - y - h, x, h, w) for x, y, w, h in rects]
    if orientation == 'I':
        return [(run - x - w, stack - y - h, w, h) for x, y, w, h in rects]
    if orientation == 'B':
        return [(y, run - x - w, h, w) for x, y, w, h in rects]
    return list(rects)


def _series_layout(element) -> dict:
    """barcode_layout for an ^FM series: every symbol that prints, each
    turned about its own origin as ^FO turns any field, in the one box round
    them all. Already turned, so the frame itself is not - and a canvas draws
    it as it draws any barcode, knowing nothing of series."""
    orientation = (element.orientation or 'N').upper()
    rects = []
    for dx, dy, kind, payload in element.series():
        run, stack = element.payload_size(kind, payload)
        rects.extend((x + dx, y + dy, w, h) for x, y, w, h in _turned_rects(
            symbol_rects(element, kind, payload), run, stack, orientation))
    return {
        'angle': 0,
        'offset': (0, 0),
        'run': element.width,
        'stack': element.height,
        'bars': (0, 0, element.width, element.height),
        'rects': rects,
        # series() has just built every piece, and said so if any failed or
        # there were more of them than origins
        'error': element.symbol_error,
        'texts': [],
    }
