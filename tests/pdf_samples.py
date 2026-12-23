"""The PDFs the tests use, drawn with reportlab (already needed for the
USPS barcode), so no PDF file is kept in the repository; and the engines
the tests hand pdfpage.set_engine()."""
import os

from PIL import Image, ImageDraw

from zplcore.pdfpage import Page, PdfEngine


def make(folder):
    """Write the sample PDFs into `folder`: {name: path} for 'label' (a 4x6
    page), 'letter', 'pages' (three), 'turned' (/Rotate 90) and 'locked'
    (opened only with the password "secret")."""
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.graphics.barcode import code128 as rl_code128
    inch = 72
    paths = {name: os.path.join(folder, name + '.pdf')
             for name in ('label', 'letter', 'pages', 'turned', 'locked')}
    # A 4x6 shipping label: a Code 128, a word, and a 50% grey box
    c = rl_canvas.Canvas(paths['label'], pagesize=(4 * inch, 6 * inch))
    rl_code128.Code128("ABC-12345", barHeight=inch, barWidth=0.02 * inch).drawOn(
        c, 0.3 * inch, 3 * inch)
    c.setFont("Helvetica", 24)
    c.drawString(0.3 * inch, 5 * inch, "SHIP TO")
    c.setFillGray(0.5)
    c.rect(0.3 * inch, 0.5 * inch, 2 * inch, inch, fill=1, stroke=0)
    c.showPage()
    c.save()
    # A letter page holding a 4x6 label at its top left, half an inch in,
    # as a carrier's site prints one: black square at the label's corner
    c = rl_canvas.Canvas(paths['letter'], pagesize=(8.5 * inch, 11 * inch))
    c.rect(0.5 * inch, 10 * inch, 0.5 * inch, 0.5 * inch, fill=1, stroke=0)
    c.showPage()
    c.save()
    # Three pages of three sizes; only the second has a black inch square
    c = rl_canvas.Canvas(paths['pages'], pagesize=(2 * inch, inch))
    c.showPage()
    c.setPageSize((3 * inch, 2 * inch))
    c.rect(0, inch, inch, inch, fill=1, stroke=0)
    c.showPage()
    c.setPageSize((inch, inch))
    c.showPage()
    c.save()
    # A page turned a quarter (/Rotate 90), shown 4 wide by 6 tall. Given
    # the turn, reportlab writes its media box 6 by 4, so the block drawn
    # 2 by 1 inches at its bottom left is shown at the top left, 1 by 2.
    c = rl_canvas.Canvas(paths['turned'], pagesize=(4 * inch, 6 * inch))
    c.rect(0, 0, 2 * inch, inch, fill=1, stroke=0)
    c.setPageRotation(90)
    c.showPage()
    c.save()
    # A page that needs a password to open, which poppler-utils isn't given
    c = rl_canvas.Canvas(paths['locked'], pagesize=(2 * inch, inch), encrypt='secret')
    c.rect(0, 0, inch, inch, fill=1, stroke=0)
    c.showPage()
    c.save()
    return paths


class FakePages:
    """Stands in for zplcore.pdfpage.Pages in the Crop window's tests, with
    no PDF and no poppler-utils: page n is a picture 20n by 10 pixels, its
    whole size 100n by 50 dots."""

    def __init__(self, count: int, page: int = 1):
        self.count, self.page = count, page

    def picture(self, number):
        return Image.new('RGB', (20 * number, 10))

    def full(self, number):
        return (100.0 * number, 50.0)


# --- engines for set_engine's tests --------------------------------------

class ShapesEngine(PdfEngine):
    """A PDF engine in pure Python that never reads a PDF, so the hook is
    tested with or without poppler-utils. It goes by the file's name:
    label.pdf is one page 4 by 6 inches, pages.pdf three pages 2x1, 3x2 and
    1x1 inches, and anything else can't be read. Each page is white with a
    black square an inch across at its top left, except pages.pdf's first
    and third, which are blank. `calls` lists each call made, (name, path,
    page)."""

    missing = "ShapesEngine is switched off."
    PAGES = {'label.pdf': [(288.0, 432.0, True)],
             'pages.pdf': [(144.0, 72.0, False), (216.0, 144.0, True), (72.0, 72.0, False)]}

    def __init__(self):
        self.calls = []

    def _shown(self, path, number):
        pages = self.PAGES.get(os.path.basename(path), [])
        return pages[number - 1] if 1 <= number <= len(pages) else None

    def available(self):
        return True

    def page(self, path, number):
        self.calls.append(('page', path, number))
        pages = self.PAGES.get(os.path.basename(path))
        shown = self._shown(path, number)
        return Page(len(pages), shown[0], shown[1]) if shown else None

    def render(self, path, number, width, height, crop):
        self.calls.append(('render', path, number))
        page_w, page_h, square = self._shown(path, number)
        left, top, right, bottom = crop
        across = width / ((right - left) * page_w)     # pixels a point
        down = height / ((bottom - top) * page_h)
        picture = Image.new('1', (width, height), 1)
        if square:
            x0, y0 = -left * page_w * across, -top * page_h * down
            ImageDraw.Draw(picture).rectangle(
                (round(x0), round(y0), round(x0 + 72 * across) - 1,
                 round(y0 + 72 * down) - 1), fill=0)
        return picture

    def preview(self, path, number, max_px):
        self.calls.append(('preview', path, number))
        page_w, page_h, _square = self._shown(path, number)
        scale = max_px / max(page_w, page_h)
        return Image.new('L', (round(page_w * scale), round(page_h * scale)), 255)


class PassThrough(PdfEngine):
    """Hands every call on to another engine, counting them: the core
    drawing through it shows it reaches PDFs only through the engine."""

    def __init__(self, inner):
        self.inner = inner
        self.counts = {'available': 0, 'page': 0, 'render': 0, 'preview': 0}

    @property
    def missing(self):
        return self.inner.missing

    def available(self):
        self.counts['available'] += 1
        return self.inner.available()

    def page(self, path, number):
        self.counts['page'] += 1
        return self.inner.page(path, number)

    def render(self, path, number, width, height, crop):
        self.counts['render'] += 1
        return self.inner.render(path, number, width, height, crop)

    def preview(self, path, number, max_px):
        self.counts['preview'] += 1
        return self.inner.preview(path, number, max_px)
