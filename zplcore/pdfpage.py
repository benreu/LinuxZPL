"""A PDF page as an image's picture, drawn by poppler-utils.

pdfinfo says how many pages a PDF has and how big each is; pdftoppm draws
one. Both are run as programs, so the core needs no PDF library and both
frontends share one way of drawing a page. Without them a PDF can't be
used, and `MISSING` says what to install: adding a PDF as an image, or
putting one into an image, raises PopplerMissing (`require`) rather than
leaving an image with no picture. They count as there only if they run, not
merely if they are on PATH (`available`).

A page is measured as a PDF viewer shows it: its crop box, turned by its
/Rotate. pdfinfo gives the crop box before the turn, and pdftoppm is told
to draw the crop box (by default it draws the media box). pdftoppm's -x,
-y, -W and -H are in the turned page's pixels. On a page turned a quarter,
pdftoppm (24.02) sizes its bitmap with -rx and -ry swapped but draws with
them as given, so a turned page is only ever drawn at one resolution for
both: one stretched out of shape is drawn at the larger, then resized.

What prints is drawn 1-bit with no anti-aliasing, straight from the page at
the size it prints, so bars and text land whole on the dot grid and greys
come out as poppler's own halftone. The Crop window's picture is drawn
anti-aliased in grey.

Every call has a time limit; a page that can't be read or drawn gives None,
which an image draws as it does a broken file.
"""
import io
import os
import re
import shutil
import subprocess
from typing import NamedTuple, Optional

from PIL import Image

from . import imagecrop

MISSING = ("Using a PDF needs poppler-utils (pdftoppm and pdfinfo), "
           "which aren't installed or won't run. On Debian or Ubuntu: "
           "sudo apt install poppler-utils")


class PopplerMissing(RuntimeError):
    """A PDF was given to be drawn, and poppler-utils isn't installed to
    draw it. Its message is `MISSING`, which says what to install."""

    def __init__(self, message: str = MISSING):
        super().__init__(message)


INFO_SECONDS = 15
DRAW_SECONDS = 60
POINTS_PER_INCH = 72.0


PROGRAMS = ('pdftoppm', 'pdfinfo')

# available()'s last answer: (what it was for, the answer)
_runs = None


def available() -> bool:
    """Whether the poppler-utils programs this needs are on PATH and run:
    each is asked its version, so one that is found but isn't a program,
    or fails, counts as missing. The answer is kept until PATH finds other
    programs, or the ones it found change (a reinstall)."""
    global _runs
    found = [shutil.which(name) for name in PROGRAMS]
    if not all(found):
        return False
    try:
        key = tuple((path, os.stat(path).st_mtime_ns) for path in found)
    except OSError:
        return False
    if _runs is None or _runs[0] != key:
        _runs = (key, all(_runs_ok(path) for path in found))
    return _runs[1]


