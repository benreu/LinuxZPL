"""What any PDF engine must do for PDF pages to work as images: the checks
test_core runs on poppler-utils, and check_pdf_engine.py on an engine of a
program's own. Each is made through the core (Document, ImageElement, the
parser), with whatever engine pdfpage.set_engine() was last given.

Left out, in test_core alone, are the checks of poppler-utils itself: its
dots byte for byte against pdftoppm's own, Page.turned, and programs on PATH
that won't run.

The sample PDFs are drawn with reportlab (pdf_samples.make)."""
import os
import traceback

from PIL import Image

from zplcore import imagecrop as _ic, model as zpl_model, parser as zpl_parser, pdfpage
from zplcore.model import Document, ImageElement

import pdf_samples


def black_bbox(image):
    """The box round an image's black dots."""
    return image.convert('L').point(lambda v: 255 - v).getbbox()


def run(check, folder, label):
    """Make the sample PDFs in `folder`, and check the engine in use on
    them, each check's name led by `label`. `check(name, ok, detail="")`
    reports one. An engine so far off that a check can't even be made -
    a sample refused, say - fails one more check, saying where, and the
    rest aren't made."""
    def ok(name, cond, extra=""):
        check(f"{label}: {name}", cond, extra)

    try:
        _run(ok, folder)
    except Exception as error:
        here = [frame.lineno for frame in traceback.extract_tb(error.__traceback__)
                if frame.filename == __file__]
        ok("the checks ran to the end", False,
           f"stopped at pdf_engine_checks.py:{here[-1]} by {error!r}")


