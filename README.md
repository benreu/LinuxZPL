# LinuxZPL - a ZPL Label Designer

Design ZPL (Zebra Programming Language) labels visually and print them straight
to a networked Zebra printer.

Two frontends sit on one core. **GTK3** and **PySide2/Qt5** are both
first-class: they answer to the same `FUNCTIONAL_SPEC.md`, and a conformance
suite checks on every change that they produce byte-identical ZPL. Which one
opens is only a question of which toolkit you have, or which you prefer.

## What makes the canvas trustworthy

The canvas is meant to be a proof of what the printer will produce, not an
approximation of it. Four things follow from that, and they are why this is not
just a drawing program that emits ZPL:

- **Everything is measured in printer dots.** Positions, sizes, font heights,
  frame thickness and bar widths are all integers, all dots. Nothing is stored
  in pixels, points or millimetres.
- **A thermal head only adds black; it cannot erase.** Overlapping fields
  combine, so an image placed over text does *not* hide the text - it prints
  through the image's white areas. The canvas composites the same way, and every
  designer affordance is translucent so it cannot conceal something that will
  still print.
- **Images are shown as the printer receives them** - resized, then reduced to
  1 bit with Floyd-Steinberg dithering. That same bitmap is what is saved and
  what is sent. A page of a PDF is drawn straight to 1 bit at the size it
  prints, placed at its actual size, and can be cropped like any image.
- **Text is drawn at the width it will print**, measured from the real font
  metrics, so `IIII` and `WWWW` do not claim the same width.

**ZPL files record no resolution.** A label of 812 x 1218 dots is 4 x 6 inches
on a 203 dpi printer and 2.7 x 4.1 on a 300 dpi one, so the designer tracks the
resolution a label was drawn for separately and offers to rescale when they
disagree.

## Features

- **Visual Designer**: drag-and-drop canvas with text, frame, circle, ellipse,
  diagonal line, graphic symbol (® © ™ UL CSA), barcode and image elements
- **Fonts**: pick any installed TrueType font per text element; upload, list and
  delete fonts on the printer, with a check before printing that the label's
  fonts are actually there
- **Stored graphics**: `^XG`/`^IM`/`^IL` recall an image the printer holds
  rather than one embedded in the file; **Printer -> Graphics...** talks to
  the real printer to view what it has stored, upload an image file to it,
  retrieve one back out to a file, or delete one
- **Printer status**: **Printer -> Status...** asks the printer about itself -
  the faults it is raising, whether it is paused or its buffer is full, how much
  RAM and Flash is left (each as a bar), how far its head has printed - with an
  optional auto-refresh and a Copy button for a support ticket. It asks the fault flags
  before `~HS`, because a Zebra answers no status query at all while its head is
  open or its media is out, so the panel explains that silence instead of going
  blank
- **Firmware update**: **Printer -> Firmware Update...** shows the printer's
  firmware version and sends it a new firmware file, over the network or down
  a USB port - the way in to a Zebra in forced download mode, whose network is
  not running. USB needs membership of the group that owns `/dev/usb/lpN`
  (`lp` on Debian and Ubuntu)
- **Network or USB printing**: straight to a Zebra over TCP, or down its USB
  printer node (`/dev/usb/lpN`), with no printing subsystem or driver
  involved. A USB printer is remembered by its serial number, so it is found
  again when it comes back under another node number. USB needs membership of
  the `lp` group
- **Select more than one**: shift-click, or drag a band across the canvas, and
  the whole selection moves together; Select All, Deselect All and Invert
  Selection are in the Edit menu
- **Group and ungroup**: Ctrl+G makes a selection one unit that any click,
  band, drag, align or z-order command treats as a whole, saved in the file
  and undone a level at a time with Ctrl+Shift+G; groups nest, Ctrl-click
  picks one element inside a group without ungrouping it, Remove from Group
  takes it out, and a selected group has resize handles that scale every
  member
