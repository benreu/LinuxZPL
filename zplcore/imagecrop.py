"""The Crop window's rectangle, shared by both frontends.

A crop is the part of its source an image keeps: (left, top, right, bottom),
each a fraction of the whole source, so FULL keeps all of it. Fractions
rather than pixels, so one crop serves whatever the source is drawn from: a
photo's pixels, or a page drawn afresh at every size.

The window itself works in printed dots. Its four number boxes are the dots
trimmed off each side at the size the image prints, and the picture it shows
is the whole source at that size, so a dot dragged on screen is a dot off the
label. This module converts between trims and crops, and answers the
pointer: which handle a press grabs, and what dragging it does to the trims.
It is to the two Crop windows what geometry.py is to the two canvases.

`full` throughout is the whole source's printed size in dots, (width,
height), floats: an image 150 dots wide keeping half its source has a full
width of 300. Trims are whole dots, and every crop leaves at least one dot
each way.
"""

from typing import Optional, Tuple

FULL = (0.0, 0.0, 1.0, 1.0)

# The canvas's own handle names (geometry.HANDLE_NAMES), and the inside of
# the kept part, which moves it whole.
HANDLES = ('tl', 'tm', 'tr', 'ml', 'mr', 'bl', 'bm', 'br')
MOVE = 'move'

# How near, in screen pixels, a press must come to a handle to grab it.
REACH = 7

# The most pixels across or down the window's picture is made from: plenty
# for a screen, and a photo of many megapixels need not be copied whole.
PICTURE_PX = 1600


def normalise(crop) -> Tuple[float, float, float, float]:
    """A crop inside the source, its right of its left and its bottom below
    its top; FULL for anything that isn't one."""
    try:
        left, top, right, bottom = (min(1.0, max(0.0, float(v))) for v in crop)
    except (TypeError, ValueError):
        return FULL
    if right <= left or bottom <= top:
        return FULL
    return (left, top, right, bottom)


def is_full(crop) -> bool:
    return normalise(crop) == FULL


def span(full) -> Tuple[int, int]:
    """The whole source's printed size in whole dots, at least one each way."""
    return (max(1, int(round(full[0]))), max(1, int(round(full[1]))))


def trims_in_dots(crop, full) -> Tuple[int, int, int, int]:
    """The dots a crop trims off the left, top, right and bottom."""
    left, top, right, bottom = normalise(crop)
    return clamp((int(round(left * full[0])), int(round(top * full[1])),
                  int(round((1 - right) * full[0])),
                  int(round((1 - bottom) * full[1]))), full)


def crop_from_trims(trims, full) -> Tuple[float, float, float, float]:
    """The crop that trims these dots off each side."""
    left, top, right, bottom = clamp(trims, full)
    width, height = max(1e-9, full[0]), max(1e-9, full[1])
    if not any((left, top, right, bottom)):
        return FULL
    return normalise((left / width, top / height,
                      1 - right / width, 1 - bottom / height))


def clamp(trims, full, keep_left=True, keep_top=True) -> Tuple[int, int, int, int]:
    """Trims of at least nothing that leave at least a dot each way.

    Where the two trims of an axis together leave nothing, the one named to
    keep stays and the other gives way: a drag of the right edge past the
    left one stops a dot short of it, rather than pushing the left edge.
    """
    across, down = span(full)
    left, top, right, bottom = (max(0, int(v)) for v in trims)
    left, right = _share(left, right, across, keep_left)
    top, bottom = _share(top, bottom, down, keep_top)
    return (left, top, right, bottom)


def _share(first, second, whole, keep_first):
    room = whole - 1
    if keep_first:
        first = min(first, room)
        second = min(second, room - first)
    else:
        second = min(second, room)
        first = min(first, room - second)
    return first, second


def kept_size(trims, full) -> Tuple[int, int]:
    """The dots a crop keeps across and down: the size the image becomes."""
    left, top, right, bottom = clamp(trims, full)
    across, down = span(full)
    return (across - left - right, down - top - bottom)


def drag(trims, handle, dx, dy, full) -> Tuple[int, int, int, int]:
    """The trims after dragging `handle` by (dx, dy) dots from where it was
    pressed, `trims` being what they were at the press.

    An edge stops a dot short of the one opposite; the inside moves the kept
    part whole and stops at the source's edges, keeping its size.
    """
    left, top, right, bottom = clamp(trims, full)
    dx, dy = int(round(dx)), int(round(dy))
    if handle == MOVE:
        dx = max(-left, min(right, dx))
        dy = max(-top, min(bottom, dy))
        return (left + dx, top + dy, right - dx, bottom - dy)
    if handle not in HANDLES:
        return (left, top, right, bottom)
    vertical, horizontal = handle[0], handle[1]
    if horizontal == 'l':
        left = max(0, left + dx)
    elif horizontal == 'r':
        right = max(0, right - dx)
    if vertical == 't':
        top = max(0, top + dy)
    elif vertical == 'b':
        bottom = max(0, bottom - dy)
    # The side being dragged gives way to the one standing still.
    return clamp((left, top, right, bottom), full,
                 keep_left=horizontal != 'l', keep_top=vertical != 't')


def fit_picture(full, area) -> float:
    """Screen pixels per dot that fill `area`, (width, height) in pixels,
    with the whole source: a small image is enlarged, so each dot can be
    taken off on its own."""
    across, down = span(full)
    if area[0] <= 0 or area[1] <= 0:
        return 1.0
    return min(area[0] / across, area[1] / down)


def kept_rect(trims, full, scale, origin=(0, 0)):
    """The kept part on screen: (x, y, width, height) in pixels."""
    left, top, _right, _bottom = clamp(trims, full)
    width, height = kept_size(trims, full)
    return (origin[0] + left * scale, origin[1] + top * scale,
            width * scale, height * scale)


def handle_points(rect) -> dict:
    """Where each handle sits on a kept rectangle, by name."""
    x, y, width, height = rect
    xs = {'l': x, 'm': x + width / 2, 'r': x + width}
    ys = {'t': y, 'm': y + height / 2, 'b': y + height}
    return {name: (xs[name[1]], ys[name[0]]) for name in HANDLES}


def handle_at(px, py, trims, full, scale, origin=(0, 0)) -> Optional[str]:
    """What a press at (px, py) on screen grabs: the nearest handle within
    REACH, else MOVE inside the kept part, else None."""
    rect = kept_rect(trims, full, scale, origin)
    nearest, shortest = None, None
    for name, (hx, hy) in handle_points(rect).items():
        if abs(px - hx) <= REACH and abs(py - hy) <= REACH:
            distance = (px - hx) ** 2 + (py - hy) ** 2
            if shortest is None or distance < shortest:
                nearest, shortest = name, distance
    if nearest is not None:
        return nearest
    x, y, width, height = rect
    if x <= px <= x + width and y <= py <= y + height:
        return MOVE
    return None


# The pointer shape over each handle, named as both toolkits can map them.
CURSORS = {'tl': 'nw-resize', 'br': 'se-resize', 'tr': 'ne-resize',
           'bl': 'sw-resize', 'tm': 'n-resize', 'bm': 's-resize',
           'ml': 'w-resize', 'mr': 'e-resize', MOVE: 'move'}