def _run(ok, folder):
    pdfs = pdf_samples.make(folder)
    pages = pdfpage.page

    def measured(path, number=1):
        shown = pages(path, number)
        return None if shown is None else (shown.count, shown.width, shown.height)

    ok("a PDF page is measured in points as a viewer shows it",
       measured(pdfs['label']) == (1, 288.0, 432.0)
       and measured(pdfs['pages'], 2) == (3, 216.0, 144.0)
       and measured(pdfs['pages'], 4) is None,
       (measured(pdfs['label']), measured(pdfs['pages'], 2)))
    ok("a page turned a quarter is measured turned",
       measured(pdfs['turned']) == (1, 288.0, 432.0), measured(pdfs['turned']))
    # What a file is goes by what it holds, not its name
    misnamed_pdf = os.path.join(folder, 'label.dat')
    with open(pdfs['label'], 'rb') as src, open(misnamed_pdf, 'wb') as dst:
        dst.write(src.read())
    misnamed_png = os.path.join(folder, 'picture.pdf')
    Image.new('RGB', (10, 10)).save(misnamed_png, format='PNG')
    ok("a PDF is told by its contents, whatever it is called",
       pdfpage.is_pdf(misnamed_pdf) and not pdfpage.is_pdf(misnamed_png)
       and ImageElement(image_path=misnamed_pdf).is_pdf
       and not ImageElement(image_path=misnamed_png).is_pdf
       and measured(misnamed_pdf) == (1, 288.0, 432.0)
       and pages(misnamed_png) is None)

    # Placed at actual size: an inch of the page an inch of the label
    d203 = Document(812, 1218, dpi=203)
    whole = d203.add_image_element(pdfs['label'])
    d300 = Document(1200, 1800, dpi=300)
    whole300 = d300.add_image_element(pdfs['label'])
    ok("a 4x6 PDF page fills a 4x6 label at 203 and at 300 dpi",
       (whole.x, whole.y, whole.width, whole.height) == (0, 0, 812, 1218)
       and (whole300.width, whole300.height) == (1200, 1800),
       ((whole.x, whole.y, whole.width, whole.height), (whole300.width, whole300.height)))
    ok("a page that fits goes straight on; a bigger one, or several, open "
       "the Crop window first",
       not d203.pdf_crop_first(pdfs['label'])
       and d203.pdf_crop_first(pdfs['letter'])
       and d203.pdf_crop_first(pdfs['pages']))
    shrunk = d203.add_image_element(pdfs['letter'])
    ok("a page bigger than the label, added whole, is shrunk with its shape kept",
       (shrunk.x, shrunk.width, shrunk.height) == (0, 812, 1050)
       and shrunk.y + shrunk.height <= 1218,
       (shrunk.x, shrunk.y, shrunk.width, shrunk.height))
    label_on_letter = (0.5 / 8.5, 0.5 / 11, 4.5 / 8.5, 6.5 / 11)
    kept = d203.add_image_element(pdfs['letter'], crop=label_on_letter)
    kept_dots = kept.get_print_bitmap()
    # The half-inch square at its corner is 101.5 dots across, starting
    # half a dot in: give or take a dot at either edge
    ok("the part kept of a letter page goes on at its actual size",
       (kept.width, kept.height) == (812, 1218) and kept.crop == label_on_letter
       and kept_dots is not None
       and all(abs(a - b) <= 1 for a, b in zip(black_bbox(kept_dots) or (), (0, 0, 101, 101))),
       ((kept.width, kept.height), kept_dots and black_bbox(kept_dots)))

    # Drawn from the page, 1-bit, at the size it prints
    dots = whole.get_print_bitmap()
    ok("a PDF page is drawn 1-bit at exactly the box's size",
       dots is not None and dots.mode == '1' and dots.size == (812, 1218))
    if dots is None:
        ok("the PDF page was drawn, so the checks of its dots can run", False)
        return
    grey = list(dots.crop((80, 950, 440, 1100)).getdata())
    grey_share = sum(1 for v in grey if not v) / len(grey)
    ok("a grey fill is halftoned, about half its dots black",
       0.4 < grey_share < 0.6, round(grey_share, 3))
    try:
        import zxingcpp
    except ImportError:
        print(f"SKIPPED: {label}: reading the PDF's barcode back - pip install zxing-cpp")
    else:
        read = [r.text for r in zxingcpp.read_barcodes(dots.convert('L'))]
        ok("the PDF's Code 128, drawn at 203 dpi, reads back", "ABC-12345" in read, read)

    turned = Document(812, 1218, dpi=203).add_image_element(pdfs['turned'])
    turned_dots = turned.get_print_bitmap()
    ok("a turned page is drawn turned, at its actual size",
       (turned.width, turned.height) == (812, 1218) and turned_dots is not None
       and all(abs(a - b) <= 1
               for a, b in zip(black_bbox(turned_dots) or (), (0, 0, 203, 406))),
       turned_dots and black_bbox(turned_dots))
    turned.width, turned.height = 400, 300      # stretched out of shape
    turned_dots = turned.get_print_bitmap()
    box = black_bbox(turned_dots) if turned_dots is not None else None
    ok("a turned page stretched out of shape is drawn stretched",
       turned_dots is not None and turned_dots.size == (400, 300) and box is not None
       and box[0] == 0 and box[1] == 0
       and abs(box[2] - 100) <= 1 and abs(box[3] - 100) <= 1, box)

    # Page choice
    first = d203.add_image_element(pdfs['pages'])
    second = d203.add_image_element(pdfs['pages'], page=2)
    ok("the page chosen is the page drawn, at its own size",
       (first.page, first.width, first.height) == (1, 406, 203)
       and (second.page, second.width, second.height) == (2, 609, 406)
       and black_bbox(first.get_print_bitmap()) is None
       and black_bbox(second.get_print_bitmap()) == (0, 0, 203, 203))
    first.page = 2
    ok("another page is never shown from the last page's drawing",
       black_bbox(first.get_print_bitmap()) is not None)
    first.page = 1
    offered = d203.pdf_pages(pdfs['pages'], 2)
    boxed = d203.pdf_pages(pdfs['pages'], into=ImageElement(0, 0, 100, 50))
    locked_box = d203.pdf_pages(pdfs['pages'],
                                into=ImageElement(0, 0, 100, 50, ratio_locked=True))
    picture = offered.picture(2)
    ok("the Crop window's pages: how many, each at its actual size, the box's, "
       "or as wide as a locked box in the page's own shape",
       (offered.count, offered.page) == (3, 2)
       and offered.full(1) == (406.0, 203.0) and offered.full(3) == (203.0, 203.0)
       and boxed.full(2) == (100.0, 50.0) and boxed.page == 1
       and locked_box.full(2) == (100.0, 100 * 144 / 216)
       and picture is not None and max(picture.size) == _ic.PICTURE_PX
       and picture.mode == 'RGB')
    crop_picture = kept.crop_picture(400)
    ok("a placed page's Crop window picture is the whole page, in grey",
       crop_picture is not None and crop_picture.size == (310, 400) and kept.has_picture(),
       crop_picture and crop_picture.size)

    # Cropping a placed page draws the part kept afresh, at the same scale
    cd = Document(812, 1218, dpi=203)
    cropped = cd.add_image_element(pdfs['label'])
    cd.crop_image(cropped, _ic.crop_from_trims((0, 0, 0, 609), cropped.uncropped_size()))
    cropped_dots = cropped.get_print_bitmap()
    ok("a page cropped in place keeps its scale, drawn 1-bit from the page",
       (cropped.x, cropped.y, cropped.width, cropped.height) == (0, 0, 812, 609)
       and cropped_dots is not None and cropped_dots.mode == '1'
       and cropped_dots.tobytes() == dots.crop((0, 0, 812, 609)).tobytes())

    # Replace: another page into the same box, then cropped there
    rd = Document(812, 1218, dpi=203)
    replaced = rd.add_image_element(pdfs['label'])
    rd.set_image_locked(replaced, False)
    replaced.x, replaced.y, replaced.width, replaced.height = 100, 100, 300, 200
    rd.replace_image(replaced, pdfs['pages'], 2,
                     _ic.crop_from_trims((0, 0, 200, 100), (300.0, 200.0)))
    ok("replacing with a page keeps the box, then crops it at the box's scale",
       (replaced.x, replaced.y, replaced.width, replaced.height) == (100, 100, 100, 100)
       and replaced.page == 2 and replaced.image_path == pdfs['pages']
       and black_bbox(replaced.get_print_bitmap()) == (0, 0, 100, 100),
       ((replaced.x, replaced.y, replaced.width, replaced.height), replaced.page))
    png = os.path.join(folder, 'halves.png')
    Image.new('RGB', (40, 20), (0, 0, 0)).save(png)
    rd.replace_image(replaced, png)
    ok("replacing a page with a picture starts it again at page 1, whole",
       (replaced.page, replaced.crop, replaced.is_pdf) == (1, _ic.FULL, False))

    # Saved and reopened: no path, and the same dots
    zpl = whole.to_zpl()
    ok("a PDF image saves no path, only its dots and their preview",
       '^FXDESIGNER_PATH:' not in zpl and '^FXDESIGNER_PREVIEW:' in zpl)
    back = [el for el in zpl_parser.parse_zpl(d203.to_zpl())[0].elements
            if isinstance(el, ImageElement)]
    ok("reopened, every PDF image is a picture with the same dots and no path",
       len(back) == 5 and not any(el.image_path or el.is_pdf for el in back)
       and back[0].get_print_bitmap().tobytes() == dots.tobytes()
       and back[2].get_print_bitmap().tobytes() == kept_dots.tobytes())

    # A PDF the engine can't read is refused, saying why, as a damaged
    # picture is, rather than added as a broken image the label leaves out
    broken = os.path.join(folder, 'broken.pdf')
    with open(broken, 'wb') as f:
        f.write(b'%PDF-1.4\n%%EOF\n')
    bd = Document(812, 1218, dpi=203)
    errors = []
    for path in (broken, pdfs['locked']):
        try:
            bd.add_image_element(path)
        except zpl_model.UnreadableImage as error:
            errors.append(str(error))
    ok("a damaged PDF, or one locked with a password, raises UnreadableImage "
       "saying it can't be read, and adds nothing",
       errors == [f"{n} isn't a PDF LinuxZPL can read: it may be damaged, "
                  "or locked with a password."
                  for n in ('broken.pdf', 'locked.pdf')]
       and bd.elements == []
       and not Document(812, 1218).pdf_crop_first(broken), errors)
    ok("a page past a PDF's last is refused as not there",
       bd.image_problem(pdfs['pages'], 4) == "pages.pdf has no page 4."
       and bd.image_problem(pdfs['pages'], 3) is None)
    still = bd.add_image_element(pdfs['label'])
    before = (still.image_path, still.page, still.crop, still.width, still.height)
    refused = None
    try:
        bd.replace_image(still, pdfs['locked'])
    except zpl_model.UnreadableImage as error:
        refused = error
    ok("putting a locked PDF into an image raises and leaves the image as it was",
       refused is not None
       and (still.image_path, still.page, still.crop, still.width, still.height) == before)