- **Align**: line a selection up on any edge, or centre it on either axis; a
  group moves as one box, and a single element lines up against the label itself
- **Per-element Print Toggle**: keep an element in the design and in the saved
  file, but leave it off the printed label
- **203, 300 and 600 dpi**: label size is set in inches, and a label drawn for
  one head resolution can be rescaled for another
- **Undo and redo** of every document change, 50 deep
- **Zoom**: fit the whole label, fit its width, or pin a scale from 5% to 800%
  — from the View menu, the header bar, or Ctrl with the wheel
- **Grid**: View → Show Grid draws one over the label, spaced in inches,
  millimetres or dots (View → Grid Settings…), thinning out as you zoom out;
  it is never printed. View → Snap to Grid puts what you drag, resize or add
  from the palette on it, and View → Snap to Elements lines what you drag up
  with the edges and centres of other elements and the label, with magenta
  guides - hold Alt mid-drag to place freely, Shift to keep a move on one axis
- **Rulers and pointer position**: View → Rulers puts rulers along the
  canvas's edges, and the status bar shows where the pointer is on the label,
  both in the grid's unit

## Requirements

- Python 3.10+
- Pillow >= 9.0.0, numpy >= 1.20.0
- fontconfig (`fc-list`) finds installed fonts when present; if it's missing or
  finds nothing, LinuxZPL falls back to scanning the usual font directories
  itself - Settings → Local Fonts… shows which is in effect
- optional: `apt install fonts-urw-base35`, whose Nimbus Sans Narrow Bold has
  letters shaped like the printer's resident font 0; without it, font 0 is
  drawn in DejaVu Sans. Its text is as wide as it prints either way
- optional: `apt install poppler-utils`, whose `pdftoppm` and `pdfinfo` draw a
  PDF page as an image; without it + Image and Replace Image say so when given
  a PDF, and JPEG and PNG work as before. A program that uses LinuxZPL as a
  library must install it itself, or give LinuxZPL its own way to draw PDF
  pages: see [POPPLER_UTILS.md](POPPLER_UTILS.md)
- **one** GUI toolkit:
  - GTK: `apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0`
  - Qt: `apt install python3-pyside2.qtcore python3-pyside2.qtgui python3-pyside2.qtwidgets`

```bash
pip install -r requirements.txt        # core only
pip install -r requirements-gtk.txt    # or -qt.txt, if not using system packages
```

## Usage

```bash
./linuxzpl.py           # GTK if it is installed, otherwise Qt
./linuxzpl.py --gtk     # force the GTK frontend
./linuxzpl.py --qt      # force the Qt frontend
./linuxzpl.py --load-file sample.zpl   # open a template on start (works with --gtk / --qt)
./linuxzpl.py --load-file label.zpl --field 1=Hello --field 2=World   # fill ^FN1, ^FN2 (needs --load-file)
./linuxzpl.py --load-file label.zpl --field 1=Hello --save-file out.zpl   # write the filled label and exit, no window
```

In VS Code, press **F5**; the default configuration is the flagless one.

`man ./help/linuxzpl.1` describes the command line, its exit statuses and the
Python API below. To have `man linuxzpl` find it:

```bash
install -Dm644 help/linuxzpl.1 ~/.local/share/man/man1/linuxzpl.1
```

`man` looks there when `~/.local/bin` is on your `PATH`, as most distributions
arrange.

### Desktop icon

Both frontends set the window icon when launched directly. To add LinuxZPL
to your applications menu and let the desktop match running windows to a
pinned launcher, run this from the unpacked folder with the Python you use
to start LinuxZPL:

```bash
python3 install_desktop.py
```

This installs a launcher and icons under `$XDG_DATA_HOME` (normally
`~/.local/share`) for your account. Run it again if you move the folder
or change Python environments.

### Help

