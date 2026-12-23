"""A PDF page as an image's picture, drawn by a PDF engine: poppler-utils
unless a program using LinuxZPL gives another (set_engine).

The module functions here - available, page, render, preview, and those
built on them - are all the core and both frontends call. They ask the
engine in use, and are the one gate every engine is reached through:
- an engine is asked about a page only of a file whose contents say it is
  a PDF (`is_pdf`), page 1 or later, and only while it says it is available
- page() keeps each answer until the file changes or the engine does, so an
  engine need not keep its own
- what render() gives back is made 1-bit at exactly the size asked, and what
  preview() gives back grey at the size asked
- an engine that raises counts as having no answer, as a damaged file
  does, and a RuntimeWarning names it and the call.
Without an engine that can draw, a PDF can't be used: adding a PDF as an
image, or putting one into an image, raises PopplerMissing (`require`),
whose message is the engine's `missing`, rather than leaving an image with
no picture.

PdfEngine is what an engine is, and what each of its calls is given and
gives back; Poppler is the one LinuxZPL comes with. pdfinfo says how many
pages a PDF has and how big each is; pdftoppm draws one. Both are run as
programs, so the core needs no PDF library. They count as there only if they
run, not merely if they are on PATH, and `MISSING` says what to install.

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

Every poppler-utils call has a time limit; a page that can't be read or
drawn gives None, which an image draws as it does a broken file.
"""
import io
import os
import re
import shutil
import subprocess
import warnings
from typing import NamedTuple, Optional

from PIL import Image

from . import imagecrop

MISSING = ("Using a PDF needs poppler-utils (pdftoppm and pdfinfo), "
           "which aren't installed or won't run. On Debian or Ubuntu: "
           "sudo apt install poppler-utils")


class PopplerMissing(RuntimeError):
    """A PDF was given to be drawn, and no engine is there to draw it - by
    default, poppler-utils isn't installed or won't run. Its message is the
    engine's `missing` as it is when raised (`MISSING` for poppler-utils),
    which says what to install."""

    def __init__(self, message: Optional[str] = None):
        super().__init__(missing_message() if message is None else message)


INFO_SECONDS = 15
DRAW_SECONDS = 60
POINTS_PER_INCH = 72.0


class Page(NamedTuple):
    """One page as a viewer shows it."""
    count: int       # pages in the PDF
    width: float     # points, after the page's turn
    height: float
    turned: bool = False   # a quarter turn; only Poppler sets or reads it


class PdfEngine:
    """What draws PDF pages for LinuxZPL. Subclass it and override all of
    it, then hand one to set_engine(). These defaults draw nothing, so a
    bare PdfEngine refuses every PDF, saying `missing`.

    Each call is made through the module's own function of the same name,
    which checks what it is given and what comes back (see the top of this
    file). `path` is a file's path, `number` a page counted from 1."""

    missing = ("Using a PDF needs something to draw its pages, and "
               "nothing that can is available.")
    """What a person is told when available() is False: the message of the
    PopplerMissing raised, so it should say what to install or do."""

    def available(self) -> bool:
        """Whether PDFs can be drawn at all. Asked often, so keep the answer
        if finding it out is slow."""
        return False

    def page(self, path: str, number: int) -> Optional[Page]:
        """Page `number` as a viewer shows it, or None if the PDF has no
        such page or can't be read (damaged, or locked with a password):
        Page(count, width, height), where count is how many pages the PDF
        has, and width and height are the page's size in points - its crop
        box, turned by its /Rotate."""
        return None

    def render(self, path: str, number: int, width: int, height: int,
               crop) -> Optional[Image.Image]:
        """The part `crop` keeps of page `number`, drawn as it prints:
        1-bit, not anti-aliased, exactly `width` x `height` pixels, a pixel
        a printer dot. `crop` is (left, top, right, bottom), fractions of
        the page as page() measures it; (0, 0, 1, 1) is the whole page.
        Draw it from the page at this size rather than shrink a bigger
        picture, so bars and text land whole on the dots. None if it can't
        be drawn."""
        return None

    def preview(self, path: str, number: int, max_px: int) -> Optional[Image.Image]:
        """Page `number` whole, in grey ('L') and anti-aliased, its longer
        side `max_px` pixels: the picture the Crop window shows. None if it
        can't be drawn."""
        return None


