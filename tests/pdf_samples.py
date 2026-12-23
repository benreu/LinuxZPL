"""The PDFs the tests use, drawn with reportlab (already needed for the
USPS barcode), so no PDF file is kept in the repository."""
import os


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
        from PIL import Image
        return Image.new('RGB', (20 * number, 10))

    def full(self, number):
        return (100.0 * number, 50.0)