**Help → Contents** (F1) opens the help in Yelp. The pages are Mallard, in
`help/C/`, and are read from there, so nothing needs installing. Yelp comes with
GNOME, Cinnamon and MATE. Without it, LinuxZPL opens the help in a viewer of its
own, made to look and work like Yelp - Back and Forward, Search, Find, larger
and smaller text - in the frontend's toolkit; `./linuxzpl.py --show-help` opens
it alone. Its Print makes the page into a PDF, kept in `~/.cache/linuxzpl/help/`,
and opens it in your PDF viewer to print from. Each window's **Help** button, or
F1 inside it, opens the page about that window.

### From Python

`pip install -e .` makes the core importable. No GUI toolkit is needed.
pip can't install poppler-utils, which draws PDF pages. A program using
LinuxZPL as a library either installs it itself or gives LinuxZPL a PDF engine
of its own, as [POPPLER_UTILS.md](POPPLER_UTILS.md) describes:

```python
from zplcore import pdfpage
pdfpage.set_engine(MyEngine())      # a pdfpage.PdfEngine; None for poppler-utils
```

```python
from zplcore import Label           # also: from linuxzpl import Label

label = Label.load("shipping.zpl")  # or Label.from_zpl(text)
label[1] = "Hello"                  # ^FN1
label.fill({2: "World"}, f3="123")  # several at once
label.copies = 5                    # ^PQ
label.set_data("OLD TEXT", "new")   # a field with no ^FN: by its data, or by element index
label["customer"] = "ACME"          # the element whose ^FX ID is customer (see below)
label.serial(start=100, increment=2, leading_zeros=True)   # a ^SN field

zpl = label.to_zpl()                # what --save-file writes
image = label.render()              # a PIL image
label.save("out.zpl"); label.save_image("out.png")
```

To fill an element that has no `^FN`, give it an ID with a `^FX` comment inside
its field, between `^FO` and `^FS`:
`^FO50,50^FXid:customer^A0N,30^FDplaceholder^FS`. Every editor of an element that
carries data (text, clock, serial, numbered, barcode, symbol) has an **ID** row
that writes it. Printers ignore `^FX`, so the printed label is unchanged.
`label.ids` lists the IDs; `label["customer"] = ...` or
`label.fill(customer=...)` sets every element with that ID (an `^FN` value, if
given, wins). Plain-number strings are refused as IDs, and an unknown ID raises
`KeyError`.
A runnable example, filling several records from one template, is in
[examples/ids.py](examples/ids.py).

Data may contain `^` and `~`: they are written as `^FH` escapes (`_5E`,
`_7E`), so they print instead of running as commands.

Nothing is changed in the template itself, so one `Label` can be filled again
and again in a loop. `to_zpl(template=True)` keeps the `^FN`/`^DF` and writes
any prompts set with `set_prompt`. Bad input raises `ValueError`, `KeyError` or
`IndexError`; an unreadable file raises `OSError`. `label.dropped` lists what
a save would not keep.

### Embedding the designer window

A program can open the designer as one of its own windows -
`qtui.window.ZPLDesignerWindow` or `gtkui.window.ZPLViewerWindow` - and keep
its labels somewhere other than in files. Both windows take the same calls,
and with none of them made the window behaves as it does on its own. For + Image
to take PDFs, the program must install poppler-utils or give LinuxZPL its own
PDF engine: see [POPPLER_UTILS.md](POPPLER_UTILS.md).