PROGRAMS = ('pdftoppm', 'pdfinfo')

# Poppler.available()'s last answer: (what it was for, the answer)
_runs = None

_FIELD = re.compile(rb'^(Pages|Page\s*\d*\s*size|Page\s*\d*\s*rot):\s*(.*)$', re.M)
_SIZE = re.compile(rb'([\d.]+)\s*x\s*([\d.]+)')


class Poppler(PdfEngine):
    """poppler-utils' pdfinfo and pdftoppm, run as programs: the engine
    used unless set_engine() was given another."""

    @property
    def missing(self) -> str:
        """`MISSING`, as it is when asked, so a program may reword it."""
        return MISSING

    def available(self) -> bool:
        """Whether the poppler-utils programs this needs are on PATH and
        run: each is asked its version, so one that is found but isn't a
        program, or fails, counts as missing. The answer is kept until PATH
        finds other programs, or the ones it found change (a reinstall)."""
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

    def page(self, path: str, number: int) -> Optional[Page]:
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
        turned = turn % 180 == 90
        if turned:
            width, height = height, width
        return Page(count, width, height, turned)

    def _measured(self, path: str, number: int) -> Optional[Page]:
        """The page, measured through page() and its kept answers when this
        is the engine in use, else asked afresh."""
        return page(path, number) if _engine is self else self.page(path, number)

    def render(self, path: str, number: int, width: int, height: int,
               crop) -> Optional[Image.Image]:
        """Only the part kept is drawn, so a small piece of a big page
        costs no more than the piece."""
        shown = self._measured(path, number)
        if shown is None:
            return None
        left, top, right, bottom = crop
        # The whole page's size in pixels at the scale the kept part prints
        whole_w = width / (right - left)
        whole_h = height / (bottom - top)
        res_x = whole_w * POINTS_PER_INCH / shown.width
        res_y = whole_h * POINTS_PER_INCH / shown.height
        pages = ['-f', str(number), '-l', str(number)]
        crisp = ['-aa', 'no', '-aaVector', 'no']
        if not shown.turned:
            return _draw(pages + ['-mono'] + crisp +
                         ['-rx', f'{res_x:.6f}', '-ry', f'{res_y:.6f}',
                          '-x', str(round(left * whole_w)), '-y', str(round(top * whole_h)),
                          '-W', str(width), '-H', str(height), path])
        # One resolution for both ways (see the top of this file)
        res = max(res_x, res_y)
        part_w, part_h = width * res / res_x, height * res / res_y
        at = ['-r', f'{res:.6f}',
              '-x', str(round(left * whole_w * res / res_x)),
              '-y', str(round(top * whole_h * res / res_y))]
        if round(part_w) - width <= 1 and round(part_h) - height <= 1:
            # In shape, give or take the rounding of a dot. A part reaching
            # the page's far edge can come back a dot short where pdftoppm
            # rounds the page's size down; render() makes it the size asked.
            return _draw(pages + ['-mono'] + crisp + at +
                         ['-W', str(width), '-H', str(height), path])
        grey = _draw(pages + ['-gray'] + crisp + at +
                     ['-W', str(round(part_w)), '-H', str(round(part_h)), path])
        return (grey.convert('L').resize((width, height), Image.LANCZOS)
                if grey is not None else None)

    def preview(self, path: str, number: int, max_px: int) -> Optional[Image.Image]:
        return _draw(['-f', str(number), '-l', str(number), '-gray',
                      '-scale-to', str(max_px), path])


