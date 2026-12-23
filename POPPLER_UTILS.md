# poppler-utils: required when LinuxZPL is used as a library

A program that uses LinuxZPL as a library, whether it calls `zplcore` or
embeds the designer window, must install **poppler-utils** itself.

LinuxZPL draws a PDF page as an image with poppler-utils' `pdftoppm` and
`pdfinfo`. These are a system package, not a Python one. `pip install` can't
install them, and neither `pyproject.toml` nor `requirements.txt` will pull
them in.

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
  isn't on the sandbox's `PATH`.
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

The embedded windows check for poppler-utils. When given a PDF, + Image and
Replace Image show a message naming the package to install
(`zplcore.pdfpage.MISSING`) and change nothing.

In code, `Document.add_image_element` and `Document.replace_image` raise
`zplcore.pdfpage.PopplerMissing` when given a PDF without poppler-utils.
Nothing is added and the image is left as it was. `PopplerMissing` is a
`RuntimeError` whose message is `pdfpage.MISSING`, so it can be shown to the
person as it is.

poppler-utils counts as missing when `pdftoppm` or `pdfinfo` isn't on `PATH`,
and also when either is found but won't run. `pdfpage.available()` runs each
once with `-v`, and keeps the answer until `PATH` finds other programs or the
ones it found change.

## Files that can't be drawn

The same two methods refuse any file they can't draw, PDF or not, rather than
add an image with no picture, which the saved label would leave out. They
raise `zplcore.model.UnreadableImage` for:

- a PDF poppler-utils can't read, because it's damaged or locked with a
  password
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

To check first, `document.image_problem(path)`, or `image_problem(path, page)`
for a PDF, gives the same message, or `None` for a file that can be drawn. The
windows ask it before opening the Crop window on a PDF. `pdfpage.available()`
says only whether poppler-utils is there and runs, and `pdfpage.require(path)`
raises `PopplerMissing` on its own, for a PDF only. Both it and
`pdfpage.is_pdf(path)` read the start of the file, so a PDF is caught whatever
it's called.

## Running it in your program

Each page is measured with `pdfinfo` and drawn with `pdftoppm`, run as a
subprocess in the calling thread. A call waits up to 15 seconds for `pdfinfo`
and 60 seconds for `pdftoppm`. If `pdfinfo` fails or runs out of time when a
PDF is added or put into an image, the PDF is refused with `UnreadableImage`.
If `pdftoppm` fails or runs out of time drawing a page, the image shows no
picture at that size.

LinuxZPL's own test suites skip their PDF checks when poppler-utils is
missing, and print a line saying so. Install it in CI if PDFs matter to your
program.

How PDF pages behave for the person using the designer is in
[help/C/image.page](help/C/image.page) (the PDF pages section) and
[FUNCTIONAL_SPEC.md](FUNCTIONAL_SPEC.md).