```python
from zplcore.embedding import DocumentHandler

class StoredLabel(DocumentHandler):     # override only what you need
    def __init__(self, window):
        self.window, self.name = window, None
    def opened(self, filepath):          # New, a file, or load_text (None)
        ...
    def saved(self, filepath):           # File > Save or Save As wrote it
        ...
    def dirty_changed(self, dirty):      # window.unsaved_changes turned
        ...
    def title(self):                     # None: the window's own title
        if self.name:
            return self.name + (" *" if self.window.unsaved_changes else "")
    def check_unsaved(self):             # before New, Open, Open Recent, close:
        return None                      # True go on, False stop, None ask as usual
    def image_chosen(self, path):        # + Image or Replace Image has its file:
        return path                      # the file to use, or None to stop
    def resolution_differs(self, document_dpi, printer_dpi, assumed):
        return None                      # 'rescale', 'keep', 'handled', None ask
    def recording(self, entry):          # an undo entry is about to be recorded
        ...
    def restored(self, entry):           # undo or redo has gone to an entry
        ...
    def history_started(self, entry):    # a new history: New, or a load
        ...

window.set_document_handler(StoredLabel(window))
window.load_text(zpl)                    # a label with no file
window.update_title()                    # after the program's own state changes
window.show_document(document, history)  # another document of the same label
```

- `opened` comes once the label is in place, its undo history started and
  `unsaved_changes` settled; the title is read again after it, and after
  `saved`.
- `title()` is asked after every load, save, New, change, undo and redo, and
  whenever `unsaved_changes` turns.
- `check_unsaved()` is asked every time, even with nothing unsaved: the
  program may have unsaved state of its own.
- `load_zpl_file(path)` and `load_text(text)` return whether the label
  loaded. Neither asks about unsaved work; call `check_unsaved_changes()`
  first. A label from `load_text` has no file, so File > Save asks for a
  name, and it is not added to Open Recent.
- `image_chosen(path)` is asked once + Image or the panel's Replace Image
  has its file - and, for a PDF, its page and what to keep of it - just
  before the image is added or changed. It gives back the path to use (a
  copy in a folder every computer can reach, say), or `None` to add or
  change nothing. It is never asked about a file an image can't draw, and
  another path it gives back is checked the same way, for the page chosen.
  A saved label names the file of a JPEG or PNG (`^FXDESIGNER_PATH`) unless
  it is cropped, and never a PDF's.
- `resolution_differs(document_dpi, printer_dpi, assumed)` is asked before the
  window's own question about a label drawn for another resolution, on a load
  and when the printer's resolution changes. `assumed` is true when the label
  doesn't say, and is taken to be 203 dpi. It answers `'rescale'`, `'keep'`
  (the dots stay as they are, now the printer's), `'handled'` (the window
  leaves the document at its own resolution) or `None` for the window's
  question; anything else is a `ValueError`. It may call `show_document` first
  and answer `'handled'`. It is asked about an empty label too, where
  `None` rescales it without a question.
- `recording(entry)` comes just before a change is recorded, so whatever it
  does to the document is undone and redone with that change; if it changes
  what the Properties panel shows, call `properties.refresh()`.
  `restored(entry)` comes after undo or redo, and `history_started(entry)`
  just before `opened`. An entry is a `zplcore.history.UndoEntry`, the same
  object each time the window comes back to that state, so a program can keep
  state of its own beside it, in a `weakref.WeakKeyDictionary` say.
- `show_document(document, history=None)` puts another document of the same
  label on the canvas: the label drawn for another resolution, say. The file
  name, `unsaved_changes` and the printer's resolution stay as they are, and
  `opened` and `history_started` are not called. An edit still pending is
  recorded for the document being replaced. Don't call it from `recording`.
- `window.history` is the `zplcore.history.History` in use: the `current`
  entry, and the `undo` and `redo` lists. Keep it to hand back to
  `show_document`, or build one: `History(document.snapshot(), undo=entries)`,
  each entry an `UndoEntry(snapshot)` of that same document.
- `recent_files()` lists Open Recent, the latest first, and
  `forget_recent(path)` takes a file off it.
- `set_document_handler(None)` goes back to the window's own ways.

Three more places let the program step in:

