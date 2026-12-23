# poppler-utils, or your own PDF engine

A program that uses LinuxZPL as a library, whether it calls `zplcore` or
embeds the designer window, must do one of two things to use PDF pages as
images:

- install **poppler-utils** itself, or
- give LinuxZPL its own way to draw PDF pages, as described in
  [Drawing PDF pages another way](#drawing-pdf-pages-another-way).

LinuxZPL draws a PDF page as an image with poppler-utils' `pdftoppm` and
`pdfinfo`, unless it is given another engine. These are a system package, not
a Python one. `pip install` can't install them, and neither `pyproject.toml`
nor `requirements.txt` will pull them in.

## Installing it

| System         | Command                          |
|----------------|----------------------------------|
| Debian, Ubuntu | `sudo apt install poppler-utils` |
| Fedora         | `sudo dnf install poppler-utils` |
| Arch           | `sudo pacman -S poppler`         |

Both programs must be on the `PATH` of the process that runs LinuxZPL.
LinuxZPL is tested with poppler-utils 24.02.

If your program is packaged, make the dependency part of the package:

- **Debian package:** add `poppler-utils` to `Depends:`.
- **Flatpak or Snap:** bundle poppler-utils inside it, because the host's copy
  isn't on the sandbox's `PATH`. If the sandbox won't let your program start
  programs at all, give LinuxZPL your own engine instead.
- **Container image:** install it in the image.

## What needs it

- Adding a PDF page as an image. In the embedded window, that's **+ Image** and
  **Replace Image…**. In code, it's `Document.add_image_element`,
  `Document.replace_image` and `Document.pdf_pages` when given a PDF.
- Resizing, cropping, or using **Actual Size** on an image added from a PDF
  since the label was loaded. Each of these draws the page again from the PDF.

These don't need it:

- Opening, filling, rendering, saving and printing a label. This includes a
  label that already holds an image made from a PDF. That image is saved as a
  `^GF` bitmap and a preview, with no link back to the PDF.
- JPEG and PNG images.
- Everything in the `Label` API (`Label.load`, `fill`, `to_zpl`, `render`,
  `save`).

## What happens without it

The embedded windows check that PDFs can be drawn. When given a PDF they
can't draw, + Image and Replace Image show a message and change nothing. With
poppler-utils, the message names the package to install
(`zplcore.pdfpage.MISSING`).

In code, `Document.add_image_element` and `Document.replace_image` raise
`zplcore.pdfpage.PopplerMissing` when given a PDF and nothing can draw it.
Nothing is added and the image is left as it was. `PopplerMissing` is a
`RuntimeError` whose message is the engine's `missing`, read when it is
raised. For poppler-utils that's `pdfpage.MISSING`, which a program may set to
reword it. It can be shown to the person as it is. `pdfpage.missing_message()` gives the same message.

poppler-utils counts as missing when `pdftoppm` or `pdfinfo` isn't on `PATH`,
and also when either is found but won't run. `pdfpage.available()` runs each
once with `-v`, and keeps the answer until `PATH` finds other programs or the
ones it found change.

## Files that can't be drawn

The same two methods refuse any file they can't draw, PDF or not, rather than
add an image with no picture, which the saved label would leave out. They
raise `zplcore.model.UnreadableImage` for:

- a PDF the engine can't read, because it's damaged or locked with a password.
  The message is "*name* isn't a PDF LinuxZPL can read: it may be damaged, or
  locked with a password.", whatever the engine.
- a page past a PDF's last
- a damaged or cut-off JPEG or PNG, or a file that isn't a picture
- a path with no file

`UnreadableImage` is a `RuntimeError` too, and its message names the file and
says why. The embedded windows show that message and change nothing.

```python
from zplcore import pdfpage
from zplcore.model import UnreadableImage

try:
    element = document.add_image_element(path)
except (pdfpage.PopplerMissing, UnreadableImage) as error:
    show_message(str(error))
```

To check first, call `document.image_problem(path)`, or
`image_problem(path, page)` for a PDF. It gives the same message, or `None`
for a file that can be drawn. The windows ask it before opening the Crop
window on a PDF.

`pdfpage.available()` says only whether the engine in use can draw PDFs: for
poppler-utils, whether it's there and runs. `pdfpage.require(path)` raises
`PopplerMissing` on its own, for a PDF only. `require` and
`pdfpage.is_pdf(path)` both read the start of the file, so a PDF is caught
whatever it's called.

## Running it in your program

With poppler-utils, each page is measured with `pdfinfo` and drawn with
`pdftoppm`. Each runs as a subprocess in the calling thread. A call waits up
to 15 seconds for `pdfinfo` and 60 seconds for `pdftoppm`.

- If `pdfinfo` fails or runs out of time when a PDF is added or put into an
  image, the PDF is refused with `UnreadableImage`.
- If `pdftoppm` fails or runs out of time drawing a page, the image shows no
  picture at that size.

LinuxZPL's own test suites skip their poppler-utils checks when it is missing,
and print a line saying so. The checks of the engine hook itself run either
way. Install poppler-utils in CI if PDFs matter to your program and you use it.

## Drawing PDF pages another way

A program that can't use poppler-utils can give LinuxZPL its own PDF engine.
For example, a sandbox may not let it start programs, or it may carry a PDF
library of its own. Subclass `pdfpage.PdfEngine`, override all of it, and hand
an instance to `pdfpage.set_engine()`:

```python
from zplcore import pdfpage

class MyEngine(pdfpage.PdfEngine):
    missing = "PDF pages can't be drawn: install MyPdfLibrary."

    def available(self):
        return my_pdf_library_loaded

    def page(self, path, number):
        ...  # pdfpage.Page(count, width, height), or None

    def render(self, path, number, width, height, crop):
        ...  # a 1-bit PIL image, width x height, or None

    def preview(self, path, number, max_px):
        ...  # a grey PIL image, its longer side max_px, or None

pdfpage.set_engine(MyEngine())
```

From then on, the whole program, both windows and the core, draws PDF pages
with that engine. There is one engine for the whole program, not one per
window or document. `pdfpage.engine()` gives the one in use, and
`pdfpage.set_engine(None)` puts poppler-utils back.

### What each call is given, and gives back

`path` is the file's path. `number` is the page, counted from 1.

| Call | Gives back |
|------|------------|
| `available()` | Whether PDFs can be drawn at all. It is asked often, so keep the answer if it is slow to find. |
| `page(path, number)` | `pdfpage.Page(count, width, height)`: how many pages the PDF has, and the page's size in points (1/72 inch), as a PDF viewer shows it: its crop box, turned by its `/Rotate`. `None` if there's no such page, or the PDF can't be read because it's damaged or locked. |
| `render(path, number, width, height, crop)` | The part of the page that `crop` keeps, as it prints: mode `'1'`, not anti-aliased, exactly `width` by `height` pixels, a pixel a printer dot. `None` if it can't be drawn. |
| `preview(path, number, max_px)` | The whole page in grey (mode `'L'`), anti-aliased, its longer side `max_px` pixels. This is the picture the Crop window shows. `None` if it can't be drawn. |
| `missing` | The message shown when `available()` is False. Say what to install or do. |

`crop` is `(left, top, right, bottom)`, each a fraction of the page as
`page()` measures it, so `(0, 0, 1, 1)` is the whole page. Images are PIL
images.

Draw `render()`'s picture from the page at the size asked, rather than
shrinking a bigger picture of it. Then bars and text land whole on the
printer's dots, and barcodes stay readable. Halftone greys rather than
rounding each dot to black or white.

### What LinuxZPL does around an engine

Every call goes through `pdfpage`'s module functions of the same names, and
these take care of the following, so an engine needn't:

- An engine is asked about a page only for a file whose first 1024 bytes
  hold `%PDF-`, only for page 1 or later, and only while `available()` is
  True. A picture named `.pdf` never reaches it.
- Each `page()` answer is kept until the file's modified time or size changes,
  or `set_engine()` is called again. The engine needs no cache of its own.
- A `page()` answer with a size of 0 or less, or a page past its `count`, is
  taken as `None`.
- What `render()` gives back is made 1-bit, and resized to exactly `width` by
  `height` if it isn't already. What `preview()` gives back is made grey and
  resized so its longer side is `max_px`. A resize blurs the dots, so give back
  the size asked.
- An exception from any call counts as `None`, or as False from
  `available()`. The page is then treated as a damaged file would be: refused
  when added, or drawn with no picture. A `RuntimeWarning` names the engine,
  the call and the exception.

Calls are made in the calling thread. In the designer window that's the GUI
thread, so a slow engine makes the window wait.

Without an engine that can draw, a PDF is refused with `PopplerMissing`, as
described in [What happens without it](#what-happens-without-it). The class
keeps its name whatever the engine. Its message is your engine's `missing`. A
bare `pdfpage.PdfEngine()` draws nothing, so with it every PDF is refused with
its `missing`.

### Checking your engine

```sh
python3 tests/check_pdf_engine.py mypackage.mymodule:MyEngine
```

This makes your engine with no arguments, hands it to `set_engine()`, and runs
on it the checks LinuxZPL's own tests run on poppler-utils
(`tests/pdf_engine_checks.py`). They use sample PDFs drawn with reportlab,
which LinuxZPL already requires. The checks cover pages that are:

- measured
- placed and drawn at their actual size
- turned
- cropped
- chosen from several
- replaced
- saved and reopened
- refused when damaged or locked

They also check that a 50% grey comes out halftoned. If zxing-cpp is
installed, they check that a Code 128 reads back. The script prints PASS or
FAIL for each check and exits 1 if any failed. It finds your module from the
current folder, or anywhere on Python's path. Without an argument, it checks
poppler-utils.

The checks of poppler-utils itself are left out: its dots against
`pdftoppm`'s own, byte for byte, and programs on `PATH` that won't run.

How PDF pages behave for the person using the designer is in
[help/C/image.page](help/C/image.page) (the PDF pages section) and
[FUNCTIONAL_SPEC.md](FUNCTIONAL_SPEC.md).