def _runs_ok(path: str) -> bool:
    try:
        done = subprocess.run([path, '-v'], capture_output=True, timeout=INFO_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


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


_POPPLER = Poppler()
_engine = _POPPLER

# page()'s answers by (path, modified time, size, page): a panel asks again
# every time it is built, and the file is the same until it changes. Emptied
# when the engine changes.
_pages = {}


def set_engine(engine: Optional[PdfEngine] = None) -> None:
    """Draw PDF pages with `engine` - a PdfEngine, or anything with the same
    calls and `missing` - from now on, in the whole program; None puts
    poppler-utils back. Pages already measured are measured again."""
    global _engine
    _engine = _POPPLER if engine is None else engine
    _pages.clear()


def engine() -> PdfEngine:
    """The engine in use: what set_engine() was last given, or Poppler."""
    return _engine


def missing_message() -> str:
    """What the engine in use says when it can't draw PDFs."""
    return str(getattr(_engine, 'missing', PdfEngine.missing))


def _ask(name: str, *args):
    """The engine's answer to call `name`, or None if it raised, with a
    warning saying so: a page it fails on draws as a broken file would."""
    try:
        return getattr(_engine, name)(*args)
    except Exception as error:
        warnings.warn(f"PDF engine {type(_engine).__name__}.{name} failed: {error!r}",
                      RuntimeWarning, stacklevel=3)
        return None


def available() -> bool:
    """Whether the engine in use can draw PDFs: for poppler-utils, whether
    pdftoppm and pdfinfo are on PATH and run (Poppler.available)."""
    return bool(_ask('available'))


def is_pdf(path: str) -> bool:
    """Whether a file is a PDF, by its contents rather than its name. The
    standard lets the %PDF- header start anywhere in the first 1024 bytes."""
    try:
        with open(path, 'rb') as f:
            return b'%PDF-' in f.read(1024)
    except OSError:
        return False


def require(path: str) -> None:
    """Raise PopplerMissing if `path` is a PDF and no engine is there to
    draw it. Any other file, readable or not, passes."""
    if is_pdf(path) and not available():
        raise PopplerMissing()


def page(path: str, number: int = 1) -> Optional[Page]:
    """Page `number` (from 1) of a PDF, or None if it isn't there or the
    PDF can't be read: not a PDF, damaged, locked, or nothing to draw it."""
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
    shown = _ask('page', path, number)
    if shown is None:
        return None
    try:
        shown = Page(*shown)
        count, width, height = int(shown.count), float(shown.width), float(shown.height)
    except (TypeError, ValueError):
        return None
    if number > count or not (width > 0 and height > 0):
        return None
    return Page(count, width, height, bool(shown.turned))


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


def render(path: str, number: int, width: int, height: int,
           crop=imagecrop.FULL) -> Optional[Image.Image]:
    """The part `crop` keeps of page `number`, drawn 1-bit at exactly
    width x height dots, the way it prints."""
    if page(path, number) is None:
        return None
    width, height = max(1, int(width)), max(1, int(height))
    picture = _ask('render', path, number, width, height, imagecrop.normalise(crop))
    try:
        picture = picture.convert('1')
        if picture.size != (width, height):
            picture = picture.resize((width, height), Image.NEAREST)
    except Exception:
        return None
    return picture


def preview(path: str, number: int = 1,
            max_px: int = imagecrop.PICTURE_PX) -> Optional[Image.Image]:
    """Page `number` drawn whole, in grey and anti-aliased, its longer side
    `max_px` pixels: the picture the Crop window shows."""
    if page(path, number) is None:
        return None
    max_px = max(1, int(max_px))
    picture = _ask('preview', path, number, max_px)
    try:
        picture = picture.convert('L')
        longer = max(picture.size)
        if longer != max_px:
            scale = max_px / longer
            picture = picture.resize((max(1, round(picture.width * scale)),
                                      max(1, round(picture.height * scale))),
                                     Image.LANCZOS)
    except Exception:
        return None
    return picture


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