```python
def add_completer(element, form):        # the panel built an element's form
    box = form.body.findChild(QLineEdit, "element_id")  # GTK: the Gtk.Entry
    ...                                                 # named element_id
window.properties.add_form_hook(add_completer)
window.properties.refresh()              # build the panel again

window.image_start_dir = images_folder   # where + Image opens

from zplcore import helpdocs
helpdocs.set_help_handler(show_my_help)  # show_my_help(parent, topic) -> bool
```

- A form hook is called as `hook(element, form)` each time the Properties
  panel builds one element's editor form, with the rows already in it. The
  panel builds again when the selection changes, after any change made
  outside the panel, and on `refresh()`; adding or removing a hook builds it
  again by itself. Several elements selected, or an image, build no form.
- `form.body` holds the rows: in Qt a `QWidget`, with `form.rows` its
  `QFormLayout`; in GTK a vertical `Gtk.Box`, filled before it is shown, so
  what a hook adds is shown with the rows. An element that carries data has
  its ID box there, named `element_id`. `form.on_change(fn)` hears each edit.
- `image_start_dir` is the folder + Image and the panel's Replace Image open
  in. `None`, the default, leaves it to the file chooser.
- The help handler is given every help request (each Help button, F1, and
  Help > Contents) as the window asking and a topic: a page of `help/C`,
  perhaps with `#section`, or `index` for the contents. A true answer means
  it showed the help; a false one leaves it to LinuxZPL's own viewer. There
  is one for the whole program, not one per window, and
  `set_help_handler(None)` takes it away.

These names stay: `tests/test_embedding.py` runs them against both windows.

### Quick Start

1. Add elements with the **+ Text**, **+ Frame**, **+ Circle**, **+ Ellipse**,
   **+ Diagonal**, **+ Barcode** and **+ Image** buttons, and a ®, ©, ™, UL or
   CSA mark from **+ Symbol ▾**. Click a button to add at a staggered spot, or
   drag it onto the canvas to drop the element where you want it
2. Drag elements to position them, or drag the handles to resize
3. Double-click an element to edit it - text, font, barcode value, image file
4. Right-click an element for **Print This Element**, **Delete** and the z-order actions
5. Choose the printer - a network address, or a USB printer - and its
   resolution under **File -> Choose Printer...** (**Test Connection** also
   asks the printer what dpi it is, and fills it in). Tick **Save as the
   default printer** to keep it for next time; left unticked, the choice
   lasts until LinuxZPL closes
6. **File -> Print...** to set the copies, how the label is laid down and the
   printer's darkness, speed and media, then send it - or **File -> Quick
   Print** to send it as it is

Use **Settings -> Label Size** for the label dimensions - presets of 4x6, 5x7,
6x4, 3x5 and 2x3 inches, or a custom size - **Printer -> Fonts...** to manage
the fonts stored on the printer, **Printer -> Graphics...** to manage the
images `^XG`/`^IM`/`^IL` recall, and **Printer -> Objects...** to see and
delete everything else stored there, all against the printer chosen in
**File -> Choose Printer...**, on the network or by USB.

`sample.zpl` is included to try the designer out.

### Keyboard shortcuts

Identical in both frontends.