def _runs_ok(path: str) -> bool:
    try:
        done = subprocess.run([path, '-v'], capture_output=True, timeout=INFO_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def is_pdf(path: str) -> bool:
    """Whether a file is a PDF, by its contents rather than its name. The
    standard lets the %PDF- header start anywhere in the first 1024 bytes."""
    try:
        with open(path, 'rb') as f:
            return b'%PDF-' in f.read(1024)
    except OSError:
        return False


def require(path: str) -> None:
    """Raise PopplerMissing if `path` is a PDF and poppler-utils isn't
    there to draw it. Any other file, readable or not, passes."""
    if is_pdf(path) and not available():
        raise PopplerMissing()


class Page(NamedTuple):
    """One page as a viewer shows it."""
    count: int       # pages in the PDF
    width: float     # points, after the page's turn
    height: float
    turned: bool     # a quarter turn: pdftoppm's -rx and -ry swap


_FIELD = re.compile(rb'^(Pages|Page\s*\d*\s*size|Page\s*\d*\s*rot):\s*(.*)$', re.M)
_SIZE = re.compile(rb'([\d.]+)\s*x\s*([\d.]+)')

# pdfinfo answers by (path, modified time, size, page): a panel asks again
# every time it is built, and the file is the same until it changes.
_pages = {}


def page(path: str, number: int = 1) -> Optional[Page]:
    """Page `number` (from 1) of a PDF, or None if it isn't there or the
    PDF can't be read: not a PDF, damaged, locked, or no poppler-utils."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    key = (path, stat.st_mtime_ns, stat.st_size, number)
    if key not in _pages:
        _pages[key] = _read_page(path, number)
    return _pages[key]


def _read_page(path: str, number: int) -> Optional[Page]:
    if number < 1 or not is_pdf(path) or not available():
        return None
    try:
        done = subprocess.run(['pdfinfo', '-f', str(number), '-l', str(number), path],
                              capture_output=True, timeout=INFO_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    fields = {name.split()[-1]: value.strip()
              for name, value in _FIELD.findall(done.stdout)}
    try:
        count = int(fields[b'Pages'])
        width, height = (float(v) for v in _SIZE.match(fields[b'size']).groups())
        turn = int(float(fields.get(b'rot', b'0')))
    except (KeyError, ValueError, AttributeError):
        return None
    if number > count or width <= 0 or height <= 0:
        return None
    turned = turn % 180 == 90
    if turned:
        width, height = height, width
    return Page(count, width, height, turned)


def page_count(path: str) -> int:
    """How many pages a PDF has; 0 if it can't be read or isn't a PDF."""
    first = page(path, 1)
    return first.count if first else 0


def several_pages(path: str) -> bool:
    """Whether a file is a PDF with more than one page to choose from."""
    return page_count(path) > 1


def size_in_dots(path: str, number: int, dpi: int, crop=imagecrop.FULL):
    """The part `crop` keeps of a page at its actual size - an inch of the
    page an inch of label - in dots at `dpi`, as floats; None if the page
    can't be read."""
    shown = page(path, number)
    if shown is None:
        return None
    left, top, right, bottom = imagecrop.normalise(crop)
    scale = dpi / POINTS_PER_INCH
    return ((right - left) * shown.width * scale, (bottom - top) * shown.height * scale)


def _draw(args, timeout=DRAW_SECONDS):
    """Run pdftoppm, which writes the page to stdout as PBM or PGM."""
    try:
        done = subprocess.run(['pdftoppm', '-cropbox'] + args,
                              capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0 or not done.stdout:
        return None
    try:
        picture = Image.open(io.BytesIO(done.stdout))
        picture.load()
    except Exception:
        return None
    return picture


def render(path: str, number: int, width: int, height: int,
           crop=imagecrop.FULL) -> Optional[Image.Image]:
    """The part `crop` keeps of page `number`, drawn 1-bit at exactly
    width x height dots, the way it prints. Only that part is drawn, so a
    small piece of a big page costs no more than the piece."""
    shown = page(path, number)
    if shown is None:
        return None
    width, height = max(1, int(width)), max(1, int(height))
    left, top, right, bottom = imagecrop.normalise(crop)
    # The whole page's size in pixels at the scale the kept part prints
    whole_w = width / (right - left)
    whole_h = height / (bottom - top)
    res_x = whole_w * POINTS_PER_INCH / shown.width
    res_y = whole_h * POINTS_PER_INCH / shown.height
    pages = ['-f', str(number), '-l', str(number)]
    crisp = ['-aa', 'no', '-aaVector', 'no']
    if not shown.turned:
        picture = _draw(pages + ['-mono'] + crisp +
                        ['-rx', f'{res_x:.6f}', '-ry', f'{res_y:.6f}',
                         '-x', str(round(left * whole_w)), '-y', str(round(top * whole_h)),
                         '-W', str(width), '-H', str(height), path])
    else:
        # One resolution for both ways (see the top of this file)
        res = max(res_x, res_y)
        part_w, part_h = width * res / res_x, height * res / res_y
        at = ['-r', f'{res:.6f}',
              '-x', str(round(left * whole_w * res / res_x)),
              '-y', str(round(top * whole_h * res / res_y))]
        if round(part_w) - width <= 1 and round(part_h) - height <= 1:
            # In shape, give or take the rounding of a dot
            picture = _draw(pages + ['-mono'] + crisp + at +
                            ['-W', str(width), '-H', str(height), path])
        else:
            grey = _draw(pages + ['-gray'] + crisp + at +
                         ['-W', str(round(part_w)), '-H', str(round(part_h)), path])
            picture = (grey.convert('L').resize((width, height), Image.LANCZOS)
                       if grey is not None else None)
    if picture is None:
        return None
    picture = picture.convert('1')
    # A part reaching the page's far edge can come back a dot short where
    # pdftoppm rounds the page's size down
    if picture.size != (width, height):
        picture = picture.resize((width, height), Image.NEAREST)
    return picture


def preview(path: str, number: int = 1,
            max_px: int = imagecrop.PICTURE_PX) -> Optional[Image.Image]:
    """Page `number` drawn whole, in grey and anti-aliased, its longer side
    `max_px` pixels: the picture the Crop window shows."""
    if page(path, number) is None:
        return None
    picture = _draw(['-f', str(number), '-l', str(number), '-gray',
                     '-scale-to', str(max(1, int(max_px))), path])
    return picture.convert('L') if picture is not None else None


class Pages:
    """A PDF's pages as the Crop window's Page row offers them: how many
    there are, which is showing, and each one's picture and whole size in
    dots. `full` is a function giving a page's size, so whoever opens the
    window decides how a page is measured (Document.pdf_pages)."""

    def __init__(self, path: str, page: int, full):
        self.path = path
        self.count = page_count(path)
        self.page = max(1, min(int(page), max(1, self.count)))
        self._full = full

    def picture(self, number: int):
        """Page `number` as the Crop window shows it, RGB, or None."""
        shown = preview(self.path, number)
        return shown.convert('RGB') if shown is not None else None

    def full(self, number: int):
        """Page `number`'s whole size in dots, (width, height) floats."""
        return self._full(number)