| | | | |
|---|---|---|---|
| Ctrl+N | New | Ctrl+Z | Undo |
| Ctrl+O | Open | Ctrl+Shift+Z, Ctrl+Y | Redo |
| Ctrl+S | Save | Delete | Delete element |
| Ctrl+Shift+S | Save As | Ctrl+G / Ctrl+Shift+G | Group / Ungroup |
| Ctrl+P / Ctrl+Shift+P | Print... / Quick Print | Ctrl+] / Ctrl+Shift+] | Bring Forward / to Front |
| Ctrl+Q | Quit | Ctrl+[ / Ctrl+Shift+[ | Send Backward / to Back |
| Ctrl+A | Select All | Ctrl++ / Ctrl+- | Zoom In / Out |
| Ctrl+Shift+A | Deselect All | Ctrl+0 / Ctrl+9 / Ctrl+1 | Fit Label / Fit Width / 1:1 |
| Ctrl+R | Rulers | Ctrl+' / Ctrl+Shift+' | Show Grid / Snap to Grid |
| F1 | Help Contents | | |

## Settings

The default printer - its address and port, or the USB printer's serial
number - and its resolution, as **Save as the default printer** last kept
them, are kept in
`~/.config/linuxzpl/settings.ini`, shared by both frontends, along with the
window's size and position from the last time it was closed, the files
listed under File > Open Recent, and the grid. A missing or
corrupt file never blocks startup; the defaults are `192.168.50.21:9100` at
203 dpi, and a window sized to the monitor it opens on.

## Structure

```
zplcore/    no GUI toolkit, runs headless
  model.py       elements and the Document, the ZPL written out
  parser.py      the ZPL read back in
  label.py       Label, the public entry point for Python programs
  fonts.py       discovery, printer object naming, printer I/O
  graphic_store.py  the in-session ^IS/^XG memory, and real printer I/O for
                    Printer -> Graphics... (view/store/retrieve/delete)
  printer_objects.py  real printer I/O for Printer -> Objects... (view/
                    store/retrieve/delete of everything on the printer,
                    any device including Z:, any extension)
  printer_status.py  what the printer reports about itself, for Printer ->
                    Status... (faults, work state, memory, head wear)
  connection.py  which printer: a network address or a USB printer found
                    by its serial number, and the one send/reply fonts.py,
                    graphic_store.py, printer_objects.py, printer_status.py
                    and both windows use, whichever it is
  printer_io.py  the raw socket send/reply underneath, for a network one
  local_port.py  the same send/reply down a USB printer node, /dev/usb/lpN
  firmware.py    the version ~HI reports, and a firmware file sent to the
                    printer for Printer -> Firmware Update...
  helpdocs.py    the help pages in help/C, and starting a viewer for them
  helpview.py    the help pages as the built-in viewer draws them, its
                 search, Back and Forward, and text size
  helppdf.py     the help pages made into linked PDFs, for the viewer's
                 Print
  renderer.py    ZPL to a PIL image, for file chooser previews
  geometry.py    handles, hit-testing, dragging, resizing
  grid.py        the grid over the canvas: its unit, where its lines fall,
                 the rulers' marks and the pointer readout
  snap.py        where a drag lands: on the grid, against other elements,
                 held to one axis; the guides that show it
  tips.py        what each hard-to-grasp row means, in the words its
                 tooltip shows in either frontend
  textraster.py  the text raster both canvases blit
  font0.py       how wide the printer's own font 0 prints each character, and
                 the sizes fonts P to V have of it
  graphic_symbols.py  the ^GS symbols, drawn, since there is no file for
                 the printer's GS font
  workflow.py    the decisions that decide whether a label prints correctly
  symbology.py   the barcode catalogue: which command spells each symbology,
                 what its parameters mean, what the editors offer for it
  code128.py, code39.py, ean13.py, i2of5.py, upcext.py, upca.py, upce.py,
  ean8.py, code93.py, codabar.py, code11.py, msi.py, plessey.py,
  twoof5.py, postal.py, qr.py, datamatrix.py, pdf417.py, micropdf417.py,
  tlc39.py, aztec.py, maxicode.py, databar.py, pdf417_patterns.py,
  maxicode_map.py
                 barcode encoding, one file per symbology
help/C/     the help, as Mallard pages
help/linuxzpl.1  the man page: the command line and the Python API
gtkui/      GTK3 frontend: Cairo painting, dialogs, menus, the help viewer
qtui/       PySide2/Qt5 frontend: QPainter painting, dialogs, menus, the help viewer
tests/      core checks, and the conformance suite the frontends must agree on
```

Work that could be wrong in a way that changes what the printer produces lives
in `zplcore`; the frontends hold only what genuinely differs. See
`CONTRIBUTING.md` for how a feature lands in both, and `FUNCTIONAL_SPEC.md` for
the behaviour they implement.

## Tests

```bash
./tests/run.sh
```

`test_core.py` and `test_deviations.py` run offscreen and need no display.
`test_conformance.py` drives **both** frontends through the same scripted
editing session and diffs the ZPL after every step, and `test_gtk_editors.py`
covers the GTK element editors, which nothing else reaches.
`test_embedding.py` runs the calls a program embedding the window is given
against both frontends. Those three need a display: they run under `xvfb-run` (`apt install xvfb`), so their windows stay
off your screen, and use `$DISPLAY` when there is no xvfb.
`LINUXZPL_TEST_DISPLAY=real ./tests/run.sh` puts them on `$DISPLAY` to watch.
`python3 tests/check_pdf_engine.py mymodule:MyEngine` runs `test_core.py`'s PDF
checks on a PDF engine of your own ([POPPLER_UTILS.md](POPPLER_UTILS.md)).

## ZPL Commands Supported

[ZPL_SUPPORT.md](ZPL_SUPPORT.md) lists every command, how far each is supported,
and where the design can differ from the print. The main ones, read when loading
a file and written when saving:

- `^XA` / `^XZ` - Start / end format
- `^FO` - Set field origin (position)
- `^FD` / `^FS` - Field data / end field
- `^AF` - Built-in font selection
- `^A@` - Downloaded TrueType font, e.g. `^A@N,36,20,E:DEJAVUSA.TTF`
- `^FW` - Default field orientation, honoured when reading: an `^A`, a `^CF`
  field or a barcode that leaves its own orientation out turns with it, and
  is written back with its own letter instead
- `^FB` / `^TB` - Field block and text block: text wrapped to a width, the
  first to a number of lines, the second into a fixed height with its lines
  aligned by the field's own justification
- `^GB` / `^GC` / `^GD` / `^GE` - Draw box, circle, diagonal line, ellipse
- `^GS` - Graphic symbol: ®, ©, ™ and the UL and CSA marks, chosen by the
  field data (`A` to `E`)
- `^BC` / `^B3` / `^BE` / `^B2` / `^BS` / `^BY` - Code 128, Code 39, EAN-13,
  Interleaved 2 of 5 and UPC/EAN Extension barcodes, and their module width
- `^BD` - UPS MaxiCode, the same size on paper at every resolution, with the
  GS, RS and EOT its message is built from written as `^FH` escapes
- `^B7` / `^BF` - PDF417 and MicroPDF417, the latter in any of its 34 sizes
- `^FM` - A PDF417 or MicroPDF417 message too long for one symbol, printed as
  a series of symbols, one at each origin; one element on the canvas, moved as
  a whole, with each origin edited in Edit Barcode
- `^BT` - TLC39: a Code 39 carrying the ECI number and a MicroPDF417 under it
  carrying the rest, each at its own module width and height
- `^GF` - Graphic field (images, 1-bit, where a set bit is black)
- `^DF` / `^XF` - Store / recall a format, with `^FN` / `^FV` variable fields
- `^IM` / `^XG` - Recall a stored graphic into a field (Image Move / Recall Graphic)
- `^IL` / `^IS` - Load / save a stored graphic for a whole format (Image Load / Image Save)
- `^PW` / `^LL` - Print width / label length
- `^PQ` - Print quantity (copies), with its pause, replicate and cut options,
  set in the Print window
- `^CV` - Code validation, set in the Print window and stated when printing;
  the check itself is the printer's, and nothing is drawn for it
- `^CI` - Encoding, kept through a save; a label holding any non-ASCII text
  is written `^CI28`, since what is written is UTF-8, and printing states it.
  A file that is not UTF-8 is read by the `^CI` it declares (CP850, the
  Windows code pages, Shift-JIS) and converted on save
- `^CW` / `^FL` - Font identifier and font linking, kept through a save
  verbatim; the printer's font table, with nothing to draw
- `^PR` / `^MD` / `^MM` / `^MN` / `^MT` - Print rate, darkness, print mode,
  media tracking and media type, set in the Print window or left to the
  printer; kept through a save as written unless changed, with nothing to draw
- `^FX` - Comment; the author's own are kept through a save, and the
  designer keeps its metadata in keys of its own
- `^CC` / `^CT` / `^CD` - Redefined `^`, `~` and `,` characters are honoured
  when reading; the file is written back with the standard ones, and a literal
  `^` or `~` the data was hiding behind them becomes a `^FH` escape

Five `^FX` keys carry what ZPL itself has nowhere to put, and printers ignore
them:

| Key | Holds |
|---|---|
| `^FXDESIGNER_DPI:` | the resolution the label was drawn for |
| `^FXDESIGNER_PREVIEW:` | the image at original quality, base64 JPEG |
| `^FXDESIGNER_PATH:` | where the image came from |
| `^FXDESIGNER_NOPRINT:` | an element kept in the design but not printed |
| `^FXDESIGNER_GROUP:` | the groups the element after it belongs to, outermost first |

A `^FX` comment ends at the next caret rather than at the end of the line, so
any payload that could contain one is base64 encoded - otherwise a hidden
element's own `^FO` and `^FD` would resume executing and print anyway.

Any other `^FX` is the author's own comment, and a save keeps it: one ahead of
every field right after `^XA`, one after the last field just before `^XZ`, and
any other on its own line ahead of the field it sat in or in front of, so it
moves and is deleted with that element.

Sent to the printer but not rendered:

- `~DY` - Download a font to the printer
- `~DG` - Download a graphic to the printer
- `^HW` - List the objects stored on the printer
- `^HG` - Retrieve a stored graphic's own bytes back from the printer
- `^ID` - Delete an object from the printer
- `~HI` - Ask the printer its model and head resolution
- `~HS`, `~HQES` / `zpl.system_status` - Ask what the printer is doing and what
  is wrong with it
- `~HM`, `memory.flash_size` / `memory.flash_free` - Ask how much memory is left
- `device.uptime`, the `odometer.*` attributes / `~HQOD`, `~HQPH` - Ask how long
  it has been up and how far its head has printed

## Known limits

Recorded in `FUNCTIONAL_SPEC.md` section 18 as decisions rather than oversights:

- Barcodes are Code 128, Code 39, EAN-13, Interleaved 2 of 5, the UPC/EAN
  extension, UPC-A, UPC-E, EAN-8, Code 93, Codabar, Code 11, MSI, Plessey,
  Industrial and Standard 2 of 5, LOGMARS, the POSTAL family (Postnet,
  PLANET and USPS Intelligent Mail), Data Matrix, PDF417, MicroPDF417,
  TLC39, Aztec, UPS MaxiCode, QR, and six of `^BR`'s twelve types - UPC-A,
  UPC-E, EAN-13, EAN-8 and GS1-128. The GS1 DataBar family proper (`^BR`
  types 1-6), Code 49 and Codablock are not offered yet, and neither is `^BR`'s composite
  component, which round-trips undrawn. Data Matrix is drawn as ECC 200 whatever
  quality its command asks for. A QR code carries
  what its `^FD` switches say and no interpretation line, and is drawn as
  model 2 whatever its command asks for. No symbology's value is validated
  against its own character set or length - except UPC-E, whose zero
  suppression is a table, so a number it cannot shorten draws nothing rather
  than a readable barcode for a different product code.
- A `^TB` text block's lines are up to a tenth closer together than they print
  in some magnified bitmap fonts.
- Rescaling between resolutions cannot be exact for barcodes: a module is a
  whole number of dots, so 2 becomes 3 going from 203 to 300 dpi. Positions and
  heights scale exactly. A MaxiCode is not scaled at all: it is re-drawn at the
  one size a printer prints it.
