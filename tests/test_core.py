import base64, json, math, os, re, sys, tempfile, zlib
from pathlib import Path
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import _isolate  # a throwaway settings file, before any frontend is imported

from PySide2.QtWidgets import QApplication
from PySide2.QtGui import QImage, QPainter
from PySide2.QtCore import Qt, QPoint, QEvent
from PySide2.QtGui import QMouseEvent

from zplcore import (fonts as zpl_fonts, geometry, parser as zpl_parser,
                     textraster, transforms as zpl_transforms, workflow)
from zplcore import model as zpl_model
from zplcore.connection import Connection
from zplcore.model import (Document, TextElement, BarcodeElement, FrameElement,
                           EllipseElement, GraphicSymbolElement, ImageElement)
from zplcore import graphic_symbols
from zplcore.renderer import ZPLRenderer

app = QApplication([])
from qtui import canvas as qt_canvas, window as qt_main, dialogs as qt_dialogs
# Kept for the Help checks: checks further down stand in for it and leave
# their stand-in in place.
_real_ask_dpi_rescale = qt_dialogs.ask_dpi_rescale

# A headless run must never reach a modal dialog, so the two these checks would
# otherwise trip are stubbed and their messages recorded.
errors = []
qt_dialogs.show_error = lambda parent, message: errors.append(str(message))

fails = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ((" -- " + str(extra)) if extra else ""))
    if not cond: fails.append(name)

FONT = zpl_fonts.file_for_family('DejaVu Sans') or '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
# The face font 0 is drawn in: Nimbus Sans Narrow Bold, or DejaVu Sans where
# that is not installed. Setting fonts._resident_cache['0'] to None is how a
# check sees font 0 with neither, as the fixed-width estimate.
STANDIN = zpl_fonts.resident_face('0')
NIMBUS = bool(STANDIN) and STANDIN.endswith('NimbusSansNarrow-Bold.otf')

# Both toolkits should get the same crisp icons, even without an SVG loader.
icons = [QImage(path) for path in workflow.window_icons()]
check("window icons include taskbar and high-resolution sizes",
      {16, 24, 32, 48, 128}.issubset({icon.width() for icon in icons}))
check("window icons are square with transparent corners",
      all(icon.width() == icon.height() and icon.hasAlphaChannel()
          and icon.pixelColor(0, 0).alpha() == 0 for icon in icons))

# --- derived text width -----------------------------------------------------
narrow = TextElement(0, 0, 'IIII'); narrow.font_path = FONT
wide   = TextElement(0, 0, 'WWWW'); wide.font_path = FONT
check("proportional text: IIII narrower than WWWW",
      narrow.printed_width() < wide.printed_width(),
      f"{narrow.printed_width()} vs {wide.printed_width()}")

builtin = TextElement(0, 0, 'IIII')   # no font -> ^AF, a bitmap font
check("built-in font F is a row of its cells with its gap between them",
      builtin.printed_width() == 4 * 26 + 3 * 6, builtin.printed_width())
scalable = TextElement(0, 0, 'IIII', font_code='0')   # ^A0, no font file
check("the scalable font 0 with no font file is as wide as it prints: an I "
      "is 15/54 of the font width, in whole dots",
      scalable.printed_width() == 4 * 7, scalable.printed_width())
zpl_fonts._resident_cache['0'] = None
check("and with no face at all to draw it in, len*font_width, as it always was",
      scalable.printed_width() == 4 * scalable.font_width,
      scalable.printed_width())
zpl_fonts._resident_cache['0'] = STANDIN

# font_width_for is the inverse of printed_width
t = TextElement(0, 0, 'Hello World'); t.font_path = FONT
t.font_width = t.font_width_for(400)
check("font_width_for inverts printed_width (within 1 dot)",
      abs(t.printed_width() - 400) <= 2, t.printed_width())

# --- barcode width ----------------------------------------------------------
b = BarcodeElement(0, 0, barcode_value='ABC123', module_width=3)
check("barcode width = (35 + len*11) * module_width",
      b.printed_width() == (35 + 6 * 11) * 3, b.printed_width())

# --- ^GFA encoding ----------------------------------------------------------
from PIL import Image, ImageChops, ImageDraw, ImageOps
src = Image.new('L', (40, 12), 255)
for x in range(40): src.putpixel((x, 0), 0)          # a black top row
img_el = ImageElement(0, 0, 13, 4, _pil_image=src.convert('RGB'))
zpl = img_el.to_zpl()
m = re.search(r'\^GFA,(\d+),(\d+),(\d+),([0-9A-F]+)', zpl)
bpr = int(m.group(3))
check("bytes_per_row = ceil(width/8)", bpr == math.ceil(13/8), bpr)
check("total bytes = bpr * height", int(m.group(1)) == bpr * 4, m.group(1))
check("hex length = 2 * total bytes", len(m.group(4)) == 2 * bpr * 4, len(m.group(4)))
# a set bit is black: an all-black element must encode as FF..., padding bits 0
black = ImageElement(0, 0, 13, 2, _pil_image=Image.new('RGB', (13, 2), (0, 0, 0)))
hexdata = re.search(r'\^GFA,\d+,\d+,\d+,([0-9A-F]+)', black.to_zpl()).group(1)
row0 = bytes.fromhex(hexdata)[:bpr]
check("a set bit is black (all-black row -> 0xFF)", row0[0] == 0xFF, hex(row0[0]))
check("padding bits are white/0 (13 cols -> last byte 0xF8)", row0[1] == 0xF8, hex(row0[1]))

def _font_written(document):
    """The ^A command `document` writes for its first text element."""
    return next((w for w in document.to_zpl().split() if w.startswith('^A')),
                None)


# --- printer object naming --------------------------------------------------
check("unsafe chars stripped, truncated to 8",
      zpl_fonts.printer_font_name('/x/Catrina Demo.ttf') == 'CATRINAD',
      zpl_fonts.printer_font_name('/x/Catrina Demo.ttf'))
taken = {'DEJAVUSA'}
second = zpl_fonts.printer_font_name('/x/DejaVuSans-Bold.ttf', taken=taken)
check("collision gets a numeric suffix", second != 'DEJAVUSA' and len(second) <= 8, second)
check("empty result becomes FONT", zpl_fonts.printer_font_name('/x/...ttf') == 'FONT',
      zpl_fonts.printer_font_name('/x/...ttf'))

# --- the line under a printer manager's list ---------------------------------
# One function builds it for both frontends (workflow.listing_status), so the
# two cannot word this differently, and a drive that gave nothing is named
# whether it was empty or unreadable.
_LS_DEVICES = ('R', 'E', 'B', 'A')
check("listing_status(): just the count when every drive gave something",
      workflow.listing_status('10.0.0.1', 'object', _LS_DEVICES,
                              ['R:A.GRF', 'E:B.GRF', 'B:C.GRF', 'A:D.GRF'], [])
      == '4 object(s) on 10.0.0.1',
      workflow.listing_status('10.0.0.1', 'object', _LS_DEVICES,
                              ['R:A.GRF', 'E:B.GRF', 'B:C.GRF', 'A:D.GRF'], []))
check("listing_status(): empty drives are named",
      workflow.listing_status('10.0.0.1', 'object', _LS_DEVICES,
                              ['E:B.GRF'], [])
      == '1 object(s) on 10.0.0.1 \u2014 nothing on R:, B:, A:',
      workflow.listing_status('10.0.0.1', 'object', _LS_DEVICES, ['E:B.GRF'], []))
check("listing_status(): an unreadable drive is worded apart from an empty one",
      workflow.listing_status('10.0.0.1', 'object', _LS_DEVICES,
                              ['E:B.GRF'], ['A'])
      == '1 object(s) on 10.0.0.1 \u2014 nothing on R:, B:; A: could not be read',
      workflow.listing_status('10.0.0.1', 'object', _LS_DEVICES, ['E:B.GRF'], ['A']))
# With nothing found at all the count sentence has already said every drive
# gave nothing; repeating it as a list reads as an error rather than an empty
# printer, so only the unreadable drives are worth adding.
check("listing_status(): no empties clause when nothing was found at all",
      workflow.listing_status('10.0.0.1', 'object', _LS_DEVICES, [], ['A'])
      == 'No objects on 10.0.0.1 \u2014 A: could not be read',
      workflow.listing_status('10.0.0.1', 'object', _LS_DEVICES, [], ['A']))
check("listing_status(): and nothing appended when a printer is simply empty",
      workflow.listing_status('10.0.0.1', 'font', _LS_DEVICES, [], [])
      == 'No fonts on 10.0.0.1',
      workflow.listing_status('10.0.0.1', 'font', _LS_DEVICES, [], []))
check("listing_status(): drives are named in the order they were asked",
      workflow.listing_status('10.0.0.1', 'object', _LS_DEVICES, ['E:B.GRF'],
                              ['A', 'R']).endswith('R:, A: could not be read'),
      workflow.listing_status('10.0.0.1', 'object', _LS_DEVICES, ['E:B.GRF'],
                              ['A', 'R']))
# Objects then says where another printer is chosen, on a line of its own so
# it never runs on from advice that ends in a command to copy.
check("with_other_printer(): the line, then where to choose another printer",
      workflow.with_other_printer('4 object(s) on 10.0.0.1')
      == '4 object(s) on 10.0.0.1\nTo use another printer, choose it in '
         'File \u203a Choose Printer\u2026',
      workflow.with_other_printer('4 object(s) on 10.0.0.1'))

# --- which memory a font is written to ---------------------------------------
# ~DYd:f,... and ^A@o,h,w,d:f.x both take a drive, and this app used to spell
# E: into every one of them. The drive is a parameter now, defaulting to E: so
# nothing moves for a caller that does not care.
check("printer_font_path(): E: unless another drive is asked for",
      (zpl_fonts.printer_font_path('ANI'),
       zpl_fonts.printer_font_path('ANI', 'R')) == ('E:ANI.TTF', 'R:ANI.TTF'),
      (zpl_fonts.printer_font_path('ANI'), zpl_fonts.printer_font_path('ANI', 'R')))
check("split_font_spec(): drive and name back apart, defaulting to E: not R:",
      [zpl_fonts.split_font_spec(x) for x in
       ('E:ANI.TTF', 'B:CYRI_UB.FNT', 'ANI.TTF')]
      == [('E', 'ANI'), ('B', 'CYRI_UB'), ('E', 'ANI')],
      [zpl_fonts.split_font_spec(x) for x in ('E:ANI.TTF', 'B:CYRI_UB.FNT', 'ANI.TTF')])

_upl = {d: zpl_fonts.build_font_upload('/etc/hostname', 'ANI', d)
        for d in zpl_fonts.DEVICES}
check("build_font_upload(): the ~DY header names the drive it was given",
      all(v.startswith(f"~DY{d}:ANI,".encode()) for d, v in _upl.items()),
      [v[:14] for v in _upl.values()])
check("build_font_upload(): defaults to E: when no drive is given",
      zpl_fonts.build_font_upload('/etc/hostname', 'ANI').startswith(b'~DYE:ANI,'),
      zpl_fonts.build_font_upload('/etc/hostname', 'ANI')[:14])
# The b and x parameters stay as they were: real hardware accepts A,TT, and
# the manual's own B,T is a question for a printer rather than for a reading.
check("build_font_upload(): the A,TT format parameters are left alone",
      b',A,TT,' in zpl_fonts.build_font_upload('/etc/hostname', 'ANI'),
      zpl_fonts.build_font_upload('/etc/hostname', 'ANI')[:28])

_font_sent = []
from zplcore import printer_io as _font_pio
_font_real_send = _font_pio.send
_font_pio.send = lambda a, p, payload, t, read_reply=False, cancel=None: (
    _font_sent.append(payload) or b'\r\n*ANI.TTF  1024\r\n')
try:
    zpl_fonts.delete_printer_font(Connection.network('h', 1), 'ANI', 'B')
    _listed = zpl_fonts.query_printer_fonts(Connection.network('h', 1))
finally:
    _font_pio.send = _font_real_send
check("delete_printer_font(): ^ID names the drive, not an assumed E:",
      _font_sent[0] == b'^XA^IDB:ANI.TTF^FS^XZ', _font_sent[0])
check("query_printer_fonts(): one ^HW per drive, in DEVICES order",
      _font_sent[1:] == [f'^XA^HW{d}:*.TTF^XZ'.encode()
                         for d in zpl_fonts.DEVICES], _font_sent[1:])
check("query_printer_fonts(): answers with specs, so the drive is not lost",
      _listed[0] == {f'{d}:ANI.TTF' for d in zpl_fonts.DEVICES}, _listed)
check("query_printer_fonts(): no drive is unreadable when every one answers",
      _listed[1] == [], _listed[1])

# A real ^HW reply, captured from a printer rather than composed here: its
# entries carry the drive themselves ("* E:ANI.TTF"), which the manual's own
# format for the command does not show, and one name runs to the full eight
# characters with a trailing underscore. ABYSSINIA.TTF is not from the
# capture - it is added here, one character longer than ABYSSINI.TTF, to
# cover the boundary a real printer's own E:BLUETOOTH.WML once broke: a
# regex capped at 8 characters used to slide a 9-character name forward by
# one and silently hand back "BYSSINIA.TTF" instead of failing or keeping
# the whole name.
_REAL_HW = (b"\r\n- DIR E:*.TTF \r\n"
            b"* E:ABYSSINI.TTF    312804          \r\n"
            b"* E:ABYSSINIA.TTF    312804          \r\n"
            b"* E:ANI.TTF    120404          \r\n"
            b"* E:TT0003M_.TTF    169188  P       \r\n"
            b"\r\n-  66119680 bytes free E: ONBOARD FLASH \r\n")
_font_real_send = _font_pio.send
_font_pio.send = lambda a, p, payload, t, read_reply=False, cancel=None: (
    _REAL_HW if b'^HWE:' in payload else b'')
try:
    _real_listed = zpl_fonts.query_printer_fonts(Connection.network('h', 1))
    _font_pio.send = lambda a, p, payload, t, read_reply=False, cancel=None: b''
    _silent = zpl_fonts.query_printer_fonts(Connection.network('h', 1))
    _font_pio.send = lambda a, p, payload, t, read_reply=False, cancel=None: (
        b'\r\n- DIR R:*.TTF \r\n\r\n-  1000 bytes free\r\n')
    _empty = zpl_fonts.query_printer_fonts(Connection.network('h', 1))
finally:
    _font_pio.send = _font_real_send
check("query_printer_fonts(): a real ^HW reply parses to its fonts and nothing else",
      _real_listed[0] == {'E:ABYSSINI.TTF', 'E:ABYSSINIA.TTF', 'E:ANI.TTF',
                          'E:TT0003M_.TTF'},
      _real_listed)
check("query_printer_fonts(): a name over 8 characters comes back whole",
      'E:ABYSSINIA.TTF' in _real_listed[0]
      and 'E:BYSSINIA.TTF' not in _real_listed[0], _real_listed)
# Reachability cannot be judged on the first device alone once every device is
# asked: R: comes first, and a printer with nothing on R: is not unreachable.
check("query_printer_fonts(): silence on R: is not unreachable when E: answers",
      _real_listed is not None and len(_real_listed[0]) == 4, _real_listed)
check("query_printer_fonts(): and the silent drives come back named",
      _real_listed[1] == ['R', 'B', 'A'], _real_listed[1])
check("query_printer_fonts(): None only when no device answered at all",
      _silent is None, _silent)
check("query_printer_fonts(): a drive that lists nothing is an empty set, not None",
      _empty[0] == set(), _empty)

# query_resident_fonts(): Zebra's built-in fonts, conventionally reported as
# .FNT objects on Z:. ALERTCFG0.FNT is one character past the 8-char cap
# that used to slide a long name forward and truncate it - see
# query_printer_fonts()'s own ABYSSINIA.TTF check above for the same bug.
_RESIDENT_HW = (b"\r\n- DIR Z:*.FNT \r\n"
                b"* Z:0.FNT    4096          \r\n"
                b"* Z:A.FNT    4096          \r\n"
                b"* Z:ALERTCFG0.FNT    4096          \r\n"
                b"\r\n-  66119680 bytes free Z: READ-ONLY \r\n")
_font_real_send = _font_pio.send
_font_pio.send = lambda a, p, payload, t, read_reply=False, cancel=None: _RESIDENT_HW
try:
    _resident = zpl_fonts.query_resident_fonts(Connection.network('h', 1))
finally:
    _font_pio.send = _font_real_send
check("query_resident_fonts(): parses every .FNT object, long name included",
      _resident == {'0', 'A', 'ALERTCFG0'}, _resident)

# Document.font_device is where a font this app assigns goes; an element that
# carries a path of its own - anything loaded from a file - overrides it.
_fd = Document(400, 400)
_fd.set_font('/x/NewFace.ttf', 'New Face', 'NEWFACE')
_fd.add_text_element('x')
check("font_sources(): specs at the document's own drive, E: by default",
      _fd.font_sources() == {'E:NEWFACE.TTF': '/x/NewFace.ttf'}, _fd.font_sources())
_fd.font_device = 'R'
check("font_sources(): and it follows the Font memory setting when that moves",
      _fd.font_sources() == {'R:NEWFACE.TTF': '/x/NewFace.ttf'}, _fd.font_sources())
check("to_zpl(): the ^A@ follows it too",
      '^A@N,26,26,R:NEWFACE.TTF' in _fd.to_zpl(), _font_written(_fd))
# A loaded element carries a font name *and* a path of its own, and that
# path wins over the setting - which is what keeps a file saying what it said.
_loaded = zpl_parser.parse_zpl(
    '^XA^FO50,50^A@N,53,19,B:CYRI_UB.FNT^FDx^FS^XZ')[0]
_loaded.font_device = 'R'
check("a loaded element's own path wins over the setting, in both",
      _loaded.font_sources() == {'B:CYRI_UB.FNT': None}
      and '^A@N,53,19,B:CYRI_UB.FNT' in _loaded.to_zpl(),
      (_loaded.font_sources(), _font_written(_loaded)))
# ...but an element with no font of its own still follows the document, which
# is why to_zpl only trusts a path when the element names the font too.
check("an element with no font of its own follows the document's drive",
      '^A@N,26,26,R:NEWFACE.TTF' in _fd.to_zpl(), _font_written(_fd))

# --- ^A@'s own d:f.x path ----------------------------------------------------
# ^A@o,h,w,d:f.x names a drive (R:/E:/B:/A:, defaulting to R: - not E:) and an
# extension (.FNT, .TTF or .TTE). Only the font name was ever read back, and
# E:/.TTF was assumed on the way out, so a font anywhere but E: - or in any
# format but TrueType - was rewritten into a different object and then saved
# that way. The path is carried as the file wrote it now, case included.
def _font_roundtrip(command):
    """The ^A@ that `command` comes back as, after a load and a save."""
    _doc = zpl_parser.parse_zpl('^XA^FO50,50' + command + '^FDx^FS^XZ')[0]
    _written = [w for w in _doc.to_zpl().split() if w.startswith('^A')]
    return _written[0] if _written else None

for _path, _why in (('R:MYFONT.TTF', "the manual's own default drive"),
                    ('B:CYRI_UB.FNT', "a .FNT, as the manual's own example"),
                    ('A:MYFONT.TTE', 'a .TTE'),
                    ('MYFONT.TTF', 'no drive named at all'),
                    ('E:myfont.ttf', 'lower case')):
    _cmd = '^A@N,53,19,' + _path
    check(f"^A@ carries {_why} through a save: {_path}",
          _font_roundtrip(_cmd) == _cmd, _font_roundtrip(_cmd))

check("^A@ naming no path at all is still written back naming none",
      _font_roundtrip('^A@N,53,19') == '^A@N,53,19',
      _font_roundtrip('^A@N,53,19'))

# The name stays the lookup key - drive and extension off, upper case - since
# the renderer's font registry, file_for_printer_name and the collision set
# are all keyed on it. Only the written path is verbatim.
_named = {p: zpl_parser.parse_zpl(
              '^XA^FO50,50^A@N,53,19,' + p + '^FDx^FS^XZ')[0]
          .elements[0].printer_font_name
          for p in ('E:MYFONT.TTF', 'R:MYFONT.TTF', 'A:MYFONT.TTE',
                    'MYFONT.TTF', 'E:myfont.ttf')}
check("every path shape still resolves to the same upper-case lookup name",
      set(_named.values()) == {'MYFONT'}, _named)

# A font this app assigns is one it uploads, so it is written at E: as a .TTF
# whatever the element was loaded naming - otherwise the old path would be
# written against the new name.
_reassign = zpl_parser.parse_zpl(
    '^XA^FO50,50^A@N,53,19,R:MYFONT.TTF^FDx^FS^XZ')[0]
_reassign.set_element_font(_reassign.elements[0], '/x/NewFace.ttf',
                           'New Face', 'NEWFACE')
check("reassigning an element's font writes it at E:, not the loaded path",
      _font_written(_reassign) == '^A@N,53,19,E:NEWFACE.TTF',
      _font_written(_reassign))

# And a document-wide font, which this app also uploads, is unaffected by any
# path an element carried.
_designed = Document(400, 400)
_designed.set_font('/x/NewFace.ttf', 'New Face', 'NEWFACE')
_designed.add_text_element('designed here')
check("a font assigned in the designer is still written at E: as a .TTF",
      (_font_written(_designed) or '').endswith(',E:NEWFACE.TTF'),
      _font_written(_designed))

# --- hidden elements --------------------------------------------------------
doc = Document(400, 400)
keep = doc.add_text_element('visible')
hide = doc.add_text_element('hidden')
hide.print_enabled = False
doc.add_frame_element()
out = doc.to_zpl()
payload = re.search(r'\^FXDESIGNER_NOPRINT:(\S+)', out).group(1)
check("hidden payload is base64 with no caret", '^' not in payload)
check("hidden text does not appear as a live field", '^FDhidden^FS' not in out)
check("hidden text is inside the payload",
      '^FDhidden^FS' in base64.b64decode(payload).decode())
back, _ = zpl_parser.parse_zpl(out)
check("hidden element survives round trip",
      len(back.elements) == 3 and back.elements[1].print_enabled is False
      and back.elements[1].text == 'hidden'
      and back.elements[0].print_enabled and back.elements[2].element_type == 'frame',
      [(e.element_type, e.print_enabled) for e in back.elements])

# --- new elements land on the label even when it's too small for their
#     default offset, rather than off the edge where nothing can reach them
# A square picture, so an image goes on 200 dots by 200, as a click adds it
_square_png = os.path.join(tempfile.mkdtemp(prefix="linuxzpl-square-"), 'square.png')
Image.new('RGB', (20, 20), (255, 255, 255)).save(_square_png)
small = Document(60, 60)
added = [small.add_text_element('hi'), small.add_frame_element(),
         small.add_barcode_element(), small.add_image_element(_square_png)]
on_label = [(0 <= el.x and 0 <= el.y
             and el.x + el.width <= small.label_width
             and el.y + el.height <= small.label_height) for el in added]
check("a new element on a small label stays within its bounds",
      all(on_label), [(el.x, el.y, el.width, el.height) for el in added])

# the barcode's default y (250) overshoots a label this short; it should be
# moved up to fit at full size, not trimmed down to a sliver at the bottom
natural_barcode_height = BarcodeElement(
    50, 250, font=BarcodeElement.DEFAULT_FONT).height
roomy = Document(400, 300)
placed_barcode = roomy.add_barcode_element()
check("a barcode that overshoots a short label is repositioned, not trimmed",
      placed_barcode.height == natural_barcode_height
      and placed_barcode.y + placed_barcode.height == roomy.label_height,
      (placed_barcode.y, placed_barcode.height, natural_barcode_height))

# --- a palette button dropped on the canvas lands centred on the point it was
#     let go at, rather than at the staggered spot a click uses
dropped = Document(812, 1218)
centred = [dropped.add_frame_element(at=(400, 600)),
           dropped.add_text_element('drop', at=(400, 600)),
           dropped.add_barcode_element(at=(400, 600)),
           dropped.add_image_element(_square_png, at=(400, 600))]
check("a dropped element is centred on the drop point",
      all(abs(el.x + el.width / 2 - 400) <= 1 and abs(el.y + el.height / 2 - 600) <= 1
          for el in centred),
      [(el.element_type, el.x, el.y, el.width, el.height) for el in centred])
check("a dropped element is the selection", dropped.selected_element is centred[-1])

# a drop near a corner lands against it at full size, as a click's overshoot does
natural = FrameElement(0, 0)
cornered = [(dropped.add_frame_element(at=point), point)
            for point in ((0, 0), (812, 0), (0, 1218), (812, 1218))]
check("a drop at each corner of the label lands against that corner, at full size",
      all(el.width == natural.width and el.height == natural.height
          and el.x == (0 if px == 0 else 812 - el.width)
          and el.y == (0 if py == 0 else 1218 - el.height)
          for el, (px, py) in cornered),
      [(el.x, el.y, el.width, el.height) for el, _ in cornered])
tiny_drop = Document(60, 60).add_barcode_element(at=(30, 30))
check("a drop on a label too small for the element still lands on it",
      0 <= tiny_drop.x and tiny_drop.x + tiny_drop.width <= 60
      and 0 <= tiny_drop.y and tiny_drop.y + tiny_drop.height <= 60,
      (tiny_drop.x, tiny_drop.y, tiny_drop.width, tiny_drop.height))

# --- what a drag shows under the pointer is the element the drop will add,
#     built by the same code, and building it adds nothing
previewed = Document(812, 1218)
kept = previewed.add_text_element('kept')
before_preview = previewed.to_zpl()
previews = {kind: previewed.drop_preview(kind, (400, 600))
            for kind in ('text', 'time', 'serial', 'numbered', 'frame', 'circle',
                         'ellipse', 'diagonal', 'barcode', 'stored_graphic')}
check("a drop preview leaves the document, its selection and its ZPL as they were",
      previewed.elements == [kept] and previewed.selection == [kept]
      and previewed.to_zpl() == before_preview,
      [el.element_type for el in previewed.elements])
landed = {kind: getattr(previewed, f'add_{kind}_element')(at=(400, 600)) for kind in previews}
check("each element drops exactly onto its preview",
      all(type(landed[k]) is type(p)
          and (landed[k].x, landed[k].y, landed[k].width, landed[k].height)
          == (p.x, p.y, p.width, p.height) for k, p in previews.items()),
      {k: ((p.x, p.y, p.width, p.height),
           (landed[k].x, landed[k].y, landed[k].width, landed[k].height))
       for k, p in previews.items()})

# --- full round trip against the reference sample ---------------------------
orig = open(str(Path(__file__).resolve().parent / 'fixtures' / 'sample_300dpi.zpl')).read()
d1, dpi1 = zpl_parser.parse_zpl(orig); d1.dpi = dpi1
once = d1.to_zpl()
d2, dpi2 = zpl_parser.parse_zpl(once); d2.dpi = dpi2
twice = d2.to_zpl()
check("sample.zpl round trip is stable", once == twice)
check("sample dpi preserved", dpi1 == 300 and dpi2 == 300, (dpi1, dpi2))
check("GFA bytes identical to the GTK app's output",
      re.search(r'\^GFA,\d+,\d+,\d+,([0-9A-F]+)', orig).group(1) ==
      re.search(r'\^GFA,\d+,\d+,\d+,([0-9A-F]+)', once).group(1))

# --- a reopened image keeps its width, and its dots ------------------------
# ^GF rows are whole bytes, so a 203 dot image is sent 208 wide. Reopened, it
# must come back 203 wide, with the dots it was saved with, whether or not
# its original file is still where it was.
_rw_dir = Path(tempfile.mkdtemp(prefix="linuxzpl-reopen-"))
_rw_src = _rw_dir / "pic.png"
Image.linear_gradient('L').resize((300, 120)).save(_rw_src)
_rw_doc = Document(812, 1218, dpi=203)
_rw_el = _rw_doc.add_image_element(str(_rw_src))
_rw_el.width, _rw_el.height = 203, 81
_rw_dots = _rw_el.get_print_bitmap().tobytes()
_rw_zpl = _rw_doc.to_zpl()
_rw_present = zpl_parser.parse_zpl(_rw_zpl)[0].elements[0]
_rw_src.rename(_rw_dir / "moved.png")
_rw_moved = zpl_parser.parse_zpl(_rw_zpl)[0].elements[0]
check("a reopened image keeps its width rather than the ^GF's whole bytes, "
      "with its original file in place and with it moved away",
      [(e.width, e.height) for e in (_rw_present, _rw_moved)] == [(203, 81), (203, 81)],
      [(e.width, e.height) for e in (_rw_present, _rw_moved)])
check("...and prints the same dots, so opening and saving changes nothing",
      _rw_present.get_print_bitmap().tobytes() == _rw_dots
      and _rw_moved.get_print_bitmap().tobytes() == _rw_dots
      and re.search(r'\^GFA[^\n]*', _rw_doc.to_zpl()).group(0)
      == re.search(r'\^GFA[^\n]*', zpl_parser.parse_zpl(_rw_zpl)[0].to_zpl()).group(0))
_rw_moved.width = 150
check("resized after reopening, it is dithered again at the new size",
      _rw_moved.get_print_bitmap().size == (150, 81))
_rw_foreign = zpl_parser.parse_zpl("^XA^FO1,1^GFA,8,8,1,FF00FF00FF00FF00^FS^XZ")[0].elements[0]
check("a ^GF from another program, with no preview, is its whole raster",
      (_rw_foreign.width, _rw_foreign.height) == (8, 8),
      (_rw_foreign.width, _rw_foreign.height))

# --- a new barcode names the font its value prints in ----------------------
_vf_doc = Document(812, 1218, dpi=203)
_vf = _vf_doc.add_barcode_element()
_vf_zpl = _vf_doc.to_zpl()
check("a new barcode names its value's font, so it prints in the font the "
      "canvas draws rather than whatever ^CF the printer last selected",
      _vf.font == _vf.DEFAULT_FONT and '^BY2\n^A0N,20,20\n^BC,100' in _vf_zpl
      and _vf.height == _vf.bar_height + _vf.text_height(),
      (_vf.font, _vf_zpl))

# ^CF has no say in a bar code's line of text. A 203 dpi printer drew twelve
# kinds the same to the dot under ^CF0,60, ^CF0,30,30, ^CFF,52,26 and
# ^CFD,36,20 as under none, at the top of the label or inside the field; only
# an ^A of its own changed one. So a bar code with no ^A goes on naming none:
# given the ^CF's font, a save wrote an ^A that changed what printed.
def _vf_open(src):
    opened = zpl_parser.parse_zpl(src)[0]
    return opened.elements[0], opened.to_zpl()

for _vf_name, _vf_field in (('Code 128', '^BC,100^FD123'),
                            ('Code 39', '^B3N,N,100,Y^FD123'),
                            ('EAN-13', '^BEN,100,Y^FD123456789012'),
                            ('one with no line', '^BCN,100,N^FD123')):
    _vf_none, _vf_none_zpl = _vf_open(f"^XA^FO10,10^BY2{_vf_field}^FS^XZ")
    for _vf_cf in ('^CF0,30^FO10,10', '^CFF,52,26^FO10,10', '^FO10,10^CF0,60'):
        _vf_el, _vf_zpl = _vf_open(f"^XA{_vf_cf}^BY2{_vf_field}^FS^XZ")
        check(f"a ^CF gives a bar code no font, so a save adds no ^A: "
              f"{_vf_name}, {_vf_cf}",
              _vf_el.font is None and _vf_zpl == _vf_none_zpl
              and '^A' not in _vf_zpl
              and (_vf_el.width, _vf_el.height)
              == (_vf_none.width, _vf_none.height), (_vf_el.font, _vf_zpl))
        _vf_seen = [ZPLRenderer(500, 300).render(
            f"^XA{lead}^BY2{_vf_field}^FS^XZ").tobytes()
            for lead in ('^FO10,10', _vf_cf)]
        check(f"and the preview draws it the same: {_vf_name}, {_vf_cf}",
              _vf_seen[0] == _vf_seen[1])
_vf_own, _ = _vf_open("^XA^CF0,30^FO10,10^AFN,26,13^BY2^BC,100^FD123^FS^XZ")
_vf_bare, _ = _vf_open("^XA^CF0,30,30^FO10,10^A0N^BY2^BC,100^FD123^FS^XZ")
check("its own ^A is kept, and one with no sizes takes them from the ^CF, as "
      "printed", _vf_own.font == ('F', 26, 13) and _vf_bare.font == ('0', 30, 30),
      (_vf_own.font, _vf_bare.font))

# --- empty document ---------------------------------------------------------
check("blank document refuses to save", Document().is_empty())
check("document with an element is savable", not d1.is_empty())

# --- dpi rescale ------------------------------------------------------------
r = Document(812, 1218, dpi=203)
rt = r.add_text_element('scale me'); rt.font_path = FONT; r.sync_text_width(rt)
rb = r.add_barcode_element()
rf = r.add_frame_element()
before_in = r.label_width / 203
r.rescale(300 / 203)
check("rescale keeps physical width", abs(r.label_width / 300 - before_in) < 0.02,
      f"{r.label_width} dots")
check("barcode module width rounds to a whole dot", rb.module_width == 3, rb.module_width)
check("barcode width follows its module width", rb.width == rb.printed_width())
check("frame thickness scaled", rf.thickness == 3, rf.thickness)
check("text width recomputed from metrics", rt.width == rt.printed_width(r.font_path))

# --- undo history -----------------------------------------------------------
w = qt_main.ZPLDesignerWindow()
w.resize(900, 1000)
w.on_add_text(); w.on_add_frame(); w.on_add_barcode()
check("three adds -> three undo entries", len(w._undo_stack) == 3, len(w._undo_stack))
w.on_undo(); w.on_undo()
check("undo removes elements", len(w.document.elements) == 1, len(w.document.elements))
w.on_redo()
check("redo restores", len(w.document.elements) == 2, len(w.document.elements))
w.on_add_frame()
check("new action discards the redo branch", not w._redo_stack)
for i in range(60): w.on_add_text()
check("history capped at 50", len(w._undo_stack) == 50, len(w._undo_stack))

# dropping a palette button on the canvas, and clicking one
from PySide2.QtCore import QMimeData, QPointF
from PySide2.QtGui import QDragEnterEvent, QDropEvent
from zplcore import view as zpl_view
w.unsaved_changes = False; w.on_new()
w.canvas.set_zoom(0.5)

def palette_mime(kind):
    mime = QMimeData()
    mime.setData(qt_canvas.PALETTE_MIME, kind.encode())
    return mime

# An event does not own its mime data, so each is held in a name for as long
# as the event that carries it - a temporary is freed under the event. A drop
# only reaches the widget that took the drag's enter, so one goes first, as in
# a real drag.
def drop_on_canvas(kind, x, y):
    mime = palette_mime(kind)
    QApplication.sendEvent(w.canvas, QDragEnterEvent(QPoint(x, y), Qt.CopyAction, mime,
                                                     Qt.LeftButton, Qt.NoModifier))
    event = QDropEvent(QPointF(x, y), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(w.canvas, event)
    app.processEvents()      # the element is added once the drag has finished
    return event.isAccepted()

frame_mime = palette_mime('frame')
ours = QDragEnterEvent(QPoint(10, 10), Qt.CopyAction, frame_mime,
                       Qt.LeftButton, Qt.NoModifier)
QApplication.sendEvent(w.canvas, ours)
plain_text = QMimeData(); plain_text.setText('not a palette button')
theirs = QDragEnterEvent(QPoint(10, 10), Qt.CopyAction, plain_text,
                         Qt.LeftButton, Qt.NoModifier)
QApplication.sendEvent(w.canvas, theirs)
check("the Qt canvas takes a palette button's drag and nothing else",
      ours.isAccepted() and not theirs.isAccepted())

accepted = drop_on_canvas('frame', 200, 300)
dropped_frame = w.document.elements[-1] if w.document.elements else None
check("a frame dropped on the Qt canvas is centred where it was let go, in dots",
      accepted and dropped_frame is not None and dropped_frame.element_type == 'frame'
      and abs(dropped_frame.x + dropped_frame.width / 2 - 400) <= 1
      and abs(dropped_frame.y + dropped_frame.height / 2 - 600) <= 1,
      dropped_frame and (dropped_frame.x, dropped_frame.y))
check("a drop is one undo entry", len(w._undo_stack) == 1, len(w._undo_stack))

real_choose_image = qt_dialogs.choose_image_file
qt_dialogs.choose_image_file = lambda parent, title, start_dir=None: _square_png
try:
    drop_on_canvas('image', 100, 100)
finally:
    qt_dialogs.choose_image_file = real_choose_image
dropped_image = w.document.elements[-1]
check("+ Image dropped on the Qt canvas asks for its file, then lands where it was let go",
      dropped_image.element_type == 'image' and dropped_image.image_path == _square_png
      and abs(dropped_image.x + dropped_image.width / 2 - 200) <= 1
      and abs(dropped_image.y + dropped_image.height / 2 - 200) <= 1,
      (dropped_image.element_type, dropped_image.x, dropped_image.y))

# the drag watches every press on a palette button; a click must still get through
before = len(w.document.elements)
text_button = next(b for b, kind in w._palette_kinds.items() if kind == 'text')
QApplication.sendEvent(text_button, QMouseEvent(QEvent.MouseButtonPress, QPointF(5, 5),
                                                 Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
QApplication.sendEvent(text_button, QMouseEvent(QEvent.MouseButtonRelease, QPointF(5, 5),
                                                 Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
clicked = w.document.elements[-1]
check("a click on a palette button still adds at the staggered spot",
      len(w.document.elements) == before + 1 and clicked.element_type == 'text'
      and (clicked.x, clicked.y) == (50 + 10 * before, 50 + 10 * before),
      (len(w.document.elements), clicked.element_type, clicked.x, clicked.y))

# what a drag shows under the pointer: the element at the canvas's zoom
undo_before_picture, count_before_picture = len(w._undo_stack), len(w.document.elements)
picture_sizes = {}
for zoom in (0.5, 2.0):
    w.canvas.set_zoom(zoom)
    for kind in ('text', 'frame', 'barcode'):
        shown = w.document.drop_preview(kind, (0, 0))
        picture = w.canvas.drag_picture(kind)
        picture_sizes[(zoom, kind)] = (
            (picture.width(), picture.height()),
            (math.ceil(shown.width * zoom) + 4, math.ceil(shown.height * zoom) + 4))
check("the Qt drag picture is the element's box at the canvas's zoom, padded 2 a side",
      all(got == want for got, want in picture_sizes.values()), picture_sizes)
w.canvas.set_zoom(0.5)
drawn = w.canvas.drag_picture('frame').toImage()
inked = sum(1 for y in range(drawn.height()) for x in range(drawn.width())
            if drawn.pixelColor(x, y).alpha())
check("and the element is drawn on it", inked > 0, inked)
check("drawing it adds nothing to the design or its history",
      len(w._undo_stack) == undo_before_picture
      and len(w.document.elements) == count_before_picture)
w.canvas.set_fit(zpl_view.FIT_LABEL)

# z-order
w.unsaved_changes = False; w.on_new()
a = w.document.add_text_element('a'); bE = w.document.add_frame_element()
w.document.selected_element = a
check("can_raise for bottom element", w.document.can_raise() and not w.document.can_lower())
w.on_bring_to_front()
check("bring to front reorders", w.document.elements[-1] is a)
check("undo entry recorded for reorder", len(w._undo_stack) >= 1)

# --- selection and alignment ------------------------------------------------
def pair(label=(400, 400), first=(100, 100, 60, 40), second=(300, 250, 80, 20)):
    """A document holding two frames at known boxes, both selected."""
    d = Document(*label)
    made = []
    for x, y, wd, ht in (first, second):
        el = FrameElement(x, y, wd, ht)
        d.elements.append(el)
        made.append(el)
    d.select_many(made)
    return (d, *made)

d, one, two = pair()
check("a selection holds more than one element", len(d.selection) == 2)
check("the primary is the last one picked", d.selected_element is two)
check("selection bounds cover the pair",
      geometry.selection_bounds([one, two]) == (100, 100, 280, 170),
      geometry.selection_bounds([one, two]))
check("bounds of nothing is None, not a box at the origin",
      geometry.selection_bounds([]) is None)

d, one, two = pair()
check("align left takes both to the leftmost edge of the pair",
      d.align_selected('left') and (one.x, two.x) == (100, 100), (one.x, two.x))
check("and leaves the other axis where it was", (one.y, two.y) == (100, 250))
check("aligning what is already aligned moves nothing, so nothing is undone",
      not d.align_selected('left'))

d, one, two = pair()
d.align_selected('right')
check("align right takes both to the rightmost edge",
      (one.x + one.width, two.x + two.width) == (380, 380), (one.x, two.x))
d, one, two = pair()
d.align_selected('center')
check("centre horizontally puts both centres on the pair's centre",
      (one.x + one.width // 2, two.x + two.width // 2) == (240, 240),
      (one.x, two.x))
d, one, two = pair()
d.align_selected('top')
check("align top takes both to the topmost edge", (one.y, two.y) == (100, 100))
d, one, two = pair()
d.align_selected('bottom')
check("align bottom takes both to the bottom edge",
      (one.y + one.height, two.y + two.height) == (270, 270), (one.y, two.y))
d, one, two = pair()
d.align_selected('middle')
check("centre vertically puts both centres on the pair's centre",
      (one.y + one.height // 2, two.y + two.height // 2) == (185, 185),
      (one.y, two.y))

# one element has nothing to line up with but the label
d, one, two = pair()
d.selected_element = one
d.align_selected('right'); d.align_selected('bottom')
check("a single selection aligns to the label, not to itself",
      (one.x + one.width, one.y + one.height) == (400, 400), (one.x, one.y))
d.align_selected('center'); d.align_selected('middle')
check("and centres on the label", (one.x, one.y) == (170, 180), (one.x, one.y))
check("the other element stayed out of it", (two.x, two.y) == (300, 250))

d, one, two = pair(first=(50, 50, 600, 40))
d.selected_element = one
d.align_selected('right')
check("an element wider than the label lands at 0, not at a negative x",
      one.x == 0, one.x)
check("an unknown edge is refused rather than guessed at",
      not d.align_selected('sideways'))

# a group drags as one box, clamped as one box
d, one, two = pair()
geometry.move_selection(d, d.selection, -9999, -9999)
check("a group drag keeps the members' relative offsets",
      (two.x - one.x, two.y - one.y) == (200, 150), (one.x, one.y, two.x, two.y))
check("and stops with the whole group inside the label",
      (one.x, one.y) == (0, 0), (one.x, one.y))
geometry.move_selection(d, d.selection, 9999, 9999)
check("the far edge clamps the group too",
      (two.x + two.width, two.y + two.height) == (400, 400), (two.x, two.y))

# an arrow key nudges the selection one dot, or ten with Shift
d, one, two = pair()
check("a nudge reports that it moved something",
      geometry.nudge_selection(d, d.selection, 1, 0))
check("a nudge is one dot",
      [(el.x, el.y) for el in (one, two)] == [(101, 100), (301, 250)],
      [(el.x, el.y) for el in (one, two)])
geometry.nudge_selection(d, d.selection, 0, -1, big=True)
check("a Shift nudge is ten dots",
      [(el.x, el.y) for el in (one, two)] == [(101, 90), (301, 240)],
      [(el.x, el.y) for el in (one, two)])
d, one, two = pair(first=(3, 100, 60, 40))
geometry.nudge_selection(d, d.selection, -1, 0, big=True)
check("a Shift nudge into the edge stops the group there as one box",
      (one.x, two.x) == (0, 297), (one.x, two.x))
check("and one more nudge into the edge moves nothing, and says so",
      not geometry.nudge_selection(d, d.selection, -1, 0)
      and (one.x, two.x) == (0, 297), (one.x, two.x))
check("a nudge of nothing selected moves nothing",
      not geometry.nudge_selection(d, [], 1, 0))

# the rubber band's hit rule
d, one, two = pair()
caught = geometry.elements_in_box(d.elements, 90, 90, 170, 170)
check("a band catches what it overlaps", caught == [one], len(caught))
check("a band drawn in reverse catches the same",
      geometry.elements_in_box(d.elements, 170, 170, 90, 90) == [one])
check("a band of no area catches nothing",
      geometry.elements_in_box(d.elements, 90, 90, 90, 90) == [])
check("a band over both catches both, in z-order",
      geometry.elements_in_box(d.elements, 0, 0, 400, 400) == [one, two])

# the selection through the rest of the document
d, one, two = pair()
d.select(one, additive=True)
check("an additive pick of a selected element drops it", d.selection == [two])
d.select(one, additive=True)
check("and an additive pick of an unselected one adds it", d.selection == [two, one])
d.extend_selection([one, two])
check("an additive band adds without dropping what it passed over",
      d.selection == [two, one], len(d.selection))
d.select(two)
check("a plain pick of a member keeps the group, so it can be dragged",
      sorted(map(id, d.selection)) == sorted(map(id, [one, two])), len(d.selection))
check("and makes it the primary, so a right-click acts on what was pointed at",
      d.selected_element is two)
d.selected_element = one
check("assigning the singular name still replaces the whole selection",
      d.selection == [one])

d, one, two = pair()
snap = d.snapshot()
d.clear_selection()
d.restore(snap)
check("a snapshot brings the whole selection back, as the restored elements",
      len(d.selection) == 2 and all(el in d.elements for el in d.selection),
      len(d.selection))

d, one, two = pair()
check("delete takes the whole selection", d.remove_selected() and not d.elements)
check("and leaves nothing selected", not d.selection)

# --- groups -----------------------------------------------------------------
def quad():
    """Four frames in a column, none selected, so grouping can be tried on
    any subset and the z-order read back by position."""
    d = Document(400, 400)
    made = [FrameElement(20, 20 + i * 90, 60, 40) for i in range(4)]
    d.elements.extend(made)
    return (d, *made)

def order(d):
    return [d.elements.index(el) for el in d.selection]

check("an element belongs to no group until put in one",
      FrameElement(0, 0, 10, 10).group is None)

d, a, b, c, e = quad()
d.select_many([a, c])
check("two loose elements can be grouped", d.can_group())
check("group returns True when it did something", d.group_selected())
check("the members share one group id, one level deep",
      a.group is not None and a.group == c.group and len(a.group) == 1
      and b.group is None and e.group is None, (a.group, c.group))
check("grouping makes the members one run, where the topmost member was",
      d.elements == [b, a, c, e], [d.elements.index(x) for x in (a, b, c, e)])
check("exactly one group selected cannot be grouped again", not d.can_group())
check("but can be ungrouped", d.can_ungroup())
check("a lone element has nothing to group with",
      (d.select(b), not d.can_group())[1])

# every way into the selection widens a member to its group
d.select(a)
check("a plain click on a member selects the group, clicked member primary",
      set(d.selection) == {a, c} and d.selected_element is a, order(d))
d.select(c)
check("a click on another member keeps the group and moves the primary",
      set(d.selection) == {a, c} and d.selected_element is c, order(d))
d.select(c, additive=True)
check("a shift-click on a selected member drops the whole group", not d.selection)
d.select(b)
d.select(a, additive=True)
check("a shift-click on a member adds the whole group, clicked member primary",
      d.selection == [b, c, a], order(d))
d.select_many([c])
check("select_many of one member is the group", set(d.selection) == {a, c})
d.selected_element = a
check("assigning the singular name is the group too", set(d.selection) == {a, c})
d.clear_selection()
d.extend_selection([c])
check("extend_selection of one member is the group", set(d.selection) == {a, c})
caught = geometry.elements_in_box(d.elements, 0, 0, 100, 30)
d.select_many(caught)
check("a rubber band touching one member selects the group",
      caught == [a] and set(d.selection) == {a, c}, (len(caught), order(d)))

# the group is one unit for the z-order commands
d.select(a)
check("a group at the bottom cannot go lower", d.can_lower() and d.can_raise())
d.bring_forward()
check("bring forward moves the run past the next unit", d.elements == [b, e, a, c])
check("and now the group is on top", not d.can_raise())
d.send_to_back()
check("send to back moves the run to the bottom", d.elements == [a, c, b, e])
d.select(b); d.bring_forward()
check("a loose element steps over a group as a whole", d.elements == [a, c, e, b])
d.send_backward()
check("and back again", d.elements == [a, c, b, e])

# nest, ungroup, delete
d.select(a); d.select(e, additive=True)
check("a group plus a loose element can be grouped", d.can_group())
inner = a.group
d.group_selected()
check("grouping wraps the old group inside the new one",
      a.group == c.group == (a.group[0], inner[0]) and e.group == (a.group[0],)
      and b.group is None, [x.group for x in d.elements])
check("the new run is contiguous, where the topmost member was",
      d.elements == [b, a, c, e], [d.elements.index(x) for x in (a, b, c, e)])
check("a click on any member selects the whole nest",
      (d.select(e), set(d.selection) == {a, c, e})[1])
d.select(b); d.select(a, additive=True)
check("ungroup returns True and peels the outermost level only",
      d.ungroup_selected() and a.group == c.group == inner and e.group is None
      and b.group is None, [x.group for x in d.elements])
check("ungroup leaves the selection as it was", set(d.selection) == {a, b, c, e})
check("what was inside is a group of its own now",
      (d.select_many([a]), set(d.selection) == {a, c})[1])
d.select(b); d.select(a, additive=True)
check("a second ungroup clears the rest",
      d.ungroup_selected() and all(x.group is None for x in d.elements))
check("nothing grouped cannot be ungrouped", not d.can_ungroup())
d.select_many([a, c]); d.group_selected(); d.select(a)
check("delete takes the whole group", d.remove_selected() and d.elements == [b, e])

# align treats a group as one rigid box
d, a, b, c, e = quad()
a.x, c.x = 50, 120
d.select_many([a, c]); d.group_selected()
d.select(a); d.select(e, additive=True)
shape = (c.x - a.x, c.y - a.y)
check("align left moves the group as one, keeping its shape",
      d.align_selected('left') and (c.x - a.x, c.y - a.y) == shape and a.x == e.x == 20,
      (a.x, c.x, e.x))
d.select_many([a])
d.align_selected('right')
check("a lone group aligns against the label",
      c.x + c.width == 400 and (c.x - a.x, c.y - a.y) == shape, (a.x, c.x))
check("units_of gives z-order groups and loners",
      [len(u) for u in geometry.units_of(d.elements)] == [1, 2, 1] or
      [len(u) for u in geometry.units_of(d.elements)] == [2, 1, 1],
      [len(u) for u in geometry.units_of(d.elements)])

# undo carries the tag, as a scalar copied with the element
d, a, b, c, e = quad()
snap = d.snapshot()
d.select_many([a, c]); d.group_selected()
d.restore(snap)
check("restoring a snapshot from before the group undoes it",
      all(x.group is None for x in d.elements))
w.unsaved_changes = False; w.on_new()
ga = w.document.add_text_element('ga'); gb = w.document.add_frame_element()
w.document.select_many([ga, gb])
depth = len(w._undo_stack)
w.on_group()
check("Group in the window records an undo entry",
      ga.group is not None and len(w._undo_stack) == depth + 1)
w.on_undo()
check("and undo takes the group away", all(x.group is None for x in w.document.elements))
w.on_redo()
check("and redo brings it back, as one group",
      len({x.group for x in w.document.elements}) == 1
      and w.document.elements[0].group is not None)
w.on_ungroup()
check("Ungroup in the window is undoable too",
      all(x.group is None for x in w.document.elements) and len(w._undo_stack) == depth + 2)

# round trip: markers before each member, numbered 1.. by first appearance,
# a singleton not written, a hidden member still hidden
d = Document(400, 400)
t1 = d.add_text_element('one'); t2 = d.add_text_element('two')
f1 = d.add_frame_element(); f2 = d.add_frame_element(); lone = d.add_text_element('lone')
d.select_many([f1, f2]); d.group_selected()
d.select_many([t1, t2]); d.group_selected()
lone.group = (99,)
t2.print_enabled = False
out = d.to_zpl()
markers = re.findall(r'\^FXDESIGNER_GROUP:([\d,]+)', out)
check("a marker precedes each member, numbered from 1 in file order",
      markers == ['1', '1', '2', '2'], markers)
check("a group of one is not written", '^FXDESIGNER_GROUP:99' not in out)
check("the marker sits ahead of a hidden member's payload line",
      re.search(r'\^FXDESIGNER_GROUP:1\n\^FXDESIGNER_NOPRINT:', out) is not None)
back, _ = zpl_parser.parse_zpl(out)
tags = [(el.group, el.print_enabled) for el in back.elements]
check("groups survive a round trip, and so does the hidden member",
      tags == [((1,), True), ((1,), False), ((2,), True), ((2,), True), (None, True)],
      tags)
check("the round trip is stable", zpl_parser.parse_zpl(out)[0].to_zpl() == out)

# markers ahead of a field the model cannot hold are used up by it
leak = ("^XA^PW400^LL400\n^FXDESIGNER_GROUP:7\n^FXDESIGNER_NOPRINT\n"
        "^FO10,10^B4N,6,200^FDdata^FS\n^FO20,20^A0N,30,30^FDafter^FS\n^XZ")
back, _ = zpl_parser.parse_zpl(leak)
check("neither marker leaks onto the next supported field",
      len(back.elements) == 1 and back.elements[0].group is None
      and back.elements[0].print_enabled, [(e.group, e.print_enabled) for e in back.elements])
check("a marker with no number is ignored",
      zpl_parser.parse_zpl("^XA^FXDESIGNER_GROUP:x\n^FO1,1^GB10,10,1^FS^XZ")[0].elements[0].group is None)

# --- nested groups ----------------------------------------------------------
def nest():
    """Four frames; a and c grouped, then that pair grouped with e. Returns
    the document, the four, and the (outer, inner) ids."""
    d, a, b, c, e = quad()
    d.select_many([a, c]); d.group_selected()
    d.select_many([a, e]); d.group_selected()
    return d, a, b, c, e, a.group

d, a, b, c, e, (outer, inner) = nest()
check("paths run from the outermost group in",
      a.group == c.group == (outer, inner) and e.group == (outer,), [x.group for x in d.elements])
check("a fresh id is above every id at every depth",
      d._fresh_group_id() > max(outer, inner))
check("units go by the outermost group",
      [len(u) for u in geometry.units_of(d.elements)] == [1, 3] or
      [len(u) for u in geometry.units_of(d.elements)] == [3, 1],
      [len(u) for u in geometry.units_of(d.elements)])
check("the nest cannot be grouped on its own", (d.select(a), not d.can_group())[1])
check("the members of a nested pair cannot be sub-grouped in place",
      (d.select(a, direct=True), d.select(c, additive=True, direct=True),
       not d.can_group())[2])

# the nest in the file: outer id first, numbered by first appearance
d, a, b, c, e, (outer, inner) = nest()
c.print_enabled = False
out = d.to_zpl()
markers = re.findall(r'\^FXDESIGNER_GROUP:([\d,]+)', out)
check("a nested member writes its whole path, outermost first",
      markers == ['1,2', '1,2', '1'], markers)
check("the marker of a hidden nested member sits ahead of its payload line",
      re.search(r'\^FXDESIGNER_GROUP:1,2\n\^FXDESIGNER_NOPRINT:', out) is not None)
back, _ = zpl_parser.parse_zpl(out)
check("the nest survives a round trip",
      [x.group for x in back.elements] == [None, (1, 2), (1, 2), (1,)]
      and back.elements[2].print_enabled is False, [x.group for x in back.elements])
check("and the round trip is stable", zpl_parser.parse_zpl(out)[0].to_zpl() == out)
check("a file from before nesting reads as a path of one",
      zpl_parser.parse_zpl("^XA^FXDESIGNER_GROUP:3\n^FO1,1^GB10,10,1^FS^XZ")[0].elements[0].group == (3,))
for bad in ('1,x', '1,,2', ',1'):
    check(f"a marker of {bad!r} is ignored as a whole",
          zpl_parser.parse_zpl(f"^XA^FXDESIGNER_GROUP:{bad}\n^FO1,1^GB10,10,1^FS^XZ")[0].elements[0].group is None)

# a level with one member is not a group: a direct delete dissolves it, and
# one a file hands over is not written
d, a, b, c, e, (outer, inner) = nest()
d.select(c, direct=True); d.remove_selected()
check("deleting one of an inner pair directly dissolves that level",
      a.group == (outer,) and e.group == (outer,), [x.group for x in d.elements])
a.group = (outer, inner)
out = d.to_zpl()
markers = re.findall(r'\^FXDESIGNER_GROUP:([\d,]+)', out)
check("an inner level left with one member is dropped from the path",
      markers == ['1', '1'], markers)
check("and that round trip is stable too", zpl_parser.parse_zpl(out)[0].to_zpl() == out)

# a hand-edited file that puts one id at two depths neither raises nor drifts
odd = ("^XA^PW400^LL400\n^FXDESIGNER_GROUP:1,2\n^FO10,10^GB20,20,1^FS\n"
       "^FXDESIGNER_GROUP:2\n^FO50,50^GB20,20,1^FS\n^XZ")
back, _ = zpl_parser.parse_zpl(odd)
once = back.to_zpl()
check("an inconsistent file loads as written",
      [x.group for x in back.elements] == [(1, 2), (2,)])
check("and saves the same way twice", zpl_parser.parse_zpl(once)[0].to_zpl() == once)

# --- direct picks: Ctrl-click reaches one element inside a group ------------
d, a, b, c, e, (outer, inner) = nest()
d.select(a)
d.select(c, direct=True)
check("a direct pick narrows a selected group to the one element",
      d.selection == [c])
d.select(c)
check("a plain pick of a directly picked element keeps the pick", d.selection == [c])
d.select(a)
check("a plain pick of another member widens back to the group",
      set(d.selection) == {a, c, e} and d.selected_element is a)
d.select(c, additive=True, direct=True)
check("an additive direct pick of a selected member drops exactly it",
      set(d.selection) == {a, e}, order(d))
d.select(c, additive=True, direct=True)
check("and adds exactly it back, as the primary",
      set(d.selection) == {a, c, e} and d.selected_element is c)
d.select(b, direct=True)
d.select(c, additive=True, direct=True)
check("a partial pick built directly stays partial", d.selection == [b, c])
d.select(c, additive=True)
check("a widening drop from a partial pick drops the whole group's members that are in it",
      d.selection == [b])
d.select_many([c], direct=True)
check("select_many direct is exactly these", d.selection == [c])
d.extend_selection([a], direct=True)
check("extend_selection direct adds exactly these", d.selection == [c, a])
d.select_many([c])
check("select_many without direct still widens", set(d.selection) == {a, c, e})
d.select(c, direct=True)
at = d.elements.index(c)
d.restore(d.snapshot())
check("a snapshot keeps a direct pick direct",
      d.selection == [d.elements[at]] and d.elements[at].group == (outer, inner))

# what a direct pick can do on its own
d, a, b, c, e, (outer, inner) = nest()
d.select(c, direct=True)
before = (a.x, a.y, e.x, e.y)
geometry.move_selection(d, d.selection, 5, 7)
check("a drag moves the directly picked member alone",
      (a.x, a.y, e.x, e.y) == before and (c.x, c.y) == (25, 27 + 180), (c.x, c.y))
b.x, c.x = 40, 100
d.select(b); d.select(c, additive=True, direct=True)
d.align_selected('left')
check("align treats the directly picked member as a unit of its own",
      (b.x, c.x, a.x, e.x) == (40, 40, 20, 20), (b.x, c.x, a.x, e.x))
d.select(c, direct=True)
check("a direct member's group still is what the z-order moves",
      d.elements == [b, a, c, e] and d.can_lower() and d.send_to_back()
      and d.elements == [a, c, e, b], [d.elements.index(x) for x in (a, b, c, e)])
d.select(c, direct=True)
check("ungroup from a direct member peels the whole outer group",
      d.ungroup_selected() and a.group == c.group == (inner,) and e.group is None)
d.select(c, direct=True); d.select(b, additive=True, direct=True)
check("group with a direct member wraps its whole group",
      d.group_selected() and a.group == c.group and len(a.group) == 2 and b.group == (a.group[0],)
      and set(d.selection) == {a, b, c} and d.selected_element is b,
      ([x.group for x in d.elements], order(d)))
d.select(c, direct=True)
check("delete of a direct member takes it alone",
      d.remove_selected() and c not in d.elements and a in d.elements and b in d.elements)

# outlines: one box per whole selected group, nested boxes inside their parent
d, a, b, c, e, (outer, inner) = nest()
d.select(a)
boxes = d.group_outlines()
ib = geometry.selection_bounds([a, c]); ob = geometry.selection_bounds([a, c, e])
check("a selected nest draws its outer box and its inner box, outer first",
      boxes == [(ob[0] - 4, ob[1] - 4, ob[2] + 8, ob[3] + 8),
                (ib[0] - 2, ib[1] - 2, ib[2] + 4, ib[3] + 4)], boxes)
d.select(c, direct=True)
check("a direct pick of one member draws no group box", d.group_outlines() == [])
d.select(a, direct=True); d.select(c, additive=True, direct=True)
check("a direct pick of every member of the inner pair draws its box alone, at the plain pad",
      d.group_outlines() == [(ib[0] - 2, ib[1] - 2, ib[2] + 4, ib[3] + 4)], d.group_outlines())
d, a, b, c, e = quad()
d.select_many([a, c]); d.group_selected()
pb = geometry.selection_bounds([a, c])
check("a plain pair draws the box it always did",
      d.group_outlines() == [(pb[0] - 2, pb[1] - 2, pb[2] + 4, pb[3] + 4)])
d.elements.remove(c); d.select(a)
check("a group of one draws nothing", a.group is not None and d.group_outlines() == [])

# --- remove from group ------------------------------------------------------
d, a, b, c, e = quad()
d.select_many([a, c]); d.group_selected()             # run [b, a, c, e]
d.select(a, direct=True)
check("a directly picked member can be removed from its group", d.can_remove_from_group())
check("a plain click on the group cannot", (d.select(c), not d.can_remove_from_group())[1])
check("nor a group plus a loose element",
      (d.select(b, additive=True), not d.can_remove_from_group())[1])
check("Ungroup and Remove are never both offered on a plain click",
      (d.select(c), d.can_ungroup() and not d.can_remove_from_group())[1])
d.select(a, direct=True); d.select(b, additive=True, direct=True)
check("a direct member plus a loose element can", d.can_remove_from_group())
d.clear_selection()
check("nothing selected cannot, and nothing happens",
      not d.can_remove_from_group() and not d.remove_from_group())
d.select(b)
check("a loose element alone cannot", not d.can_remove_from_group())
d.select(a, direct=True)
check("remove lifts the member to just above the group it left, selection kept",
      d.remove_from_group() and d.elements == [b, c, a, e] and d.selection == [a],
      ([d.elements.index(x) for x in (a, b, c, e)], order(d)))
check("a pair loses its group when one member leaves", a.group is None and c.group is None)

d, a, b, c, e = quad()
d.select_many([a, b, c]); d.group_selected()          # [a, b, c, e]
d.select(b, direct=True); d.remove_from_group()
check("the middle member lifted lands above the last, the others keep the group",
      d.elements == [a, c, b, e] and b.group is None and a.group == c.group and a.group,
      [d.elements.index(x) for x in (a, b, c, e)])

d, P, X, Q, Y = quad()
d.select_many([P, X, Q, Y]); d.group_selected()
d.select(X, direct=True); d.select(Y, additive=True, direct=True); d.remove_from_group()
check("two members lifted at once keep their order, above the rest",
      d.elements == [P, Q, X, Y] and X.group is None and Y.group is None and P.group == Q.group,
      [d.elements.index(x) for x in (P, X, Q, Y)])

d, a, b, c, e, (outer, inner) = nest()                # [b, a, c, e]
d.select(a, direct=True); d.remove_from_group()
check("lifting a member out of the inner pair re-parents it and dissolves the pair",
      a.group == (outer,) and c.group == (outer,) and e.group == (outer,)
      and d.elements == [b, c, a, e], ([x.group for x in d.elements]))
d, a, b, c, e, (outer, inner) = nest()
d.select(e, direct=True); d.remove_from_group()
check("lifting the loose member out of the nest leaves both ids on the pair",
      e.group is None and a.group == c.group == (outer, inner) and d.elements == [b, a, c, e])
d, a, b, c, e, (outer, inner) = nest()
d.select(a, direct=True); d.select(c, additive=True, direct=True)
check("every member of the inner pair picked directly is the pair, which can be lifted",
      d.can_remove_from_group())
d.remove_from_group()
check("lifting the pair takes it out of the nest whole, keeping its own id",
      a.group == c.group == (inner,) and e.group is None and d.elements == [b, e, a, c],
      ([x.group for x in d.elements], [d.elements.index(x) for x in (a, b, c, e)]))

d = Document(400, 400)
t1, t2, t3, t4 = [FrameElement(20, 20 + i * 90, 60, 40) for i in range(4)]
d.elements.extend([t1, t2, t3, t4])
d.select_many([t1, t2]); d.group_selected(); A = t1.group[0]
d.select_many([t1, t3]); d.group_selected(); B = t1.group[0]
d.select_many([t1, t4]); d.group_selected(); C = t1.group[0]
d.select(t1, direct=True); d.select(t2, additive=True, direct=True); d.remove_from_group()
check("a middle group lifted out of a three-level nest keeps its inner id",
      t1.group == t2.group == (C, A) and t3.group == (C,) and t4.group == (C,),
      [x.group for x in d.elements])

w.unsaved_changes = False; w.on_new()
ra = w.document.add_text_element('ra'); rb = w.document.add_frame_element()
w.document.select_many([ra, rb]); w.on_group()
w.document.select(ra, direct=True)
depth = len(w._undo_stack)
w.on_remove_from_group()
check("Remove from Group in the window records one undo entry",
      len(w._undo_stack) == depth + 1 and ra.group is None and rb.group is None
      and w.document.elements == [rb, ra])
w.on_undo()
check("and undo restores the group and the order",
      [x.group for x in w.document.elements] == [(1,), (1,)]
      and w.document.elements[0].element_type == 'text')
w.document.select_many([ra])
w.on_remove_from_group()
check("Remove from Group does nothing, and records nothing, on a group picked whole",
      len(w._undo_stack) == depth and all(x.group for x in w.document.elements))

# --- select all, deselect all, invert ---------------------------------------
d, a, b, c, e, (outer, inner) = nest()                # [b, a, c, e]; a,c,e nested
check("select all selects everything, the topmost element primary",
      d.select_all() and set(d.selection) == {a, b, c, e} and d.selected_element is e)
check("and says so only when it changed something", not d.select_all())
d.clear_selection()
check("clear_selection is deselect all", not d.selection)
check("invert of nothing is everything", d.invert_selection() and len(d.selection) == 4)
check("invert of everything is nothing", d.invert_selection() and not d.selection)
d.select(b)
d.invert_selection()
check("invert is the complement", set(d.selection) == {a, c, e}, order(d))
d.select(a, direct=True)
d.invert_selection()
check("invert of a member picked directly brings its whole group back with the rest",
      set(d.selection) == {a, b, c, e}, order(d))
empty = Document(400, 400)
check("on an empty document none of the three does anything",
      not empty.select_all() and not empty.invert_selection() and not empty.selection)

w.unsaved_changes = False; w.on_new()
w.document.add_text_element('sa'); w.document.add_frame_element()
depth = len(w._undo_stack)
w.on_select_all()
check("Select All in the window selects everything and records no undo entry",
      len(w.document.selection) == 2 and len(w._undo_stack) == depth)
w.on_invert_selection()
check("Invert Selection records none either",
      not w.document.selection and len(w._undo_stack) == depth)
w.on_select_all(); w.on_deselect_all()
check("nor does Deselect All", not w.document.selection and len(w._undo_stack) == depth)

# --- the resize target ------------------------------------------------------
def box_of(element):
    return (element.x, element.y, element.width, element.height)

d, a, b, c, e, (outer, inner) = nest()
d.select(b)
check("one element is its own resize target", d.resize_target() is b)
d.select(a, direct=True)
check("a directly picked member is the target, not its group", d.resize_target() is a)
d.select_many([a])
t = d.resize_target()
check("a click-selected nest resizes as the outer group",
      isinstance(t, geometry.GroupBox) and t.members == [a, c, e]
      and (t.x, t.y, t.width, t.height) == geometry.selection_bounds([a, c, e]))
check("handles of a group come from its joint box",
      geometry.handles(t)['br'] == (t.x + t.width, t.y + t.height))
d.select(a, direct=True); d.select(c, additive=True, direct=True)
t = d.resize_target()
check("every member of the inner pair picked directly resizes the pair",
      isinstance(t, geometry.GroupBox) and t.members == [a, c])
d.select(a, direct=True); d.select(e, additive=True, direct=True)
check("a partial pick has no target", d.resize_target() is None)
d.clear_selection()
check("nothing selected has none", d.resize_target() is None)
d2, p, q, r, s_ = quad(); d2.select_many([p, q])
check("two loose elements have none", d2.resize_target() is None)

# --- resizing a group -------------------------------------------------------
def frame_pair():
    """Two frames whose joint box is (40, 40, 180, 140), grouped and selected."""
    d = Document(400, 400)
    f1, f2 = FrameElement(40, 40, 60, 40), FrameElement(140, 120, 80, 60)
    d.elements.extend([f1, f2])
    d.select_many([f1, f2]); d.group_selected(); d.select(f1)
    return d, f1, f2

for handle, dx, dy, expect in (
        ('br', 20, 10, (40, 40, 200, 150)), ('tl', 20, 10, (60, 50, 160, 130)),
        ('tr', 20, 10, (40, 50, 200, 130)), ('bl', 20, 10, (60, 40, 160, 150)),
        ('tm', 0, 10, (40, 50, 180, 130)), ('bm', 0, 10, (40, 40, 180, 150)),
        ('ml', 20, 0, (60, 40, 160, 140)), ('mr', 20, 0, (40, 40, 200, 140))):
    d, f1, f2 = frame_pair()
    geometry.resize_by_handle(d, d.resize_target(), handle, dx, dy)
    got = geometry.selection_bounds([f1, f2])
    ex, ey, ew, eh = expect
    fixed_ok = ((got[0] == ex) if handle[1] != 'l' else True) and \
               ((got[1] == ey) if handle[0] != 't' else True) and \
               ((got[0] + got[2] == ex + ew) if handle[1] == 'l' else True) and \
               ((got[1] + got[3] == ey + eh) if handle[0] == 't' else True)
    moving_ok = abs(got[2] - ew) <= 1 and abs(got[3] - eh) <= 1
    check(f"resizing a group by {handle} keeps the fixed edges and moves the others",
          fixed_ok and moving_ok, (got, expect))

d, f1, f2 = frame_pair()
geometry.resize_by_handle(d, d.resize_target(), 'br', 180, 140)   # exactly x2
check("members scale about the anchor, positions and sizes alike",
      (f1.x, f1.y, f1.width, f1.height) == (40, 40, 120, 80)
      and (f2.x, f2.y, f2.width, f2.height) == (240, 200, 160, 120),
      (box_of(f1), box_of(f2)))
d, f1, f2 = frame_pair()
geometry.resize_by_handle(d, d.resize_target(), 'mr', 180, 0)
check("a side handle leaves the other axis alone",
      (f2.y, f2.height, f1.height) == (120, 60, 40) and f2.width == 160)

def text_and_frame(orientation='N'):
    d = Document(812, 1218, dpi=203)
    t = d.add_text_element('Scale me'); t.font_path = FONT
    t.orientation = orientation; d.sync_text_width(t)
    t.x, t.y = 100, 100
    f = FrameElement(100, 300, 200, 100); d.elements.append(f)
    d.select_many([t, f]); d.group_selected(); d.select(t)
    return d, t, f

d, t, f = text_and_frame()
fh, fw, box = t.font_height, t.font_width, geometry.selection_bounds([t, f])
geometry.resize_by_handle(d, d.resize_target(), 'br', box[2], box[3] // 2)   # x2 across, x1.5 down
check("a text member's font scales, height with the stack and width with the run",
      t.font_height == round(fh * 1.5) and t.font_width == fw * 2, (fh, fw, t.font_height, t.font_width))
check("and its box comes back from the metrics",
      t.width == t.printed_width(d.font_path, d.display_text(t)) and t.height == t.font_height)
got = geometry.selection_bounds([t, f])
check("the anchored corner of a snapping group is exact", (got[0], got[1]) == (box[0], box[1]), (got, box))

d, t, f = text_and_frame('R')
fh, fw, box = t.font_height, t.font_width, geometry.selection_bounds([t, f])
geometry.resize_by_handle(d, d.resize_target(), 'mr', box[2], 0)             # x2 across only
check("a rotated text member's font height follows the run across the label",
      t.font_height == fh * 2 and t.font_width == fw, (fh, fw, t.font_height, t.font_width))
check("and its box stays transposed", t.width == t.font_height)

def barcode_and_frame(orientation='N'):
    d = Document(812, 1218, dpi=203)
    bc = d.add_barcode_element(); bc.orientation = orientation
    bc.font = ('0', 20, 10); bc.sync_box()
    f = FrameElement(50, 600, 200, 100); d.elements.append(f)
    d.select_many([bc, f]); d.group_selected(); d.select(bc)
    return d, bc, f

d, bc, f = barcode_and_frame()
mw, bh, font, box = bc.module_width, bc.bar_height, bc.font, geometry.selection_bounds([bc, f])
geometry.resize_by_handle(d, d.resize_target(), 'br', box[2], box[3])       # x2 both
check("a barcode member's modules and bars scale, and its font with them",
      bc.module_width == mw * 2 and bc.bar_height == bh * 2
      and bc.font == (font[0], font[1] * 2, font[2] * 2), (mw, bh, font, bc.module_width, bc.bar_height, bc.font))
check("and its box is what those print", bc.width == bc.printed_width()
      and bc.height == bc.bar_height + bc.text_height())
d, bc, f = barcode_and_frame('R')
mw, bh, box = bc.module_width, bc.bar_height, geometry.selection_bounds([bc, f])
geometry.resize_by_handle(d, d.resize_target(), 'mr', box[2], 0)
check("a rotated barcode's bars follow the run across the label, its modules the stack",
      bc.bar_height == bh * 2 and bc.module_width == mw, (mw, bh, bc.module_width, bc.bar_height))

d = Document(812, 1218, dpi=203)
blk = d.add_text_element('one two three four five six seven eight nine ten eleven twelve')
blk.font_path = FONT; blk.block = zpl_model.FieldBlock(300, 4); blk.block.line_spacing = 4; blk.block.indent = 10
d.sync_text_width(blk)
f = FrameElement(50, 300, 200, 100); d.elements.append(f)
d.select_many([blk, f]); d.group_selected(); d.select(blk)
box = geometry.selection_bounds([blk, f])
geometry.resize_by_handle(d, d.resize_target(), 'br', box[2], box[3])       # x2 both
check("a block member's wrap width, spacing and indent scale and its line count does not",
      blk.block.width == 600 and blk.block.line_spacing == 8 and blk.block.indent == 20
      and blk.block.max_lines == 4, (blk.block.width, blk.block.line_spacing, blk.block.indent, blk.block.max_lines))

d, f1, f2 = frame_pair()
f1.thickness = 10; f2.thickness = 25
geometry.resize_by_handle(d, d.resize_target(), 'br', 180, 70)              # x2 across, x1.5 down
check("a frame's thickness scales by the smaller factor and stays within its box",
      f1.thickness == 15 and f2.thickness <= f2.max_thickness(), (f1.thickness, f2.thickness, f2.max_thickness()))

d = Document(812, 1218, dpi=203)
im = ImageElement(20, 20, 60, 60, _pil_image=Image.new('RGB', (60, 60), (128, 128, 128)))
d.elements.append(im); f = FrameElement(200, 200, 100, 100); d.elements.append(f)
d.select_many([im, f]); d.group_selected(); d.select(im)
im.get_print_render(lambda rgba: rgba)
geometry.resize_by_handle(d, d.resize_target(), 'br', 280, 280)             # x2
check("an image member's box scales and its bitmap re-dithers at the new size",
      (im.width, im.height) == (120, 120) and im.get_print_render(lambda rgba: rgba).size == (120, 120)
      and im._pil_image.size == (60, 60), (im.width, im.height))

d, t, f = text_and_frame()
t.typeset = t.baseline(); box = geometry.selection_bounds([t, f]); was = t.typeset
geometry.resize_by_handle(d, d.resize_target(), 'bm', 0, box[3])            # x2 down
check("a ^FT baseline offset scales down the label",
      t.typeset == t.baseline() and abs(t.typeset - 2 * was) <= 1, (was, t.typeset))

d, a, b, c, e, (outer, inner) = nest()
d.select(a); was = box_of(c)
geometry.resize_by_handle(d, d.resize_target(), 'br', 100, 100)
check("resizing a nest scales the members of the inner group too", box_of(c) != was)

d, f1, f2 = frame_pair()
geometry.resize_by_handle(d, d.resize_target(), 'br', -5000, -5000)
got = geometry.selection_bounds([f1, f2])
check("a group cannot be dragged below the minimum size",
      got[2] >= geometry.MIN_SIZE and got[3] >= geometry.MIN_SIZE
      and all(el.width >= 1 and el.height >= 1 for el in (f1, f2)), got)
d, f1, f2 = frame_pair()
geometry.resize_by_handle(d, d.resize_target(), 'br', 99999, 99999)
got = geometry.selection_bounds([f1, f2])
check("nor past the label", got[0] + got[2] <= 400 and got[1] + got[3] <= 400 and got[0] >= 0, got)
d, f1, f2 = frame_pair()
geometry.resize_by_handle(d, d.resize_target(), 'ml', -500, 0)
got = geometry.selection_bounds([f1, f2])
check("a left handle dragged past the edge keeps the right edge where it was",
      got[0] == 0 and got[0] + got[2] == 220, got)
d = Document(812, 1218, dpi=203)
tiny = d.add_text_element('tiny'); tiny.font_path = FONT; tiny.font_height = 12; tiny.font_width = 12
d.sync_text_width(tiny); tiny.x, tiny.y = 100, 100
f = FrameElement(100, 200, 200, 100); d.elements.append(f)
d.select_many([tiny, f]); d.group_selected(); d.select(tiny)
geometry.resize_by_handle(d, d.resize_target(), 'br', -100, -100)
check("a group holding a 12-dot text still shrinks", tiny.font_height < 12 and f.height < 100,
      (tiny.font_height, f.height))

# paint every element type without exceptions
w.unsaved_changes = False; w.on_new()
w.document.add_text_element('paint me')
w.document.add_frame_element()
w.document.add_barcode_element()
img_src = Image.new('RGB', (60, 60), (128, 128, 128))
w.document.elements.append(ImageElement(20, 20, 60, 60, _pil_image=img_src))
w.document.selected_element = w.document.elements[0]
canvas = w.canvas; canvas.resize(600, 900)
target = QImage(600, 900, QImage.Format_ARGB32); target.fill(Qt.white)
canvas.render(target)
check("all element types paint, with a selection and handles", True)

# the group outline and the rubber band are their own paint paths
w.document.select_many(w.document.elements[:2])
canvas.band_origin, canvas.band_now = (10, 10), (300, 400)
canvas.render(target)
canvas.band_origin = canvas.band_now = None
w.document.selected_element = w.document.elements[0]
check("a group selection and a rubber band paint too", True)

# an unprintable element still paints (dimmed) and stays hittable
w.document.elements[0].print_enabled = False
canvas.render(target)
hit = w.document.element_at(w.document.elements[0].x + 2, w.document.elements[0].y + 2)
check("a non-printing element is still selectable", hit is not None)

# --- resize rules -----------------------------------------------------------
w.unsaved_changes = False; w.on_new()
el = w.document.add_frame_element()
w.document.selected_element = el
geometry.resize_by_handle(w.document, el, 'br', -5000, -5000)
check("resize keeps a 20x20 minimum", el.width >= 20 and el.height >= 20, (el.width, el.height))
check("frame thickness clamped to half the shorter side, rounded up",
      el.thickness <= max(1, (min(el.width, el.height) + 1) // 2), el.thickness)

# --- size limits: ZPL's own ranges, held on each element class ---------------
from zplcore import properties as _lim_props, symbology as _lim_sym
from zplcore.model import (CircleElement as _LimCircle, EllipseElement as _LimEllipse,
                           DiagonalLineElement as _LimDiagonal, FieldBlock as _LimBlock)
_lim_rows = {prop.key: prop for prop in _lim_props.SHARED}
_lim_frame = FrameElement(10, 10, 400, 3, 3)
_lim_text = TextElement(10, 10, "x")
check("a frame's Width and Height rows are ^GB's 1-32000",
      _lim_rows['width'].limits(None, [_lim_frame]) == (1, 32000)
      and _lim_rows['height'].limits(None, [_lim_frame]) == (1, 32000),
      (_lim_rows['width'].limits(None, [_lim_frame]), _lim_rows['height'].limits(None, [_lim_frame])))
check("the font rows reach ^A's 32000 and keep the minimum of 8",
      _lim_rows['font_height'].limits(None, [_lim_text]) == (8, 32000)
      and _lim_rows['font_width'].limits(None, [_lim_text]) == (8, 32000))
check("a linear barcode's Bar Height is 1-32000, as ^BC's is",
      _lim_sym.BARCODE_FEATURES['code128']['height'] == (1, 32000)
      and _lim_sym.BARCODE_FEATURES['pdf417']['height'] == (1, 9999))
check("a field block's rows reach ^FB's own limits",
      (_LimBlock.MAX_WIDTH, _LimBlock.MAX_LINES, _LimBlock.MIN_SPACING,
       _LimBlock.MAX_SPACING, _LimBlock.MAX_INDENT) == (32000, 9999, -9999, 9999, 9999))
check("an odd shorter side can be filled: half of it rounded up",
      FrameElement.thickness_limit(400, 3) == 2 and _LimCircle.thickness_limit(5) == 3
      and _LimEllipse.thickness_limit(9, 40) == 5 and _LimDiagonal.thickness_limit(7) == 7
      and FrameElement.thickness_limit(400, 4) == 2)

# A solid 3 dot rule from another program stays solid through a resize
_lim_doc = zpl_parser.parse_zpl("^XA^FO20,40^GB400,3,3^FS^XZ")[0]
_lim_rule = _lim_doc.elements[0]
geometry.resize_by_handle(_lim_doc, _lim_rule, 'mr', 50, 0)
check("^GB400,3,3 resized by a handle still writes a thickness that fills it",
      _lim_rule.width == 450 and _lim_rule.height == 3
      and 2 * _lim_rule.thickness >= _lim_rule.height
      and "^GB450,3," in _lim_doc.to_zpl(), (_lim_rule.width, _lim_rule.height,
                                             _lim_rule.thickness))
_lim_tall = _lim_rule.height
geometry.resize_by_handle(_lim_doc, _lim_rule, 'bm', 0, 5)
_lim_grown = _lim_rule.height
geometry.resize_by_handle(_lim_doc, _lim_rule, 'bm', 0, -50)
check("a thin rule's bottom handle grows it from where it was, and never "
      "shrinks it below that, rather than jumping to 20",
      _lim_tall == 3 and _lim_grown == 8 and _lim_rule.height == 8,
      (_lim_tall, _lim_grown, _lim_rule.height))
te = w.document.add_text_element('snap'); te.font_path = FONT
w.document.sync_text_width(te); w.document.selected_element = te
geometry.resize_by_handle(w.document, te, 'br', 120, 20)
check("text box snaps to its printed width",
      te.width == te.printed_width(w.document.font_path), (te.width, te.printed_width(None)))
check("text height follows font height", te.height == te.font_height)

big = w.document.add_barcode_element(); w.document.selected_element = big
geometry.resize_by_handle(w.document, big, 'br', 99999, 99999)
check("resize clamps to the label",
      big.x + big.width <= w.document.label_width and big.y + big.height <= w.document.label_height)

# A drag arrives as a stream of small deltas, and a resize snaps the box back to
# what it will print. Measured from the previous event, every delta smaller than
# that snap is discarded and a slow drag moves nothing at all - which is what a
# pointer produces and what a single scripted resize can never show. So the same
# distance is dragged both ways and the two must land in the same place.
def drag_slowly(document, element, handle, dx, dy, steps=20):
    """The same gesture a pointer makes: one press, then many small motions."""
    origin = geometry.resize_origin(element)
    for step in range(1, steps + 1):
        geometry.resize_by_handle(document, element, handle,
                                  dx * step // steps, dy * step // steps,
                                  origin=origin)

def dragged_both_ways(build, handle, dx, dy):
    """The same drag delivered both ways, on two copies of the one element."""
    slow_doc, slow_el = build()
    drag_slowly(slow_doc, slow_el, handle, dx, dy)
    fast_doc, fast_el = build()
    geometry.resize_by_handle(fast_doc, fast_el, handle, dx, dy)
    return (slow_el, fast_el)

def plain_text():
    document = Document(812, 1218, dpi=203)
    element = document.add_text_element('Stretch')
    element.font_path = FONT
    document.sync_text_width(element)
    return document, element

def wrapped_text():
    document = Document(812, 1218, dpi=203)
    element = document.add_text_element(
        'one two three four five six seven eight nine ten eleven twelve')
    element.font_path = FONT
    # Long enough at this width to fill the allowance, so the block is showing
    # every line it is allowed and a drag upward has one to cut.
    element.block = zpl_model.FieldBlock(300, 4)
    document.sync_text_width(element)
    return document, element

def a_barcode():
    document = Document(812, 1218, dpi=203)
    return document, document.add_barcode_element()

for name, build, handle, dx, dy in (
        ("a text element's width", plain_text, 'mr', 120, 0),
        ("a text element's corner", plain_text, 'br', 90, 40),
        ("a barcode's width", a_barcode, 'mr', 200, 0),
        ("a block's line count", wrapped_text, 'bm', 0, -80)):
    slow, fast = dragged_both_ways(build, handle, dx, dy)
    check(f"dragging {name} slowly lands where dragging it fast does",
          box_of(slow) == box_of(fast), (box_of(slow), box_of(fast)))

# Landing in the same place is only worth something if the place moved: two
# drags that both did nothing would agree perfectly.
_unmoved_doc, unmoved = plain_text()
widened, _fast = dragged_both_ways(plain_text, 'mr', 120, 0)
check("a slow drag of a text element's width actually widens it",
      widened.width > unmoved.width, (unmoved.width, widened.width))

# A group is dragged the same way: from the press, every member put back and
# scaled again on every event.
def text_barcode_group():
    d = Document(812, 1218, dpi=203)
    t = d.add_text_element('Slowly'); t.font_path = FONT; d.sync_text_width(t)
    bc = d.add_barcode_element()
    d.select_many([t, bc]); d.group_selected(); d.select(t)
    return d, d.resize_target()

slow_doc, slow_target = text_barcode_group()
drag_slowly(slow_doc, slow_target, 'br', 150, 90)
fast_doc, fast_target = text_barcode_group()
geometry.resize_by_handle(fast_doc, fast_target, 'br', 150, 90)
check("dragging a group slowly lands where dragging it fast does",
      [box_of(el) for el in slow_target.members] == [box_of(el) for el in fast_target.members],
      ([box_of(el) for el in slow_target.members], [box_of(el) for el in fast_target.members]))
still_doc, still_target = text_barcode_group()
check("and the slow drag actually moved something",
      [box_of(el) for el in slow_target.members] != [box_of(el) for el in still_target.members])


# The bottom handle of a block scales its text, from the press: the lines it
# breaks into, and every one of them, are kept. Re-wrapping the dragged height
# as a line count dropped the lines it no longer had room for.
def _printed_lines(document, element):
    cell = element.cell(document.font_path, document.dpi)
    return textraster.wrap(document.display_text(element), element.face(document.font_path),
                           cell.height, cell.width, element.block, cell.row_gap)

doc_block, block_el = wrapped_text()
pitch = textraster.pitch(block_el.font_height, block_el.block)
lines_before = _printed_lines(doc_block, block_el)
height_before, width_before = block_el.font_height, block_el.font_width
drag_slowly(doc_block, block_el, 'bm', 0, -pitch)
check("a slow drag of a block's bottom handle makes its letters shorter, keeping every line",
      block_el.font_height < height_before
      and block_el.font_width == width_before
      and block_el.block.max_lines == 4
      and _printed_lines(doc_block, block_el) == lines_before,
      (height_before, block_el.font_height, block_el.font_width, block_el.block,
       _printed_lines(doc_block, block_el)))

# A block's box is its wrap, so the height snaps back after every event. The top
# handle has to resize against that, not carry the element along with it.
doc_top, top_el = wrapped_text()
bottom_before = top_el.y + top_el.height
drag_slowly(doc_top, top_el, 'tm', 0, top_el.font_height)
check("the top handle of a block resizes it rather than moving it",
      top_el.y + top_el.height == bottom_before and top_el.y > 0,
      (top_el.y, top_el.height, bottom_before))

# At a quarter turn the height is the run of the text, not its font height. The
# barcode branch transposes; the text branch used to read the height either way,
# which set the font to the length of the string the moment a rotated element
# was dragged.
rot_doc = Document(812, 1218, dpi=203)
rot = rot_doc.add_text_element('Turned'); rot.font_path = FONT
rot.orientation = 'R'; rot_doc.sync_text_width(rot)
was_height, was_width = rot.font_height, rot.font_width
geometry.resize_by_handle(rot_doc, rot, 'br', 10, 40)
check("a rotated text element takes its font height across the text, not along it",
      rot.font_height == was_height + 10 and rot.font_width > was_width,
      (was_height, rot.font_height, was_width, rot.font_width))
check("a rotated text box stays transposed after a resize",
      rot.height == rot.printed_width(rot_doc.font_path)
      and rot.width == rot.font_height, (rot.width, rot.height))

# The toy-font fallback (^AF, i.e. no downloaded font) used to scale a field
# by its on-screen footprint width - which sync_text_width transposes with
# height at a quarter turn - instead of the run along the text. A rotated
# field's ink therefore stopped growing with font_width and tracked its
# (untouched) footprint width, itself just font_height, instead.
def fallback_ink_span(font_width, orientation):
    fb_doc = Document(300, 300, dpi=203)
    fb_el = fb_doc.add_text_element('IIIIIIIIII')
    fb_el.font_path = fb_el.font_family = None
    fb_el.orientation = orientation
    fb_el.font_height, fb_el.font_width = 30, font_width
    fb_doc.sync_text_width(fb_el)
    image = QImage(300, 60, QImage.Format_ARGB32); image.fill(Qt.white)
    painter = QPainter(image)
    qt_canvas.DesignCanvas(fb_doc)._draw_text_fallback(painter, fb_el, None)
    painter.end()
    left = right = -1
    for x in range(image.width()):
        for y in range(image.height()):
            c = image.pixelColor(x, y)
            if c.red() < 100 and c.green() < 100 and c.blue() < 100:
                if left == -1: left = x
                right = x
                break
    return (right - left) if left != -1 else 0

narrow_span = fallback_ink_span(10, 'R')
wide_span = fallback_ink_span(60, 'R')
check("a rotated fallback field still stretches with font_width",
      wide_span > narrow_span * 1.5, (narrow_span, wide_span))

# The canvas has to hand the geometry the box from the press. Everything above
# proves the geometry is right when it is given one; this drives the real
# press/motion/release path, because a canvas that went back to measuring from
# the previous event would pass every check above and still lose the drag.
def pointer_drag(canvas, from_x, from_y, dx, dy, steps=8):
    """Press, move in steps and release, in label dots."""
    scale = canvas._scale()
    def at(lx, ly, kind):
        return QMouseEvent(kind, QPoint(int(lx * scale), int(ly * scale)),
                           Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    canvas.last_click_time = 0
    canvas.last_click_element = None
    canvas.mousePressEvent(at(from_x, from_y, QEvent.MouseButtonPress))
    for step in range(1, steps + 1):
        canvas.mouseMoveEvent(at(from_x + dx * step / steps,
                                 from_y + dy * step / steps, QEvent.MouseMove))
    canvas.mouseReleaseEvent(at(from_x + dx, from_y + dy,
                                QEvent.MouseButtonRelease))

pdoc = Document(812, 1218, dpi=203)
ptext = pdoc.add_text_element('Stretch'); ptext.font_path = FONT
pdoc.sync_text_width(ptext)
pcanvas = qt_canvas.DesignCanvas(pdoc)
pcanvas.set_view_size(812, 1218)
pcanvas.set_zoom(1.0)
pdoc.select(ptext)
expected_doc = Document(812, 1218, dpi=203)
expected = expected_doc.add_text_element('Stretch'); expected.font_path = FONT
expected_doc.sync_text_width(expected)
geometry.resize_by_handle(expected_doc, expected, 'br', 60, 24)
corner = geometry.handles(ptext)['br']
pointer_drag(pcanvas, corner[0], corner[1], 60, 24)
check("a handle dragged with the pointer lands where the geometry says",
      (ptext.width, ptext.height, ptext.font_height, ptext.font_width) ==
      (expected.width, expected.height, expected.font_height, expected.font_width),
      ((ptext.width, ptext.height, ptext.font_height, ptext.font_width),
       (expected.width, expected.height, expected.font_height, expected.font_width)))

# Zoomed out the hit radius grows past half a text element's height - its height
# being its font height - so the hit squares overlap. The nearest handle has to
# win, or the bottom corners answer for the side handles and the user grabs one
# edge while another moves.
short = TextElement(50, 50, 'Label')
short.width, short.height = 100, 36
for zoom in (1.0, 0.5, 0.25, 0.2):
    misrouted = {name: geometry.handle_at_point(hx, hy, short, zoom)
                 for name, (hx, hy) in geometry.handles(short).items()
                 if geometry.handle_at_point(hx, hy, short, zoom) != name}
    check(f"at {zoom:g}x every handle of a short element answers for itself",
          not misrouted, misrouted)

# --- save/load through the window ------------------------------------------
tmp = tempfile.mkdtemp()
path = os.path.join(tmp, 'out.zpl')
w.unsaved_changes = False; w.on_new()
w.document.add_text_element('persisted')
w.canvas.commit()
check("editing sets the unsaved flag", w.unsaved_changes)
check("save writes the file", w.save_zpl_file(path, w.document.to_zpl()))
check("save clears the unsaved flag", not w.unsaved_changes)
w.load_zpl_file(path)
check("load restores the element",
      any(getattr(e, 'text', '') == 'persisted' for e in w.document.elements))
check("load clears the unsaved flag", not w.unsaved_changes)
check("load clears the history", not w._undo_stack and not w._redo_stack)

# A rescale on load is not parsing - it is an answer the user gave, and it moves
# every element. Clearing the flag for it discarded that answer on close without
# a word, and the file went on recording the resolution it was drawn for, so the
# same prompt came back on the next open, and the next.
_rescale_src = os.path.join(tmp, 'other_dpi.zpl')
open(_rescale_src, 'w').write(
    "^XA^PW600^LL400\n^FXDESIGNER_DPI:300\n^FO50,50^A0N,40,40^FDscaled^FS\n^XZ")
_real_reconcile = workflow.reconcile_dpi
def _answer(reply):
    def patched(document, printer_dpi, ask, file_dpi=workflow._FROM_DOCUMENT):
        return _real_reconcile(document, printer_dpi, lambda *a: reply,
                               file_dpi=file_dpi)
    return patched
w.printer_dpi = 203
try:
    workflow.reconcile_dpi = _answer('rescale')
    w.load_zpl_file(_rescale_src)
    check("a rescale on load is an unsaved change", w.unsaved_changes)
    _moved = [(e.x, e.y) for e in w.document.elements]
    # Saving is what settles it: the stamp moves to the printer's resolution,
    # so reopening asks nothing and the loop ends.
    _settled = os.path.join(tmp, 'settled.zpl')
    w.save_zpl_file(_settled, w._document_zpl())
    _asked = []
    def _counting(document, printer_dpi, ask, file_dpi=workflow._FROM_DOCUMENT):
        return _real_reconcile(document, printer_dpi,
                               lambda *a: _asked.append(a) or 'keep',
                               file_dpi=file_dpi)
    workflow.reconcile_dpi = _counting
    w.load_zpl_file(_settled)
    check("and once saved the prompt does not come back", not _asked, _asked)
    check("the rescaled positions are what got saved",
          [(e.x, e.y) for e in w.document.elements] == _moved,
          ([(e.x, e.y) for e in w.document.elements], _moved))
    # Keeping the dots leaves every element exactly as the file has them, so
    # there is nothing unsaved to report.
    workflow.reconcile_dpi = _answer('keep')
    w.load_zpl_file(_rescale_src)
    check("keeping the dots is not", not w.unsaved_changes)
finally:
    workflow.reconcile_dpi = _real_reconcile
w.printer_dpi = zpl_fonts.DEFAULT_DPI
# Put the window back on the file the checks after this one are about
w.load_zpl_file(path)
check("failed save reports and keeps the flag",
      w.save_zpl_file('/nonexistent-dir/x.zpl', '^XA^XZ') is False)

# --- what the titlebar says --------------------------------------------------
# The file being edited, or the program's name - not the toolkit, and not a
# name from before the program had the one it has.
check("a loaded file is named in the titlebar", w.windowTitle() == 'out.zpl',
      w.windowTitle())
w.unsaved_changes = False; w.on_new()
check("New goes back to the program's name", w.windowTitle() == 'LinuxZPL',
      w.windowTitle())
w.document.add_text_element('titled')
check("saving adopts the name it wrote",
      w.save_zpl_file(os.path.join(tmp, 'adopted.zpl'), w.document.to_zpl())
      and w.windowTitle() == 'adopted.zpl', w.windowTitle())
check("a failed save leaves the title on the file still being edited",
      w.save_zpl_file('/nonexistent-dir/x.zpl', '^XA^XZ') is False
      and w.windowTitle() == 'adopted.zpl', w.windowTitle())

# --- File > Open Recent through the Qt window ---------------------------------
_real_config, _real_fallback = qt_main._config_path, qt_main._fallback_config_path
_recent_ini = Path(tempfile.mkdtemp()) / 'settings.ini'
qt_main._config_path = qt_main._fallback_config_path = lambda: _recent_ini
_real_ask = qt_dialogs.ask_unsaved_changes
_asked = []
qt_dialogs.ask_unsaved_changes = lambda parent: _asked.append(1) or 'discard'
try:
    def _recent_texts():
        return [a.text() for a in w.recent_menu.actions()]
    # Through a held action: a menu() taken off a temporary one is a PySide2
    # wrapper that dies with it.
    _file_action = w.menuBar().actions()[0]
    _file_menu = _file_action.menu()
    _file_menu.aboutToShow.emit()
    check("Open Recent sits right after Open",
          [a.text() for a in _file_menu.actions()][1:3] == ['&Open…', 'Open &Recent'],
          [a.text() for a in _file_menu.actions()][:4])
    check("an empty Open Recent is greyed out and holds nothing",
          not w.recent_menu.menuAction().isEnabled() and _recent_texts() == [],
          _recent_texts())

    _first = os.path.join(tmp, 'first_label.zpl')
    _second = os.path.join(tmp, 'R&D.zpl')
    w.unsaved_changes = False; w.on_new()
    w.document.add_text_element('recent'); w.canvas.commit()
    w.save_zpl_file(_first, w.document.to_zpl())
    w.load_zpl_file(_first)
    check("a file opened is listed first, numbered, under its own name",
          _recent_texts()[0] == '&1 first_label.zpl'
          and w.recent_menu.menuAction().isEnabled(), _recent_texts())
    check("its tooltip is the full path", w.recent_menu.actions()[0].toolTip() == _first)
    w.save_zpl_file(_second, w.document.to_zpl())
    check("saving under a new name puts that one on top, its & kept out of the mnemonic",
          _recent_texts() == ['&1 R&&D.zpl', '&2 first_label.zpl', '', '&Clear List'],
          _recent_texts())
    check("and the settings file holds the same list",
          workflow.load_recent([_recent_ini]) == [_second, _first])

    w.unsaved_changes = False
    w.recent_menu.actions()[1].trigger()
    check("choosing an entry opens that file and moves it back to the top",
          w.current_filepath == _first and _recent_texts()[0] == '&1 first_label.zpl',
          (w.current_filepath, _recent_texts()))

    # Another window adding a file is seen the next time File opens.
    _elsewhere = os.path.join(tmp, 'elsewhere.zpl')
    workflow.save_recent([_recent_ini], [_elsewhere, _first, _second])
    _file_menu.aboutToShow.emit()
    check("opening File reads the list again, so another window's files appear",
          _recent_texts()[0] == '&1 elsewhere.zpl', _recent_texts())

    os.remove(_second)
    w.unsaved_changes = True
    _asked.clear(); errors.clear()
    [a for a in w.recent_menu.actions() if a.text().endswith('R&&D.zpl')][0].trigger()
    check("a file no longer there is taken off the list",
          not any('R&&D' in t for t in _recent_texts()), _recent_texts())
    check("with a message that says why",
          errors and 'no longer there' in errors[-1] and _second in errors[-1], errors)
    check("before anyone is asked about unsaved work, and the open label is left alone",
          _asked == [] and w.current_filepath == _first and w.unsaved_changes)

    w.unsaved_changes = False
    w.recent_menu.actions()[-1].trigger()
    check("Clear List empties it and greys it out",
          _recent_texts() == [] and not w.recent_menu.menuAction().isEnabled()
          and workflow.load_recent([_recent_ini]) == [])
finally:
    qt_main._config_path, qt_main._fallback_config_path = _real_config, _real_fallback
    qt_dialogs.ask_unsaved_changes = _real_ask

# --- the name a save chooser hands back -------------------------------------
from zplcore import workflow as _wf
check("a title is the file's name, not its path",
      _wf.window_title('/home/someone/labels/box.zpl') == 'box.zpl')
check("no file means the program's name",
      _wf.window_title(None) == 'LinuxZPL' and _wf.window_title('') == 'LinuxZPL')
check("a bare name gets .zpl", _wf.save_filename('/t/label') == '/t/label.zpl')
check("an extension is left alone", _wf.save_filename('/t/label.zpl') == '/t/label.zpl'
      and _wf.save_filename('/t/label.ZPL') == '/t/label.ZPL'
      and _wf.save_filename('/t/label.txt') == '/t/label.txt')
check("a dotted directory is not an extension",
      _wf.save_filename('/t.d/label') == '/t.d/label.zpl')

# The reason the suffix is settled first: the chooser confirmed "label", but
# the bytes land in "label.zpl", which nobody has been asked about yet.
asked = []
check("adding a suffix asks before clobbering",
      _wf.confirm_save_path('/t/label', lambda p: asked.append(p) or True,
                            exists=lambda p: True) == '/t/label.zpl'
      and asked == ['/t/label.zpl'])
check("declining returns to the chooser",
      _wf.confirm_save_path('/t/label', lambda p: False,
                            exists=lambda p: True) is None)
check("a suffix over free ground does not ask",
      _wf.confirm_save_path('/t/label', lambda p: 1 / 0,
                            exists=lambda p: False) == '/t/label.zpl')
check("a name the chooser already confirmed is not asked about twice",
      _wf.confirm_save_path('/t/label.zpl', lambda p: 1 / 0,
                            exists=lambda p: True) == '/t/label.zpl')

# --- File > Open Recent: the list itself ------------------------------------
_r = []
for _p in ('/t/a.zpl', '/t/b.zpl', '/t/a.zpl'):
    _r = _wf.remember_recent(_r, _p)
check("opening a listed file again moves it to the top rather than listing it twice",
      _r == ['/t/a.zpl', '/t/b.zpl'], _r)
_r = []
for _n in range(12):
    _r = _wf.remember_recent(_r, f'/t/{_n}.zpl')
check("the list keeps the newest ten",
      _r == [f'/t/{n}.zpl' for n in range(11, 1, -1)], _r)
check("a relative path is stored absolute, so it still opens from elsewhere",
      _wf.remember_recent([], 'label.zpl') == [os.path.join(os.getcwd(), 'label.zpl')])
check("forgetting drops just that entry",
      _wf.forget_recent(['/t/a.zpl', '/t/b.zpl'], '/t/a.zpl') == ['/t/b.zpl'])

_home = os.path.expanduser('~')
check("an entry is called by its file name while no other shares it",
      _wf.recent_labels(['/t/a.zpl', '/u/b.zpl']) == ['a.zpl', 'b.zpl'])
check("two of one name both show their folders, home as ~",
      _wf.recent_labels([_home + '/ship/a.zpl', '/srv/a.zpl', '/t/b.zpl'])
      == ['a.zpl (~/ship)', 'a.zpl (/srv)', 'b.zpl'],
      _wf.recent_labels([_home + '/ship/a.zpl', '/srv/a.zpl', '/t/b.zpl']))

_rd = Path(tempfile.mkdtemp())
_ini = _rd / 'cfg' / 'settings.ini'
_names = ['/t/100% done.zpl', '/t/a_b.zpl', '/t/R&D.zpl']
_ini.parent.mkdir()
_ini.write_text('[printer]\naddress = 10.0.0.1\n')
check("the list is written to the settings file", _wf.save_recent([_ini], _names))
check("and read back as it was, % and all", _wf.load_recent([_ini]) == _names,
      _wf.load_recent([_ini]))
import configparser as _cp
_kept = _cp.ConfigParser(); _kept.read(_ini)
check("writing it leaves the other sections alone",
      _kept.get('printer', 'address', fallback=None) == '10.0.0.1')
check("a path with a line break is not stored, the rest are",
      _wf.save_recent([_ini], ['/t/a\nb.zpl', '/t/c.zpl'])
      and _wf.load_recent([_ini]) == ['/t/c.zpl'])

_ini.write_text('[recent]\nfile2 = /t/b.zpl\nfile10 = /t/j.zpl\nfile1 = /t/a.zpl\n'
                'file3 = /t/50%.zpl\nfile4 = relative.zpl\nfile5 = /t/a.zpl\n')
check("entries are read in number order, file10 after file2; a stray %, a relative "
      "path and a repeat are each skipped alone",
      _wf.load_recent([_ini]) == ['/t/a.zpl', '/t/b.zpl', '/t/j.zpl'],
      _wf.load_recent([_ini]))
_ini.write_text('no section header here\n')
check("a corrupt settings file means an empty list, not a failure",
      _wf.load_recent([_ini]) == [])

# The user config directory refusing the write: a file where the directory
# should be, as the frontends' own settings checks do it.
_blocked = _rd / 'blocked'
_blocked.write_text('')
_fallback = _rd / 'fallback.ini'
_both = [_blocked / 'settings.ini', _fallback]
check("a list the config directory won't take goes to the fallback",
      _wf.save_recent(_both, ['/t/a.zpl']) and _wf.load_recent([_fallback]) == ['/t/a.zpl'])
check("and is read back from there", _wf.load_recent(_both) == ['/t/a.zpl'])
check("a list nowhere can take is reported as not written",
      not _wf.save_recent([_blocked / 'settings.ini'], ['/t/a.zpl']))

# Writes land in the first candidate that takes them, so that is the one read:
# a stale list left in the fallback must not shadow a newer one, even an empty
# one that Clear List wrote.
_primary = _rd / 'primary.ini'
_primary.write_text('[printer]\naddress = 10.0.0.1\n')
check("with no list in the config directory, the fallback's is read",
      _wf.load_recent([_primary, _fallback]) == ['/t/a.zpl'])
_wf.save_recent([_primary], [])
check("once the config directory has a list, even an empty one, a stale fallback is not read",
      _wf.load_recent([_primary, _fallback]) == [])

# --- ZPL as other tools write it -------------------------------------------
# Two real templates, kept verbatim. They are the regression test for a parser
# that used to read line by line and know nine commands.
FIXTURES = Path(__file__).resolve().parent / 'fixtures'

product = (FIXTURES / 'product_barcode.zpl').read_text()
doc, _dpi = zpl_parser.parse_zpl(product)
kinds = [e.element_type for e in doc.elements]
check("product_barcode.zpl yields both elements", kinds == ['barcode', 'text'], kinds)

serial = (FIXTURES / 'serial_barcode.zpl').read_text()
doc_s, _dpi = zpl_parser.parse_zpl(serial)
check("serial_barcode.zpl yields its barcode",
      [e.element_type for e in doc_s.elements] == ['barcode'])
# ^FO45,50^BY3 - two commands on one line, which the old scan could not see
bar = doc_s.elements[0]
check("both commands on a shared line are read",
      (bar.x, bar.y, bar.module_width) == (45, 50, 3),
      (bar.x, bar.y, bar.module_width))

text = doc.elements[1]
check("^A0 is read as the scalable font", text.font_code == '0', text.font_code)
check("^FB is read onto the element",
      text.block is not None and (text.block.width, text.block.max_lines,
                                  text.block.justification) == (182, 4, 'C'),
      text.block)
check("a block sizes the element box, not the string",
      text.width == 182, (text.width, text.height))

# nothing that changes the label may be lost between opening and saving
for name, source in (('product', product), ('serial', serial)):
    reparsed = zpl_parser.parse_zpl(source)[0].to_zpl()
    original = [c for c in zpl_parser.tokenise(source)
                if c[0] not in ('^XA', '^XZ', '^FS', '^PW', '^LL')]
    written = [c for c in zpl_parser.tokenise(reparsed)
               if c[0] not in ('^XA', '^XZ', '^FS', '^PW', '^LL', '^FX')]
    check(f"{name}_barcode.zpl round-trips its commands",
          [(c, p.strip()) for c, p in original] == [(c, p.strip()) for c, p in written],
          f"{original} != {written}")

# ^FB wrapping, measured with the metrics the box is derived from
from zplcore.model import FieldBlock
block = FieldBlock(182, 4, 1, 'C', 0)
lines = textraster.wrap("Stainless Steel Hex Head Bolt 10mm", FONT, 40, 40, block)
measure, _f = textraster.measurer(FONT, 40, 40)
check("every wrapped line fits the block",
      lines and all(measure(l) <= block.width for l in lines), lines)
_over = FieldBlock(182, 2, 1, 'L', 0)
check("lines past max_lines print over the last one, as the manual has it",
      len(textraster.wrap("one two three four five six seven eight",
                          FONT, 40, 40, _over)) > 3
      and [_over.row_top(40, row) for row in range(4)] == [0, 41, 41, 41]
      and textraster.block_size("one two three four five six seven eight",
                                FONT, 40, 40, _over) == (182, 82))
check(r"\& forces a line break",
      textraster.wrap(r"top\&bottom", FONT, 40, 40, block) == ['top', 'bottom'])
check("a block with no font file still wraps",
      len(textraster.wrap("a b c d e f g h", None, 40, 20, FieldBlock(60, 4))) > 1)

# what a save would drop is reported rather than discovered on a label
from zplcore import workflow
check("nothing is reported for the templates",
      workflow.unsupported_commands(product) == []
      and workflow.unsupported_commands(serial) == [])
check("unmodelled commands are reported",
      workflow.unsupported_commands("^XA^FO1,1^B4N,6,200^FDdata^FS^FH^XZ") == ['^B4'])
check("and the label transforms are not, now that they survive a save",
      workflow.unsupported_commands(
          "^XA^LH10,10^LS1^LT1^POI^PMY^LRY^FO1,1^A0N,30,30^FDx^FS^XZ") == [],
      workflow.unsupported_commands(
          "^XA^LH10,10^LS1^LT1^POI^PMY^LRY^FO1,1^A0N,30,30^FDx^FS^XZ"))

# ^CC/^CT/^CD move the characters the tokeniser is built on. Rather than teach
# the tokeniser, canonicalise() rewrites such a label into the one it would
# have been with the defaults - redefinitions left out, any literal ^ or ~ the
# data was hiding behind them turned into ^FH escapes - and the load notice
# says what a save will do. The scan has to find the restoring command too,
# which is spelled with the new character.
redefs = zpl_parser.control_redefinitions
check("a label that never redefines anything reports none",
      redefs(product) == [] and redefs(serial) == []
      and redefs("^XA^FO1,1^A0N,30,30^FDx^FS^XZ") == [])
check("^CC is found, and so is the /CC^ that puts it back - spelled with the "
      "new prefix, which is why this is a scan and not a regex",
      redefs("^XA^CC//FO50,50/A0N,40,40/FDCtrl^Alt/FS/CC^^XZ")
      == ['^CC/', '/CC^'],
      redefs("^XA^CC//FO50,50/A0N,40,40/FDCtrl^Alt/FS/CC^^XZ"))
check("the control prefix is tracked the same way",
      redefs("^XA^CT!!SD15!CT~~SD15^XZ") == ['^CT!', '!CT~'],
      redefs("^XA^CT!!SD15!CT~~SD15^XZ"))
check("the delimiter change and its restore are both found",
      redefs("^XA^CD;^FO50;50^A0N;40;40^FDSmith, John^FS^CD,^XZ")
      == ['^CD;', '^CD,'])
check("the ~ spellings count too",
      redefs("^XA~CC/~CD;/FO1,1/XZ") == ['~CC/', '~CD;']
      and redefs("^XA~CT!^XZ") == ['~CT!'])
check("a redefinition with nothing after it is recorded bare and breaks nothing",
      redefs("^XA^FO1,1^FDx^FS^CC") == ['^CC']
      and redefs("^XA^FO1,1^FDx^FS^CC\n^XZ") == ['^CC'])

heard = []
said = workflow.warn_unsupported("^XA^CC//FO1,1/B4N,6,200/FDdata/FS/CC^^XZ",
                                 lambda cmds: heard.append(('dropped', cmds)),
                                 lambda found: heard.append(('redefined', found)))
check("a redefining label hears the redefinition notice, then the ordinary "
      "list - read on the canonical text, so it names the real ^B4",
      heard == [('redefined', ['^CC/', '/CC^']), ('dropped', ['^B4'])]
      and said == ['^CC/', '/CC^', '^B4'], heard)
heard = []
said = workflow.warn_unsupported("^XA^FO1,1^B4N,6,200^FDdata^FS^XZ",
                                 lambda cmds: heard.append(('dropped', cmds)),
                                 lambda found: heard.append(('redefined', found)))
check("and one that does not is reported exactly as before",
      heard == [('dropped', ['^B4'])] and said == ['^B4'], heard)
heard = []
check("a clean label says nothing either way",
      workflow.warn_unsupported(product, lambda c: heard.append(c),
                                lambda f: heard.append(f)) == [] and heard == [])
check("parsing a redefining label gives the real element, not an empty label",
      [(e.x, e.y, e.text) for e in
       zpl_parser.parse_zpl("^XA^CC//FO1,1/FDx/FS/CC^^XZ")[0].elements]
      == [(1, 1, 'x')])

canon = zpl_parser.canonicalise
_plain = "^XA^FO1,1^A0N,30,30^FDx^FS^XZ"
check("a label with no redefinition comes back as the very same object",
      canon(_plain)[0] is _plain and canon(product)[0] is product
      and canon(serial)[0] is serial)

_cc = "^XA^CC//FO50,50/A0N,40,40/FDCtrl^Alt/FS/CC^^XZ"
check("^CC: the label is rewritten with ^ back in charge, and the literal "
      "caret in the data becomes a ^FH escape under a ^FH supplied for it",
      canon(_cc)[0] == "^XA^FO50,50^A0N,40,40^FH_^FDCtrl_5EAlt^FS^XZ",
      canon(_cc)[0])
_ccd = zpl_parser.parse_zpl(_cc)[0]
check("and parses to one text element that shows Ctrl^Alt",
      len(_ccd.elements) == 1 and _ccd.display_text(_ccd.elements[0]) == 'Ctrl^Alt'
      and (_ccd.elements[0].x, _ccd.elements[0].y) == (50, 50),
      [(e.x, e.y, _ccd.display_text(e)) for e in _ccd.elements])
_ccz = _ccd.to_zpl()
check("a save writes the standard characters and no redefinition",
      'CC' not in _ccz and '^FH_^FDCtrl_5EAlt' in _ccz, _ccz)
check("and what it wrote reads back to the same label",
      zpl_parser.parse_zpl(_ccz)[0].display_text(
          zpl_parser.parse_zpl(_ccz)[0].elements[0]) == 'Ctrl^Alt')

_cd = "^XA^CD;^FO50;50^A0N;40;40^FDSmith, John^FS^CD,^XZ"
check("^CD: parameters are re-delimited, and the comma in the data is data",
      canon(_cd)[0] == "^XA^FO50,50^A0N,40,40^FDSmith, John^FS^XZ", canon(_cd)[0])
_cdd = zpl_parser.parse_zpl(_cd)[0]
check("so the field lands where it was put, comma intact",
      [(e.x, e.y, e.text) for e in _cdd.elements] == [(50, 50, 'Smith, John')],
      [(e.x, e.y, e.text) for e in _cdd.elements])

check("^CT: a control command spelled with the new prefix comes back as ~",
      canon("^XA^CT!!SD15!CT~~SD15^XZ")[0] == "^XA~SD15~SD15^XZ",
      canon("^XA^CT!!SD15!CT~~SD15^XZ")[0])
check("a tilde in the data while ~ is not the control prefix is escaped",
      canon("^XA^CT!^FO1,1^FDa~b^FS!CT~^XZ")[0]
      == "^XA^FO1,1^FH_^FDa_7Eb^FS^XZ",
      canon("^XA^CT!^FO1,1^FDa~b^FS!CT~^XZ")[0])
check("but a bare ~ while it is the control prefix is data, as the tokeniser "
      "already reads it - parity, so ^FC's trigger survives the rewrite",
      canon("^XA^FO1,1^FC%,#,~^FD%m^FS^XZ^CC^")[0]
      == "^XA^FO1,1^FC%,#,~^FD%m^FS^XZ",
      canon("^XA^FO1,1^FC%,#,~^FD%m^FS^XZ^CC^")[0])

check("the ~ spellings and a nested pair, each restored in turn",
      canon("^XA~CC/~CD;/FO1;1/FDa,b;c/FS/CD,/CC^^XZ")
      == ("^XA^FO1,1^FDa,b;c^FS^XZ", ['~CC/', '~CD;', '/CD,', '/CC^']),
      canon("^XA~CC/~CD;/FO1;1/FDa,b;c/FS/CD,/CC^^XZ"))

check("a field with its own ^FH escapes under that indicator, no second ^FH",
      canon("^XA^CC//FO1,1/FH#/FDa^b/FS/CC^^XZ")[0]
      == "^XA^FO1,1^FH#^FDa#5Eb^FS^XZ",
      canon("^XA^CC//FO1,1/FH#/FDa^b/FS/CC^^XZ")[0])
check("a supplied ^FH_ also escapes the underscores already in the data, so "
      "the new indicator cannot invent an escape",
      canon("^XA^CC//FO1,1/FDa_b^c/FS/CC^^XZ")[0]
      == "^XA^FO1,1^FH_^FDa_5Fb_5Ec^FS^XZ",
      canon("^XA^CC//FO1,1/FDa_b^c/FS/CC^^XZ")[0])
check("the indicator is the field's: the next field starts without one",
      canon("^XA^CC//FO1,1/FH#/FDa/FS/FO2,2/FDb^c/FS/CC^^XZ")[0]
      == "^XA^FO1,1^FH#^FDa^FS^FO2,2^FH_^FDb_5Ec^FS^XZ",
      canon("^XA^CC//FO1,1/FH#/FDa/FS/FO2,2/FDb^c/FS/CC^^XZ")[0])
check("data with nothing to escape gets no ^FH",
      canon("^XA^CC//FO1,1/FDplain/FS/CC^^XZ")[0]
      == "^XA^FO1,1^FDplain^FS^XZ")

check("a comment holding a literal caret no longer swallows the field after it",
      [(e.x, e.y, e.text) for e in zpl_parser.parse_zpl(
          "^XA^CC//FXsee ^FD here/FO1,1/FDx/FS/CC^^XZ")[0].elements]
      == [(1, 1, 'x')])

_gf_default = "^XA^FO1,1^GFA,8,8,1,FF00FF00FF00FF00^FS^XZ"
_gf_moved = "^XA^CD;^FO1;1^GFA;8;8;1;FF00FF00FF00FF00^FS^CD,^XZ"
check("^GF under a moved delimiter: the four counts are re-delimited and the "
      "payload is left alone",
      canon(_gf_moved)[0] == _gf_default, canon(_gf_moved)[0])
check("and the image it decodes to is the same one",
      zpl_parser.parse_zpl(_gf_moved)[0].elements[0].to_zpl()
      == zpl_parser.parse_zpl(_gf_default)[0].elements[0].to_zpl())

check("the redefinitions themselves are not in the unsupported list - the "
      "notice covers them - and what follows them is read for real",
      workflow.unsupported_commands("^XA^CC//FO1,1/B4N,6,200/FDdata/FS/CC^^XZ")
      == ['^B4'],
      workflow.unsupported_commands("^XA^CC//FO1,1/B4N,6,200/FDdata/FS/CC^^XZ"))
check("a stray prefix left by the restore is skipped, as a stray ^ is today",
      canon("^XA^CC//FO1,1/FDx/FS/CC^^^XZ")[0] == "^XA^FO1,1^FDx^FS^^XZ"
      and [(e.text) for e in zpl_parser.parse_zpl(
          "^XA^CC//FO1,1/FDx/FS/CC^^^XZ")[0].elements] == ['x'])

# --- every ^BC parameter ----------------------------------------------------
from zplcore.model import BARCODE_MODES, BARCODE_ORIENTATIONS
from zplcore import code128

bc = BarcodeElement(0, 0, 100, '12345678', 2)
check("the box is the summed symbol, not a character count",
      bc.width == sum(bc.modules()) * 2, bc.width)
check("the box includes the interpretation line",
      bc.height == 100 + bc.text_height(), bc.height)

silent = BarcodeElement(0, 0, 100, '12345678', 2, '', ('N',))
check("no line, no extra height", silent.height == 100)
check("a barcode with no line writes ^BC,<h>,N",
      '^BC,100,N\n' in silent.to_zpl(), silent.to_zpl())

# subset C: the reason a numeric barcode was drawn twice its printed width
plain = BarcodeElement(0, 0, 100, '1234567890', 2, '', ('Y', 'N', 'N', 'N'))
auto = BarcodeElement(0, 0, 100, '1234567890', 2, '', ('Y', 'N', 'N', 'A'))
check("mode A packs digit pairs, and the width follows",
      auto.width < plain.width * 0.7, f"{plain.width} -> {auto.width}")
check("mode A is never wider than subset B",
      all(sum(code128.encode(v, 'A')) <= sum(code128.encode(v, 'N'))
          for v in ('123456789', 'ABC123', 'A1B2', '12', 'PART-12345678-X')))


def _c128(data, mode='N', check_digit='N', module=2, font=None):
    return BarcodeElement(0, 0, 100, data, module, '',
                          ('Y', 'N', check_digit, mode), font=font)


# Read back from a ZT410's own bars: every value of each symbol
_c128_seen = json.loads(
    (FIXTURES / 'code128_words.json').read_text(encoding='utf-8'))
_c128_off = [(mode, digit, data, got, printed)
             for mode, digit, data, printed in _c128_seen['symbols']
             for got in [code128.symbol(data, mode, digit == 'Y')[0]]
             if got != printed]
check(f"{len(_c128_seen['symbols'])} Code 128 symbols carry what a printer put "
      "in them, in every mode", not _c128_off, _c128_off[:3])
check("a new line is written \\& in mode A, and in no other",
      [code128.symbol('a\\&b', _m)[0] for _m in 'AN']
      == [code128._automatic(list('a\r\nb')), [104, 65, 60, 6, 66]],
      [code128.symbol('a\\&b', _m)[0] for _m in 'AN'])
_c128_typed = '^BCN,60,Y,N,N,A\n^FDC:\\dir\\\\x\\&^FS'
check("the escapes stay in the file as they were typed",
      _c128_typed in zpl_parser.parse_zpl(
          f'^XA^FO9,9^BY2{_c128_typed}^XZ')[0].to_zpl(),
      zpl_parser.parse_zpl(f'^XA^FO9,9^BY2{_c128_typed}^XZ')[0].to_zpl())
check("the bars are those values, their check character and the stop",
      sum(_c128('>;>80012345').modules()) == 11 * 6 + 13
      and _c128('>;>80012345').modules()[:12]
      == code128._TABLE[105] + code128._TABLE[102],
      _c128('>;>80012345').modules())

_c128_lines = {
    # mode, check digit, data: the line of text
    ('N', 'N', '>;382436>6CODE128>752375152'): '382436CODE128TEST',
    ('N', 'N', '>935473637171824'): 'CODE128',
    ('N', 'N', '>;>80012345123451234512'): '001234512345123451',
    ('N', 'N', 'A>0B>=C>1D>8E'): 'A>B~CDE',
    ('N', 'N', '>;12A345'): '1234',
    ('N', 'N', 'a~b^c'): 'abc',
    ('N', 'N', 'a>=b><c'): 'a~b^c',
    ('N', 'N', 'C:\\dir'): 'C:\\dir',
    ('A', 'N', 'a~b^c'): 'a~b^c',
    ('A', 'N', 'C:\\dir'): 'C:dir',
    ('A', 'N', 'C:\\\\dir'): 'C:\\dir',
    ('A', 'N', 'a\\&b'): 'ab',
    ('D', 'N', '(10)a~b^\\c'): '(10)a~b^\\c',
    ('N', 'Y', '>;1234567'): '12345670',
    ('N', 'Y', '>;123456'): '123456',
    ('N', 'Y', 'A1234'): 'A1234',
    ('N', 'Y', '12345678'): '12345678',
    ('A', 'N', 'AB>8CD1234'): 'AB>8CD1234',
    ('A', 'Y', '1234567'): '1234567',
    ('U', 'N', '0012345123451234512'): '00123451234512345120',
    ('U', 'N', '12A4'): '1243',
    ('U', 'N', '(00) 1'): '(00) 17',
    ('U', 'N', '12345678901234567890123'): '123456789012345678901230',
    ('D', 'N', '(00)10084423 7449200940'): '(00)10084423 7449200941',
    ('D', 'N', '(01)12345678901230(10)AB12'): '(01)12345678901231(10)AB12',
    ('D', 'N', '(10)AB>8(21)C 1'): '(10)AB(21)C 1',
    ('D', 'N', '(10)AB\x1d(21)C'): '(10)AB(21)C',
    ('D', 'N', '(02)12A45678901230'): '(02)1245678901230',
    ('D', 'N', 'AB>;CD'): 'AB',
    ('D', 'N', 'A\rB'): 'A B'}
_c128_off = {key: _c128(key[2], key[0], key[1]).text_line()
             for key, line in _c128_lines.items()
             if _c128(key[2], key[0], key[1]).text_line() != line}
check("and the line of text says what the printer's says", not _c128_off,
      _c128_off)
check("a check digit goes in the bars only to complete a subset C",
      sum(_c128('1234567', 'N', 'Y').modules())
      == sum(_c128('1234567').modules())
      and sum(_c128('>;1234567', 'N', 'Y').modules())
      == sum(_c128('>;1234567').modules()) + 11)

_c128_off = []
for _module, _data, _bars, _size in _c128_seen['lines']:
    for _font in (None, ('0', 30, 30)):
        _el = _c128(_data, 'D', module=_module, font=_font)
        if (_el.width, _el.text_font(), _el.text_from_left()) != (
                _bars, ('0', _size, _size), False):
            _c128_off.append((_data, _module, _el.width, _el.text_font(),
                              (_bars, _size)))
check("a UCC/EAN line is centred in font 0 at the size a printer fills the "
      "bars with, whatever its ^A", not _c128_off, _c128_off[:3])
check("and an ^A it came with is written back",
      '^A0N,30,30\n' in _c128('(10)AB', 'D', font=('0', 30, 30)).to_zpl(),
      _c128('(10)AB', 'D', font=('0', 30, 30)).to_zpl())
check("no value is a symbol too, in every mode",
      [(_c128('', mode).width > 0, _c128('', mode).text_font()[1] > 0)
       for mode in 'NUAD'] == [(True, True)] * 4)

for code in ('R', 'B'):
    turned = BarcodeElement(0, 0, 100, '12345678', 2, code)
    check(f"orientation {code} transposes the footprint",
          (turned.width, turned.height) == (bc.height, bc.width))
    lay = geometry.barcode_layout(turned)
    check(f"orientation {code} turns the frame", lay['angle'] in (90, 270))

# resizing asks for a module width and a bar height, not a rectangle
rdoc = Document(812, 1218, dpi=203)
rb = rdoc.add_barcode_element()
geometry.resize_by_handle(rdoc, rb, 'br', 200, 60)
check("resize leaves the box equal to what prints",
      rb.width == rb.printed_width() and rb.height == rb.bar_height + rb.text_height(),
      f"{rb.width}x{rb.height}, module {rb.module_width}, bars {rb.bar_height}")

# the round trip carries every parameter
full = BarcodeElement(5, 6, 80, '9876', 3, 'R', ('N', 'Y', 'Y', 'A'),
                      font=('0', 24, 24))
reparsed = zpl_parser.parse_zpl(f"^XA{full.to_zpl()}^XZ")[0].elements[0]
check("every ^BC parameter survives a round trip",
      (reparsed.orientation, reparsed.bar_height, reparsed.show_text,
       reparsed.text_above, reparsed.check_digit, reparsed.mode,
       reparsed.module_width, reparsed.font)
      == ('R', 80, False, True, True, 'A', 3, ('0', 24, 24)),
      reparsed.to_zpl())

check("both frontends are offered the same modes",
      [c for _l, c in BARCODE_MODES] == ['N', 'A', 'U', 'D'])
check("both frontends are offered the same orientations",
      [c for _l, c in BARCODE_ORIENTATIONS] == ['N', 'R', 'I', 'B'])

# --- the other symbologies: ^B3, ^BE, ^B2, ^BS -------------------------------
from zplcore import code39, ean13, i2of5, upcext
from zplcore.model import BARCODE_FEATURES, BARCODE_SYMBOLOGIES

for cmd in ('^B3', '^BE', '^B2', '^BS'):
    check(f"{cmd} is no longer reported as unsupported",
          cmd not in workflow.unsupported_commands(f"^XA^FO0,0{cmd}N^FD1^FS^XZ"),
          workflow.unsupported_commands(f"^XA^FO0,0{cmd}N^FD1^FS^XZ"))

from zplcore import symbology as zpl_symbology

check("both frontends are offered every symbology the catalogue holds, and "
      "the same one for each command",
      [v for _l, v in BARCODE_SYMBOLOGIES] == list(zpl_symbology.SYMBOLOGIES)
      and set(zpl_symbology.COMMAND) == set(zpl_symbology.SYMBOLOGIES)
      and all(zpl_symbology.SYMBOLOGY_OF[cmd] == key
              for key, cmd in zpl_symbology.COMMAND.items()),
      [v for _l, v in BARCODE_SYMBOLOGIES])
check("every symbology has a dialog entry, and every command a parameter list",
      set(BARCODE_FEATURES) == set(zpl_symbology.SYMBOLOGIES)
      and set(zpl_symbology.COMMAND.values()) <= set(zpl_symbology.COMMAND_PARAMS),
      (sorted(set(BARCODE_FEATURES) ^ set(zpl_symbology.SYMBOLOGIES)),
       sorted(set(zpl_symbology.COMMAND.values()) - set(zpl_symbology.COMMAND_PARAMS))))
# The editors build one row per parameter and give it each symbology's own
# label and choices, so a parameter two symbologies share must be the same
# kind of row in both: a list in one and a number box in the other would
# need two widgets.
_param_kinds = {}
for _sym, _params in zpl_symbology.BARCODE_PARAMETERS.items():
    for _attr, _label, _choices in _params:
        _param_kinds.setdefault(_attr, set()).add(
            isinstance(_choices, zpl_symbology.Spin))
check("a parameter two symbologies share is a list in both or a number box "
      "in both",
      all(len(kinds) == 1 for kinds in _param_kinds.values()),
      sorted(a for a, kinds in _param_kinds.items() if len(kinds) > 1))
check("only Code 128 offers a mode, since no other symbology has one",
      [name for name, feat in BARCODE_FEATURES.items() if feat['mode']] == ['code128'],
      [n for n, f in BARCODE_FEATURES.items() if f['mode']])
check("a symbology offers a check-digit row exactly when its command has an e",
      [name for name, feat in BARCODE_FEATURES.items()
       if feat['check_digit'] is not None]
      == [name for name in BARCODE_FEATURES
          if zpl_symbology.varies(name, 'e')],
      [(n, f['check_digit'] is not None, zpl_symbology.varies(n, 'e'))
       for n, f in BARCODE_FEATURES.items()])
check("Codabar spells a check digit its own command fixes at N",
      'e' in zpl_symbology.COMMAND_PARAMS['^BK']
      and not zpl_symbology.varies('codabar', 'e')
      and BARCODE_FEATURES['codabar']['check_digit'] is None,
      "the manual gives it as a fixed value; Codabar has no checksum")
check("a symbology offers a line exactly when it has one to print",
      [name for name, feat in BARCODE_FEATURES.items() if not feat['text']]
      == [name for name in BARCODE_FEATURES if name in zpl_symbology.NO_TEXT],
      [(n, f['text']) for n, f in BARCODE_FEATURES.items()
       if (not f['text']) != (n in zpl_symbology.NO_TEXT)])
check("and a height exactly when its size is not its grid alone",
      [name for name, feat in BARCODE_FEATURES.items()
       if feat['height'] is None]
      == [name for name in BARCODE_FEATURES
          if name in zpl_symbology.HEIGHT_UNIT
          and zpl_symbology.HEIGHT_UNIT[name] is None],
      [(n, f['height']) for n, f in BARCODE_FEATURES.items()
       if f['height'] is None])
check("a symbology offers an orientation row exactly when its command has an o "
      "- but for ^BQ, whose o turns nothing",
      [n for n, f in BARCODE_FEATURES.items()
       if f['orientation'] != zpl_symbology.varies(n, 'o')] == ['qr'],
      [n for n, f in BARCODE_FEATURES.items()
       if f['orientation'] != zpl_symbology.varies(n, 'o')])
check("and only MaxiCode offers the GS, RS and EOT buttons",
      [name for name, feat in BARCODE_FEATURES.items()
       if feat['control_chars']] == ['maxicode'])

# Code 39: self-checking, so every character costs the same twelve modules -
# three wide (2) plus six narrow (1) plus the inter-character gap.
c39 = BarcodeElement(0, 0, 60, 'CODE-39', symbology='code39')
check("Code 39 draws the value between two start/stop asterisks",
      # Twelve modules a character (nine elements, three of them twice a
      # narrow one) plus a one-module gap between every pair of them,
      # asterisks included.
      sum(code39.encode('CODE-39')) == 12 * (len('CODE-39') + 2) + (len('CODE-39') + 1),
      sum(code39.encode('CODE-39')))
check("its own mod-43 check digit is a single extra character",
      code39.mod43_check_digit('CODE-39') == code39.mod43_check_digit('code-39'),
      "case is folded, the way encode() folds it too")
c39_checked = BarcodeElement(0, 0, 60, 'CODE-39', symbology='code39', options=('Y', 'N', 'Y'))
check("Code 39's own check digit joins the text, like Code 128's",
      c39_checked.encoded_value() == 'CODE-39' + code39.mod43_check_digit('CODE-39'),
      c39_checked.encoded_value())
c39_wide = BarcodeElement(0, 0, 60, 'A', symbology='code39', ratio=2.0)
check("Code 39's ratio scales its wide elements, unlike Code 128's",
      set(c39_wide.modules()) == {1, 2} and set(code39.encode('A')) == {1, 2},
      c39_wide.modules())
c39_wider = BarcodeElement(0, 0, 60, 'A', symbology='code39', ratio=3.0)
check("a bigger ratio widens the symbol without changing its narrow modules",
      c39_wider.printed_width() > c39_wide.printed_width(),
      (c39_wide.printed_width(), c39_wider.printed_width()))

# EAN-13: always 95 modules, always thirteen digits including its own check
# digit, which is not optional - there is no ^BE parameter for it at all.
ean = BarcodeElement(0, 0, 60, '400638133393', symbology='ean13')
check("EAN-13 is always ninety-five modules",
      sum(ean.modules()) == 95, sum(ean.modules()))
check("its check digit is always appended, with no flag to ask for it",
      ean.encoded_value() == '4006381333931', ean.encoded_value())
ean_short = BarcodeElement(0, 0, 60, '123', symbology='ean13')
check("a short value is padded with zeros on the left, not on the right",
      ean_short.encoded_value().startswith('000000000123'), ean_short.encoded_value())
ean_long = BarcodeElement(0, 0, 60, '1' * 20, symbology='ean13')
check("a long one is truncated to its last twelve digits",
      ean_long.encoded_value()[:-1] == '1' * 12, ean_long.encoded_value())

# Interleaved 2 of 5: numeric, and always an even number of digits.
i25 = BarcodeElement(0, 0, 60, '123456', symbology='interleaved2of5')
check("an even value round-trips unpadded",
      i25.encoded_value() == '123456', i25.encoded_value())
i25_odd = BarcodeElement(0, 0, 60, '12345', symbology='interleaved2of5')
check("an odd one gets a leading zero, not a trailing one",
      i25_odd.encoded_value() == '012345', i25_odd.encoded_value())
i25_checked = BarcodeElement(0, 0, 60, '123456', symbology='interleaved2of5',
                             options=('Y', 'N', 'Y'))
check("its own Mod-10 check digit is added before the even-length padding",
      i25_checked.encoded_value() == '0' + '123456' + code128.ucc_check_digit('123456'),
      i25_checked.encoded_value())

# UPC/EAN Extension: a 2-digit or 5-digit add-on, no check digit at all.
ext2 = BarcodeElement(0, 0, 60, '05', symbology='upcean_extension')
check("two digits stay a two-digit extension",
      ext2.encoded_value() == '05' and sum(ext2.modules()) == 20,
      (ext2.encoded_value(), sum(ext2.modules())))
ext5 = BarcodeElement(0, 0, 60, '12345', symbology='upcean_extension')
check("five digits are a five-digit extension",
      ext5.encoded_value() == '12345' and sum(ext5.modules()) == 47,
      (ext5.encoded_value(), sum(ext5.modules())))
check("the extension's own default prints its line above the bars, not below",
      BarcodeElement(0, 0, 60, '05', symbology='upcean_extension').text_above,
      "^BS's own default for that parameter is Y, unlike every other symbology")

# every one of the four round-trips through its own command, options and all
for symbology, value, options, ratio, expect in (
        ('code39', 'ABC-1', ('N', 'Y', 'Y'), 2.5, '^B3N,Y,60,N,Y\n'),
        ('ean13', '400638133393', ('N', 'Y'), 3.0, '^BEN,60,N,Y\n'),
        ('interleaved2of5', '1234', ('Y', 'N', 'Y'), 2.0, '^B2N,60,Y,N,Y\n'),
        ('upcean_extension', '12', ('N', 'N'), 3.0, '^BSN,60,N,N\n')):
    made = BarcodeElement(1, 2, 60, value, orientation='N', options=options,
                          ratio=ratio, symbology=symbology)
    zpl = made.to_zpl()
    check(f"{symbology} writes its own command", expect in zpl, zpl)
    back = zpl_parser.parse_zpl(f"^XA{zpl}^XZ")[0].elements[0]
    check(f"{symbology} reads back the same element it wrote",
          (back.symbology, back.barcode_value, back.show_text, back.text_above,
           back.check_digit if symbology != 'ean13' and symbology != 'upcean_extension'
           else False)
          == (symbology, value, options[0] != 'N', options[1] == 'Y',
              (options[2] == 'Y') if len(options) > 2 else False),
          (back.symbology, back.barcode_value, back.show_text, back.text_above))

def _qr_square():
    """Drag a QR code's corner handle into a wide, short box."""
    doc = Document()
    el = BarcodeElement(10, 10, barcode_value='MM,AAC-42', symbology='qr',
                        module_width=4)
    doc.elements.append(el)
    was = el.module_width
    el.width, el.height = 400, 120
    geometry.resize_by_handle(doc, el, 'br', 0, 0,
                              {'x': 10, 'y': 10, 'width': 400, 'height': 120})
    return (el.width == el.height, el.module_width != was)


# --- the UPC/EAN family and the rest of the 1-D set --------------------------
from zplcore import (code11 as zpl_code11, code93 as zpl_code93,
                     codabar as zpl_codabar, ean8 as zpl_ean8,
                     msi as zpl_msi, plessey as zpl_plessey,
                     twoof5 as zpl_twoof5, upca as zpl_upca, upce as zpl_upce)

# Each symbology's own fixed length or module count - the thing that is wrong
# first when a guard pattern or a digit table is off by one.
for name, value, modules, shows in (
        ('upca', '03600029145', 95, '036000291452'),
        ('ean8', '9638507', 67, '96385074'),
        ('upce', '4210000526', 51, '04252614'),
        ('code93', 'TEST93', 9 * (6 + 2 + 2) + 1, 'TEST93'),
):
    el = BarcodeElement(0, 0, 60, value, symbology=name)
    check(f"{name} is {modules} modules",
          sum(el.modules()) == modules, sum(el.modules()))
    check(f"and its line shows {shows!r}",
          el.encoded_value() == shows, el.encoded_value())

check("UPC-A pads a short value on the left, as EAN-13 does",
      zpl_upca.normalize('45').startswith('000000000'), zpl_upca.normalize('45'))
check("EAN-8 and UPC-A share one mod-10 check digit, at different lengths",
      zpl_ean8.normalize('1234567')[-1] == code128.ucc_check_digit('1234567')
      and zpl_upca.normalize('03600029145')[-1]
      == code128.ucc_check_digit('03600029145'))

# UPC-E's zero suppression is a table that runs both ways, so a number it
# cannot shorten has no symbol at all: drawing its last six digits would give
# a perfectly readable barcode for a different product code.
for full, short in (('1230000045', '123453'), ('4210000526', '425261'),
                    ('0000000015', '000150'), ('0210000005', '020051')):
    check(f"UPC-E shortens {full} to {short}",
          zpl_upce.compress(full) == short, zpl_upce.compress(full))
    check(f"and {short} stands for {full}", zpl_upce.expand(short) == full,
          zpl_upce.expand(short))
_bad = BarcodeElement(0, 0, 60, '0425000026', symbology='upce')
check("a number UPC-E cannot shorten draws nothing and says why",
      _bad.symbol() == ('linear', []) and 'UPC-E' in (_bad.symbol_error or '')
      and geometry.barcode_layout(_bad)['rects'] == [], _bad.symbol_error)
check("and it still has a footprint, so it can be selected and corrected",
      _bad.width > 0 and _bad.height > 0, (_bad.width, _bad.height))

# Field data of any length, as a printer reads it. One digit more than the
# symbol has room for is its check digit, so the 12 digits under a UPC-A and
# the 13 under an EAN-13 are the same symbol as the first 11 and 12 of them;
# UPC-E is taken in its short form too.
from zplcore import databar as _upc_databar
_upc_commands = {'^BU': 'upca', '^BE': 'ean13', '^B8': 'ean8', '^B9': 'upce'}
_upc_bars = {'upca': lambda value: ean13.bars(value.rjust(13, '0')),
             'ean13': ean13.bars, 'ean8': zpl_ean8.bars, 'upce': zpl_upce.bars}
_upc_seen = json.loads(
    (FIXTURES / 'upc_words.json').read_text(encoding='utf-8'))['symbols']
_upc_off, _upc_refused = [], 0
for _command, _data, _held in _upc_seen:
    _kind = _upc_commands.get(_command) or _upc_databar.kind(_command[4:])
    if _command in _upc_commands:
        _el = BarcodeElement(0, 0, 60, _data, symbology=_kind,
                             options=('Y', 'N', 'Y'))
    else:
        _el = BarcodeElement(0, 0, 60, _data, symbology='databar',
                             params={'databar_type': _command[4:]})
    _, _bars = _el.symbol()
    if _command == '^B9' and not _bars:
        # A number UPC-E can't shorten, which a printer draws another's for
        _upc_refused += 'can shorten' in _el.symbol_error
        continue
    if (_bars != (_upc_bars[_kind](_held) if _held else [])
            or _command in _upc_commands and _el.text_line() != _held):
        _upc_off.append((_command, _data, _held, _el.text_line()))
check(f"{len(_upc_seen)} UPCs and EANs hold the digits a printer's did, "
      "whatever the length of their data", not _upc_off, _upc_off[:4])
check("but for the numbers UPC-E can't shorten", 0 < _upc_refused < 40,
      _upc_refused)
check("a UPC-A or an EAN given its own check digit is the symbol without it",
      [BarcodeElement(0, 0, 60, whole, symbology=name).modules()
       == BarcodeElement(0, 0, 60, whole[:-1], symbology=name).modules()
       for name, whole in (('upca', '036000291452'), ('ean13', '9780201379624'),
                           ('ean8', '96385074'))] == [True] * 3)
check("a UPC-E is taken shortened, with its number system and its check digit",
      [BarcodeElement(0, 0, 60, data, symbology='upce').text_line()
       for data in ('425261', '0425261', '1425261', '9425261', '04252614')]
      == ['04252614', '04252614', '14252614', '04252614', '04252614'])
check("a UPC/EAN extension takes the first five digits, and two or five of them",
      [upcext.normalize(data) for data in
       ('1', '12', '123', '1234567', '1A', 'A1', '12A')]
      == ['01', '12', '00123', '12345', '10', '01', '00120'])

# Printed: the bars of each symbol tests/test_decode.py has to read back
# through a decoder that reports UPC and Codabar differently from one build to
# the next. Captured off a ZT410 at 203 dpi - stored with ^IS and fetched with
# ^HG rather than printed on media - and measured a run at a time: one digit a
# run here, in modules, bar first. The bars settle which symbol was drawn,
# whatever a decoder chooses to call it.
for label, _sym, _value, _params, _printed in (
        ('^BU', 'upca', '03600029145', None,
         '11132111411111432113211321111111212231122221113212312122111'),
        ('^B9', 'upce', '4210000526', None,
         '111231121221321221211142221111111'),
        ('^B9', 'upce', '1230000045', None,
         '111122222121411231112311411111111'),
        ('^BK A,A', 'codabar', '123456',
         {'start_char': 'A', 'stop_char': 'A'},
         '113313111111331111131131331111111131131131111311131111311133131'),
        ('^BK B,C', 'codabar', '12-34',
         {'start_char': 'B', 'stop_char': 'C'},
         '1313113111113311111311311113311133111111113113111113133'),
        ('^BR type 7', 'databar', '12345678901|composite',
         {'databar_type': '7'},
         '11122212122141111321231111411111131212133112321122212122111'),
        ('^BR type 8', 'databar', '4210000526', {'databar_type': '8'},
         '111231121221321221211142221111111'),
):
    _el = BarcodeElement(0, 0, 60, _value, symbology=_sym, params=_params)
    _bars = ''.join(str(m) for m in _el.modules())
    check(f"printed: {label} {_value}'s bars are the printer's, module for "
          f"module", _bars == _printed, _bars)
# The five linear ones also printed at their own ^FO to the dot and as tall as
# their command asked, at ^BY3 and a height of 100. The ^BR pair are placed and
# sized by rules of their own (below), and with a composite half in the data
# the printer draws that too - 99 modules wide, starting 4 modules past the
# ^FO - over a separator, pushing the linear symbol 12 modules down, which this
# app does not; FUNCTIONAL_SPEC.md section 18 says so.

# Code 93's two check characters are not optional the way Code 39's is: ^BA's
# own e says whether the line shows them, not whether the symbol carries them.
check("Code 93's check characters for TEST93 are +6",
      zpl_code93.check_characters('TEST93') == '+6',
      zpl_code93.check_characters('TEST93'))
_c93 = BarcodeElement(0, 0, 60, 'TEST93', symbology='code93')
_c93_shown = BarcodeElement(0, 0, 60, 'TEST93', symbology='code93',
                            options=('Y', 'N', 'Y'))
check("the symbol carries them either way, and only the line changes",
      _c93.modules() == _c93_shown.modules()
      and _c93.encoded_value() == 'TEST93'
      and _c93_shown.encoded_value() == 'TEST93+6',
      (_c93.encoded_value(), _c93_shown.encoded_value()))

# Read back from a ZT410: a character Code 93 has not got is left out, and the
# line writes a shift and the character after it as the one they stand for.
_c93_lines = {
    ("A!B", 'N'): 'AB', ('*ab{', 'Y'): 'ABV-',
    ("'AX'EX'FX'JX'KX'OX'PX'SX", 'N'): '\u25a0[X\u25a0_X;X?X[X_X{X~X',
    ("'TX'UX'VX'WX'YX'1X", 'N'): '\u25a0 X\u25a0@X@X`X\u25a0 X\u25a0 X',
    ('(AX(MX(YX(ZX(1X', 'N'): '!X-X9X:X X',
    ('&AX&ZX&1', 'N'): '\u25a0AX\u25a0ZX\u25a01', (')AX)ZX)1', 'N'): 'aXzX1',
    # a check character that is a shift
    ('AO', 'Y'): 'AO~S', ('AQ', 'Y'): 'AQyY', ('AT', 'Y'): 'AT2&'}
_c93_off = {key: got for key, line in _c93_lines.items()
            for got in [BarcodeElement(0, 0, 60, key[0], symbology='code93',
                                       options=('Y', 'N', key[1])).text_line()]
            if got != f'\u25a1{line}\u25a1'}
check("Code 93's line shows what its shifts stand for, as a printer's does",
      not _c93_off, _c93_off)
check("and its bars leave out a character it has not got",
      zpl_code93.encode('A!b*') == zpl_code93.encode('AB')
      and zpl_code93.encode('A B') != zpl_code93.encode('AB'))
check("an MSI with no digits in it has no line of text",
      [BarcodeElement(0, 0, 60, '-', symbology='msi',
                      params={'msi_check': c, 'msi_show_check': 'N'}).text_line()
       for c in 'ABCD'] == [''] * 4)

# Code 11 is the one command whose e reads backwards: Y is one check
# character and N - the default - is two.
check("^B1's N means two check characters and Y means one",
      (len(zpl_code11.check_characters('123456', 2)),
       len(zpl_code11.check_characters('123456', 1))) == (2, 1))
check("and 123456 checks out to 11, by the C then K weightings",
      zpl_code11.check_characters('123456') == '11',
      zpl_code11.check_characters('123456'))
_c11 = BarcodeElement(0, 0, 60, '123456', symbology='code11')
check("the element defaults to two, as the manual does",
      _c11.code11_check == 'N' and _c11.encoded_value() == '12345611',
      _c11.encoded_value())

# Codabar names its start and stop separately - the whole point of having
# four of them - and they are not data.
_cb = BarcodeElement(0, 0, 60, '12-34', symbology='codabar',
                     params={'start_char': 'B', 'stop_char': 'C'})
check("Codabar's start and stop round-trip through its own command",
      '^BK,N,60,Y,N,B,C\n' in _cb.to_zpl(), _cb.to_zpl())
check("a start character typed into the data is dropped, not drawn",
      zpl_codabar.normalize('A12A') == '12',
      "a second start character mid-symbol is not something a reader gets past")

# MSI's four schemes, and the flag that says whether the line shows what they
# added.
check("MSI's schemes add none, one, two, and a mod 11 then a mod 10",
      [len(zpl_msi.check_digits('1234', s)) for s in 'ABCD'] == [0, 1, 2, 2],
      [zpl_msi.check_digits('1234', s) for s in 'ABCD'])
_msi_hidden = BarcodeElement(0, 0, 60, '1234', symbology='msi')
_msi_shown = BarcodeElement(0, 0, 60, '1234', symbology='msi',
                            params={'msi_show_check': 'Y'})
check("the symbol carries the check digit either way; the line may not",
      _msi_hidden.modules() == _msi_shown.modules()
      and (_msi_hidden.encoded_value(), _msi_shown.encoded_value())
      == ('1234', '12344'),
      (_msi_hidden.encoded_value(), _msi_shown.encoded_value()))

# Plessey's CRC is eight bits over the whole message, and is never optional.
check("Plessey's check is eight bits, shown as two hex digits when asked",
      len(zpl_plessey.check_bits('1234')) == 8
      and BarcodeElement(0, 0, 60, '1234', symbology='plessey',
                         options=('Y', 'N', 'Y')).encoded_value() == '12340D',
      BarcodeElement(0, 0, 60, '1234', symbology='plessey',
                     options=('Y', 'N', 'Y')).encoded_value())

# Both 2 of 5 variants put every bit of information in the bars, and differ
# only in how they start and stop.
_ind = zpl_twoof5.encode('1234')
_std = zpl_twoof5.encode('1234', 'standard2of5')
check("Industrial and Standard 2 of 5 share a digit table and differ at the ends",
      _ind[6:-5] == _std[4:-3] and _ind != _std,
      (len(_ind), len(_std)))
check("every space in both is narrow - all the information is in the bars",
      set(_ind[1::2]) == {1} and set(_std[1::2]) == {1})

# LOGMARS is Code 39 with a check digit that is not optional, and no way to
# switch its interpretation line off.
_log = BarcodeElement(0, 0, 60, '12ab', symbology='logmars')
check("LOGMARS folds to upper case and always adds its Mod-43 digit",
      _log.encoded_value() == '12AB' + code39.mod43_check_digit('12AB'),
      _log.encoded_value())
check("and its command has no f at all, so the line always prints",
      'f' not in zpl_symbology.COMMAND_PARAMS['^BL']
      and BARCODE_FEATURES['logmars']['text'] == 'always'
      and _log.show_text)

# Every new command round-trips through its own parameter order.
for zpl_text, expect in (
        ('^BUN,60,Y,N,N', ('upca', False)),
        ('^B9N,60,Y,N,Y', ('upce', True)),
        ('^B8N,60', ('ean8', False)),
        ('^BAN,60,Y,N,Y', ('code93', True)),
        ('^BKN,N,60,Y,N,D,D', ('codabar', False)),
        ('^B1Y,60', ('code11', False)),
        ('^BMN,C,60,Y,N,Y', ('msi', False)),
        ('^BPN,Y,60', ('plessey', True)),
        ('^BIN,60', ('industrial2of5', False)),
        ('^BJN,60', ('standard2of5', False)),
        ('^BLN,60,N', ('logmars', False))):
    page = f"^XA^PW812^LL1218^FO10,10^BY2\n{zpl_text}\n^FD1234^FS^XZ"
    read = zpl_parser.parse_zpl(page)[0].elements[0]
    check(f"{zpl_text} reads as {expect[0]}",
          (read.symbology, read.check_digit) == expect,
          (read.symbology, read.check_digit))
    check(f"and {zpl_text} writes back the same command",
          zpl_text.split(',')[0] in read.to_zpl(), read.to_zpl().replace(chr(10), ' '))
    again = zpl_parser.parse_zpl(f"^XA{read.to_zpl()}^XZ")[0].elements[0]
    check(f"and {zpl_text} is stable across a second save",
          again.to_zpl() == read.to_zpl(), (read.to_zpl(), again.to_zpl()))

for command in ('^BU', '^B9', '^B8', '^BA', '^BK', '^B1', '^BM', '^BP',
                '^BI', '^BJ', '^BL'):
    check(f"{command} is no longer a command a save would drop",
          workflow.unsupported_commands(
              f"^XA^FO0,0{command}N,60^FD1234^FS^XZ") == [])

# --- ^BZ and ^B5, the postal codes ------------------------------------------
from zplcore import postal as zpl_postal

# The one family drawn as bars of differing height rather than differing
# width: every bar is narrow, every gap the same, and what carries the data is
# how tall each bar is and where it sits.
_post = BarcodeElement(0, 0, 40, '12345', symbology='postal', module_width=3)
check("Postnet is a frame bar, five bars a digit, and a frame bar",
      _post.symbol()[0] == 'postal' and len(_post.symbol()[1]) == 2 + 5 * 6,
      len(_post.symbol()[1]))
check("its check digit brings the digit sum to a multiple of ten",
      zpl_postal.normalize('12345') == '123455'
      and sum(int(c) for c in zpl_postal.normalize('12345')) % 10 == 0,
      zpl_postal.normalize('12345'))
# As a ZT410 did it, for each length up to 15: a digit more than a ZIP code has
# is a check digit already there, so it is left out of the new one's sum and of
# the line, though not of the bars.
check("a POSTNET or PLANET given its own check digit works another out without it",
      [(zpl_postal.normalize('987654321098765'[:n], kind)[-1],
        len(zpl_postal.printed('987654321098765'[:n], kind)))
       for kind in ('postnet', 'planet') for n in (5, 6, 9, 10, 11, 12, 13)]
      == [('5', 5), ('5', 5), ('5', 9), ('5', 9), ('6', 11), ('6', 11),
          ('1', 13)] * 2,
      [zpl_postal.normalize('987654321098765'[:n])
       for n in (5, 6, 9, 10, 11, 12, 13)])
check("two of every digit's five bars are full height",
      all(sum(1 for top, _b in _post.symbol()[1][1 + n * 5:6 + n * 5] if top == 0.0) == 2
          for n in range(6)))
_planet = BarcodeElement(0, 0, 40, '12345', symbology='postal', module_width=3,
                         params={'postal_type': '1'})
check("PLANET is Postnet inverted - three full bars a digit, not two",
      all(sum(1 for top, _b in _planet.symbol()[1][1 + n * 5:6 + n * 5] if top == 0.0) == 3
          for n in range(6)))
check("^B5 is PLANET too, without a type to choose",
      BarcodeElement(0, 0, 40, '12345', symbology='planet').symbol()[1]
      == _planet.symbol()[1])

_imb = BarcodeElement(0, 0, 40, '00123123456123456789', symbology='postal',
                      module_width=3, params={'postal_type': '3'})
check("the Intelligent Mail barcode is always sixty-five bars",
      len(_imb.symbol()[1]) == 65, len(_imb.symbol()[1]))
check("and uses all four of its states, which are four distinct rectangles",
      len({(r[1], r[3]) for r in geometry.barcode_layout(_imb)['rects']}) == 4,
      sorted({(r[1], r[3]) for r in geometry.barcode_layout(_imb)['rects']}))

_reserved = BarcodeElement(0, 0, 40, '12345', symbology='postal',
                           params={'postal_type': '2'})
check("^BZ's reserved type draws nothing rather than a Postnet it never asked for",
      _reserved.symbol() == ('postal', []) and _reserved.symbol_error
      and geometry.barcode_layout(_reserved)['rects'] == [],
      _reserved.symbol_error)

check("a postal barcode's bars are one module wide, two and a half apart",
      all(r[2] == 3 for r in geometry.barcode_layout(_post)['rects'])
      and [r[0] for r in geometry.barcode_layout(_post)['rects'][:3]] == [0, 7, 14])
check("and its footprint is the bars and the gap after each, the last too",
      _post.width == 32 * 7, _post.width)
check("the postal codes print no interpretation line unless asked",
      not _post.show_text and not _planet.show_text
      and BarcodeElement(0, 0, 40, '1', symbology='postal',
                         options=('Y',)).show_text)

for zpl_text, expect in (('^BZN,40', ('postal', '0')),
                         ('^BZN,40,N,N,1', ('postal', '1')),
                         ('^BZN,40,Y,N,3', ('postal', '3')),
                         ('^B5N,40', ('planet', '0'))):
    page = f"^XA^PW812^LL1218^FO10,10^BY3\n{zpl_text}\n^FD12345^FS^XZ"
    read = zpl_parser.parse_zpl(page)[0].elements[0]
    check(f"{zpl_text} reads as {expect[0]} type {expect[1]}",
          (read.symbology, read.postal_type) == expect,
          (read.symbology, read.postal_type))
    check(f"and {zpl_text} writes itself back unchanged",
          zpl_text + '\n' in read.to_zpl(), read.to_zpl().replace(chr(10), ' '))

for command in ('^BZ', '^B5'):
    check(f"{command} is no longer a command a save would drop",
          workflow.unsupported_commands(
              f"^XA^FO0,0{command}N,40^FD12345^FS^XZ") == [])

# --- ^BX, Data Matrix -------------------------------------------------------
from zplcore import datamatrix as zpl_dm

_dm = BarcodeElement(0, 0, 60, 'HELLO', symbology='datamatrix', module_width=8)
check("a Data Matrix is a square grid, sized by the data",
      _dm.symbol()[0] == 'grid' and len(_dm.symbol()[1]) == 12
      and len(_dm.symbol()[1][0]) == 12, len(_dm.symbol()[1]))
check("and its box is that grid at its own module size",
      (_dm.width, _dm.height) == (96, 96), (_dm.width, _dm.height))
check("every symbol's corner is the solid finder pattern",
      _dm.symbol()[1][0][0] and _dm.symbol()[1][-1][0]
      and all(row[0] for row in _dm.symbol()[1])
      and all(_dm.symbol()[1][-1]),
      "left column and bottom row solid, which is what a reader finds it by")
check("and the other two sides alternate",
      [row[-1] for row in _dm.symbol()[1]][:4] == [False, True, False, True]
      and _dm.symbol()[1][0][:4] == [True, False, True, False])

check("only ECC 200 sizes exist, and every one's capacity matches its grid",
      all((rows - 2 * rr) * (cols - 2 * rc) // 8 == data + ecc
          for rows, cols, rr, rc, data, ecc, _b in zpl_dm.SIZES + zpl_dm.RECTANGULAR),
      [(r, c) for r, c, rr, rc, d, e, _b in zpl_dm.SIZES + zpl_dm.RECTANGULAR
       if (r - 2 * rr) * (c - 2 * rc) // 8 != d + e])
check("a rectangular symbol is one of the six ZPL offers",
      (lambda g: (len(g), len(g[0])))(
          zpl_dm.encode('ZEBRA TECH', rectangular=True)) in
      [(r, c) for r, c, *_rest in zpl_dm.RECTANGULAR])
check("forcing rows and columns takes the next size up, never a smaller one",
      len(zpl_dm.encode('AB', rows=26, columns=26)) == 26
      and len(zpl_dm.encode('AB')) < 26)
try:
    zpl_dm.encode('x' * 20, rows=10, columns=10)
    _too_small = False
except ValueError:
    _too_small = True
check("and data that will not fit a forced size is refused, not truncated",
      _too_small, "the manual: 'no symbol is printed'")

# What a printer put in the symbol for a message, codeword for codeword
# (tests/fixtures/datamatrix_words.json): which of the codings that carry it
# decides the symbol's size, and every module follows.
import json as _dm_json
_dm_words = _dm_json.loads((Path(__file__).parent / 'fixtures'
                            / 'datamatrix_words.json').read_text())
_dm_off, _dm_tried = {}, 0
for _asked, _symbols in _dm_words.items():
    if _asked == 'what':
        continue
    _shape = ({'rectangular': True} if _asked == 'rectangular' else
              {'rows': int(_asked), 'columns': int(_asked)}
              if _asked.isdigit() else {})
    for _text, _words in _symbols.items():
        _dm_tried += 1
        _words = list(bytes.fromhex(_words))
        _size = zpl_dm.choose_size(len(_words), **_shape)
        _printed = zpl_dm._framed(zpl_dm._place(
            _size[0] - 2 * _size[2], _size[1] - 2 * _size[3],
            zpl_dm._interleave(_words, _size)), _size)
        try:
            _drawn = zpl_dm.encode(
                _text, escape='_' if _asked == '_' else '', **_shape)
        except ValueError as _exc:
            _drawn = str(_exc)
        if _drawn != _printed:
            _dm_off[_text] = _asked
check(f"a Data Matrix is the symbol a printer drew for its data ({_dm_tried})",
      not _dm_off, dict(list(_dm_off.items())[:8]))
for _text, _why in (('a\u20acb', "a character no byte holds"),
                    ('\u65e5\u672c', "nor two of them")):
    try:
        _said = zpl_dm.encode(_text)
    except ValueError as _exc:
        _said = str(_exc)
    check(f"{_why} is refused by name",
          _said == f"Data Matrix has no way to carry {_text.strip('ab')[0]!r}",
          _said)
_mixed = ['\u00e9' * 5 + '_1' + '\u00e9' * 5, '_1' + '\u00e9' * 8,
          'a' + '>' * 30, '_1_1_1', 'a>' * 20 + '*' * 20, '']
check("and an FNC1 among accents, or a long run of X12's own, ends",
      all(zpl_dm.encode(_text) for _text in _mixed))

check("the encodation is whichever scheme is shortest for this data",
      len(zpl_dm.encode('ZEBRA TECHNOLOGIES CORPORATION'))
      < len(zpl_dm.encode('Zebra Technologies Corporation!')),
      "upper case packs three characters into two codewords; mixed case does not")

# ^BX's escapes. The manual's default is an underscore, or a tilde before
# that, but a printer put _1ABC in the symbol as it stood unless the command
# named the _, and a save left it out of the one that did.
for _named, _wrote, _same in (('', '^BXN,4,200\n', '_1ABC'),
                              (',,,,_', '^BXN,4,200,0,0,6,_\n', None),
                              (',,,,!', '^BXN,4,200,0,0,6,!\n', '_1ABC')):
    _el = zpl_parser.parse_zpl(
        f"^XA^FO10,10^BXN,4,200{_named}^FD_1ABC^FS^XZ")[0].elements[0]
    check(f"^BXN,4,200{_named} takes _1 for "
          + ("two characters" if _same else "an FNC1") + ", and is saved so",
          (_el._grid() == zpl_dm.encode('_1ABC', escape='')) == bool(_same)
          and _wrote in _el.to_zpl(), _el.to_zpl())
check("_d065 is the character with that decimal value, and __ a literal one",
      zpl_dm.encode('AB_d065CD', escape='_') == zpl_dm.encode('ABACD', escape='')
      and zpl_dm.encode('AB__CD', escape='_') == zpl_dm.encode('AB_CD', escape=''))
check("a trailing escape character with nothing after it is just a character",
      zpl_dm.encode('TRAILING_', escape='_') == zpl_dm.encode('TRAILING_', escape=''))

# ^BX with no module size of its own means "fit the symbol into ^BY's
# height", which cannot be known until the data has been encoded.
_sized = zpl_parser.parse_zpl(
    "^XA^PW600^LL600^FO20,20^BY3,3,240^BXN,,200^FDZEBRA TECHNOLOGIES^FS^XZ"
)[0].elements[0]
check("^BX with no module size takes ^BY's height, divided by its own rows",
      _sized.module_width == round(240 / len(_sized.symbol()[1]))
      and abs(_sized.height - 240) <= len(_sized.symbol()[1]),
      (_sized.module_width, _sized.height))
check("and the size it worked out is written back, not left to the printer",
      f"^BXN,{_sized.module_width},200" in _sized.to_zpl(),
      _sized.to_zpl().replace(chr(10), ' '))

_dm_round = BarcodeElement(1, 2, 60, 'ZEBRA TECH', symbology='datamatrix',
                           module_width=6, orientation='N',
                           params={'aspect': '2', 'quality_dm': '200'})
_dm_back = zpl_parser.parse_zpl(f"^XA{_dm_round.to_zpl()}^XZ")[0].elements[0]
check("^BX round-trips its shape and quality",
      (_dm_back.aspect, _dm_back.quality_dm, _dm_back.module_width) == (2, 200, 6),
      (_dm_back.aspect, _dm_back.quality_dm, _dm_back.module_width))
check("a Data Matrix has no interpretation line either",
      not _dm.show_text and geometry.barcode_layout(_dm)['texts'] == [])
check("^BX is no longer a command a save would drop",
      workflow.unsupported_commands("^XA^FO0,0^BXN,8,200^FDHI^FS^XZ") == [])

# --- ^B7, PDF417 ------------------------------------------------------------
from zplcore import pdf417 as zpl_pdf417
from zplcore import pdf417_patterns as zpl_pdf417_patterns

# The low-level table is the standard's own, so it is checked against the
# standard's own rules rather than taken on trust: seventeen modules, eight
# elements alternating bar and space, none wider than six, and each pattern in
# the cluster whose number its bar widths give.
def _pattern_widths(value, bits=17):
    text = format(value, f'0{bits}b')
    runs, current, count = [], text[0], 0
    for bit in text:
        if bit == current:
            count += 1
        else:
            runs.append(count); current = bit; count = 1
    runs.append(count)
    return runs

_wrong = []
for _cluster, _patterns in enumerate(zpl_pdf417_patterns.PATTERNS):
    for _value, _pattern in enumerate(_patterns):
        _w = _pattern_widths(_pattern)
        _bars = _w[0::2]
        if (sum(_w) != 17 or len(_w) != 8 or max(_w) > 6
                or (_bars[0] - _bars[1] + _bars[2] - _bars[3]) % 9 != _cluster * 3):
            _wrong.append((_cluster, _value))
check("every one of the 2787 low-level patterns obeys the standard's rules",
      not _wrong and all(len(p) == 929 for p in zpl_pdf417_patterns.PATTERNS),
      _wrong[:4])

check("each of the four text submodes holds exactly thirty values",
      all(len(table) == 30 for table in
          (zpl_pdf417._UPPER, zpl_pdf417._LOWER, zpl_pdf417._MIXED,
           zpl_pdf417._PUNCT)),
      [len(t) for t in (zpl_pdf417._UPPER, zpl_pdf417._LOWER,
                        zpl_pdf417._MIXED, zpl_pdf417._PUNCT)])
check("and their last three values are switches, not characters",
      zpl_pdf417._UPPER[27:] == '\0\0\0' and zpl_pdf417._LOWER[27:] == '\0\0\0',
      "putting a full stop at 27 made a.b decode as aAk")

_pdf = BarcodeElement(0, 0, 3, 'PDF417 test', symbology='pdf417',
                      module_width=2)
_kind, _grid = _pdf.symbol()
check("PDF417 is rows of modules, each drawn its own height in dots",
      _kind == 'stacked'
      and _pdf.symbol_size()[1] == len(_grid) * _pdf.bar_height,
      (len(_grid), _pdf.bar_height, _pdf.symbol_size()))
check("every row is the same width, and starts and ends on a bar",
      len({len(row) for row in _grid}) == 1
      and all(row[0] and row[-1] for row in _grid))
check("a row is the start, an indicator, the data, an indicator and the stop",
      (len(_grid[0]) - zpl_pdf417.STOP_WIDTH) % zpl_pdf417.CODEWORD == 0,
      len(_grid[0]))

_trunc = BarcodeElement(0, 0, 3, 'PDF417 test', symbology='pdf417',
                        module_width=2, params={'truncate': 'Y'})
check("truncation drops the right indicator and the stop pattern",
      len(_trunc.symbol()[1][0]) < len(_grid[0])
      and len(_trunc.symbol()[1][0]) == len(_grid[0]) - 17 - 18 + 1,
      (len(_grid[0]), len(_trunc.symbol()[1][0])))

check("more security means more codewords, so more rows at the same width",
      len(BarcodeElement(0, 0, 3, 'PDF417 test', symbology='pdf417',
                         params={'security': '5'}).symbol()[1])
      > len(_grid))
check("the columns asked for are the columns drawn",
      len(BarcodeElement(0, 0, 3, 'PDF417 test', symbology='pdf417',
                         module_width=2, params={'columns': '5'}).symbol()[1][0])
      # start, left indicator, five data codewords, right indicator, stop -
      # and the stop is the one pattern that is eighteen modules, not seventeen
      == (5 + 3) * zpl_pdf417.CODEWORD + zpl_pdf417.STOP_WIDTH)

for params, why in (({'columns': '30', 'rows': '31'},
                     "thirty by thirty-one is over the 928 codeword limit"),
                    ({'columns': '1', 'rows': '3'},
                     "one column and three rows holds almost nothing")):
    _over = BarcodeElement(0, 0, 3, 'x' * 300, symbology='pdf417', params=params)
    check(f"a symbol that cannot be built draws nothing - {why}",
          _over.symbol() == ('stacked', []) and _over.symbol_error,
          _over.symbol_error)

# ^B7's h is each row's height in dots - a printer drew ^BY2^B7N,4 in rows 4
# dots tall, where the manual's "multiplied by the module" would make them 8
# - so ^BY's height divided by the rows is what an omitted one means, and a
# rescale scales it as it scales every other height.
_row_sized = zpl_parser.parse_zpl(
    "^XA^PW700^LL500^FO20,20^BY2,3,100^B7N^FDPDF417 test^FS^XZ")[0].elements[0]
check("^B7 with no row height divides ^BY's height by the rows it needs",
      abs(_row_sized.height - 100) <= len(_row_sized.symbol()[1]) / 2
      and _row_sized.bar_height > 1,
      (_row_sized.bar_height, _row_sized.height))
_scaled_doc = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO20,20^BY2^B7N,4,3^FDPDF417^FS^XZ")[0]
_before = _scaled_doc.elements[0].bar_height
_scaled_doc.rescale(300 / 203)
check("a rescale scales the row height in dots, and the module",
      _scaled_doc.elements[0].bar_height == round(_before * 300 / 203)
      and _scaled_doc.elements[0].module_width == 3,
      (_before, _scaled_doc.elements[0].bar_height,
       _scaled_doc.elements[0].module_width))

check("PDF417 writes a ^BY, whose module width it really is drawn at",
      '^BY3' in zpl_parser.parse_zpl(
          "^XA^PW700^LL500^FO20,20^BY3^B7N,8,5^FDHELLO^FS^XZ"
      )[0].elements[0].to_zpl(),
      "only the symbologies carrying their own w in the command leave it out")
check("^B7 is no longer a command a save would drop",
      workflow.unsupported_commands("^XA^FO0,0^B7N,3,5^FDHI^FS^XZ") == [])

# --- ^BF, MicroPDF417 -------------------------------------------------------
from zplcore import micropdf417 as zpl_micropdf417

# The manual's Table 10, p.107: each mode's columns, rows, share of error
# correction codewords, and the most upper-case letters and digits it holds.
# Four figures a mode, all checked, because the table's order is the
# standard's with one size moved - mode 33 is four by four - and because the
# digits only fit if a short run of them goes into numeric mode.
_TABLE_10 = (
    (1, 11, 64, 6, 8), (1, 14, 50, 12, 17), (1, 17, 41, 18, 26),
    (1, 20, 40, 22, 32), (1, 24, 33, 30, 44), (1, 28, 29, 38, 55),
    (2, 8, 50, 14, 20), (2, 11, 41, 24, 35), (2, 14, 32, 36, 52),
    (2, 17, 29, 46, 67), (2, 20, 28, 56, 82), (2, 23, 28, 64, 93),
    (2, 26, 29, 72, 105), (3, 6, 67, 10, 14), (3, 8, 58, 18, 26),
    (3, 10, 53, 26, 38), (3, 12, 50, 34, 49), (3, 15, 47, 46, 67),
    (3, 20, 43, 66, 96), (3, 26, 41, 90, 132), (3, 32, 40, 114, 167),
    (3, 38, 39, 138, 202), (3, 44, 38, 162, 237), (4, 6, 50, 22, 32),
    (4, 8, 44, 34, 49), (4, 10, 40, 46, 67), (4, 12, 38, 58, 85),
    (4, 15, 35, 76, 111), (4, 20, 33, 106, 155), (4, 26, 31, 142, 208),
    (4, 32, 30, 178, 261), (4, 38, 29, 214, 313), (4, 44, 28, 250, 366),
    (4, 4, 50, 14, 20))


def _micro_fits(data, mode):
    return (len(zpl_micropdf417.data_codewords(data))
            <= zpl_micropdf417.capacity(mode))


_table_wrong = []
for _mode, (_c, _r, _pct, _alpha, _digits) in enumerate(_TABLE_10):
    _cols, _rows, _ec = zpl_micropdf417.size(_mode)
    _letters = ('ABCDEFGHIJKLMNOPQRSTUVWXYZ' * 10)[:_alpha + 1]
    _numbers = ('1234567890' * 40)[:_digits + 1]
    if not ((_cols, _rows) == (_c, _r)
            and int(_ec * 100 / (_cols * _rows) + 0.5) == _pct
            and _micro_fits(_letters[:-1], _mode)
            and not _micro_fits(_letters, _mode)
            and _micro_fits(_numbers[:-1], _mode)
            and not _micro_fits(_numbers, _mode)):
        _table_wrong.append(_mode)
check("every ^BF mode is Table 10's size, correction and capacity exactly",
      zpl_micropdf417.MODES == 34 and not _table_wrong, _table_wrong)

# The row address patterns are ten modules, three bars and three spaces, a
# bar first - checked against the standard's rule, as PDF417's are.
_rap_wrong = [value for value in zpl_micropdf417._RAP_SIDE
              + zpl_micropdf417._RAP_CENTRE
              if len(_pattern_widths(value, 10)) != 6
              or not format(value, '010b').startswith('1')]
check("every one of the 104 row address patterns is three bars and three "
      "spaces in ten modules",
      len(zpl_micropdf417._RAP_SIDE) == len(zpl_micropdf417._RAP_CENTRE) == 52
      and not _rap_wrong, [hex(v) for v in _rap_wrong])

# Symbols zint drew (backend/pdf417.c, a separate implementation), one size of
# each column count, as each row's modules in hexadecimal - each filled to
# the last codeword, since zint pads with text latches and a printer does not
# (below).
_ZINT_MICRO = (
    (0, 'HELLO', ('3228632735', '3a2f94c7b5', '3b2fcdd795', '332cc90715',
                  '372f6d0615', '37a9e88635', '33ae391625', '3bab8be725',
                  '39acf897a5', '3daa8207ad', '3caf58c7a9')),
    (6, 'MICRO PDF MIC', ('6450c648b60645', '745e902b0f9745', '7657046b438765',
                          '66516c0e8cf665', '6e5eb60875f6e5', '6f5ba0ecf856f5',
                          '675e85e9108675', '775c4688ebe775')),
    (13, 'ZEBRA 13', ('322863259d39ecd20c645', '3a2eb0249de08aa7ee745',
                      '3b29e0a4dd2178df12765', '332f35c45dc34ce51c665',
                      '372df2f44dfb6e81796e5', '37ade9846d1cce8f226f5')),
    (33, 'LABEL LABEL L', ('69d7eb093c14edd718f221691',
                           '699897cfaf34e9ba70dd1c6b1',
                           '689638c82364c9ae78bb846b9',
                           '68dd30497e74cdf666f4e76bd')))
for _mode, _data, _rows_hex in _ZINT_MICRO:
    _ours = zpl_micropdf417.encode(_data, _mode)
    _width = zpl_micropdf417.dimensions(_mode)[0]
    check(f"^BF mode {_mode} draws {_data!r} module for module as zint does",
          [format(int(''.join('1' if b else '0' for b in row), 2), 'x')
           for row in _ours] == list(_rows_hex)
          and all(len(row) == _width for row in _ours),
          len(_ours))

# The room the data leaves is padded as a printer padded it: eight codewords
# of nothing but text compaction's switches, over and over. Read back from the
# new_commands label's ^BF mode 33, which is these codewords module for module.
_MODE33_PRINTED = [900, 387, 423, 146, 843, 119, 900, 838]
check("^BF pads as a printer does - its mode 33 'Mode 33' module for module",
      zpl_micropdf417.encode('Mode 33', 33)
      == zpl_micropdf417._rows(_MODE33_PRINTED, 33)
      and zpl_micropdf417.PADDING[:8]
      == (900, 838, 779, 867, 865, 898, 868, 839))
_long_pad = zpl_micropdf417.encode('AB', 32)
check("three times over, and then a 900 more before it starts again",
      _long_pad == zpl_micropdf417._rows(
          [900, 1] + (([900, 838, 779, 867, 865, 898, 868, 839] * 3 + [900])
                      * 5)[:124], 32))

# And every mode, filled to capacity with letters: a digest of zint's 34
# symbols, since 34 symbols of up to 44 rows are too many to spell out.
import hashlib as _hashlib
_micro_digest = _hashlib.sha256()
for _mode in range(zpl_micropdf417.MODES):
    _data = ('ABCDEFGHIJKLMNOPQRSTUVWXYZ' * 20)[
        :2 * (zpl_micropdf417.capacity(_mode) - 1)]
    for _row in zpl_micropdf417.encode(_data, _mode):
        _micro_digest.update(bytes(int(b) for b in _row) + b'\n')
check("all 34 modes, each full, are the symbols zint draws for the same data",
      _micro_digest.hexdigest()
      == '25e5d05763a3c8cf8016ee154825a4a3e6715a9f7ef5947e537fb6ca48a2d59b')

check("a message that opens with text latches into it: MicroPDF417 starts in "
      "byte mode",
      zpl_micropdf417.data_codewords('AB')[0] == 900
      and zpl_micropdf417.data_codewords('12345678')[0] == 902,
      (zpl_micropdf417.data_codewords('AB'),
       zpl_micropdf417.data_codewords('12345678')))

# --- how a printer compacts a message -----------------------------------------
# Read back codeword by codeword from ^BF and ^B7 symbols a ZT410 drew into its
# memory: what each of these came out as, less the padding.
_ZT_MICRO = {
    '1': [902, 11],
    '1234567': [902, 13, 782, 767],
    '12345678A': [900, 841, 63, 125, 187, 268, 29],
    'A1234567890123': [900, 28, 32, 94, 156, 218, 270, 32, 119],
    'A12345678901234B': [900, 29, 902, 171, 209, 269, 12, 434, 900, 59],
    'aABCDa': [900, 810, 810, 811, 812, 813, 29],
    'aABCDEa': [900, 810, 868, 1, 63, 147, 29],
    'A!".A': [900, 29, 329, 629, 510],
    'A!".;A': [900, 28, 760, 617, 29, 29],
    'a,.-/b': [900, 810, 865, 407, 499, 897, 59],
    'aABC DE': [900, 810, 868, 1, 86, 94],
    'WXYZ wxyz 7890': [900, 683, 745, 807, 683, 745, 808, 218, 270],
    'A-1234567890123-B': [900, 29, 508, 32, 94, 156, 218, 270, 32, 106, 841],
    'A\x01': [900, 29, 913, 1],
    'A\x01B': [901, 65, 1, 66],
    'ABCD\x01E': [924, 109, 326, 368, 108, 21],
    'ABCDE\x01': [900, 1, 63, 149, 913, 1],
    'ABCDE\x01FGHI': [900, 1, 63, 149, 901, 1, 70, 71, 72, 73],
    'ABCDE\x01FGHIJ': [900, 1, 63, 149, 913, 1, 156, 218, 299],
    'ABCDE\x01\x02FGHIJ': [900, 1, 63, 149, 901, 1, 2, 900, 156, 218, 299],
    '\x01ABCD': [901, 1, 65, 66, 67, 68],
    '\x01ABCDE': [901, 1, 900, 1, 63, 149],
    'ABC\x01\x02\x03': [924, 109, 326, 362, 629, 399],
    '12\x0134': [902, 112, 901, 1, 51, 52],
    'A\x0112345678901234\x02B': [901, 65, 1, 902, 171, 209, 269, 12, 434, 901,
        2, 66],
    'ABCDE\x011234567\x01ABCDE': [900, 1, 63, 149, 913, 1, 841, 63, 125, 187,
        913, 1, 840, 32, 94],
    'ABCDE\x0112345678\x01ABCDE': [900, 1, 63, 149, 913, 1, 902, 138, 628, 478,
        901, 1, 900, 1, 63, 149],
    '\x0112345\x01ABCDE': [901, 1, 902, 124, 745, 901, 1, 900, 1, 63, 149],
}
_ZT_PDF = {
    '1': [841],
    '1234567': [841, 63, 125, 187],
    'A1234567890123': [28, 32, 94, 156, 218, 270, 32, 119],
    'A!".A': [29, 329, 629, 510],
    'WXYZ wxyz 7890': [683, 745, 807, 683, 745, 808, 218, 270],
    'A\x01': [29, 913, 1],
    'A\x01B': [901, 65, 1, 66],
    'ABCDE\x01': [1, 63, 149, 913, 1],
    'ABCDE\x01FGHI': [1, 63, 149, 901, 1, 70, 71, 72, 73],
    '\x01ABCD': [901, 1, 65, 66, 67, 68],
    'ABC\x01\x02\x03': [924, 109, 326, 362, 629, 399],
    '12\x0134': [901, 49, 50, 1, 51, 52],
    'A\x0112345678901234\x02B': [901, 65, 1, 902, 171, 209, 269, 12, 434, 901,
        2, 66],
    'ABCDE\x011234567\x01ABCDE': [1, 63, 149, 913, 1, 841, 63, 125, 187, 913,
        1, 840, 32, 94],
    'ABCDE\x0112345678\x01ABCDE': [1, 63, 149, 913, 1, 902, 138, 628, 478, 901,
        1, 900, 1, 63, 149],
    '\x0112345\x01ABCDE': [913, 1, 841, 63, 125, 913, 1, 840, 32, 94],
    '1234': [841, 63, 149],
    '12345678': [902, 138, 628, 478],
    '123456789': [902, 1, 486, 885, 289],
}
_zt_wrong = {data: zpl_micropdf417.data_codewords(data)
             for data, printed in _ZT_MICRO.items()
             if zpl_micropdf417.data_codewords(data) != printed}
check("printed: ^BF compacts a message as a printer does - five capitals or "
      "four of punctuation latch, fourteen digits are numeric, and short text "
      "goes in with the bytes it meets", not _zt_wrong, _zt_wrong)
_zt_wrong = {data: zpl_pdf417.compact(data)
             for data, printed in _ZT_PDF.items()
             if zpl_pdf417.compact(data) != printed}
check("printed: and so does ^B7, but for starting in text, where fewer than "
      "eight digits stay", not _zt_wrong, _zt_wrong)

# Text that does not fit the size asked for goes in bytes alone if it fits so
_BYTES_PRINTED = [924, 109, 226, 867, 437, 815, 167, 832, 536, 38, 793]
check("printed: letters and digits by turns, too long for their size as text, "
      "go in as bytes",
      zpl_micropdf417.encode('A1b2C3d4E5A1', 23)
      == zpl_micropdf417._rows(_BYTES_PRINTED + [900], 23)
      and zpl_pdf417.byte_codewords('A1b2C3d4E5A1') == _BYTES_PRINTED)
check("and in a ^B7 given both its columns and its rows",
      len(zpl_pdf417.encode('A1b2C3d4E5F6', 2, 7)) == 7
      and [len(zpl_pdf417.encode('A1b2C3d4E5F6', c, r))
           for c, r in ((2, 0), (0, 6))] == [8, 6])
for _encode in (lambda: zpl_micropdf417.encode('A1b2C3d4E5F6g7H8', 23),
                lambda: zpl_pdf417.encode('A1b2C3d4E5F6g7', 2, 7)):
    try:
        _encode()
        _refused = False
    except ValueError:
        _refused = True
    check("printed: nothing is drawn when the bytes do not fit either",
          _refused)

# The manual's own example: ^BY6^BFN,8,3. Its drawing has modules 6 dots
# wide and rows 8 tall, so h is each row's height in dots, not a multiple of
# the module as ^B7's is.
_bf = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO100,100^BY6^BFN,8,3^FDABCDEFGHIJKLMNOPQRSTUV^FS^XZ"
)[0].elements[0]
_bf_kind, _bf_rows = _bf.symbol()
check("^BF is read as a MicroPDF417: one column, twenty rows, for mode 3",
      _bf.symbology == 'micropdf417' and _bf.micro_mode == 3
      and _bf_kind == 'stacked' and len(_bf_rows) == 20
      and len(_bf_rows[0]) == 38 and not _bf.symbol_error,
      (_bf.symbology, _bf_kind, len(_bf_rows), _bf.symbol_error))
check("each row is h dots tall and each module ^BY's w dots wide",
      (_bf.width, _bf.height) == (38 * 6, 20 * 8)
      and _bf.module_width == 6 and _bf.bar_height == 8,
      (_bf.width, _bf.height))
check("the rectangles fill the footprint: rows h dots apart",
      max(y + h for _x, y, _w, h in geometry.barcode_rects(_bf)) == 160
      and {y % 8 for _x, y, _w, _h in geometry.barcode_rects(_bf)} == {0})
check("^BF writes itself back with the ^BY it is drawn at",
      "^FO100,100\n^BY6\n^BFN,8,3\n^FDABCDEFGHIJKLMNOPQRSTUV^FS"
      in _bf.to_zpl(), _bf.to_zpl().replace('\n', ' '))

for _source, _height, _why in (
        ("^BY2,3,30^BF", 2, "^BY's height over its eleven rows, rounded down"),
        ("^BY2,3,65^BF", 5, "and so at any height"),
        ("^BY2,3,65^BFN,,33", 16, "over the four rows of another mode"),
        ("^BF", 1, "a dot when there is no ^BY either: 10 will not go round")):
    _read = zpl_parser.parse_zpl(
        f"^XA^PW812^LL1218^FO10,10{_source}^FDHELLO^FS^XZ")[0].elements[0]
    check(f"an omitted ^BF height is {_why}",
          _read.bar_height == _height, _read.bar_height)
check("and an omitted mode is 0, left off when written back",
      "^BF,2\n" in zpl_parser.parse_zpl(
          "^XA^PW812^LL1218^FO10,10^BY2,3,30^BF^FDHELLO^FS^XZ"
      )[0].elements[0].to_zpl())

_bf_turned = BarcodeElement(0, 0, 4, 'HELLO', module_width=2,
                            orientation='R', symbology='micropdf417',
                            params={'micro_mode': '33'})
check("a turned ^BF has its footprint turned",
      (_bf_turned.width, _bf_turned.height) == (4 * 4, 99 * 2),
      (_bf_turned.width, _bf_turned.height))

_bf_full = BarcodeElement(0, 0, 4, 'X' * 7, module_width=2,
                          symbology='micropdf417')
check("data too long for the mode draws nothing, and keeps that size's "
      "footprint",
      _bf_full.symbol() == ('stacked', []) and _bf_full.symbol_error
      and (_bf_full.width, _bf_full.height) == (38 * 2, 11 * 4),
      (_bf_full.symbol_error, _bf_full.width, _bf_full.height))

_bf_drag = BarcodeElement(0, 0, 4, 'HELLO', module_width=2,
                          symbology='micropdf417')
geometry._resize_barcode(_bf_drag, 38 * 3, 11 * 7)
check("a drag asks for a module width and a row height separately",
      (_bf_drag.module_width, _bf_drag.bar_height) == (3, 7),
      (_bf_drag.module_width, _bf_drag.bar_height))

_bf_doc = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO20,20^BY2^BFN,4,0^FDHELLO^FS^XZ")[0]
_bf_doc.rescale(300 / 203)
check("a rescale scales the row height, which is in dots, and the module",
      (_bf_doc.elements[0].module_width, _bf_doc.elements[0].bar_height)
      == (3, 6),
      (_bf_doc.elements[0].module_width, _bf_doc.elements[0].bar_height))
check("^BF is no longer a command a save would drop",
      workflow.unsupported_commands("^XA^FO0,0^BFN,8,3^FDHI^FS^XZ") == [])

# --- ^FM, a series of PDF417 or MicroPDF417 symbols -------------------------

check("^FM reads one origin a symbol, and e as one excluded",
      zpl_parser.read_multiple_origins("100,100,e,e,100,1200")
      == ((100, 100), None, (100, 1200)),
      zpl_parser.read_multiple_origins("100,100,e,e,100,1200"))
check("a pair that is not two numbers excludes its symbol as e does, and "
      "there are at most sixty",
      zpl_parser.read_multiple_origins("5,x,7") == (None, None)
      and len(zpl_parser.read_multiple_origins(",".join(["1"] * 130))) == 60
      and zpl_parser.read_multiple_origins("") == ())

# The control block a printer wrote into both symbols of the new_commands
# label's MicroPDF417 series, read back from the scan: the marker, the index,
# a file ID of three codewords, the count, and a terminator on the last.
check("the control block is a printer's: the marker, the index, the file ID, "
      "the count, and a terminator on the last",
      zpl_pdf417.control_block(0, 2)
      == (928, 111, 100, 0, 0, 36, 923, 1, 111, 102)
      and zpl_pdf417.control_block(1, 2)
      == (928, 111, 101, 0, 0, 36, 923, 1, 111, 102, 922))
# Symbols zint drew with its own structured append, given the same file ID -
# the last of three PDF417s and the first of two MicroPDF417s: where the
# control block goes after the padding, and what the length descriptor
# counts, as zint has them.
_zint_piece = zpl_pdf417.encode('LASTXPIECE', 3, 0, 2,
                                macro=zpl_pdf417.control_block(2, 3))
check("a PDF417 carrying the last piece of three is zint's module for module",
      [format(int(''.join('1' if b else '0' for b in row), 2), 'x')
       for row in _zint_piece]
      == ['ff547d5f358e1b082e6137d5f3fa29', 'ff547a8438dd19704afce7a903fa29',
          'ff5454f031f258f92e3f5543c3fa29', 'ff546bcfa8411e85eeae06bcfbfa29',
          'ff546b823eac1ae109fa67ae73fa29', 'ff547d7b3abf1a17cfa397afb3fa29',
          'ff5474efbbee5ee4c9bb074efbfa29', 'ff547e97391d9f5b8813d57ee3fa29',
          'ff547e9937e65213cf6f97d3a3fa29'],
      len(_zint_piece))
_zint_micro_piece = zpl_micropdf417.encode('FIR', 7,
                                           zpl_pdf417.control_block(0, 2))
check("and a MicroPDF417 carrying the first of two",
      [format(int(''.join('1' if b else '0' for b in row), 2), 'x')
       for row in _zint_micro_piece]
      == ['6450c649660735', '74537c89f937b5', '765a17ca31f795',
          '665d5c0eae0715', '6e5ae109fa6615', '6f5d5f8d0be635',
          '675e85ecee6625', '775e828c87b725', '735b05ef13d7a5',
          '7b5c742b9ec7ad', '795a78c9a7e7a9'])
check("a PDF417 of 925 to 928 codewords is shaped inside the limit, as 22 by "
      "43 was not",
      all(c * r <= 928 for c, r in (zpl_pdf417._shape(n, 0, 0)
                                    for n in range(925, 929))),
      [zpl_pdf417._shape(n, 0, 0) for n in range(925, 929)])

# Printed: the columns and rows a ^B7 is given when it names neither, as the
# first and the last count of codewords at each number of columns, read off a
# ZT410 at every count to 140 and every few from there on
_SHAPES_PRINTED = {
    1: (4, 20), 2: (21, 42), 3: (43, 72), 4: (73, 105), 5: (106, 145),
    6: (147, 189), 7: (191, 239), 8: (241, 297), 9: (299, 358),
    10: (363, 428), 11: (433, 503), 12: (508, 583), 13: (588, 668),
    14: (673, 753), 15: (758, 853), 16: (858, 928)}
_shapes = {columns: [zpl_pdf417._shape(count, 0, 0) for count in ends]
           for columns, ends in _SHAPES_PRINTED.items()}
check("printed: a PDF417 left to choose is the nearest it can be to twice as "
      "wide as it is tall",
      all(_shapes[columns] == [(columns, -(-count // columns))
                               for count in ends]
          for columns, ends in _SHAPES_PRINTED.items()), _shapes)
check("printed: and a truncated one goes by its own narrower width",
      [zpl_pdf417._shape(n, 0, 0, True) for n in (8, 19, 24, 41, 43, 63, 73)]
      == [(1, 8), (2, 10), (2, 12), (3, 14), (3, 15), (4, 16), (4, 19)])
_b7_plain = zpl_parser.parse_zpl(
    f"^XA^FO10,10^BY1,3,10^B7N,2^FD{'ABCDEFGHIJKLMNOPQRSTUVWXYZ' * 4}^FS^XZ"
    )[0].elements[0]
check("printed: 104 letters are 3 columns by 19 rows, 120 x 38 dots",
      (_b7_plain.width, _b7_plain.height) == (120, 38),
      (_b7_plain.width, _b7_plain.height))
# Printed: a size left to ^BY's height is that height divided, rounded down
for _source, _sizes in (
        ('^BY1,3,{}^B7N,,0,2^FDABCDEFGHIJ', {1: 4, 6: 4, 14: 12, 30: 28,
                                             46: 44, 55: 52}),
        ('^BY1,3,{}^BFN,,0^FDAB', {10: 11, 20: 11, 24: 22, 34: 33, 65: 55}),
        ('^BY2,3,{}^BXN,,200^FDAB', {4: 10, 19: 10, 26: 20, 35: 30, 55: 50})):
    _drawn = {h: zpl_parser.parse_zpl(
        f"^XA^FO10,10{_source.format(h)}^FS^XZ")[0].elements[0].height
        for h in _sizes}
    check(f"printed: {_source[9:12]} with no size of its own rounds ^BY's "
          "height down over its rows", _drawn == _sizes, _drawn)
    _drawn = {h: ImageOps.invert(ZPLRenderer(400, 300).render(
        f"^XA^PW400^LL300^FO10,10{_source.format(h)}^FS^XZ").convert('L')
        ).getbbox()[3] - 10 for h in _sizes}
    check("and the preview draws it that size", _drawn == _sizes, _drawn)

# The manual's own example, p.192: the paragraph seven times over is too
# much for one 9 by 83 symbol, and prints as three.
_MANUAL_PARAGRAPH = (
    "Zebra Technologies Corporation strives to be the expert supplier of "
    "innovative solutions to specialty demand labeling and ticketing problems "
    "of business and government. We will attract and retain the best people "
    "who will understand our customer's needs and provide them with systems, "
    "hardware, software, consumables and service offering the best value, "
    "high quality, and reliable performance, all delivered in a timely "
    "manner") * 7
_fm_doc = zpl_parser.parse_zpl(
    "^XA^PW1218^LL2436^FM100,100,100,600,100,1200^BY2,3^B7N,5,5,9,83,N"
    f"^FD{_MANUAL_PARAGRAPH}^FS^XZ")[0]
_fm = _fm_doc.elements[0]
check("^FM places the manual's three PDF417s, one at each origin",
      len(_fm_doc.elements) == 1 and _fm.in_series()
      and [(dx, dy) for dx, dy, _k, _p in _fm.series()]
      == [(0, 0), (0, 500), (0, 1100)] and not _fm.symbol_error,
      (_fm.origins, _fm.symbol_error))
_one_symbol = _fm.payload_size(*_fm.series()[0][2:])
check("its box is round all three: from the first origin to the last "
      "symbol's far corner",
      (_fm.x, _fm.y, _fm.width, _fm.height)
      == (100, 100, _one_symbol[0], 1100 + _one_symbol[1]),
      (_fm.x, _fm.y, _fm.width, _fm.height, _one_symbol))
check("the three pieces put back together are the message",
      ''.join(zpl_pdf417.series(_MANUAL_PARAGRAPH, 9, 83, 5))
      == _MANUAL_PARAGRAPH
      and len(zpl_pdf417.series(_MANUAL_PARAGRAPH, 9, 83, 5)) == 3)
check("and it writes ^FM back in place of ^FO",
      "^FM100,100,100,600,100,1200\n^BY2\n^B7N,5,5,9,83\n" in _fm.to_zpl()
      and "^FO" not in _fm.to_zpl(), _fm.to_zpl()[:80].replace('\n', ' '))
check("^FM is no longer a command a save would drop",
      workflow.unsupported_commands(
          "^XA^FM10,10,10,300^B7N,5,5^FDHI^FS^XZ") == [])

_fm_skip = zpl_parser.parse_zpl(
    "^XA^PW1218^LL2436^FM100,100,e,e,100,1200^BY2,3^B7N,5,5,9,83,N"
    f"^FD{_MANUAL_PARAGRAPH}^FS^XZ")[0].elements[0]
check("the manual's second example leaves the second symbol out",
      [(dx, dy) for dx, dy, _k, _p in _fm_skip.series()]
      == [(0, 0), (0, 1100)]
      and "^FM100,100,e,e,100,1200\n" in _fm_skip.to_zpl(),
      _fm_skip.origins)
_fm_short = zpl_parser.parse_zpl(
    "^XA^PW1218^LL2436^FM50,50,50,400^BY2^B7N,4,1,4,10"
    f"^FD{'A' * 200}^FS^XZ")[0].elements[0]
# The manual: "if too few are designated, no symbols print" - and a printer
# printed none of a PDF417 cut into four with three origins
check("data cut into more pieces than there are origins prints none of them",
      len(zpl_pdf417.series('A' * 200, 4, 10, 1)) > 2
      and _fm_short.series() == [] and _fm_short.symbol_error
      and (_fm_short.x, _fm_short.y) == (50, 50),
      (len(zpl_pdf417.series('A' * 200, 4, 10, 1)), _fm_short.symbol_error))
_fm_fits = zpl_parser.parse_zpl(
    "^XA^PW1218^LL2436^FM50,50,50,400^BY2^B7N,4,1,4,10^FDSHORT^FS^XZ"
)[0].elements[0]
# A printer gave a ^FM symbol that holds all its data a control block of one
check("data that fits one symbol draws one symbol, one of one, at the first "
      "origin",
      len(_fm_fits.series()) == 1
      and _fm_fits.series()[0][3] == zpl_pdf417.encode(
          'SHORT', 4, 10, 1, macro=zpl_pdf417.control_block(0, 1)))

_fm_micro = zpl_parser.parse_zpl(
    "^XA^PW1218^LL2436^LH10,20^FM30,30,30,400^BY2^BFR,4,22"
    f"^FD{'MICRO' * 40}^FS^XZ")[0]
_fmm = _fm_micro.elements[0]
check("^FM places a MicroPDF417 too, ^LH added to every origin and taken "
      "back out on the way",
      _fmm.in_series() and (_fmm.x, _fmm.y) == (40, 50)
      and len(_fmm.series()) == 2
      and "^FM30,30,30,400\n" in _fm_micro.to_zpl(),
      ((_fmm.x, _fmm.y), _fmm.origins))
check("each turned about its own origin, so the box is two turned symbols "
      "high",
      _fmm.height == 370 + _fmm.payload_size(*_fmm.series()[1][2:])[0],
      (_fmm.height, _fmm.payload_size(*_fmm.series()[1][2:])))

_fm_ignored = zpl_parser.parse_zpl(
    "^XA^FO50,60^FM100,100^BCN,50^FDIGNORED^FS^XZ")[0]
check("^FM ahead of a Code 128 is ignored, as the printer ignores it",
      not _fm_ignored.elements[0].origins
      and (_fm_ignored.elements[0].x, _fm_ignored.elements[0].y) == (50, 60)
      and "^FM" not in _fm_ignored.to_zpl()
      and workflow.unsupported_commands(
          "^XA^FO50,60^FM100,100^BCN,50^FDIGNORED^FS^XZ") == [])

check("a series offers no resize handles", not _fm.resizable)
geometry.move_element(_fm_doc, _fm, 20, 30)
check("a drag moves the whole series",
      "^FM120,130,120,630,120,1230\n" in _fm.to_zpl(),
      _fm.to_zpl()[:40].replace('\n', ' '))
_fm_doc.rescale(300 / 203)
check("a rescale moves each origin as it moves the box",
      _fm.origins == ((0, 0), (0, 739), (0, 1626)),
      _fm.origins)

_fm_chain = zpl_parser.parse_zpl(
    "^XA^PW1218^LL2436^FM100,100,100,600^BY2^B7N,4,1,4,10"
    f"^FD{'A' * 60}^FS^FT,^A0N,30,30^FDAFTER^FS^XZ")[0]
check("a field following a series follows its first origin",
      geometry.typeset_point(_fm_chain.elements[1]) == (100, 100),
      geometry.typeset_point(_fm_chain.elements[1]))

# The preview draws a series where the model puts it - after another field,
# whose ^FO it once added to every origin, and under ^LH, counted once
_FM_PREVIEWED = ("^FM70,300,e,e,440,300,440,400^BY2^B7N,4,1,3,10^FDMacro "
                 "PDF417: this message is cut into three symbols and the "
                 "second is not printed.^FS")
for _before, _how in (("", "on its own"),
                      ("^FO560,600^GB20,20,20^FS", "after an ^FO field"),
                      ("^LH50,40", "under ^LH"),
                      ("^LH50,40^FO560,600^GB20,20,20^FS",
                       "under ^LH, after an ^FO field")):
    _fm_label = f"^XA^PW812^LL1218{_before}{_FM_PREVIEWED}^XZ"
    _fm_series = [e for e in zpl_parser.parse_zpl(_fm_label)[0].elements
                  if e.element_type == 'barcode'][0]
    _fm_ink = ZPLRenderer(812, 1218).render(_fm_label).convert('L').crop(
        (0, 0, 812, 590)).point(lambda v: 255 if v < 128 else 0).getbbox()
    check(f"the preview draws a series in the box the canvas shows ({_how})",
          _fm_ink == (_fm_series.x, _fm_series.y,
                      _fm_series.x + _fm_series.width,
                      _fm_series.y + _fm_series.height),
          (_fm_ink, (_fm_series.x, _fm_series.y, _fm_series.width,
                     _fm_series.height)))

_fm_paste_doc = Document()
_fm_paste_doc.paste_zpl(
    "^XA^FXDESIGNER_DPI:203^FM20,20,20,300^BY2^B7N,4,1,4,10"
    f"^FD{'A' * 60}^FS^XZ")
check("a paste brings the series whole",
      _fm_paste_doc.elements[0].in_series()
      and "^FM20,20,20,300\n" in _fm_paste_doc.to_zpl(),
      _fm_paste_doc.to_zpl()[:200].replace('\n', ' '))

# --- ^BT, TLC39 --------------------------------------------------------------
from zplcore import tlc39 as zpl_tlc39

_TLC = "123456,ABCd12345678901234,5551212,88899"      # the manual's, p.135
check("a TLC39's Code 39 carries the six-digit ECI, and its MicroPDF417 the "
      "rest, its commas asterisks as a printer wrote them",
      zpl_tlc39.split(_TLC) == ('123456', 'ABCd12345678901234*5551212*88899')
      and zpl_tlc39.split("123456789") == ('123456', None)
      and zpl_tlc39.split("123456") == ('123456', None),
      zpl_tlc39.split(_TLC))
for _bad in ("12345", "ABCDEF,SERIAL"):
    try:
        zpl_tlc39.split(_bad)
        _refused = False
    except ValueError:
        _refused = True
    check(f"{_bad!r} is refused: the ECI is six digits", _refused)
check("printed: what is not a letter or a digit is left out, and a comma at "
      "the end",
      [zpl_tlc39.split('123456,' + rest)[1]
       for rest in ('AB-12 c', 'AB,', ',,', 'AB,,CD', 'A.b,(1)/2', '', '\u00e9A')]
      == ['AB12c', 'AB', '*', 'AB**CD', 'Ab*12', '', 'A'])
for _bad, _why in (('A' * 26, '25'), (','.join(['A' * 25] * 6), '150')):
    try:
        zpl_tlc39.split('123456,' + _bad)
        _refused = ''
    except ValueError as exc:
        _refused = str(exc)
    check(f"printed: more than {_why} characters draws nothing",
          _why in _refused, _refused)
check("up to 25 between commas, and 150 in all, is taken",
      len(zpl_tlc39.split('123456,' + ','.join(['A' * 25] * 5 + ['A' * 20])
                          )[1]) == 150)

# How many rows of MicroPDF417 a printer leaves room for goes by the number of
# characters: the last length at each size, read from every length there is
_ROWS_ALONE = {1: 6, 22: 6, 23: 8, 25: 8}
_ROWS_MORE = {13: 6, 14: 8, 20: 8, 21: 10, 27: 10, 28: 12, 34: 12, 35: 15,
              45: 15, 46: 20, 63: 20, 64: 26, 85: 26, 86: 32, 106: 32,
              107: 38, 128: 38, 129: 44, 150: 44}
_rows_laid = lambda rest: zpl_micropdf417.size(
    zpl_tlc39.laid_out_mode(rest))[1]
check("printed: a serial number alone has six rows up to 22 characters and "
      "eight past it",
      {n: _rows_laid('A' * n) for n in _ROWS_ALONE} == _ROWS_ALONE
      and _rows_laid('') == 6,
      {n: _rows_laid('A' * n) for n in _ROWS_ALONE})
check("printed: with more after it, as many as it needs in bytes alone",
      {n: _rows_laid(('A' * 4 + '*') * 30 + 'A' * 150
                     if n > 150 else (('A' * 4 + '*') * 30)[:n - 1] + 'A')
       for n in _ROWS_MORE} == _ROWS_MORE,
      {n: _rows_laid((('A' * 4 + '*') * 30)[:n - 1] + 'A')
       for n in _ROWS_MORE})
# What does not fit the rows left for it: text first, then bytes with no
# linkage flag, then the same a size up, then none at all
_alternate = 'A1b2C3d4E5F6g7H8i9J0k1L2m3'
_UP = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
_micro_of = lambda rest: (len(zpl_tlc39.micro_symbol(rest)[0]),
                          zpl_tlc39.micro_symbol(rest)[1])
check("printed: a serial number too long for its rows is drawn a size up, in "
      "the room of the smaller",
      [_micro_of(rest) for rest in
       (_UP[:20], _UP[:21], _UP[:23], _alternate[:13], _alternate[:14],
        _alternate[:20], _alternate[:23])]
      == [(6, 6), (8, 6), (8, 8), (6, 6), (8, 6), (8, 6), (10, 8)],
      [_micro_of(rest) for rest in (_UP[:20], _UP[:21], _UP[:23])])
check("printed: as text with the linkage flag if that fits, and as bytes "
      "without it if not",
      zpl_tlc39.micro_symbol(_alternate[:10])[0]
      == zpl_micropdf417._rows([918] + zpl_micropdf417.data_codewords(
          _alternate[:10]), 23)
      and zpl_tlc39.micro_symbol(_alternate[:11])[0]
      == zpl_micropdf417._rows(zpl_pdf417.byte_codewords(_alternate[:11])
                               + [900], 23)
      and zpl_tlc39.micro_symbol('')[0]
      == zpl_micropdf417._rows(list(zpl_micropdf417.PADDING[:12]), 23))
_bt_none = BarcodeElement(0, 0, 40, '123456,' + _alternate[:21],
                          symbology='tlc39', module_width=2)
check("a printer leaves the MicroPDF417 off what does not fit a size up "
      "either, and the element says so",
      _bt_none.symbol() == ('dots', [])
      and 'does not fit' in _bt_none.symbol_error, _bt_none.symbol_error)
# Read back from the new_commands label: the linkage flag, then the data in
# text, numeric and text compaction, then a printer's padding
_TLC_PRINTED = [918, 900, 1, 87, 119, 902, 171, 209, 269, 12, 434, 900, 892,
                845, 155, 32, 32, 668, 248, 279, 900, 838, 779, 867, 865, 898,
                868, 839, 900, 838]
check("printed: the linkage flag, then the message as ^BF compacts it, module "
      "for module",
      zpl_micropdf417.encode('ABCd12345678901234*5551212*88899', 26,
                             linked=True)
      == zpl_micropdf417._rows(_TLC_PRINTED, 26))
check("in the twelve rows the manual's example printed in",
      _micro_of('ABCd12345678901234*5551212*88899') == (12, 12))

# Drawn by a ZT410 with these escapes and without them, dot for dot the same;
# the manual gives the first two, for ^B7 and for ^BF
check("a backslash starts an escape in a PDF417's data: \\& a new line, two "
      "of them one, and dropped before anything else or at the end",
      [zpl_pdf417.unescape(d) for d in
       ('ab\\&cd', 'ab\\\\cd', 'ab\\cd', 'ab\\', 'ab\\\\&c', '\\&\\&', 'plain')]
      == ['ab\r\ncd', 'ab\\cd', 'abcd', 'ab', 'ab\\&c', '\r\n\r\n', 'plain'],
      [zpl_pdf417.unescape(d) for d in ('ab\\&cd', 'ab\\\\cd', 'ab\\cd', 'ab\\')])


def _escaped(symbology, value, **more):
    """The symbol a ^B7 or a ^BF makes of `value`."""
    elem = BarcodeElement(0, 0, 8, value, symbology=symbology, **more)
    elem.micro_mode = 25                # room for all of these
    return elem.symbol()


check("so both draw what a printer reads, whether typed or in ^FH's hex",
      all(_escaped(_sym, 'ab\\&cd') == _escaped(
              _sym, 'ab_0D_0Acd', hex_indicator='_')
          == _escaped(_sym, 'ab_5C&cd', hex_indicator='_')
          != _escaped(_sym, 'ab&cd')
          and _escaped(_sym, 'ab\\cd') == _escaped(_sym, 'abcd')
          for _sym in ('pdf417', 'micropdf417')))
_esc_text = 'word \\& Zebra \\\\ 77 ' * 20
_esc_series = zpl_parser.parse_zpl(
    "^XA^FM20,20,20,220,20,420,20,620,20,820,20,1020^BY2^B7N,3,2,6,20"
    f"^FD{_esc_text}^FS^XZ")[0].elements[0].series_symbols()
check("and an ^FM series is cut up after they are read, not through one",
      len(_esc_series) > 1 and [_rows for _k, _rows in _esc_series]
      == [zpl_pdf417.encode(_piece, columns=6, rows=20, security=2,
                            macro=zpl_pdf417.control_block(
                                _n, len(_esc_series)))
          for _n, _piece in enumerate(zpl_pdf417.series(
              'word \r\n Zebra \\ 77 ' * 20, 6, 20, 2))],
      len(_esc_series))
check("while a Data Matrix, an Aztec and a Code 128 keep theirs, as printed",
      all(BarcodeElement(0, 0, 8, 'ab\\cd', symbology=_sym).symbol()
          != BarcodeElement(0, 0, 8, 'abcd', symbology=_sym).symbol()
          for _sym in ('datamatrix', 'aztec', 'code128')))

_bt_doc = zpl_parser.parse_zpl(f"^XA^FO100,100^BT^FD{_TLC}^FS^XZ")[0]
_bt = _bt_doc.elements[0]
check("^BT is read as a TLC39, at a 203 dpi head's defaults",
      _bt.symbology == 'tlc39' and not _bt.symbol_error
      and (_bt.module_width, _bt.ratio, _bt.bar_height, _bt.micro_width,
           _bt.micro_height) == (2, 2.0, 40, 2, 4),
      (_bt.module_width, _bt.ratio, _bt.bar_height, _bt.micro_width,
       _bt.micro_height, _bt.symbol_error))
_bt_runs = _bt.symbol()[1].runs
# As printed: the MicroPDF417 a module in and a dot down, 198 x 48;
# the Code 39 a module under it, 206 x 40, at the left; and the T a quiet
# zone past it, 24 wide, 8 dots past each end - 250 x 99 in all
_bt_at = lambda x0, x1, y0, y1: sorted({(x, y) for x, y, n in _bt_runs
                                        if x0 <= x < x1 and y0 <= y < y1})
check("the MicroPDF417 goes above the Code 39, and a T beside it, as a "
      "printer drew them",
      (_bt.width, _bt.height) == (250, 99)
      and min(y for x, y, _l in _bt_runs if x >= 2 and y < 49) == 1
      and min(x for x, y, _l in _bt_runs if y < 49) == 2
      and min(y for x, y, _l in _bt_runs if y >= 50 and x < 206) == 51
      and max(y for x, y, _l in _bt_runs if x < 206) == 90
      and min(x for x, y, _l in _bt_runs if y >= 51) == 0
      and (min(x for x, y, _l in _bt_runs if x >= 207),
           min(y for x, y, _l in _bt_runs if x >= 207),
           max(y for x, y, _l in _bt_runs if x >= 207)) == (226, 43, 98),
      (_bt.width, _bt.height))
# Printed: w1, r1, h1, w2 and h2 each on its own, as the Code 39's first and
# last row, the T's left edge, its first and last row, and its right edge -
# from the ^FO's own dot
_BT_PRINTED = {
    (2, 2.0, 40, 2, 4): (27, 67, 226, 19, 75, 250),
    (1, 2.0, 40, 2, 4): (26, 66, 113, 18, 74, 125),
    (3, 2.0, 40, 2, 4): (28, 68, 339, 20, 76, 375),
    (4, 2.0, 40, 2, 4): (29, 69, 452, 21, 77, 500),
    (2, 2.0, 80, 2, 4): (27, 107, 226, 10, 124, 250),
    (2, 2.0, 20, 2, 4): (27, 47, 226, 23, 51, 250),
    (2, 2.0, 40, 5, 4): (27, 67, 226, 19, 75, 250),
    (2, 2.0, 40, 2, 2): (15, 55, 226, 7, 63, 250),
    (2, 2.0, 40, 2, 8): (51, 91, 226, 43, 99, 250),
    (2, 2.0, 60, 1, 1): (9, 69, 226, -3, 81, 250),
    (2, 2.0, 150, 1, 1): (9, 159, 226, -23, 191, 250),
    (1, 2.3, 12, 1, 1): (8, 20, 120, 6, 22, 132),
    (2, 2.7, 12, 1, 1): (9, 21, 259, 7, 23, 286),
    (3, 2.4, 12, 1, 1): (10, 22, 367, 8, 24, 406),
    (3, 2.5, 12, 1, 1): (10, 22, 375, 8, 24, 414),
    (4, 2.9, 12, 1, 1): (11, 23, 538, 9, 25, 595),
}


def _bt_parts(sizes):
    whole = zpl_tlc39.symbol('123456,A', *sizes)
    code = [y for x, y, _l in whole.runs if x == 0]
    # Nothing but the T is in the last row, and it goes up unbroken from there
    link = min(x for x, y, _l in whole.runs if y == whole.height - 1)
    rows = {y for x, y, _l in whole.runs if x == link}
    top = whole.height - 1
    while top - 1 in rows:
        top -= 1
    return code[0], code[-1] + 1, link, top, whole.height, whole.width


_bt_wrong = {sizes: _bt_parts(sizes) for sizes, printed in _BT_PRINTED.items()
             if _bt_parts(sizes) != printed}
check("printed: each part of a TLC39 goes with the size it goes with",
      not _bt_wrong, _bt_wrong)
check("printed: the MicroPDF417 is one Code 39 module in and one dot down, "
      "whatever its own modules are",
      all((min(x for x, y, _l in runs if y == 1), min(y for _x, y, _l in runs))
          == (w1, 1) for w1, w2 in ((1, 1), (3, 1), (2, 4), (4, 2))
          for runs in [zpl_tlc39.symbol('123456,A', w1, 2.0, 10, w2, 4).runs]))
_LINK_PRINTED = {5: 1, 12: 2, 20: 4, 35: 7, 40: 8, 50: 10, 65: 13, 70: 14,
                 80: 17, 90: 19, 100: 21, 120: 25, 150: 32, 400: 85, 500: 106,
                 600: 128, 700: 149, 3000: 640, 4000: 854, 4500: 961,
                 5000: 1067, 5170: 1104}
_overhangs = {h: int(h * zpl_tlc39._LINK_OVERHANG) for h in _LINK_PRINTED}
check("printed: the T stands past the Code 39 by a part of its height",
      _overhangs == _LINK_PRINTED,
      {h: (v, _LINK_PRINTED[h]) for h, v in _overhangs.items()
       if v != _LINK_PRINTED[h]})

# Printed: where a turned one stands, and that an ^FT names the last row of
# the Code 39 - as the box of the ink
def _ink_of(zpl, width=832, height=1243):
    return ZPLRenderer(width, height).render(
        f"^XA{zpl}^XZ").convert('L').point(
        lambda v: 255 if v < 128 else 0).getbbox()


_BT_TURNED = {
    '^FO20,50^BTN': (20, 51, 270, 125), '^FO310,50^BTR': (310, 50, 384, 300),
    '^FO420,50^BTI': (420, 50, 670, 124), '^FO720,50^BTB': (721, 50, 795, 300),
    '^FT20,750^BTN': (20, 685, 270, 759),
    '^FT310,750^BTR': (302, 750, 376, 1000),
    '^FT420,750^BTI': (170, 742, 420, 816),
    '^FT720,750^BTB': (655, 500, 729, 750)}
_turned = {at: _ink_of(at + ',2,2.0,40,2,4^FD123456,A^FS') for at in _BT_TURNED}
check("printed: a TLC39 stands at its ^FO and ^FT at every turn as a printer "
      "put it", _turned == _BT_TURNED, _turned)
# A T that reaches up past the ^FO, and a MicroPDF417 wider than the Code 39
_BT_PAST = {
    '^FO200,250^BTN,2,2.0,150,2,1^FD123456,A': (200, 227, 450, 441),
    '^FO200,700^BTI,1,2.0,20,2,4^FD123456,ABCDEFGHIJKLMNOPQRSTUV':
        (126, 700, 325, 757)}
_past = {at: _ink_of(at + '^FS') for at in _BT_PAST}
check("printed: and what reaches past its corner is drawn past it",
      _past == _BT_PAST, _past)
_bt_tall = zpl_parser.parse_zpl(
    "^XA^FO200,250^BTN,2,2.0,150,2,1^FD123456,A^FS^XZ")[0].elements[0]
check("its box holds the whole of the T, and its ^FO is written back",
      (_bt_tall.y, _bt_tall.height) == (227, 214)
      and "^FO200,250\n" in _bt_tall.to_zpl(),
      (_bt_tall.y, _bt_tall.height, _bt_tall.to_zpl()))
check("and ^BT writes every parameter back, and no ^BY",
      "^FO100,100\n^BT,2,2.0,40,2,4\n" in _bt.to_zpl()
      and "^BY" not in _bt.to_zpl(), _bt.to_zpl().replace('\n', ' '))
for _dpi, _expect in ((300, (2, 60, 2, 4)), (600, (4, 120, 4, 8))):
    _at = zpl_parser.parse_zpl(
        f"^XA^FXDESIGNER_DPI:{_dpi}^FO10,10^BT^FD{_TLC}^FS^XZ")[0].elements[0]
    check(f"^BT's defaults at {_dpi} dpi are the manual's for that head",
          (_at.module_width, _at.bar_height, _at.micro_width, _at.micro_height)
          == _expect,
          (_at.module_width, _at.bar_height, _at.micro_width,
           _at.micro_height))
_bt_given = zpl_parser.parse_zpl(
    f"^XA^FO10,10^BY4,3.0,90^BTR,3,2.5,50,3,6^FD{_TLC}^FS^XZ")[0].elements[0]
check("its own ratio and sizes are its own, not ^BY's",
      (_bt_given.module_width, _bt_given.ratio, _bt_given.bar_height,
       _bt_given.micro_width, _bt_given.micro_height) == (3, 2.5, 50, 3, 6)
      and "^BTR,3,2.5,50,3,6\n" in _bt_given.to_zpl(),
      _bt_given.to_zpl().replace('\n', ' '))
check("a turned TLC39 has its footprint turned",
      (_bt_given.width, _bt_given.height)
      == zpl_tlc39.symbol(_TLC, 3, 2.5, 50, 3, 6)[1::-1])
check("a ratio outside 2.0 to 3.0 is held to it",
      zpl_parser.parse_zpl(f"^XA^FO10,10^BTN,2,4.5^FD{_TLC}^FS^XZ"
                           )[0].elements[0].ratio == 3.0)
_bt_bad = zpl_parser.parse_zpl(
    "^XA^FO10,10^BT^FD12AB56^FS^XZ")[0].elements[0]
check("an ECI that is not six digits draws nothing and keeps the Code 39's "
      "footprint",
      _bt_bad.symbol() == ('dots', []) and 'ECI' in _bt_bad.symbol_error
      and (_bt_bad.width, _bt_bad.height) == (206, 40),
      (_bt_bad.symbol_error, _bt_bad.width, _bt_bad.height))
check("a TLC39 offers no resize handles", not _bt.resizable)
_bt_doc.rescale(300 / 203)
check("a rescale scales both symbols' sizes",
      (_bt.module_width, _bt.bar_height, _bt.micro_width, _bt.micro_height)
      == (3, 59, 3, 6),
      (_bt.module_width, _bt.bar_height, _bt.micro_width, _bt.micro_height))
check("^BT is no longer a command a save would drop",
      workflow.unsupported_commands(f"^XA^FO0,0^BT^FD{_TLC}^FS^XZ") == [])

# --- ^B0, Aztec Code --------------------------------------------------------
from zplcore import aztec as zpl_aztec

# The Reed-Solomon behind Aztec runs over four different fields depending on
# how big the symbol is, and a fifth for the mode message. A systematic
# codeword must vanish at each of the generator's roots, which is a check on
# all five that does not depend on drawing anything.
_rs_bad = []
for _width in (4, 6, 8, 10, 12):
    _exp, _log = zpl_aztec._field(_width)
    _mul = lambda a, b: 0 if a == 0 or b == 0 else _exp[_log[a] + _log[b]]
    _data = [(i * 37 + 5) % ((1 << _width) - 1) + 1 for i in range(6)]
    for _count in (3, 5, 8):
        _word = _data + zpl_aztec.error_codewords(_data, _count, _width)
        for _power in range(1, _count + 1):
            _total = 0
            for _value in _word:
                _total = _mul(_total, _exp[_power]) ^ _value
            if _total:
                _rs_bad.append((_width, _count, _power))
check("every Aztec field's Reed-Solomon leaves no syndrome behind",
      not _rs_bad, _rs_bad[:4])

# No codeword may be all ones or all zeros, since a reader uses those to find
# its way. Getting the stuffing wrong shifts every bit after it, which is a
# symbol that decodes to nothing at all.
for _width in (6, 8, 10, 12):
    _stuffed = zpl_aztec._stuffed([0] * (_width * 4), _width)
    _words = [_stuffed[i:i + _width] for i in range(0, len(_stuffed), _width)]
    check(f"a run of zeros is stuffed at width {_width}",
          all(any(word) for word in _words) and len(_stuffed) > _width * 4,
          (len(_stuffed), _width * 4))
    _stuffed = zpl_aztec._stuffed([1] * (_width * 4), _width)
    _words = [_stuffed[i:i + _width] for i in range(0, len(_stuffed), _width)]
    check(f"and a run of ones is too, at width {_width}",
          all(not all(word) for word in _words))

_az = BarcodeElement(0, 0, 60, 'Aztec test', symbology='aztec', module_width=6)
check("an Aztec symbol is a square grid of odd size, so it has a centre",
      _az.symbol()[0] == 'grid' and len(_az.symbol()[1]) % 2 == 1
      and len(_az.symbol()[1]) == len(_az.symbol()[1][0]),
      len(_az.symbol()[1]))
_centre = len(_az.symbol()[1]) // 2
check("its bullseye is rings of alternating dark and light about that centre",
      _az.symbol()[1][_centre][_centre]
      and not _az.symbol()[1][_centre][_centre + 1]
      and _az.symbol()[1][_centre][_centre + 2]
      and not _az.symbol()[1][_centre][_centre + 3]
      and _az.symbol()[1][_centre][_centre + 4])
check("and its box is that grid at the magnification the command gives",
      (_az.width, _az.height) == (len(_az.symbol()[1]) * 6,) * 2,
      (_az.width, _az.height))

# ^B0's d carries two different things in one number.
for value, shape in ((0, (0, None)), (50, (0, None)), (101, (1, True)),
                     (104, (4, True)), (201, (1, False)), (232, (32, False))):
    _el = BarcodeElement(0, 0, 60, 'x', symbology='aztec',
                         params={'aztec_size': str(value)})
    check(f"^B0's d of {value} asks for layers {shape[0]}, compact {shape[1]}",
          _el._aztec_shape()[:2] == shape, _el._aztec_shape())
check("a percentage asks for more correction, not a bigger symbol outright",
      BarcodeElement(0, 0, 60, 'x', symbology='aztec',
                     params={'aztec_size': '95'})._aztec_shape()[2] == 95)
check("forcing four compact layers gives a symbol of exactly that size",
      len(BarcodeElement(0, 0, 60, 'x', symbology='aztec',
                         params={'aztec_size': '104'}).symbol()[1]) == 11 + 4 * 4)

# What a printer put in the symbol for a message (tests/fixtures/
# aztec_words.json): which modes it goes through, how big a symbol that takes
# at each correction, and a byte for an accented letter.
_az_words = _dm_json.loads((Path(__file__).parent / 'fixtures'
                            / 'aztec_words.json').read_text())
_az_off, _az_tried = {}, 0
for _asked, _symbols in _az_words.items():
    if _asked == 'what':
        continue
    _shape = BarcodeElement(symbology='aztec', params={
        'aztec_size': _asked or '0'})._aztec_shape()
    for _text, _printed in _symbols.items():
        _az_tried += 1
        _size, _hex = _printed.split()
        try:
            _bits = zpl_aztec._encode_text(_text)
            _layers, _compact, _total, _width = zpl_aztec._choose(
                _bits, *_shape)
            _stuffed = zpl_aztec._stuffed(_bits, _width)
            _drawn = (f"{_layers}{'c' if _compact else 'f'}", [
                int(''.join(map(str, (_stuffed[i:i + _width]
                                      + [1] * _width)[:_width])), 2)
                for i in range(0, len(_stuffed), _width)])
        except ValueError as _exc:
            _drawn = str(_exc)
        if _drawn != (_size, [int(_hex[i:i + 3], 16)
                              for i in range(0, len(_hex), 3)]):
            _az_off[_text] = (_asked, _size, _drawn[0])
check(f"an Aztec is the symbol a printer drew for its data ({_az_tried})",
      not _az_off, (len(_az_off), dict(list(_az_off.items())[:6])))


def _az_refusal(text, **shape):
    try:
        return len(zpl_aztec.encode(text, **shape))
    except ValueError as exc:
        return str(exc)


check("a character the printer leaves out of an Aztec is refused by name",
      _az_refusal('A\u20acB') == "Aztec has no way to carry '\u20ac'",
      _az_refusal('A\u20acB'))
# 5% of a symbol is less than the stuffing adds to ten of these, and the
# printer drew a symbol with its last codewords missing.
check("correction too small for the data is refused rather than drawn whole",
      'too little for this data' in str(_az_refusal('\u00ff' * 10, percent=5))
      and _az_refusal('\u00ff' * 10, percent=23) == 19,
      (_az_refusal('\u00ff' * 10, percent=5),
       _az_refusal('\u00ff' * 10, percent=23)))
check("a message that leaves its forced size no correction is still drawn",
      _az_refusal('A' * 48, layers=2, compact=True) == 19,
      _az_refusal('A' * 48, layers=2, compact=True))
check("and one too long for it is refused, not truncated",
      'too much data for an Aztec code of this size'
      in str(_az_refusal('A' * 49, layers=2, compact=True)),
      _az_refusal('A' * 49, layers=2, compact=True))
check("nor is a run of bytes longer than an Aztec can count",
      'in a row' in str(_az_refusal('\u00e9' * 2100, layers=32,
                                    compact=False)),
      _az_refusal('\u00e9' * 2100, layers=32, compact=False))

_rune = BarcodeElement(0, 0, 60, '42', symbology='aztec',
                       params={'aztec_size': '300'})
check("an Aztec Rune is carried but not drawn - it holds a number, not a message",
      _rune.symbol() == ('grid', []) and 'Rune' in (_rune.symbol_error or ''),
      _rune.symbol_error)

# ^BO is ^B0 spelled with the letter, which the manual lists twice.
_alias = zpl_parser.parse_zpl(
    "^XA^PW700^LL500^FO20,20^BON,4^FDalias^FS^XZ")[0].elements[0]
check("^BO reads as the same symbology as ^B0",
      _alias.symbology == 'aztec' and _alias.module_width == 4)
check("and comes back spelled ^B0, the one this designer writes",
      '^B0N,4' in _alias.to_zpl(), _alias.to_zpl().replace(chr(10), ' '))

_az_round = zpl_parser.parse_zpl(
    "^XA^PW700^LL500^FO20,20^B0R,7,N,0,N,1,0^FDlabel 7^FS^XZ")[0].elements[0]
check("the manual's own ^B0 example round-trips every parameter",
      '^B0R,7,N,0,N,1,0' in _az_round.to_zpl(),
      _az_round.to_zpl().replace(chr(10), ' '))
check("^B0 carries no ^BY, whose module width it is not drawn at",
      '^BY' not in _az_round.to_zpl())
for command in ('^B0', '^BO'):
    check(f"{command} is no longer a command a save would drop",
          workflow.unsupported_commands(
              f"^XA^FO0,0{command}N,4^FDHI^FS^XZ") == [])

# --- ^BD, UPS MaxiCode -----------------------------------------------------
from zplcore import fields as zpl_fields, maxicode as zpl_maxicode
from zplcore.maxicode_map import MODULE_BITS as _MAXI_BITS, DARK as _MAXI_DARK
from PySide2.QtWidgets import (QComboBox as _QComboBox,
                               QDialogButtonBox as _QDialogButtonBox,
                               QLineEdit as _QLineEdit,
                               QPushButton as _QPushButton)

# The manual's own example: a US parcel's sorting code - class of service 001,
# country 840, ZIP 15238-2802 - and then the UPS message, fields separated by
# GS, formats by RS and ended with EOT, all written as ^FH escapes.
_UPS = ("001840152382802[)>_1E01_1D961Z00004951_1DUPSN_1D_06X610_1D159_1D1234567"
        "_1D1/1_1D_1DY_1D634 ALPHA DR_1DPITTSBURGH_1DPA_1E_04")
_UPS_LABEL = f"^XA^PW812^LL1218^FO50,50^BD^FH^FD{_UPS}^FS^XZ"

# Every one of the 864 codeword bits has exactly one module, and the modules
# a reader orients itself by are none of them.
_placed = sorted(bit for row in _MAXI_BITS for bit in row if bit >= 0)
check("the MaxiCode module map places every codeword bit exactly once",
      _placed == list(range(864)) and len(_MAXI_BITS) == 33
      and all(len(row) == 30 for row in _MAXI_BITS))
check("and the thirteen orientation and filler modules are always dark",
      sum(row.count(_MAXI_DARK) for row in _MAXI_BITS) == 13
      and all(zpl_maxicode.encode('X', 4)[r][c]
              for r, row in enumerate(_MAXI_BITS)
              for c, bit in enumerate(row) if bit == _MAXI_DARK))

# The primary's correction covers its ten codewords; the secondary's is split
# between its odd and even codewords, twenty each in the standard modes and
# twenty-eight in mode 5. Each must vanish at every root of its generator.
_exp6, _log6 = zpl_aztec._field(6)


def _syndromes(word, count):
    bad = []
    for power in range(1, count + 1):
        total = 0
        for value in word:
            total = (0 if total == 0 else _exp6[_log6[total] + power]) ^ value
        if total:
            bad.append(power)
    return bad


for _mode, _correction in ((2, 40), (3, 40), (4, 40), (5, 56), (6, 40)):
    _data = {2: zpl_fields.decode_hex(_UPS, '_'),
             3: "066826ABC123[)>\x1e01\x1d96INTL\x1e\x04"}.get(
                 _mode, "MAXICODE 123456789 mixed Case, Été")
    _words = zpl_maxicode.codewords(_data, _mode)
    _body = _words[20:]
    check(f"mode {_mode}: 144 codewords whose three corrections all check out",
          len(_words) == 144 and not _syndromes(_words[:20], 10)
          and not _syndromes(_body[0::2], _correction // 2)
          and not _syndromes(_body[1::2], _correction // 2),
          (_syndromes(_words[:20], 10), _syndromes(_body[0::2], _correction // 2),
           _syndromes(_body[1::2], _correction // 2)))


# The sorting code is packed as bits across the primary's first ten
# codewords, in an order the standard fixes. Read back through those bit
# numbers - 1 is the top bit of codeword 0 - it has to be what was written.
def _primary_bits(words, positions):
    value = 0
    for position in positions:
        index = position - 1
        value = (value << 1) | ((words[index // 6] >> (5 - index % 6)) & 1)
    return value


_POSTCODE = (33, 34, 35, 36, 25, 26, 27, 28, 29, 30, 19, 20, 21, 22, 23, 24,
             13, 14, 15, 16, 17, 18, 7, 8, 9, 10, 11, 12, 1, 2)
_COUNTRY = (53, 54, 43, 44, 45, 46, 47, 48, 37, 38)
_SERVICE = (55, 56, 57, 58, 59, 60, 49, 50, 51, 52)
_us = zpl_maxicode.codewords(zpl_fields.decode_hex(_UPS, '_'), 2)
check("mode 2 packs the ZIP+4, the country and the class of service",
      (_us[0] & 0x0F, _primary_bits(_us, _POSTCODE),
       _primary_bits(_us, (39, 40, 41, 42, 31, 32)),
       _primary_bits(_us, _COUNTRY), _primary_bits(_us, _SERVICE))
      == (2, 152382802, 9, 840, 1),
      (_us[0] & 0x0F, _primary_bits(_us, _POSTCODE), _primary_bits(_us, _COUNTRY),
       _primary_bits(_us, _SERVICE)))
_intl = zpl_maxicode.codewords("066826ab1 c2", 3)
_letters = [_primary_bits(_intl, bits) for bits in (
    (39, 40, 41, 42, 31, 32), (33, 34, 35, 36, 25, 26), (27, 28, 29, 30, 19, 20),
    (21, 22, 23, 24, 13, 14), (15, 16, 17, 18, 7, 8), (9, 10, 11, 12, 1, 2))]
check("mode 3 packs six letters and digits, upper-cased, in code set A",
      (_intl[0] & 0x0F, ''.join(zpl_maxicode.CODE_SETS['A'][v] for v in _letters),
       _primary_bits(_intl, _COUNTRY), _primary_bits(_intl, _SERVICE))
      == (3, 'AB1 C2', 826, 66),
      (_letters, _primary_bits(_intl, _COUNTRY), _primary_bits(_intl, _SERVICE)))

# Structured append is a PAD and one codeword - which symbol of how many - at
# the head of the message, and only when there is more than one symbol.
_sa = zpl_maxicode.codewords("PART", 4, 3, 5)
check("symbol 3 of 5 opens its message with PAD and (3-1)<<3 | (5-1)",
      _sa[1:3] == [33, (2 << 3) | 4], _sa[:4])
check("and a symbol that is one of one says nothing of the kind",
      zpl_maxicode.codewords("PART", 4, 1, 1)[1] != 33)

# Nine digits in a row go in as one number, five codewords after an NS, which
# is a third of what writing them out costs.
check("nine digits are packed behind a Numeric Shift",
      zpl_maxicode.codewords("123456789", 4)[1:7]
      == [31] + [(123456789 >> s) & 0x3F for s in (24, 18, 12, 6, 0)],
      zpl_maxicode.codewords("123456789", 4)[1:7])
check("every character from 0 to 255 has a code set that carries it",
      all(chr(c) in zpl_maxicode._WHERE for c in range(256)))
try:
    zpl_maxicode.codewords("x" * 100, 5)
    _too_long = None
except ValueError as exc:
    _too_long = str(exc)
check("a message too long for the mode says so rather than truncating",
      _too_long is not None and 'mode 5 holds 77' in _too_long, _too_long)

# Reading it: the manual's example, with no orientation, height, magnification
# or ^BY, comes back written the same way.
_maxi = zpl_parser.parse_zpl(_UPS_LABEL)[0].elements
check("^BD is read as a MaxiCode barcode, mode 2 by default",
      len(_maxi) == 1 and _maxi[0].symbology == 'maxicode'
      and (_maxi[0].maxi_mode, _maxi[0].symbol_number, _maxi[0].symbol_count)
      == (2, 1, 1) and _maxi[0].symbol_error is None,
      [(e.symbology, getattr(e, 'symbol_error', None)) for e in _maxi])
_maxi_zpl = _maxi[0].to_zpl() if _maxi else ''
check("and written back as ^BD and the ^FH data it came with, no ^BY",
      f"^BD\n^FH_^FD{_UPS}^FS" in _maxi_zpl and '^BY' not in _maxi_zpl,
      _maxi_zpl.replace('\n', ' '))
_maxi_out = zpl_parser.parse_zpl(_UPS_LABEL)[0].to_zpl()
check("a label holding one round-trips unchanged",
      zpl_parser.parse_zpl(_maxi_out)[0].to_zpl() == _maxi_out)
check("^BD is no longer a command a save would drop",
      workflow.unsupported_commands(_UPS_LABEL) == [],
      workflow.unsupported_commands(_UPS_LABEL))
_three = zpl_parser.parse_zpl("^XA^FO10,10^BD3,2,4^FDx^FS^XZ")[0].elements[0]
check("every parameter is kept: mode 3, symbol 2 of 4",
      (_three.maxi_mode, _three.symbol_number, _three.symbol_count) == (3, 2, 4)
      and "^BD3,2,4\n" in _three.to_zpl(), _three.to_zpl().replace('\n', ' '))
_lettered = zpl_parser.parse_zpl("^XA^FO10,10^BDN,2,3^FDx^FS^XZ")[0].elements[0]
check("an orientation letter written out of habit is an unreadable mode, so 2",
      (_lettered.maxi_mode, _lettered.symbol_number, _lettered.symbol_count)
      == (2, 2, 3), (_lettered.maxi_mode, _lettered.symbol_number))
_glued = zpl_parser.parse_zpl("^XA^FO10,10^BD4,3,5^FDx^FS^XZ")[0].elements[0]
check("and a glued first parameter is not split as if it were one",
      (_glued.maxi_mode, _glued.symbol_number, _glued.symbol_count) == (4, 3, 5))
_turned = zpl_parser.parse_zpl(
    "^XA^FWR^FO10,10^BD4^FDturn me^FS^XZ")[0].elements[0]
check("^FW does not turn a MaxiCode, which has no orientation to take",
      _turned.orientation == '' and not _turned.rotated()
      and (_turned.width, _turned.height) == zpl_maxicode.size(203),
      (_turned.orientation, _turned.width, _turned.height))

# One size on paper, whatever the head: 28.14 mm across with the blank module
# either side that a symbol has to have, in whole dots to a module.
for _dpi, _dots in ((203, (210, 200)), (300, (300, 299)), (600, (630, 596))):
    _sized = zpl_parser.parse_zpl(
        f"^XA^FXDESIGNER_DPI:{_dpi}\n^FO10,10^BD4^FDa size^FS^XZ")[0].elements[0]
    _placed_by = geometry.placed_run(_sized) / _dpi * 25.4
    check(f"at {_dpi} dpi a MaxiCode is {_dots[0]} x {_dots[1]} dots, "
          f"{_placed_by:.1f} mm across with the blank either side",
          (_sized.width, _sized.height) == _dots
          and abs(_placed_by - 28.14) < 1.1,
          (_sized.width, _sized.height, _placed_by))

# The dots a ZT410 at 300 dpi drew, and one at 203: a hexagon row by row, how
# far right every other row stands, and the rings' edges from their middle
import numpy as _maxi_np
for _dpi, _across, _down, _shift, _rows, _middle, _edges in (
        (203, 7, 6, 3, (2, 4, 6, 6, 6, 4, 2), (102, 101), None),
        (300, 10, 9, 4, (3, 5, 7, 9, 9, 9, 9, 7, 5, 3), (146, 151),
         (6, 14, 22, 30, 38, 46))):
    _grid = [[False] * 30 for _row in range(33)]
    _grid[0][3] = _grid[1][20] = True
    _drawn = zpl_maxicode.raster(_grid, _dpi)[:3 * _down]
    _half = 12 * _across
    _hexes = [_drawn[:, :_half], _drawn[:, _half:]]
    _at = [[int(_maxi_np.flatnonzero(_hex.any(axis=axis)).min())
            for axis in (0, 1)] for _hex in _hexes]
    check(f"at {_dpi} dpi a MaxiCode's hexagon has the dots a printer gave it",
          [tuple(int(n) for n in _hex.sum(axis=1) if n) for _hex in _hexes]
          == [_rows, _rows], [list(_hex.sum(axis=1)) for _hex in _hexes])
    check("and every other row stands as far right as it printed",
          _at == [[1 + 3 * _across, 1],
                  [1 + 20 * _across + _shift - _half, 1 + _down]], _at)
    if _edges:
        _x, _y = _middle
        _ringed = zpl_maxicode.raster([[False] * 30 for _row in range(33)], _dpi)
        for _line, _at, _way in ((_ringed[_y], _x, "across"),
                                 (_ringed[:, _x], _y, "down")):
            _turns = [int(turn) + 1 - _at for turn in _maxi_np.flatnonzero(
                _maxi_np.diff(_line.astype(int)))]
            check(f"and its rings the edges it gave them, {_way}",
                  _turns == [-edge for edge in reversed(_edges)] + list(_edges),
                  _turns)

# What a printer put in the symbol for a message, codeword for codeword: which
# of the codings that carry it is its own affair, and every module follows.
import json as _json
_off = {}
_maxi_words = _json.loads((Path(__file__).parent / 'fixtures'
                           / 'maxicode_words.json').read_text())['symbols']
for _parameters, _text, _want in _maxi_words:
    _mode, _number, _count = (
        [int(v) for v in _parameters.split(',')] + [1, 1])[:3]
    try:
        zpl_maxicode.symbol(_text, _mode, _number, _count, 203)
        _all = zpl_maxicode.codewords(_text, _mode, _number, _count)
        _got = _all[:10] + _all[20:104]
        while _got[-1] == 33:
            _got.pop()
    except ValueError:
        _got = None
    if _got != _want:
        _off[_parameters, _text] = (_got, _want)
check(f"a message is coded as a printer codes it ({len(_maxi_words)} symbols)",
      len(_maxi_words) > 100 and not _off, _off)
_short = zpl_parser.parse_zpl("^XA^FO10,10^BD4^FDHELLO^FS^XZ")[0]
check("one too short for a printer to print at all is not drawn, and says why",
      '6 characters' in (_short.elements[0].blank_reason() or '')
      and '^FDHELLO^FS' in _short.to_zpl(), _short.elements[0].blank_reason())

# Where it lands: a dot in from the point ^FO names and a dot down, on the row
# of dots ^FT names, and right justified by the width the standard gives it.
for _at, _want in (('^FO100,100', (101, 101, 310, 300)),
                   ('^FT400,500', (401, 302, 610, 501)),
                   ('^FO400,300,1', (177, 301, 386, 500)),
                   ('^FT400,500,1', (177, 302, 386, 501))):
    _image = ZPLRenderer(800, 800).render(
        f"^XA^PW800^LL800{_at}^BD4,1,1^FDHello World 12345^FS^XZ")
    _box = _image.convert('L').point(lambda v: 255 if v < 128 else 0).getbbox()
    check(f"{_at} puts a MaxiCode where a printer put it", _box == _want, _box)
_bad = BarcodeElement(0, 0, 60, '12345', symbology='maxicode')
check("a mode 2 message with no 15-digit sorting code draws nothing, and says "
      "why, over the ground the symbol will take",
      _bad.symbol()[1] == [] and 'mode 2' in (_bad.symbol_error or '')
      and (_bad.width, _bad.height) == zpl_maxicode.size(203),
      (_bad.symbol_error, _bad.width, _bad.height))
check("the rectangles are one dot tall and inside the symbol",
      all(h == 1 and 0 <= x and x + w <= 210 and 0 <= y < 200
          for x, y, w, h in geometry.barcode_rects(_maxi[0])))

# Following the printer: kept dots, rescaled dots and undo all leave it the
# same size on paper, since that is the only size a printer draws it at.
_kept = zpl_parser.parse_zpl(_UPS_LABEL)[0]
_before = _kept.snapshot()
workflow.reconcile_dpi(_kept, 300, lambda *a: 'keep')
check("keeping the dots on a 300 dpi printer re-draws it at 300 dpi",
      (_kept.elements[0].dpi, box_of(_kept.elements[0])) == (300, (50, 50, 300, 299)),
      (_kept.elements[0].dpi, box_of(_kept.elements[0])))
_kept.restore(_before)
check("and an undo across the change brings it back at the new resolution",
      (_kept.elements[0].dpi, box_of(_kept.elements[0])) == (300, (50, 50, 300, 299)),
      (_kept.elements[0].dpi, box_of(_kept.elements[0])))
_scaled = zpl_parser.parse_zpl(_UPS_LABEL)[0]
workflow.reconcile_dpi(_scaled, 600, lambda *a: 'rescale')
check("rescaling to 600 dpi moves it and re-draws it, not scales it",
      box_of(_scaled.elements[0]) == (148, 148, 630, 596)
      and '^BD\n' in _scaled.to_zpl() and '^BY' not in _scaled.to_zpl(),
      box_of(_scaled.elements[0]))
_new_doc = Document(812, 1218, dpi=300)
check("a barcode added to a 300 dpi label is drawn for it",
      _new_doc.add_barcode_element().dpi == 300)
# A paste reads its elements through the parser, which draws them for the
# resolution the text names - or 203 when it names none. Either way they land
# on this label, so a MaxiCode is re-drawn for this label's head.
_copied_from = zpl_parser.parse_zpl(_UPS_LABEL)[0]
_copied_from.selection = list(_copied_from.elements)
for _how, _text in (("copied from a 203 dpi label", _copied_from.copy_zpl()),
                    ("from ZPL that names no resolution", _UPS_LABEL)):
    _into = Document(1200, 1800, dpi=300)
    _into.paste_zpl(_text)
    check(f"a MaxiCode pasted into a 300 dpi label {_how} is drawn for it",
          (_into.elements[0].dpi, _into.elements[0].width,
           _into.elements[0].height) == (300, 300, 299),
          (_into.elements[0].dpi, _into.elements[0].width,
           _into.elements[0].height))

# No handles, and nothing a drag or a group resize could ask of it.
_fixed_doc = zpl_parser.parse_zpl(_UPS_LABEL)[0]
_fixed = _fixed_doc.elements[0]
_fixed_doc.selection = [_fixed]
check("a MaxiCode offers no resize handles",
      _fixed_doc.resize_target() is None and not _fixed.resizable)
geometry.resize_by_handle(_fixed_doc, _fixed, 'br', 60, 40)
check("and a drag at where one would be changes nothing",
      box_of(_fixed) == (50, 50, 210, 200), box_of(_fixed))
geometry.scale_element(_fixed_doc, _fixed, 0, 0, 2.0, 2.0)
check("a group scaled round it moves it and leaves its size alone",
      box_of(_fixed) == (100, 100, 210, 200), box_of(_fixed))

# Made a MaxiCode in an editor, a barcode drops what ^BD cannot say.
_switched = BarcodeElement(10, 10, 80, 'ABC', orientation='R')
_switched.symbology = 'maxicode'
_switched.maxi_mode = 4
_switched.sync_box()
check("a rotated Code 128 made a MaxiCode is no longer turned or lined",
      (_switched.orientation, _switched.show_text, box_of(_switched))
      == ('', False, (10, 10, 210, 200)),
      (_switched.orientation, _switched.show_text, box_of(_switched)))
check("and is written as ^BD4 with no ^BY",
      "^BD4\n^FDABC^FS" in _switched.to_zpl() and '^BY' not in _switched.to_zpl(),
      _switched.to_zpl().replace('\n', ' '))

# The Insert buttons' one rule.
check("an escape goes in at the cursor, switching ^FH on",
      zpl_fields.insert_escape('AB', 1, 0x1D) == ('A_1DB', 4, '_'))
check("switching ^FH on escapes the underscores already typed, and the cursor "
      "moves with them",
      zpl_fields.insert_escape('A_B', 2, 0x04) == ('A_5F_04B', 7, '_'))
check("a field that has ^FH keeps its own indicator",
      zpl_fields.insert_escape('A_1DB', 5, 0x1E, '_') == ('A_1DB_1E', 8, '_')
      and zpl_fields.insert_escape('X', 1, 0x1D, '\\') == ('X\\1D', 4, '\\'))

# Edit Barcode: MaxiCode's own rows, and the buttons, in the Qt dialog.
_qt_maxi = BarcodeElement(40, 40, 80, 'A_B', orientation='R')
_qt_accepted = []
_qt_dialog = qt_dialogs.edit_barcode_dialog(
    None, _qt_maxi, on_accept=lambda: _qt_accepted.append(True))
_qt_symbology = _qt_dialog.findChild(_QComboBox, 'symbology')
_qt_symbology.setCurrentIndex(_qt_symbology.findData('maxicode'))
_qt_orientation = _qt_dialog.findChild(_QComboBox, 'orientation')
_qt_insert = _qt_dialog.findChild(_QPushButton, 'insert_GS')
check("Edit Barcode hides Orientation for a MaxiCode and shows Insert",
      not _qt_orientation.isVisibleTo(_qt_dialog)
      and _qt_insert.isVisibleTo(_qt_dialog))
_qt_value = _qt_dialog.findChild(_QLineEdit, 'value')
_qt_value.setCursorPosition(3)
_qt_insert.click()
_qt_dialog.findChild(_QPushButton, 'insert_EOT').click()
check("Insert GS then EOT write their escapes at the cursor",
      _qt_value.text() == 'A_5FB_1D_04' and _qt_value.cursorPosition() == 11,
      (_qt_value.text(), _qt_value.cursorPosition()))
_qt_maxi.hex_indicator = None
_qt_dialog.findChild(_QDialogButtonBox).button(_QDialogButtonBox.Ok).click()
check("OK makes it a MaxiCode with ^FH on, unturned",
      _qt_accepted and _qt_maxi.symbology == 'maxicode'
      and _qt_maxi.hex_indicator == '_' and _qt_maxi.orientation == ''
      and "^BD\n^FH_^FDA_5FB_1D_04^FS" in _qt_maxi.to_zpl(),
      _qt_maxi.to_zpl().replace('\n', ' '))
_qt_cancelled = BarcodeElement(40, 40, 80, 'AB')
_qt_cancel = qt_dialogs.edit_barcode_dialog(None, _qt_cancelled)
_qt_cancel.findChild(_QPushButton, 'insert_RS').click()
_qt_cancel.findChild(_QDialogButtonBox).button(_QDialogButtonBox.Cancel).click()
check("Cancel leaves both the value and ^FH as they were",
      (_qt_cancelled.barcode_value, _qt_cancelled.hex_indicator) == ('AB', None))
_qt_code128 = qt_dialogs.edit_barcode_dialog(None, BarcodeElement(0, 0, 80, 'AB'))
check("and a Code 128 keeps its Orientation row and has no Insert",
      _qt_code128.findChild(_QComboBox, 'orientation').isVisibleTo(_qt_code128)
      and not _qt_code128.findChild(_QPushButton, 'insert_GS').isVisibleTo(_qt_code128))
# Closed, or the checks that drive the next dialog by finding whichever one is
# on screen would find this one.
_qt_code128.findChild(_QDialogButtonBox).button(_QDialogButtonBox.Cancel).click()

# Edit Barcode: MicroPDF417's Size row, and a row height under the 20 dots a
# linear barcode's row starts at, which OK used to clamp up to 20.
_qt_micro = BarcodeElement(40, 40, 4, 'HELLO', module_width=2,
                           symbology='micropdf417',
                           params={'micro_mode': '33'})
_qt_micro_dialog = qt_dialogs.edit_barcode_dialog(None, _qt_micro)
_qt_size = _qt_micro_dialog.findChild(_QComboBox, 'micro_mode')
check("Edit Barcode offers a MicroPDF417 its Size, set to its own mode",
      _qt_size.isVisibleTo(_qt_micro_dialog) and _qt_size.currentData() == 33
      and _qt_size.count() == 34,
      (_qt_size.currentData(), _qt_size.count()))
_qt_size.setCurrentIndex(_qt_size.findData(18))
_qt_micro_dialog.findChild(_QDialogButtonBox).button(_QDialogButtonBox.Ok).click()
check("OK makes it mode 18 and keeps its rows 4 dots tall",
      (_qt_micro.micro_mode, _qt_micro.bar_height) == (18, 4)
      and "^BY2\n^BFN,4,18\n" in _qt_micro.to_zpl(),
      _qt_micro.to_zpl().replace('\n', ' '))
_qt_pdf = BarcodeElement(40, 40, 3, 'HELLO', symbology='pdf417')
_qt_pdf_dialog = qt_dialogs.edit_barcode_dialog(None, _qt_pdf)
_qt_pdf_dialog.findChild(_QDialogButtonBox).button(_QDialogButtonBox.Ok).click()
check("and a PDF417's row height of 3 modules survives an OK unchanged",
      _qt_pdf.bar_height == 3, _qt_pdf.bar_height)

# A Data Matrix and a PDF417 share the columns and rows rows. Each must show
# its own label and choices: a PDF417 shown Data Matrix's lost its columns
# to "Fit the data" on the next edit, and the panel applies every edit.
_qt_cr = BarcodeElement(40, 40, 3, 'HELLO', symbology='pdf417')
_qt_cr.columns, _qt_cr.rows = 3, 5
_qt_cr_form = qt_dialogs.barcode_form(_qt_cr)
_qt_cr_cols = _qt_cr_form.body.findChild(_QComboBox, 'columns')
_qt_cr_rows = _qt_cr_form.body.findChild(_QComboBox, 'rows')
_qt_cr_label = lambda w: _qt_cr_form.rows.labelForField(w).text()
check("a PDF417's Columns and Rows rows are its own, set to 3 and 5",
      (_qt_cr_label(_qt_cr_cols), _qt_cr_cols.currentData(),
       _qt_cr_label(_qt_cr_rows), _qt_cr_rows.currentData())
      == ("Columns:", 3, "Rows:", 5)
      and _qt_cr_cols.itemText(0) == "Fit the aspect",
      (_qt_cr_label(_qt_cr_cols), _qt_cr_cols.currentText(),
       _qt_cr_label(_qt_cr_rows), _qt_cr_rows.currentText()))
_qt_cr_form.body.findChild(_QLineEdit, 'value').setText('HELLO AGAIN')
_qt_cr_form.apply()
check("and an edit to another row leaves its columns and rows alone",
      (_qt_cr.columns, _qt_cr.rows) == (3, 5), (_qt_cr.columns, _qt_cr.rows))
_qt_cr_sym = _qt_cr_form.body.findChild(_QComboBox, 'symbology')
_qt_cr_sym.setCurrentIndex(_qt_cr_sym.findData('datamatrix'))
_qt_cr_dm = (_qt_cr_label(_qt_cr_cols), _qt_cr_cols.itemText(1))
_qt_cr_sym.setCurrentIndex(_qt_cr_sym.findData('pdf417'))
check("switching to a Data Matrix and back relabels and refills them each way",
      _qt_cr_dm == ("Least Columns:", "10")
      and (_qt_cr_label(_qt_cr_cols), _qt_cr_cols.itemText(1))
      == ("Columns:", "1"),
      (_qt_cr_dm, _qt_cr_label(_qt_cr_cols), _qt_cr_cols.itemText(1)))

# Edit Barcode: ^FM's Positions, for the two symbologies it places.
from PySide2.QtWidgets import QTableWidget as _QTableWidget
_qt_series = zpl_parser.parse_zpl(
    "^XA^PW1218^LL2436^FM100,100,e,e,100,1200^BY2^BFN,4,22"
    f"^FD{'X' * 400}^FS^XZ")[0].elements[0]
_qt_series_dialog = qt_dialogs.edit_barcode_dialog(None, _qt_series)
_qt_positions = _qt_series_dialog.findChild(_QTableWidget, 'positions')


def _qt_rows(table):
    return [(table.cellWidget(row, 0).value(), table.cellWidget(row, 1).value(),
             table.cellWidget(row, 2).isChecked())
            for row in range(table.rowCount())]


check("Edit Barcode lists a series' origins, the one excluded not printing",
      _qt_positions.isVisibleTo(_qt_series_dialog)
      and _qt_rows(_qt_positions)
      == [(100, 100, True), (0, 0, False), (100, 1200, True)],
      _qt_rows(_qt_positions))
_qt_series_dialog.findChild(_QPushButton, 'add_position').click()
check("Add puts an origin under the last, a symbol's height and a gap down",
      _qt_rows(_qt_positions)[-1]
      == (100, 1200 + 44 * 4 + BarcodeElement.SERIES_GAP, True),
      _qt_rows(_qt_positions))
_qt_positions.cellWidget(1, 2).setChecked(True)
_qt_positions.cellWidget(1, 1).setValue(700)
_qt_positions.cellWidget(1, 0).setValue(100)
_qt_series_dialog.findChild(_QDialogButtonBox).button(
    _QDialogButtonBox.Ok).click()
check("OK writes the origins back as ^FM",
      "^FM100,100,100,700,100,1200,100,1396\n" in _qt_series.to_zpl(),
      _qt_series.to_zpl()[:60].replace('\n', ' '))
_qt_series_dialog = qt_dialogs.edit_barcode_dialog(None, _qt_series)
_qt_positions = _qt_series_dialog.findChild(_QTableWidget, 'positions')
while _qt_positions.rowCount():
    _qt_series_dialog.findChild(_QPushButton, 'remove_position').click()
_qt_series_dialog.findChild(_QDialogButtonBox).button(
    _QDialogButtonBox.Ok).click()
check("and with every origin removed, it is placed by ^FO where its box was",
      not _qt_series.origins and "^FO100,100\n" in _qt_series.to_zpl(),
      _qt_series.to_zpl()[:40].replace('\n', ' '))
_qt_plain = qt_dialogs.edit_barcode_dialog(None, BarcodeElement(0, 0, 80, 'AB'))
check("a Code 128 offers no Positions",
      not _qt_plain.findChild(_QTableWidget, 'positions').isVisibleTo(_qt_plain))
_qt_plain.findChild(_QDialogButtonBox).button(_QDialogButtonBox.Cancel).click()

# Edit Barcode: a TLC39's MicroPDF417 sizes, as spin buttons.
from PySide2.QtWidgets import QSpinBox as _QSpinBox
_qt_tlc = zpl_parser.parse_zpl(
    "^XA^FO10,10^BT^FD123456,ABCd12345678901234,5551212,88899^FS^XZ"
)[0].elements[0]
_qt_tlc_dialog = qt_dialogs.edit_barcode_dialog(None, _qt_tlc)
_qt_row_height = _qt_tlc_dialog.findChild(_QSpinBox, 'micro_height')
check("Edit Barcode offers a TLC39's MicroPDF417 row height as a number",
      _qt_row_height.isVisibleTo(_qt_tlc_dialog)
      and _qt_row_height.value() == 4
      and _qt_tlc_dialog.findChild(_QSpinBox, 'micro_width').value() == 2)
_qt_row_height.setValue(7)
_qt_tlc_dialog.findChild(_QDialogButtonBox).button(
    _QDialogButtonBox.Ok).click()
check("and OK writes it back, the Code 39's own sizes kept",
      "^BTN,2,2.0,40,2,7\n" in _qt_tlc.to_zpl(),
      _qt_tlc.to_zpl().replace('\n', ' '))

# --- ^BR, the GS1 DataBar family and its relations --------------------------
from zplcore import databar as zpl_databar

# ^BR's field data is the linear value, a bar, and a composite component that
# would print above it. Only the linear part is drawn; the rest round-trips.
check("^BR splits its field data at the bar the manual uses",
      zpl_databar.split('12345678901|this is composite info')
      == ('12345678901', 'this is composite info'),
      zpl_databar.split('12345678901|this is composite info'))
check("and a field with no bar in it is all linear",
      zpl_databar.split('12345678901') == ('12345678901', ''))

# Six of the twelve are not DataBar at all, and are drawn by the encoders
# those symbologies already have.
for kind, value, modules in (('upca', '12345678901', 95), ('upce', '4210000526', 51),
                             ('ean13', '400638133393', 95), ('ean8', '9638507', 67)):
    _el = BarcodeElement(0, 0, 60, value + '|composite', symbology='databar',
                         params={'databar_type': str(
                             [k for k, v in zpl_databar.TYPES.items() if v == kind][0])})
    check(f"^BR's {kind} is the same {modules} modules that symbology always was",
          sum(_el.modules()) == modules, sum(_el.modules()))
    check(f"and its composite half is not drawn into the {kind} symbol",
          _el.modules() == BarcodeElement(0, 0, 60, value, symbology='databar',
                                          params={'databar_type': str(
                                              [k for k, v in zpl_databar.TYPES.items()
                                               if v == kind][0])}).modules())

_gs1 = BarcodeElement(0, 0, 60, '0112345678901231', symbology='databar',
                      params={'databar_type': '11'})
_plain = BarcodeElement(0, 0, 60, '0112345678901231', symbology='code128',
                        options=('Y', 'N', 'N', 'A'))
_br_seen = json.loads(
    (FIXTURES / 'databar_symbols.json').read_text(encoding='utf-8'))
_br_off = [(data, code128.databar_symbol(data), printed)
           for data, printed in _br_seen['words']
           if code128.databar_symbol(data) != printed]
check(f"{len(_br_seen['words'])} of ^BR's GS1-128s carry what a printer put in "
      "them", not _br_off, _br_off[:3])
check("^BR's types 11 and 12 are GS1-128: Code 128 with an FNC1 in front",
      sum(_gs1.modules()) == sum(_plain.modules()) + 11,
      (sum(_gs1.modules()), sum(_plain.modules())))
check("and the FNC1 is what a reader takes as an application identifier",
      code128.FNC1 == 102)

# The six that are DataBar are carried but not drawn.
for number in ('1', '2', '3', '4', '5', '6'):
    _not_yet = BarcodeElement(0, 0, 60, '12345678901|composite',
                              symbology='databar',
                              params={'databar_type': number})
    check(f"^BR type {number} keeps its footprint and says it is not drawn",
          _not_yet.symbol() == ('linear', []) and _not_yet.symbol_error
          and 'DataBar' in _not_yet.symbol_error and _not_yet.width > 0,
          (_not_yet.symbol_error or '')[:60])

_br = zpl_parser.parse_zpl(
    "^XA^PW700^LL500^FO10,10^BRN,7,5,2,100"
    "^FD12345678901|this is composite info^FS^XZ")[0].elements[0]
check("^BR round-trips every parameter, and the composite half of its data",
      '^BRN,7,5,2,100' in _br.to_zpl()
      and _br.barcode_value == '12345678901|this is composite info',
      _br.to_zpl().replace(chr(10), ' '))
# Where a printer drew each type: its ink, at every turn, by ^FO and ^FT, left
# and right justified. The blank it keeps either end of the bars is in the box
# and the height of four types is the printer's own; ^BY's does nothing.
from zplcore.renderer import ZPLRenderer as _BrRenderer
from PIL import ImageOps as _BrOps
_br_off = []
for _zpl, _ink in _br_seen['boxes']:
    # as wide as that printer's head
    _got = _BrOps.invert(_BrRenderer(832, 1000, 203).render(
        f'^XA^PW832^LL1000{_zpl}^XZ').convert('L')).getbbox()
    if list(_got or ()) != _ink:
        _br_off.append((_zpl, _got, _ink))
check(f"{len(_br_seen['boxes'])} ^BR fields print where a printer put them, at "
      "the size it gave them", not _br_off, _br_off[:3])


def _br_made(command, value='0112345678901231'):
    return zpl_parser.parse_zpl(f"^XA^PW800^LL800^BY3,3,90^FO50,50{command}"
                                f"^FD{value}^FS^XZ")[0].elements[0]


check("^BR's height is in modules, 25 of them when it is left out",
      [(_br_made(c).bar_height, _br_made(c).height)
       for c in ('^BRN,11,2,1,40', '^BRN,11,3,1', '^BRN,11,3,1,0')]
      == [(80, 80), (75, 75), (75, 75)]
      and [_br_made(c).to_zpl().split('^FD')[0].split('\n')[1]
           for c in ('^BRN,11,2,1,40', '^BRN,11,3,1')]
      == ['^BRN,11,2,1,40', '^BRN,11,3,1,25'],
      _br_made('^BRN,11,3,1').to_zpl())
check("and a file's own height goes back out, though the type has no use for it",
      '^BRN,9,3,1,41' in _br_made('^BRN,9,3,1,41', '123456789012').to_zpl()
      and _br_made('^BRN,9,3,1,41', '123456789012').height == 74 * 3)
_br_el = _br_made('^BRN,11,2,1,40')
_br_el.bar_height = 55
_br_el.sync_box()
check("a height that is not a whole number of modules goes to one that is",
      (_br_el.bar_height, _br_el.height) == (56, 56)
      and '^BRN,11,2,1,28' in _br_el.to_zpl(), _br_el.to_zpl())
check("^BR's magnification stops at 10, where the printer's does",
      (_br_made('^BRN,11,14,1,3').module_width, zpl_symbology.largest_module(
          'databar')) == (10, 10))
check("it has no line of text, and nothing offers one",
      not _br_el.show_text and not _br_el.text_pieces()
      and not BARCODE_FEATURES['databar']['text'])
check("the types not drawn stand in at the size they print",
      [(_br_made(f'^BRN,{n},2,{d}').width, _br_made(f'^BRN,{n},2,{d}').height)
       for n, d in ((1, 1), (2, 1), (3, 1), (3, 2), (4, 1), (4, 2), (5, 1))]
      == [(192, 66), (192, 26), (100, 26), (100, 28), (100, 138), (100, 144),
          (148, 20)])
check("and a GS1-128 with CC-C too short for the printer says it prints nothing",
      [_br_made('^BRN,12,2,1,40', data).symbol_error is None
       for data in ('12', 'AB', '1234', '123', 'ABC', '12345')]
      == [False] * 3 + [True] * 3
      and _br_made('^BRN,11,2,1,40', '12').symbol_error is None)

# Dragged: the width is the magnification, and the height a whole number of
# modules, or nothing where the printer has a height of its own
_br_doc = zpl_parser.parse_zpl(
    "^XA^PW800^LL800^FO50,50^BRN,11,2,1,40^FD0112345678901231^FS"
    "^FO50,400^BRN,7,2,1,40^FD12345678901^FS^XZ")[0]
_br_drag, _br_upc = _br_doc.elements
geometry._resize_barcode(_br_drag, _br_drag.width, 121)
geometry._resize_barcode(_br_upc, _br_upc.width * 3 // 2, 300)
_br_drag.sync_box()
_br_upc.sync_box()
check("dragging a ^BR asks for a magnification and a height in modules",
      (_br_drag.module_width, _br_drag.bar_height) == (2, 120)
      and (_br_upc.module_width, _br_upc.height) == (3, 222)
      and '^BRN,7,3,1,27' in _br_upc.to_zpl(),
      (_br_drag.bar_height, _br_upc.module_width, _br_upc.to_zpl()))
geometry._resize_barcode(_br_upc, 5000, 300)
check("and no more than 10", _br_upc.module_width == 10, _br_upc.module_width)

# The Bar Height row: there for the types it does something to
from zplcore.properties import SHARED as _br_shared
_br_row = next(p for p in _br_shared if p.key == 'bar_height')
check("only ^BR's GS1-128s offer a height",
      [_br_row.applies(BarcodeElement(0, 0, 50, '123', symbology='databar',
                                      params={'databar_type': str(n)}))
       for n in range(1, 13)] == [False] * 10 + [True] * 2)
from PySide2 import QtWidgets
_br_form = qt_dialogs.editor_form(_br_drag, _br_doc)
_br_type = _br_form.body.findChild(QtWidgets.QComboBox, 'databar_type')
_br_high = _br_form.body.findChild(QtWidgets.QSpinBox, 'bar_height')
_br_shows = [not _br_high.isHidden()]
for _number in ('7', '12', '1'):
    _br_type.setCurrentIndex(_br_type.findData(_number))
    _br_shows.append(not _br_high.isHidden())
check("and choosing another type shows the row or hides it",
      _br_shows == [True, False, True, False], _br_shows)

check("^BR carries its own magnification, so it writes no ^BY",
      '^BY' not in _br.to_zpl() and _br.module_width == 5)
check("^BR is no longer a command a save would drop",
      workflow.unsupported_commands(
          "^XA^FO0,0^BRN,7,3^FD12345678901^FS^XZ") == [])

# --- ^BQ, the QR code -------------------------------------------------------
from zplcore import qr as zpl_qr

# Most of what ^BQ encodes is in the field data, not the command: the manual's
# own examples put the error correction, the input mode and the character mode
# in front of the value, and the value itself starts after them.
for data, expect in (
        # the manual's Example 2: standard reliability, manual, alphanumeric
        ('MM,AAC-42', ('M', 'M', None, [('A', 'AC-42')])),
        # its Example 1: high reliability, automatic
        ('QA,0123456789ABCD 2D code',
         ('Q', 'A', None, [(None, '0123456789ABCD 2D code')])),
        # manual input, numeric
        ('HM,N123456789012345', ('H', 'M', None, [('N', '123456789012345')])),
        # mixed mode: code 03 of 04 divisions, parity 8F, three segments
        ('D03048F,LM,N0123456789,A12AABB,B0006qrcode',
         ('L', 'M', ('03', '04', '8F'),
          [('N', '0123456789'), ('A', '12AABB'), ('B', 'qrcode')])),
        # a field with no switches at all is the whole value, automatic
        ('www.example.com', (None, 'A', None, [(None, 'www.example.com')]))):
    read = zpl_qr.read_switches(data)
    check(f"^BQ reads the switches in {data!r}",
          (read['ecc'], read['input'], read['mixed'], read['segments']) == expect,
          read)

check("a value that only looks like a switch keeps its first characters",
      zpl_qr.read_switches('HELLO')['segments'] == [(None, 'HELLO')],
      zpl_qr.read_switches('HELLO'))
check("the switch's own error correction wins over the command's",
      zpl_qr.error_correction('HM,Nx', 'L') == 'H',
      "the mandatory one is the switch; a file that spells both means it")
check("an omitted level is Q and an unreadable one is M, which are different",
      (zpl_qr.error_correction('x', ''), zpl_qr.error_correction('x', 'Z'))
      == ('Q', 'M'),
      "the manual is explicit: 'Q = if empty, M = invalid values'")

_qr = BarcodeElement(0, 0, barcode_value='MM,AAC-42', symbology='qr',
                     module_width=10)
check("the manual's own example is a 21-module symbol",
      _qr.symbol()[0] == 'grid' and len(_qr.symbol()[1]) == 21
      and len(_qr.symbol()[1][0]) == 21, len(_qr.symbol()[1]))
check("and its box is the grid at the magnification, square",
      (_qr.width, _qr.height) == (210, 210), (_qr.width, _qr.height))
check("a QR code has no interpretation line to draw its own switches in",
      not _qr.show_text and _qr.text_height() == 0
      and geometry.barcode_layout(_qr)['texts'] == [])
check("more data needs a bigger grid, at the same magnification",
      len(BarcodeElement(0, 0, barcode_value='QA,' + 'x' * 200,
                         symbology='qr').symbol()[1]) > 21)
check("a higher error correction level needs a bigger grid than a lower one",
      len(BarcodeElement(0, 0, barcode_value='HA,' + 'x' * 100,
                         symbology='qr').symbol()[1])
      > len(BarcodeElement(0, 0, barcode_value='LA,' + 'x' * 100,
                           symbology='qr').symbol()[1]))

# ^BQ's magnification has no ^BY to fall back on, so an omitted one is the
# manual's own default for the resolution the label was made for.
for dpi, expect in ((150, 1), (203, 2), (300, 3), (600, 6)):
    page = (f"^XA^PW400^LL400^FXDESIGNER_DPI:{dpi}\n"
            f"^FO20,20^BQ^FDLA,hi^FS^XZ")
    read = zpl_parser.parse_zpl(page)[0].elements[0]
    check(f"an omitted magnification at {dpi} dpi is {expect}",
          read.module_width == expect, read.module_width)
    check(f"and it is written back, not left for the printer to guess at {dpi}",
          f",{expect}" in read.to_zpl().split('^BQ')[1].split(chr(10))[0],
          read.to_zpl().replace(chr(10), ' '))

_qr_round = BarcodeElement(1, 2, barcode_value='MM,AAC-42', symbology='qr',
                           module_width=10, orientation='N',
                           params={'quality': 'H', 'qr_model': '1',
                                   'qr_mask': '3'})
check("^BQ writes every parameter it was given, in the manual's order",
      '^BQN,1,10,H,3\n' in _qr_round.to_zpl(), _qr_round.to_zpl())
_qr_back = zpl_parser.parse_zpl(f"^XA{_qr_round.to_zpl()}^XZ")[0].elements[0]
check("and reads them all back",
      (_qr_back.symbology, _qr_back.quality, _qr_back.qr_model,
       _qr_back.qr_mask, _qr_back.module_width, _qr_back.barcode_value)
      == ('qr', 'H', 1, 3, 10, 'MM,AAC-42'),
      (_qr_back.quality, _qr_back.qr_model, _qr_back.qr_mask))
check("the field data round-trips byte for byte, switches and all",
      _qr_back.barcode_value == 'MM,AAC-42',
      "the switches are the encoder's business, never the parser's")

check("a defaulted ^BQ writes only what it must",
      BarcodeElement(1, 2, barcode_value='x', symbology='qr',
                     module_width=2).to_zpl().split(chr(10))[2] == '^BQ,2,2',
      BarcodeElement(1, 2, barcode_value='x', symbology='qr',
                     module_width=2).to_zpl().replace(chr(10), ' '))
check("a ^BQ's ^BY names no module width, which it would not be drawn at",
      '^BY,,1\n' in BarcodeElement(0, 0, barcode_value='x', symbology='qr').to_zpl())

# Where a QR code goes, off a 203 dpi printer that drew it into its memory. It
# moves an ^FO's by one dot less than ^BY's height, down the field's own frame,
# and leaves room at the right of it and, for an ^FT, below, that fills it out
# to a multiple of 8 modules. It never turns the code itself. (left, top) of the 84 dot code from the point.
_QR_AT = {('FO', ''): {'N': (0, 29), 'R': (0, 0), 'I': (0, 0), 'B': (29, 0)},
          ('FT', ''): dict.fromkeys('NRIB', (0, -95)),
          ('FO', ',1'): {'N': (-96, 29), 'R': (-125, 0), 'I': (-96, 0),
                         'B': (-96, 0)},
          ('FT', ',1'): dict.fromkeys('NRIB', (-96, -95))}

def _qr_at(origin, module=4, by='^BY2,3,30', data='QA,HELLO', turn='N',
           at=(250, 250)):
    """(element, its corner from the point, the preview's ink from it)"""
    page = (f"^XA^PW600^LL600{by}^{origin[0]}{at[0]},{at[1]}{origin[1]}"
            f"^BQ{turn},2,{module}^FD{data}^FS^XZ")
    element = zpl_parser.parse_zpl(page)[0].elements[0]
    ink = ImageOps.invert(ZPLRenderer(600, 600).render(page).convert('L')).getbbox()
    return (element, (element.x - at[0], element.y - at[1]),
            (ink[0] - at[0], ink[1] - at[1]))

_got, _kept = [], []
for _origin, _turns_at in _QR_AT.items():
    for _turn, _want in _turns_at.items():
        _el, _core, _ink = _qr_at(_origin, turn=_turn)
        if not (_core == _ink == _want and _el.width == 84):
            _got.append((_origin, _turn, _core, _ink, _want))
        _out = _el.to_zpl()
        if (f"^{_origin[0]}250,250{_origin[1]}\n" not in _out
                or f"^BQ{_turn},2,4\n" not in _out
                or ('^BY,,30\n' in _out) != (_origin[0] == 'FO')):
            _kept.append((_origin, _turn, _out))
check("a QR code goes where a printer puts it, at every turn and justification",
      not _got, _got)
check("and a save keeps its point and its letter, with the ^BY height that "
      "places it", not _kept, _kept)
# The same at other sizes and heights: 1, 2, 5, 6 and 7 dots a module, and a
# longer value's 41 modules, which leave 7 clear and not 3
_long_qr = 'QA,' + 'LONGER DATA 0123456789 ' * 4
_got = [(_what, _qr_at(_origin, **_how)[1:], _want)
        for _what, _origin, _how, _want in (
            ('^BY height 1', ('FO', ''), dict(by='^BY2,3,1'), (0, 0)),
            ('^BY height 100', ('FO', ''), dict(by='^BY2,3,100', at=(9, 9)), (0, 99)),
            ('no ^BY at all', ('FO', ''), dict(by=''), (0, 9)),
            ('a ^BY with no height', ('FO', ''), dict(by='^BY3'), (0, 9)),
            ('1 dot', ('FT', ''), dict(module=1), (0, -23)),
            ('2 dots', ('FT', ''), dict(module=2), (0, -47)),
            ('5 dots', ('FT', ''), dict(module=5), (0, -119)),
            ('7 dots', ('FT', ''), dict(module=7), (0, -167)),
            ('long, ^FT', ('FT', ''), dict(data=_long_qr), (0, -191)),
            ('long, right', ('FO', ',1'), dict(data=_long_qr), (-192, 29)))]
check("whatever its size and the height ^BY last set",
      all(core == ink == want for _w, (core, ink), want in _got), _got)

# Only the place turns. The letter is kept, and a ^BQ that leaves it out takes
# ^FW's, which a printer placed it by.
_inks = {_turn: ZPLRenderer(300, 300).render(
    f"^XA^FT100,200^BQ{_turn},2,4^FDQA,HELLO^FS^XZ").tobytes() for _turn in 'NRIB'}
check("a QR code is drawn upright whatever its letter, as printed",
      len(set(_inks.values())) == 1
      and all(geometry.barcode_layout(_qr_at(('FO', ''), turn=_turn)[0])['angle']
              == 0 for _turn in 'NRIB'))
check("so the editors offer no turn for one",
      not zpl_model.BARCODE_FEATURES['qr']['orientation'])

# A new one has no ^BY height to answer to, so it says 1, which puts the code
# on its ^FO wherever it is dragged. One dragged closer to the top than its own
# height allows does the same, rather than writing an ^FO above the label.
_qr_new = Document(812, 1218, dpi=203).add_barcode_element()
_qr_new.symbology = 'qr'; _qr_new.sync_box(); _qr_new.x, _qr_new.y = 30, 0
check("a new QR code is written at the place it is drawn",
      _qr_new.to_zpl().startswith('^FO30,0\n^BY,,1\n'), _qr_new.to_zpl())
for _turn, _where in (('N', (40, 5)), ('B', (5, 40))):
    _el = _qr_at(('FO', ''), turn=_turn)[0]
    _el.x, _el.y = _where
    _back = zpl_parser.parse_zpl(f"^XA{_el.to_zpl()}^XZ")[0].elements[0]
    check(f"one opened at {_turn} and dragged to the edge stays where it is put",
          '-' not in _el.to_zpl().split('^FD')[0]
          and (_back.x, _back.y) == _where, _el.to_zpl())
_el = _qr_at(('FO', ''))[0]
_el.x += 7; _el.y += 11
check("and one moved by hand keeps the file's ^BY height",
      _el.to_zpl().startswith('^FO257,261\n^BY,,30\n'), _el.to_zpl())

check("a QR code resized by a handle stays square",
      _qr_square() == (True, True), _qr_square())

check("^BQ is no longer reported as a command a save would drop",
      workflow.unsupported_commands("^XA^FO0,0^BQ,2,4^FDMM,AHI^FS^XZ") == [])
# Data no QR version can hold draws nothing and says why, the way a printer
# prints no symbol - rather than losing every other field on the label.
_qr_huge = BarcodeElement(0, 0, barcode_value='HA,' + 'x' * 5000, symbology='qr')
check("data too long for any version draws nothing and keeps a footprint",
      _qr_huge.symbol() == ('grid', []) and _qr_huge.symbol_error
      and _qr_huge.width > 0 and geometry.barcode_layout(_qr_huge)['rects'] == [],
      _qr_huge.symbol_error)

# ...and the canvas draws a placeholder over the symbol's area instead, pale
# red crossed corner to corner in red, so it does not read as blank label.
# It keys on the layout's error, which an empty symbol always carries; an
# ^FM series with more pieces than origins carries one too.
_qr_ok = BarcodeElement(20, 20, barcode_value='HA,12345', symbology='qr')
check("the layout says why the symbol is missing, and nothing when it is there",
      geometry.barcode_layout(_qr_huge)['error'] == _qr_huge.symbol_error
      and geometry.barcode_layout(_qr_ok)['error'] is None
      and geometry.barcode_layout(_fm_short)['error'] == _fm_short.symbol_error
      and geometry.barcode_layout(_fm_short)['rects'] == [],
      (geometry.barcode_layout(_qr_ok)['error'],
       geometry.barcode_layout(_fm_short)['error']))


def _qt_barcode_image(element, label_font=None):
    """`element` as the Qt canvas draws it at zoom 1, on white, on a label
    whose own font is the file `label_font`."""
    pl_canvas = qt_canvas.DesignCanvas(Document(400, 400, dpi=203))
    pl_canvas.document.font_path = label_font
    pl_canvas.set_zoom(1.0)
    image = QImage(400, 400, QImage.Format_ARGB32)
    image.fill(Qt.white)
    painter = QPainter(image)
    pl_canvas._draw_barcode_element(painter, element, False)
    painter.end()
    return image


def _shows_through():
    """What the preview and the Qt canvas draw that is not the bar code and
    what lies under it, one ink on the other - which is what a ZT410 printed,
    dot for dot, whichever of the two came first."""
    off = []
    under = '^FO20,600^GB300,160,8^FS^FO20,680^GB300,2,2^FS'
    for code in ('^BY2^FO60,620^BCN,100,Y^FD123456^FS',
                 '^BY2^FO60,620^BCB,100,Y^FD12^FS', '^FO60,620^BQN,2,4^FDQA,A^FS'):
        ink = [ImageChops.invert(ZPLRenderer(812, 1218).render(
                   f'^XA^PW812^LL1218{fields}^XZ').convert('L'))
               for fields in (under, code, under + code, code + under)]
        both = ImageChops.lighter(ink[0], ink[1])
        off += [(code, first) for first, seen in enumerate(ink[2:])
                if ImageChops.difference(both, seen).getbbox()]
    image = QImage(200, 100, QImage.Format_ARGB32)
    image.fill(Qt.red)
    painter = QPainter(image)
    qt_canvas.DesignCanvas(Document(400, 400, dpi=203))._draw_barcode_element(
        painter, BarcodeElement(20, 20, 60, '1'), False)
    painter.end()
    colours = {image.pixelColor(x, y).getRgb()[:3]
               for x in range(24, 60) for y in range(24, 70)}
    return off + ([] if colours == {(255, 0, 0), (0, 0, 0)} else [colours])


_shown_off = _shows_through()
check("what a bar code is drawn over shows through it, as it prints",
      _shown_off == [], _shown_off)


def _is_placeholder_line(colour):
    return colour.red() > 150 and colour.green() < 80 and colour.blue() < 80


def _placeholder_pixels(image, element):
    """(a red pixel where the diagonals cross, the colour halfway between the
    left edge and the crossing) - which lies on neither diagonal."""
    _x, _y, w, h = geometry.barcode_layout(element)['bars']
    cx, cy = element.x + w // 2, element.y + h // 2
    crossed = any(_is_placeholder_line(image.pixelColor(cx + i, cy + j))
                  for i in (-1, 0, 1) for j in (-1, 0, 1))
    fill = image.pixelColor(element.x + w // 4, cy)
    return crossed, (fill.red(), fill.green(), fill.blue())


_pl_huge = BarcodeElement(20, 20, barcode_value='HA,' + 'x' * 5000,
                          symbology='qr')
_pl_crossed, _pl_fill = _placeholder_pixels(_qt_barcode_image(_pl_huge), _pl_huge)
check("Qt: a symbol that cannot be built is drawn pale red, crossed in red",
      _pl_crossed and _pl_fill == geometry.PLACEHOLDER_FILL,
      (_pl_crossed, _pl_fill))
_pl_huge.reverse_print = True
_pl_crossed, _pl_fill = _placeholder_pixels(_qt_barcode_image(_pl_huge), _pl_huge)
check("Qt: reversed too, since the placeholder is not ink to invert",
      _pl_crossed and _pl_fill == geometry.PLACEHOLDER_FILL,
      (_pl_crossed, _pl_fill))
_pl_image = _qt_barcode_image(_qr_ok)
check("Qt: a symbol that is there has no placeholder",
      not any(_is_placeholder_line(_pl_image.pixelColor(x, y))
              for x in range(0, 200) for y in range(0, 200)))

# The Properties panel and the canvas's tooltip say why, from blank_reason():
# a fresh build, so the answer never waits on a paint.
check("blank_reason says why a symbol is missing, and nothing otherwise",
      _qr_huge.blank_reason() == _qr_huge.symbol_error
      and _qr_huge.blank_reason()
      and _fm_short.blank_reason() and 'origins' in _fm_short.blank_reason()
      and _qr_ok.blank_reason() is None
      and TextElement(0, 0, 'A').blank_reason() is None,
      (_qr_huge.blank_reason(), _fm_short.blank_reason()))
# Data no version holds is said in words the user can act on, rather than
# `qrcode`'s own "Invalid version (was 41, expected 1 to 40)".
check("data too long for any QR version says so, at the level it was tried at",
      _qr_huge.blank_reason() == "QR Code: the data is too long for the "
      "largest symbol, version 40, at error correction H; a lower level "
      "holds more"
      and BarcodeElement(0, 0, barcode_value='LA,' + 'x' * 5000,
                         symbology='qr').blank_reason()
      == "QR Code: the data is too long for the largest symbol, version 40, "
      "at error correction L", _qr_huge.blank_reason())
import qrcode as _bl_qrcode
_bl_make = _bl_qrcode.QRCode.make


def _bl_raise(exc):
    def make(self, fit=True):
        raise exc
    return make


try:
    # qrcode 7.0 to 7.3 reach their own DataOverflowError instead
    _bl_qrcode.QRCode.make = _bl_raise(_bl_qrcode.exceptions.DataOverflowError())
    _bl_old = BarcodeElement(0, 0, barcode_value='QA,x', symbology='qr').blank_reason()
    # ...and a ValueError that is not about the version is not taken for one
    _bl_qrcode.QRCode.make = _bl_raise(ValueError("something else"))
    _bl_other = BarcodeElement(0, 0, barcode_value='QA,x', symbology='qr').blank_reason()
finally:
    _bl_qrcode.QRCode.make = _bl_make
check("an older qrcode's overflow says the same, and another error its own",
      _bl_old == "QR Code: the data is too long for the largest symbol, "
      "version 40, at error correction Q; a lower level holds more"
      and _bl_other == "QR Code: something else", (_bl_old, _bl_other))
# The ChoreBoy before 6.3.0: no qrcode at all. zplcore.qr imports it only
# when a QR code is built, so hiding it from sys.modules is the machine
# without it.
_bl_saved = {name: module for name, module in sys.modules.items()
             if name == 'qrcode' or name.startswith('qrcode.')}
sys.modules['qrcode'] = None
try:
    _bl_missing = BarcodeElement(0, 0, barcode_value='QA,x', symbology='qr').blank_reason()
finally:
    del sys.modules['qrcode']
    sys.modules.update(_bl_saved)
check("a machine without qrcode says that is why a QR code is not drawn",
      _bl_missing == "QR Code needs a Python package this machine does not "
      "have: qrcode.", _bl_missing)

# --- a barcode's own downloaded font ------------------------------------------
# "The interpretation line can be printed in any font by placing the font
# command before the bar code command." An ^A@'s path was dropped there, and only
# its sizes kept, so a save wrote ^A@N,40,40: whatever font the printer last had.
def _bf_open(command, rest='^BCN,60'):
    return zpl_parser.parse_zpl('^XA^FO20,20' + command + rest
                                + '^FD12345^FS^XZ')[0]

def _bf_written(document):
    return [w for w in document.to_zpl().split() if w.startswith('^A')]

_bf_paths = ['R:MYFONT.TTF', 'B:CYRI_UB.FNT', 'A:MYFONT.TTE', 'MYFONT.TTF',
             'E:myfont.ttf']
_bf_back = {p: _bf_written(_bf_open('^A@N,40,40,' + p)) for p in _bf_paths}
check("a barcode's ^A@ keeps its font's path through a save, as the file gave it",
      all(back == ['^A@N,40,40,' + p] for p, back in _bf_back.items()), _bf_back)
check("and one naming no path, with none named before it, still names none",
      _bf_written(_bf_open('^A@N,40,40')) == ['^A@N,40,40'],
      _bf_written(_bf_open('^A@N,40,40')))
_bf_named = zpl_parser.parse_zpl(
    '^XA^FO20,20^A@N,30,30,R:MYFONT.TTF^FDx^FS'
    '^FO20,80^A@N,40,40^BCN,60^FD12345^FS^XZ')[0]
check("one naming no path means the last one named, as on a text field",
      _bf_written(_bf_named) == ['^A@N,30,30,R:MYFONT.TTF',
                                 '^A@N,40,40,R:MYFONT.TTF'],
      _bf_written(_bf_named))
check("a built-in font before a barcode is written as it was",
      _bf_written(_bf_open('^A0N,40,30')) == ['^A0N,40,30'],
      _bf_written(_bf_open('^A0N,40,30')))

_bf_doc = _bf_open('^A@N,40,40,E:DEJAVUSA.TTF')
_bf = _bf_doc.elements[0]
check("its file is found on this machine by name, as a text field's is",
      (_bf.printer_font_name, _bf.font_path) == ('DEJAVUSA', FONT),
      (_bf.printer_font_name, _bf.font_path))
check("so the check before printing asks for it, and can upload it",
      _bf_doc.font_sources() == {'E:DEJAVUSA.TTF': FONT}, _bf_doc.font_sources())
check("and no other font is given its name",
      _bf_doc.printer_font_names() == {'DEJAVUSA'}
      and _bf_doc.printer_font_names(same_file=FONT) == set(),
      _bf_doc.printer_font_names())
_bf_unused = {rest: (_bf_open('^A@N,40,40,E:DEJAVUSA.TTF', rest).font_sources(),
                     _bf_written(_bf_open('^A@N,40,40,E:DEJAVUSA.TTF', rest)))
              for rest in ('^BCN,60,N', '^BQN,2,4')}
check("one that prints no line does not ask for its font, but still names it",
      all(use == ({}, ['^A@N,40,40,E:DEJAVUSA.TTF'])
          for use in _bf_unused.values()), _bf_unused)

_bf_form = qt_dialogs.barcode_form(_bf)
next(s for s in _bf_form.body.findChildren(_QSpinBox)
     if s.value() == 40).setValue(30)
_bf_form.apply()
check("Qt: changing its Text Height keeps its font",
      _bf_written(_bf_doc) == ['^A@N,30,30,E:DEJAVUSA.TTF'],
      _bf_written(_bf_doc))

_bf_plain = BarcodeElement(20, 20, 60, '12345', font=('0', 30, 30))
_bf_same = BarcodeElement(20, 20, 60, '12345', font=('@', 30, 30))
_bf_same.font_path = FONT
_bf_own = _qt_barcode_image(_bf)
check("Qt: the canvas draws its line in its own font",
      _bf_own == _qt_barcode_image(_bf_same)
      and _bf_own != _qt_barcode_image(_bf_plain))
check("Qt: and one in font 0 in font 0, whatever font the label's text is in",
      _qt_barcode_image(_bf_plain, label_font=FONT)
      == _qt_barcode_image(_bf_plain))
_bf_mono = zpl_fonts.file_for_family('DejaVu Sans Mono')
if _bf_mono:
    check("Qt: before the label's",
          _qt_barcode_image(_bf, label_font=_bf_mono) == _bf_own
          != _qt_barcode_image(_bf_plain, label_font=_bf_mono))
else:
    print("SKIPPED: DejaVu Sans Mono is not installed")

# --- text in a downloaded font that is not installed --------------------------
# Its letters' widths are not known here. A full font width each, the rule font
# F's fixed cells were given first, made it about twice as wide as any
# proportional font is, and a resize by its box wrote half the width needed. It
# is measured in DejaVu Sans instead, which is also what draws it.
def _mf_open(fields):
    opened = zpl_parser.parse_zpl('^XA^PW812^LL400' + fields + '^XZ')[0]
    return opened, opened.elements[0]

_mf_doc, _mf = _mf_open('^FO20,20^A@N,60,60,E:NOSUCHXX.TTF^FDIllinois 111^FS')
_mf_like = TextElement(20, 20, 'Illinois 111', 60, 60)
_mf_like.font_path = FONT
check("text in a font not installed is as wide as DejaVu Sans makes it",
      _mf.width == _mf_like.printed_width() < 12 * 60 / 2 + 1, _mf.width)
check("and is resized by that font's widths",
      _mf.font_width_for(400) == _mf_like.font_width_for(400),
      (_mf.font_width_for(400), _mf_like.font_width_for(400)))
check("the stand-in is not taken for the font: it is still reported missing",
      _mf.font_path is None and _mf_doc.font_sources() == {'E:NOSUCHXX.TTF': None}
      and '^A@N,60,60,E:NOSUCHXX.TTF' in _mf_doc.to_zpl(),
      (_mf.font_path, _mf_doc.font_sources()))
_mf_right = _mf_open('^FO700,20,1^A@N,60,60,E:NOSUCHXX.TTF^FDIllinois 111^FS')[1]
check("justified right, it ends where the ^FO says",
      _mf_right.x + _mf_right.width == 700, (_mf_right.x, _mf_right.width))
_mf_block, _mf_in = _mf_open('^FO20,20^A@N,60,60,E:NOSUCHXX.TTF^FB400,4,0,L,0'
                             '^FDIllinois 111^FS')
check("in a block, it wraps by those widths too",
      _mf_block.block_lines(_mf_in) == ['Illinois 111'],
      _mf_block.block_lines(_mf_in))
_mf_real = zpl_fonts.missing_face
zpl_fonts.missing_face = lambda: None
try:
    check("with no DejaVu Sans either, the estimate is a font width a character",
          _mf.printed_width() == 12 * 60, _mf.printed_width())
finally:
    zpl_fonts.missing_face = _mf_real

check("the Font row names the font, or says it is not installed",
      [zpl_fonts.font_row_text(*a) for a in (
          (None, None, None, None), (None, None, None, 'DejaVu Sans'),
          (None, None, 'NOSUCHXX', 'DejaVu Sans'),
          (FONT, 'DejaVu Sans', 'DEJAVUSA', None), (FONT, None, 'DEJAVUSA', None))]
      == ['Default', 'Default (DejaVu Sans)', 'NOSUCHXX (not installed)',
          'DejaVu Sans', Path(FONT).stem])

# Clear went by the font's file, so it did nothing with no file to compare; and
# with one it left an ^A@ naming no font, which prints in the last one named.
def _mf_clear(document, element):
    form = qt_dialogs.text_form(element, document)
    shown = [label.text() for label in form.body.findChildren(_QLabel)]
    next(b for b in form.body.findChildren(_QPushButton)
         if b.text() == "Clear").click()
    form.apply()
    return shown, [w for w in document.to_zpl().split() if w.startswith('^A')]

from PySide2.QtWidgets import QLabel as _QLabel
_mf_shown, _mf_cleared = _mf_clear(_mf_doc, _mf)
check("Qt: the Font row shows a missing font's name",
      'NOSUCHXX (not installed)' in _mf_shown, _mf_shown)
check("Qt: Clear puts a field in a missing font back in font F",
      _mf_cleared == ['^AFN,60,60'], _mf_cleared)
_mf_cleared = _mf_clear(*_mf_open('^FO20,20^A@N,60,60,E:DEJAVUSA.TTF^FDx^FS'))[1]
check("Qt: and one in an installed font, rather than an ^A@ naming none",
      _mf_cleared == ['^AFN,60,60'], _mf_cleared)
_mf_same = _mf_open('^FO20,20^A@N,60,60,E:NOSUCHXX.TTF^FDx^FS')
qt_dialogs.text_form(_mf_same[1], _mf_same[0]).apply()
check("Qt: applying the rows without Clear keeps the missing font",
      '^A@N,60,60,E:NOSUCHXX.TTF' in _mf_same[0].to_zpl(), _mf_same[0].to_zpl())

# --- every symbology reaches the canvas as plain rectangles ------------------

# The preview and both canvases draw `rects` and nothing else, so a symbology
# they cannot walk the bar-and-space widths of - a matrix code, a postal code -
# reaches all three without any of them learning a second shape.
for symbology, value in (('code128', '12345'), ('code39', 'AB'),
                         ('ean13', '400638133393'), ('interleaved2of5', '1234'),
                         ('upcean_extension', '12')):
    el = BarcodeElement(0, 0, 60, value, module_width=3, symbology=symbology)
    layout = geometry.barcode_layout(el)
    mods = el.modules()
    # What the three sinks used to compute for themselves, from the widths.
    # A symbology whose line prints above the bars - the UPC/EAN extension -
    # starts them that far down, which is the offset barcode_layout applies. An
    # EAN-13's guard bars, its first, middle and last two, are 13 dots longer.
    top = el.text_height() if el.text_above else 0
    guards = (0, 1, 14, 15, 28, 29) if symbology == 'ean13' else ()
    expected, x = [], 0
    for index, width in enumerate(mods):
        if index % 2 == 0 and width:
            expected.append((x, top, width * 3,
                             73 if index // 2 in guards else 60))
        x += width * 3
    check(f"{symbology}'s rects are the bars it always drew",
          layout['rects'] == expected,
          (layout['rects'][:3], expected[:3]))
    check(f"and {symbology}'s run and stack still bound them",
          layout['run'] == sum(mods) * 3 and layout['stack'] == 60
          and max(rx + rw for rx, ry, rw, rh in layout['rects']) <= layout['run'],
          (layout['run'], layout['stack']))

_above = BarcodeElement(0, 0, 60, '12345', module_width=3, options=('Y', 'Y'))
check("an interpretation line above the bars moves the rects down, not the box",
      all(ry == _above.text_height() for _rx, ry, _rw, _rh in
          geometry.barcode_layout(_above)['rects'])
      and _above.height == 60 + _above.text_height(),
      (geometry.barcode_layout(_above)['rects'][0], _above.height))

# --- ^FR (reverse print) -----------------------------------------------------
for make, describe in (
        (lambda: TextElement(0, 0, 'Reversed'), 'text'),
        (lambda: FrameElement(0, 0, 100, 50), 'frame'),
        (lambda: EllipseElement(0, 0, 100, 50), 'ellipse'),
        (lambda: BarcodeElement(0, 0, 80, '12345'), 'barcode')):
    plain = make()
    check(f"an untouched {describe} element writes no ^FR",
          '^FR' not in plain.to_zpl(), plain.to_zpl())

    was_reversed = make()
    was_reversed.reverse_print = True
    check(f"a reversed {describe} element writes ^FR",
          '^FR' in was_reversed.to_zpl(), was_reversed.to_zpl())
    reparsed = zpl_parser.parse_zpl(f"^XA{was_reversed.to_zpl()}^XZ")[0].elements[0]
    check(f"^FR survives a round trip on a {describe} element",
          reparsed.reverse_print is True, reparsed.to_zpl())

check("^FR is modelled, not reported as an unsupported command",
      '^FR' not in workflow.unsupported_commands(was_reversed.to_zpl()))

# ^FR must sit immediately before the command it reverses - a real printer
# was seen not to honour it at all when it sat right after ^FO instead, ahead
# of the field's own setup commands.
for make, describe, marker in (
        (lambda: TextElement(0, 0, 'Reversed'), 'text', '^FD'),
        (lambda: BarcodeElement(0, 0, 80, '12345'), 'barcode', '^FD')):
    el = make()
    el.reverse_print = True
    zpl = el.to_zpl()
    check(f"^FR immediately precedes {marker} on a {describe} element",
          f'^FR\n{marker}' in zpl, zpl)

numbered = TextElement(0, 0, field_number=1)
numbered.reverse_print = True
check("^FR immediately precedes ^FN on a numbered text element",
      '^FR\n^FN' in numbered.to_zpl(), numbered.to_zpl())

# --- wrapped text (^FB) -----------------------------------------------------

# the editor's line breaks and ZPL's are the same thing, spelled differently
check(r"a typed line break becomes \&",
      textraster.from_editor("top\nbottom") == r"top\&bottom")
check(r"\& comes back into the box as a line break",
      textraster.to_editor(r"top\&bottom") == "top\nbottom")
check("switching wrapping off joins the lines rather than leaving a break",
      textraster.join_lines(r"top\&bottom") == "top bottom")

from zplcore.model import TextBlock

# A printer reads more than \& in a ^FB: \\ is one backslash, and it drops one
# before anything else, \# with the character after it and \(..) whole. As a
# ZT410 printed each
_fb_printed = {r'a\b': ['ab'], r'a\\b': [r'a\b'], r'a\&b': ['a', 'b'],
               r'a\\\\b': [r'a\\b'], r'a\(b': ['ab'], 'ab\\': ['ab'],
               r'one\\two\&C:\\x': [r'one\two', r'C:\x'],
               r'one\&t\wo': ['one', 'two'], r'x\ bcd ef': ['x bcd ef'],
               r'a\-b': ['a-b'], r'a\.b': ['a.b'], 'a\\\nb': ['ab'],
               r'a\#bcdefg': ['acdefg'], r'a\#b\&cd': ['a', 'cd'],
               r'a\#b\\cd': [r'a\cd'], r'a\##b': ['ab'], r'a\(b)c': ['ab)c'],
               r'a\(12)c': ['ac']}
check("a ^FB's backslashes are read as a printer reads them",
      {d: FieldBlock.paragraphs(d) for d in _fb_printed} == _fb_printed,
      {d: FieldBlock.paragraphs(d) for d in _fb_printed})

def _fb_page(field):
    return ZPLRenderer(400, 120, 203).render(
        f"^XA^PW400^LL120^FO9,9^A0N,30,30{field}^FS^XZ").tobytes()
check("and drawn so: \\\\ in one as \\ out of one, and a lone one not at all",
      _fb_page(r'^FB300,2^FDC:\\dir') == _fb_page(r'^FDC:\dir')
      and _fb_page(r'^FB300,2^FDC:\dir') == _fb_page('^FDC:dir')
      != _fb_page(r'^FDC:\dir'))
check("a ^TB prints each as it is",
      TextBlock(300, 60).paragraphs(r'a\\b\&c') == [r'a\\b\&c'])

# A backslash before anything else in a ^FB is a soft hyphen, a place its word may
# break, with a hyphen if it does (tests/fixtures/soft_hyphens.json)
import json as _shy_json
from zplcore import textraster as _shy_raster
_soft = _shy_json.loads((Path(__file__).parent / 'fixtures'
                         / 'soft_hyphens.json').read_text())
_off, _tried = {}, 0
for _font, _data in _soft.items():
    if _font == 'what':
        continue
    for _d, _indents in _data.items():
        for _indent, _widths in _indents.items():
            for _w, _want in _widths.items():
                _tried += 1
                _doc = zpl_parser.parse_zpl(
                    f"^XA^PW832^LL1243^FO9,9^A{_font}^FB{_w},8,0,L,{_indent}"
                    f"^FD{_d}^FS^XZ")[0]
                _el = _doc.elements[0]
                _cell = _el.cell(_doc.font_path, _doc.dpi)
                _got = [line.replace('\u00ad', '-') for line, _hangs in
                        _shy_raster.breaks(
                            _doc.display_text(_el), _el.face(_doc.font_path),
                            _cell.height, _cell.width, _el.block, _cell.row_gap)]
                if _got != _want:
                    _off[_font, _d, _indent, _w] = (_got, _want)
check(f"a word with soft hyphens breaks where a printer broke it ({_tried} "
      "blocks)", not _off, dict(list(_off.items())[:5]))
_shy = zpl_parser.parse_zpl(
    "^XA^FO9,9^A0N,30,30^FB90,3^FDabcd\\efgh^FS^XZ")[0]
check("and one is neither typed text nor lost from the file",
      _shy_raster.to_editor(_shy.elements[0].text, _shy.elements[0].block)
      == 'abcdefgh' and "^FDabcd\\efgh^FS" in _shy.to_zpl(),
      _shy.to_zpl())
check("a block that breaks a word only at a soft hyphen holds it whole",
      _shy_raster.fits_block('abcd\\efgh', _shy.elements[0].face(None), 30, 30,
                             _shy.elements[0].block, 90)
      and not _shy_raster.fits_block('abcdefgh', _shy.elements[0].face(None),
                                     30, 30, _shy.elements[0].block, 90))

# A ZT410 sent a ^FB whose data ended in a backslash with nothing after it, or in
# \# without the character that is part of it, stopped until it was restarted, so
# neither is ever written. They print nothing
def _fb_sent(field, printing=True):
    _doc = zpl_parser.parse_zpl(f"^XA^FO9,9^A0N,30,30{field}^FS^XZ")[0]
    return re.search(r'\n(\^F[HDVN].*?)\^FS\n',
                     _doc.to_zpl(explicit_flips=printing), re.DOTALL)[1]
_fb_ends = {'^FD\\': '^FD', '^FDa \\': '^FDa ', '^FDa\\&\\': '^FDa\\&',
            '^FDa\\\\\\': '^FDa\\\\', '^FDa\\#': '^FDa', '^FDa\\#\\\\': '^FDa\\#\\',
            '^FH^FDa\\_23': '^FH_^FDa', '^FH^FDa_5C': '^FH_^FDa',
            '^FN1^FDa\\': '^FN1^FDa', '^FDa\\^SNa\\,1,N': '^FDa^SNa,1,N',
            # nor with only what a printer passes over after it
            '^FDa\\\n': '^FDa\n', '^FDa \\\r\n': '^FDa \r\n',
            '^FDa\\\n\\\n': '^FDa\\\n\\\n',
            # and what is safe there stays
            '^FDa\\\\': '^FDa\\\\', '^FDa\\&': '^FDa\\&', '^FDa\\b': '^FDa\\b',
            '^FH^FDa_5C\\': '^FH_^FDa_5C\\', '^FH^FDa\\_0D_0A': '^FH_^FDa\\_0D_0A',
            '^FDa\\ ': '^FDa\\ ', '^FDa\\#b': '^FDa\\#b', '^FDa\\\\#': '^FDa\\\\#',
            '^FDa\\(': '^FDa\\('}
check("a ^FB is never sent, nor saved, ending in a backslash code cut short",
      {_d: _fb_sent('^FB300,2' + _d) for _d in _fb_ends} == _fb_ends
      and _fb_sent('^FB300,2^FDa\\', False) == '^FDa',
      {_d: _fb_sent('^FB300,2' + _d) for _d in _fb_ends})
check("but text in no block, a ^TB or a bar code is, where it prints or is read",
      [_fb_sent(_d) for _d in ('^FDa\\', '^TBN,300,60^FDa\\', '^BXN,5,200^FDa\\')]
      == ['^FDa\\'] * 3)

# The text box shows what prints, and what is typed into it is written so that
# it does: by the block it is in, None for text in none
def _boxed(data, block, kind, typed=None):
    """The text box for a field's data, and the data after an edit."""
    _e = TextElement(0, 0, data)
    _e.block = block
    _box = textraster.to_editor(data, block)
    return _box, textraster.typed_data(_box if typed is None else typed, _e,
                                       kind)

check("a backslash typed into a ^FB is written as two, and shows as one",
      _boxed('x', FieldBlock(300, 2), 'FB', 'C:\\dir\nb')[1] == r'C:\\dir\&b'
      and _boxed(r'C:\\dir\&b', FieldBlock(300, 2), 'FB')
      == ('C:\\dir\nb', r'C:\\dir\&b'))
check("one a file has a printer drop does not show, and stays in the file "
      "until the text is edited",
      _boxed(r'C:\dir', FieldBlock(300, 2), 'FB') == ('C:dir', r'C:\dir')
      and _boxed(r'C:\dir', FieldBlock(300, 2), 'FB', 'C:dirs')[1] == 'C:dirs')
check("text in no block, and a ^TB's, is written as it is typed",
      _boxed(r'C:\dir', None, None, r'C:\dirs')[1] == r'C:\dirs'
      and _boxed(r'C:\dir', TextBlock(300, 60), 'TB', r'C:\dirs')
      == (r'C:\dir', r'C:\dirs'))
check("going into a ^FB and out of it, or to a ^TB, prints the same text",
      [_boxed(r'C:\dir', None, 'FB')[1],
       _boxed(r'C:\dir', TextBlock(300, 60), 'FB')[1],
       _boxed(r'C:\\dir', FieldBlock(300, 2), 'TB')[1],
       textraster.join_lines(_boxed(r'C:\\dir', FieldBlock(300, 2), None)[1],
                             FieldBlock(300, 2))]
      == [r'C:\\dir', r'C:\\dir', r'C:\dir', r'C:\dir'])
_fb_typed = TextElement(0, 0, r'C:\\dir\&b', 30, 30, font_code='0')
_fb_plain = TextElement(0, 0, r'C:\dir', 30, 30, font_code='0')
check("a line break typed gets the text a block as wide as it prints",
      _fb_typed.default_block(None, 203, FieldBlock(1)).width
      == _fb_plain.default_block(None, 203).width
      == _fb_plain.printed_width() + 1,
      (_fb_typed.default_block(None, 203, FieldBlock(1)).width,
       _fb_plain.default_block(None, 203).width, _fb_plain.printed_width()))

# switching wrapping on must not move the element
wdoc = Document(812, 1218, dpi=203)
wt = wdoc.add_text_element('Stainless Steel Hex Head Bolt 10mm')
wt.font_path = FONT
wdoc.sync_text_width(wt)
unwrapped = wt.width
wt.block = wt.default_block(wdoc.font_path)
wdoc.sync_text_width(wt)
check("a default block wraps the text where it already ended",
      abs(wt.width - unwrapped) <= 2 and wt.height == wt.font_height,
      (unwrapped, wt.width, wt.height))

# the box is the block by its lines, not the string by its glyphs
wt.block = FieldBlock(200, 4, 0, 'L', 0)
wdoc.sync_text_width(wt)
wrapped = textraster.wrap(wt.text, FONT, wt.font_height, wt.font_width, wt.block)
check("the box is the block by however many lines it wraps into",
      (wt.width, wt.height) == (200, len(wrapped) * wt.font_height),
      (wt.width, wt.height, len(wrapped)))

# every parameter reaches the file and comes back
wt.block = FieldBlock(240, 3, 4, 'J', 6)
wdoc.sync_text_width(wt)
check("^FB is written between the font and the data",
      re.search(r"\^A[^\n]*\n\^FB[^\n]*\n\^FD", wt.to_zpl()) is not None,
      wt.to_zpl().replace("\n", " "))
reblocked = zpl_parser.parse_zpl(f"^XA{wt.to_zpl()}^XZ")[0].elements[0]
check("every ^FB parameter survives a round trip",
      reblocked.block == wt.block, reblocked.block)

broken = TextElement(0, 0, textraster.from_editor("ACME Widget\nModel 4400"))
broken.block = FieldBlock(400, 4)
rebroken = zpl_parser.parse_zpl(f"^XA{broken.to_zpl()}^XZ")[0].elements[0]
check("a typed break survives the file",
      textraster.to_editor(rebroken.text) == "ACME Widget\nModel 4400",
      rebroken.text)

# dragging a wrapped element scales its text, and the wrap with it
rd = Document(812, 1218, dpi=203)
rw = rd.add_text_element('one two three four five six seven eight nine ten')
rw.font_path = FONT
rw.block = FieldBlock(300, 8)
rd.sync_text_width(rw)
rw_lines = _printed_lines(rd, rw)
rw_height = rw.font_height
geometry.resize_by_handle(rd, rw, 'mr', -120, 0)
# A dot or two wider than dragged, where a line that filled the block would
# otherwise round past its edge and break a word early
check("a side handle narrows the letters and the wrap width together",
      180 <= rw.block.width <= 186 and rw.width == rw.block.width
      and rw.font_height == rw_height and rw.font_width < rw_height,
      (rw.block.width, rw.width, rw.font_height, rw.font_width))
check("so the text breaks into the same lines, none dropped",
      _printed_lines(rd, rw) == rw_lines, (_printed_lines(rd, rw), rw_lines))
geometry.resize_by_handle(rd, rw, 'bm', 0, -rw.height // 2)
check("a bottom handle makes the letters shorter and keeps the line count",
      rw.block.max_lines == 8 and abs(rw.font_height - rw_height / 2) <= 1
      and _printed_lines(rd, rw) == rw_lines,
      (rw.block.max_lines, rw.font_height, _printed_lines(rd, rw)))

# a block is an object, so a snapshot must not be holding the live one
udoc = Document(812, 1218, dpi=203)
ut = udoc.add_text_element('wrap me around for a while')
ut.block = FieldBlock(300, 4)
udoc.sync_text_width(ut)
snap = udoc.snapshot()
ut.block.width = 120
udoc.restore(snap)
check("undo restores the wrap width a drag changed",
      udoc.elements[0].block.width == 300, udoc.elements[0].block.width)

# a block is in dots like everything else, so it scales with the head
sdoc = Document(812, 1218, dpi=203)
st = sdoc.add_text_element('wrap me')
st.block = FieldBlock(400, 4, 2, 'C', 10)
sdoc.rescale(300 / 203)
check("rescale carries the wrap width to the new resolution",
      st.block.width == max(1, round(400 * 300 / 203)), st.block.width)

check("both frontends are offered the same justifications",
      [c for _l, c in zpl_model.TEXT_JUSTIFICATIONS] == ['L', 'C', 'R', 'J'])

# --- justified text ---------------------------------------------------------
JTEXT = 'one two three four five six seven eight nine'
jblock = FieldBlock(300, 6, 0, 'J', 0)
jmeasure, _jf = textraster.measurer(FONT, 40, 40)
jmarked = textraster.wrap_marked(JTEXT, FONT, 40, 40, jblock)
jstretch = [line for line, last in jmarked if not last]
check("a justified block has a line to stretch", bool(jstretch), jmarked)
jplaces = textraster.placements(jstretch[0], jmeasure, jblock, False)
check("a justified line starts at the left edge", jplaces[0][1] == 0, jplaces[0])
check("a justified line ends at the right edge",
      abs(jplaces[-1][1] + jmeasure(jplaces[-1][0]) - jblock.width) <= 1,
      (jplaces[-1], jblock.width))
check("the line that ends the text is not stretched",
      len(textraster.placements(jmarked[-1][0], jmeasure, jblock, True)) == 1)

jimage = textraster.raster_block(JTEXT, FONT, 40, 40, jblock)
jband = jimage.crop((0, 0, jimage.width, textraster.pitch(40, jblock)))
jcols = [x for x in range(jband.width)
         if any(jband.getpixel((x, y))[3] for y in range(jband.height))]
check("the drawn ink spans the block, not just the words that fit",
      jcols and jcols[0] <= textraster.MARGIN + 2
      and jcols[-1] >= jblock.width - 6,
      (jcols[0], jcols[-1], jblock.width))

# --- wrapping shows before a font is chosen ---------------------------------
def _ink_bands(image, element):
    """Separate horizontal bands of black ink inside an element's box.

    The canvas paints the box a translucent blue and outlines it in blue, so
    only the glyphs are dark in all three channels.
    """
    x0, y0 = max(0, element.x), max(0, element.y)
    x1 = min(image.width(), element.x + element.width)
    y1 = min(image.height(), element.y + element.height + 4)
    bands, inside = 0, False
    for y in range(y0, y1):
        dark = False
        for x in range(x0, x1):
            rgb = image.pixel(x, y)
            if (((rgb >> 16) & 0xFF) < 100 and ((rgb >> 8) & 0xFF) < 100
                    and (rgb & 0xFF) < 100):
                dark = True
                break
        if dark and not inside:
            bands += 1
        inside = dark
    return bands

# Pinned to 1:1, so one pixel is one dot and the element's own coordinates
# index the rendered image directly.
nw = qt_main.ZPLDesignerWindow()
nw.unsaved_changes = False
nw.on_new()
nw.document.set_label_size(812, 1218)
nofont = nw.document.add_text_element('one two three four five six')
nofont.x, nofont.y = 20, 20
nofont.block = FieldBlock(200, 6)
nw.document.sync_text_width(nofont)
nw.canvas.set_zoom(1.0)
plain = QImage(812, 1218, QImage.Format_ARGB32); plain.fill(Qt.white)
nw.canvas.render(plain)
check("a block with no font chosen still draws as several lines",
      _ink_bands(plain, nofont) > 1, _ink_bands(plain, nofont))
nofont.block = None
nw.document.sync_text_width(nofont)
flat = QImage(812, 1218, QImage.Format_ARGB32); flat.fill(Qt.white)
nw.canvas.render(flat)
check("the same text unwrapped draws as one",
      _ink_bands(flat, nofont) == 1, _ink_bands(flat, nofont))

# --- the dialog, driven -----------------------------------------------------
from PySide2.QtCore import QTimer
from PySide2.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QPlainTextEdit, QSpinBox)

def _drive_text_dialog(element, document, fill):
    """Open the text editor, let `fill` set its fields, then accept it.

    The editor is non-modal, so it can be filled in and accepted on this same
    stack rather than through a timer that waits for a blocked call to yield.
    """
    accepted = []
    dialog = qt_dialogs.edit_text_dialog(
        None, element, document, on_accept=lambda: accepted.append(True))
    fill(dialog)
    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
    return bool(accepted)

ddoc = Document(812, 1218, dpi=203)
de = ddoc.add_text_element('one two three four five six seven eight')

def _fill_wrap(dialog):
    dialog.findChild(QPlainTextEdit, 'text').setPlainText("ACME Widget\nModel 4400")
    dialog.findChild(QCheckBox, 'wrap').setChecked(True)
    dialog.findChild(QSpinBox, 'block_width').setValue(220)
    dialog.findChild(QSpinBox, 'max_lines').setValue(5)
    dialog.findChild(QSpinBox, 'line_spacing').setValue(3)
    dialog.findChild(QComboBox, 'justification').setCurrentIndex(1)   # Centred
    dialog.findChild(QSpinBox, 'indent').setValue(4)

check("the text dialog reports the change", _drive_text_dialog(de, ddoc, _fill_wrap))
check("the wrap set in the dialog reaches the element",
      de.block.wrap_width == 220
      and (de.block.max_lines, de.block.line_spacing, de.block.justification,
           de.block.indent) == (5, 3, 'C', 4), (de.block, de.block.limit))
check("a break typed in the dialog reaches the field data",
      de.text == r"ACME Widget\&Model 4400", de.text)
# Font F's 26-dot cells are 32 dots apart, so "ACME Widget" (346) no longer
# fits 220 and breaks at its space: four lines, not two - and the block,
# which prints them, narrows to the widest of them
check("the dialog leaves the box equal to the block, narrowed to its text",
      (de.width, de.height) == (de.block.width, 4 * (de.font_height + 3))
      and de.block.width < 220
      and _printed_lines(ddoc, de) == ['ACME', 'Widget', 'Model', '4400'],
      (de.width, de.height, de.block, _printed_lines(ddoc, de)))

_drive_text_dialog(de, ddoc,
                   lambda dialog: dialog.findChild(QCheckBox, 'wrap').setChecked(False))
check("unticking wrap joins the lines rather than leaving a break behind",
      de.block is None and de.text == "ACME Widget Model 4400", de.text)

_drive_text_dialog(
    de, ddoc,
    lambda dialog: dialog.findChild(QCheckBox, 'reverse_print').setChecked(True))
check("reverse print set in the text dialog reaches the element",
      de.reverse_print is True)
check("a reversed field written from the dialog carries ^FR",
      '^FR' in de.to_zpl(), de.to_zpl())

from PySide2.QtGui import QColor

# The canvas must invert against what a *previous* element really put down,
# not against its own translucent "you can select this" affordance box - the
# affordance is drawn first (so a reversed field stays visible with nothing
# to invert yet) and was, for one build, drawn before the ink instead of
# after, so the invert picked up its own light-blue tint rather than the
# black frame underneath.
rw = qt_main.ZPLDesignerWindow()
rw.unsaved_changes = False
rw.on_new()
rw.document.set_label_size(200, 150)
rbox = rw.document.add_frame_element()
rbox.x, rbox.y, rbox.width, rbox.height, rbox.thickness = 10, 10, 180, 130, 180
rtext = rw.document.add_text_element('Hi')
rtext.x, rtext.y, rtext.font_height, rtext.font_width = 20, 20, 40, 40
rtext.font_path = FONT
rtext.reverse_print = True
rw.document.sync_text_width(rtext)
rw.document.clear_selection()
rw.canvas.set_zoom(1.0)
reversed_canvas = QImage(200, 150, QImage.Format_ARGB32); reversed_canvas.fill(Qt.white)
rw.canvas.render(reversed_canvas)
check("the canvas inverts a reversed field's ink against the real box beneath it",
      QColor(reversed_canvas.pixel(26, 30)).red() > 200,
      QColor(reversed_canvas.pixel(26, 30)).getRgb())
check("...and leaves the rest of the box untouched",
      QColor(reversed_canvas.pixel(15, 30)).red() < 50,
      QColor(reversed_canvas.pixel(15, 30)).getRgb())

# --- the Properties panel ----------------------------------------------------
# One panel shows the selection's rows and edits them as they are changed; a
# burst of edits is one undo entry. The window is never shown here, so nothing
# paints on its own: the panel is synced by hand where a paint would sync it.

import configparser
import os
import tempfile as _ptempfile
from PySide2.QtGui import QContextMenuEvent, QKeyEvent, QKeySequence
from PySide2.QtWidgets import (QMenu, QCheckBox as _PCheck, QComboBox as _PCombo,
                               QLabel as _PLabel, QPlainTextEdit as _PText,
                               QPushButton as _PButton, QSpinBox as _PSpin)

pw = qt_main.ZPLDesignerWindow()
pw._save_settings = lambda *a: None
pw.canvas.set_zoom(1.0)
pp = pw.properties
pdoc = pw.document

def _prow(kind, name):
    return pp._content.findChild(kind, name)

def _pdepth():
    return len(pw._undo_stack)

def _same_sel(a, b):
    return len(a) == len(b) and all(x is y for x, y in zip(a, b))

def _pkey(key):
    QApplication.sendEvent(pp, QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier))

check("the Properties panel starts docked on the right of the window",
      pw.dockWidgetArea(pp) == Qt.RightDockWidgetArea and not pp.isFloating()
      and not pp.isHidden())
pp.sync()
check("with nothing selected it says so",
      pp._title.text() == "Nothing selected" and _prow(_PSpin, 'prop_x') is None)

p_frame = pdoc.add_frame_element()
pw.canvas.commit()
pp.sync()
check("it shows the element just added, with X and Y and the frame's own rows",
      pp._title.text() == "Frame" and _prow(_PSpin, 'prop_x').value() == p_frame.x
      and _prow(_PCombo, 'colour') is not None, pp._title.text())

p_oval = pdoc.add_ellipse_element()
pw.canvas.commit()
pdoc.select(p_frame)
_p_paint = QImage(pw.canvas.size(), QImage.Format_ARGB32)
pw.canvas.render(_p_paint)
app.processEvents()
check("a paint is what moves it to the new selection",
      pp._bound == (p_frame,), pp._bound)

# Live, and one undo entry a burst
_pd = _pdepth()
_prow(_PCombo, 'colour').setCurrentIndex(1)
_prow(_PSpin, 'rounding').setValue(3)
check("an edit reaches the element as it is made",
      (p_frame.colour, p_frame.rounding) == ('W', 3))
check("...and is not an undo entry yet", _pdepth() == _pd and pp.pending)
check("...while a pause would end it", pp._quiet.isActive())
pp.finish_edit()
check("the burst is one undo entry", _pdepth() == _pd + 1 and not pp.pending,
      _pdepth() - _pd)
pw.on_undo()
pp.sync()
_p_back = pdoc.elements[0]
check("undo takes the whole burst back, and the panel follows the restored selection",
      (_p_back.colour, _p_back.rounding) == ('B', 0) and _p_back is not p_frame
      and _same_sel(pp._bound, pdoc.selection))
p_frame = _p_back
pdoc.select(p_frame)
pp.sync()

_pd = _pdepth()
_prow(_PCombo, 'colour').setCurrentIndex(1)
_pkey(Qt.Key_Escape)
pp.sync()
check("Escape throws the burst away, and records nothing",
      pdoc.selected_element.colour == 'B' and _pdepth() == _pd and not pp.pending)
check("...and stays on the element being edited",
      pdoc.selected_element is pdoc.elements[0] and pp._bound == (pdoc.elements[0],))
p_frame = pdoc.selected_element

_prow(_PCombo, 'colour').setCurrentIndex(1)
_pkey(Qt.Key_Return)
check("Enter ends the burst", _pdepth() == _pd + 1 and not pp.pending)
_prow(_PSpin, 'rounding').setValue(2)
pp._quiet.timeout.emit()
check("so does a pause", _pdepth() == _pd + 2 and not pp.pending)
_prow(_PSpin, 'rounding').setValue(4)
QApplication.sendEvent(pw.canvas, QMouseEvent(QEvent.MouseButtonPress, QPoint(700, 1100),
                                              Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
QApplication.sendEvent(pw.canvas, QMouseEvent(QEvent.MouseButtonRelease, QPoint(700, 1100),
                                              Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
check("so does a click on the canvas, before it acts",
      _pdepth() == _pd + 3 and not pp.pending, _pdepth() - _pd)

pdoc.select(p_frame)
pp.sync()
_prow(_PSpin, 'rounding').setValue(5)
_pd = _pdepth()
pw.duplicate_action.trigger()
check("a command records the burst first, as an entry of its own",
      _pdepth() == _pd + 2, _pdepth() - _pd)
pw.on_undo()
check("...so undoing the command leaves the edit made before it",
      len(pdoc.elements) == 2 and pdoc.elements[0].rounding == 5)

# X and Y, on one element and on a group
pdoc.select(pdoc.elements[0])
pp.sync()
p_frame = pdoc.elements[0]
p_frame.x += 10           # as a drag in progress would
pp.sync()
check("X follows the element as it is dragged", _prow(_PSpin, 'prop_x').value() == p_frame.x)
_prow(_PSpin, 'prop_x').setValue(150)
check("typing an X moves the element", p_frame.x == 150)
pp.finish_edit()

p_oval = pdoc.elements[1]
p_oval.x, p_oval.y = 400, 400
pdoc.select_many([p_frame, p_oval])
pdoc.group_selected()
pdoc.select(p_frame)
pp.sync()
check("a whole group is titled as one", pp._title.text() == "Group of 2", pp._title.text())
_p_before = [(e.x, e.y) for e in (p_frame, p_oval)]
_prow(_PSpin, 'prop_x').setValue(190)
check("X moves the whole group by the same amount",
      [(e.x, e.y) for e in (p_frame, p_oval)]
      == [(_p_before[0][0] + 40, _p_before[0][1]), (_p_before[1][0] + 40, _p_before[1][1])],
      [(e.x, e.y) for e in (p_frame, p_oval)])
pp.finish_edit()
check("the shared rows are what a frame and an ellipse both have",
      _prow(_PSpin, 'prop_thickness') is not None and _prow(_PSpin, 'prop_rounding') is None
      and _prow(_PLabel, 'properties_hint') is not None)
pdoc.ungroup_selected()

p_other = pdoc.add_frame_element()
p_frame.thickness, p_other.thickness = 2, 6
p_frame.print_enabled = False
pw.canvas.commit()
pdoc.select_many([p_frame, p_other])
pp.sync()
_p_thick = _prow(_PSpin, 'prop_thickness')
check("loose elements are counted, not called a group", pp._title.text() == "2 elements",
      pp._title.text())
check("a value they disagree on shows as Mixed",
      _p_thick.value() == _p_thick.minimum() and _p_thick.specialValueText() == "Mixed")
check("...and so does Print This Element, as a half-ticked box",
      _prow(_PCheck, 'prop_print_enabled').checkState() == Qt.PartiallyChecked)
_pd = _pdepth()
_p_thick.setValue(4)
_prow(_PCheck, 'prop_print_enabled').setCheckState(Qt.Checked)
check("setting a shared row writes it to every element",
      (p_frame.thickness, p_other.thickness) == (4, 4)
      and p_frame.print_enabled and p_other.print_enabled)
pp.finish_edit()
check("...as one undo entry", _pdepth() == _pd + 1)

# A text element: its form changes with what feeds it, and Wrap keeps up
p_time = pdoc.add_time_element()
pw.canvas.commit()
pp.sync()
check("a clock field shows its own rows", pp._title.text() == "Time Field", pp._title.text())
_prow(_PCheck, 'clock_format').setChecked(False)
app.processEvents()
check("unticking the clock shows plain text's rows in their place",
      pp._title.text() == "Text" and pp._bound == (p_time,), pp._title.text())
pp.finish_edit()
p_text = pdoc.add_text_element("one")
pw.canvas.commit()
pp.sync()
_prow(_PText, 'text').setPlainText("one\ntwo")
check("a line break typed gets the text a block, and ticks Wrap",
      p_text.block is not None and _prow(_PCheck, 'wrap').isChecked())
_prow(_PText, 'text').setPlainText("one\ntwos")
check("...which the next keystroke keeps", p_text.block is not None
      and p_text.text == 'one\\&twos', p_text.text)
_prow(_PCheck, 'wrap').setChecked(False)
check("clearing Wrap joins the lines, and the text box shows them joined",
      p_text.block is None and '\n' not in _prow(_PText, 'text').toPlainText(),
      _prow(_PText, 'text').toPlainText())
_p_steps = []
for _p_do in (lambda: _prow(_PText, 'text').setPlainText('C:\\dir'),
              lambda: _prow(_PCheck, 'wrap').setChecked(True),
              lambda: _prow(_PText, 'text').setPlainText('C:\\dirs'),
              lambda: _prow(_PCheck, 'wrap').setChecked(False)):
    _p_do()
    _p_steps.append((p_text.text, _prow(_PText, 'text').toPlainText()))
check("a backslash prints wrapped and unwrapped, and the text box always "
      "shows the one that was typed",
      _p_steps == [('C:\\dir', 'C:\\dir'), ('C:\\\\dir', 'C:\\dir'),
                   ('C:\\\\dirs', 'C:\\dirs'), ('C:\\dirs', 'C:\\dirs')],
      _p_steps)
pp.finish_edit()

# A change made elsewhere is read back in
pdoc.select(p_oval)
pp.sync()
p_oval.width = 333
pw.canvas.commit()
app.processEvents()
check("a change made on the canvas shows in the rows",
      _prow(_PSpin, 'width').value() == 333, _prow(_PSpin, 'width').value())

# An image's one setting is its file
_p_dir = _ptempfile.mkdtemp()
_p_png = os.path.join(_p_dir, 'swap.png')
Image.new('RGB', (8, 8), (0, 0, 0)).save(_p_png)
p_image = ImageElement(10, 10, 40, 40, _pil_image=Image.new('RGB', (40, 40), (255, 255, 255)))
pdoc.elements.append(p_image)
pdoc.select(p_image)
pp.sync()
_pd = _pdepth()
_p_real_choose = qt_dialogs.choose_image_file
qt_dialogs.choose_image_file = lambda parent, title, start_dir=None: _p_png
try:
    _prow(_PButton, 'replace_image').click()
finally:
    qt_dialogs.choose_image_file = _p_real_choose
check("an image shows Replace Image, which swaps the file as one undo entry",
      pp._title.text() == "Image" and p_image.image_path == _p_png
      and _pdepth() == _pd + 1, (pp._title.text(), p_image.image_path))

# Crop…, on its own row: the Crop window's OK is one undo entry; Cancel, and
# an OK that keeps the crop it had, are none
p_image.x, p_image.y, p_image.width, p_image.height = 10, 10, 40, 40
pw.canvas.commit()
pp.sync()
_p_crop_button = _prow(_PButton, 'crop_image')
_p_real_crop = qt_dialogs.crop_image_dialog
_p_asked = []
def _p_crop_answer(answer):
    def ask(parent, picture, full, crop):
        _p_asked.append((picture.size, full, crop))
        return answer
    return ask
try:
    _pd = _pdepth()
    qt_dialogs.crop_image_dialog = _p_crop_answer(None)
    _p_crop_button.click()
    qt_dialogs.crop_image_dialog = _p_crop_answer(p_image.crop)
    _prow(_PButton, 'crop_image').click()
    check("Crop… asks the Crop window about the whole picture, and its Cancel or "
          "an unchanged OK change nothing",
          _p_crop_button.isEnabled() and _pdepth() == _pd
          and _p_asked[0] == ((8, 8), (40.0, 40.0), ImageElement.FULL_CROP),
          (_pdepth() - _pd, _p_asked))
    qt_dialogs.crop_image_dialog = _p_crop_answer((0.5, 0.0, 1.0, 1.0))
    _prow(_PButton, 'crop_image').click()
    check("its OK crops the image as one undo entry",
          p_image.crop == (0.5, 0.0, 1.0, 1.0)
          and (p_image.x, p_image.width) == (30, 20) and _pdepth() == _pd + 1,
          (p_image.crop, p_image.x, p_image.width, _pdepth() - _pd))
finally:
    qt_dialogs.crop_image_dialog = _p_real_crop
_p_blank = ImageElement(100, 100, 40, 40)
pdoc.elements.append(_p_blank)
pdoc.select(_p_blank)
pp.sync()
check("an image with no picture can't be cropped",
      not _prow(_PButton, 'crop_image').isEnabled())
pdoc.elements.remove(_p_blank)
pdoc.select(p_image)

# The Crop window itself, driven: its boxes and its picture follow each
# other, each box goes only as far as leaves a dot, Reset keeps everything,
# and OK answers the crop.
from PySide2.QtWidgets import QSpinBox as _CSpin, QLabel as _CLabel
from zplcore import imagecrop as _ic
_c_seen = {}
def _c_drive(steps):
    def act(tries=[0]):
        window = QApplication.activeModalWidget()
        if window is None:
            tries[0] += 1
            if tries[0] < 100:
                QTimer.singleShot(30, act)
            return
        steps(window)
    QTimer.singleShot(30, act)

def _c_spin(window, side):
    return window.findChild(_CSpin, 'crop_' + side)

def _c_drag(view, start, end):
    for kind, point in ((QEvent.MouseButtonPress, start), (QEvent.MouseMove, end),
                        (QEvent.MouseButtonRelease, end)):
        QApplication.sendEvent(view, QMouseEvent(kind, QPoint(*point), Qt.LeftButton,
                                                 Qt.LeftButton, Qt.NoModifier))

def _c_steps(window):
    view = window.findChild(qt_dialogs.CropView, 'crop_view')
    _c_spin(window, 'left').setValue(50)
    _c_seen['box'] = (view.trims, window.findChild(_CLabel, 'crop_result').text(),
                      _c_spin(window, 'right').maximum())
    scale, origin = view.placement()
    x, y, w, h = _ic.kept_rect(view.trims, view.full, scale, origin)
    _c_drag(view, (round(x + w), round(y + h)),
            (round(x + w - 20 * scale), round(y + h - 10 * scale)))
    _c_seen['drag'] = (view.trims, [_c_spin(window, side).value()
                                    for side in ('left', 'top', 'right', 'bottom')])
    inside = (round(x + w / 2), round(y + h / 2))
    _c_drag(view, inside, (round(inside[0] - 1000 * scale), inside[1]))
    _c_seen['move'] = view.trims
    window.findChild(_PButton, 'crop_reset').click()
    _c_seen['reset'] = view.trims
    _c_spin(window, 'top').setValue(25)
    window.accept()

_c_drive(_c_steps)
_c_answer = qt_dialogs.crop_image_dialog(None, Image.new('RGB', (400, 100)),
                                         (200.0, 100.0), ImageElement.FULL_CROP)
check("Crop window: a box trims the picture and says what is left",
      _c_seen['box'] == ((50, 0, 0, 0), "Result: 150 \u00d7 100 dots", 149),
      _c_seen['box'])
check("Crop window: dragging a corner moves two edges, and the boxes follow",
      _c_seen['drag'] == ((50, 0, 20, 10), [50, 0, 20, 10]), _c_seen['drag'])
check("Crop window: the inside moves the kept part whole, as far as the edge",
      _c_seen['move'] == (0, 0, 70, 10), _c_seen['move'])
check("Crop window: Reset keeps the whole picture, and OK answers the crop",
      _c_seen['reset'] == (0, 0, 0, 0) and _c_answer == (0.0, 0.25, 1.0, 1.0),
      (_c_seen['reset'], _c_answer))
_c_drive(lambda window: window.accept())
_c_odd = (0.123456, 0.0, 0.9, 1.0)
check("Crop window: an untouched OK answers the very crop it was given",
      qt_dialogs.crop_image_dialog(None, Image.new('RGB', (40, 40)), (203.0, 101.0),
                                   _c_odd) == _c_odd)
_c_drive(lambda window: window.reject())
check("Crop window: Cancel answers nothing",
      qt_dialogs.crop_image_dialog(None, Image.new('RGB', (40, 40)), (200.0, 100.0),
                                   ImageElement.FULL_CROP) is None)

# A PDF's pages: a Page row for several, each page its own size, another
# page starting uncropped, and OK answering the crop and the page
import pdf_samples
def _c_page_steps(window):
    view = window.findChild(qt_dialogs.CropView, 'crop_view')
    page = window.findChild(_CSpin, 'crop_page')
    _c_seen['page row'] = (page.minimum(), page.maximum(), page.value(), page.text())
    _c_spin(window, 'left').setValue(10)
    page.setValue(2)
    _c_seen['page 2'] = (view.trims, view.full,
                         window.findChild(_CLabel, 'crop_result').text(),
                         _c_spin(window, 'right').maximum())
    _c_spin(window, 'bottom').setValue(5)
    window.accept()

_c_drive(_c_page_steps)
_c_paged = qt_dialogs.choose_pdf_part(None, pdf_samples.FakePages(3))
check("Crop window: a PDF of several pages has a Page row, from 1 to how many",
      _c_seen['page row'] == (1, 3, 1, "1 of 3"), _c_seen['page row'])
check("Crop window: another page shows at its own size, uncropped",
      _c_seen['page 2'] == ((0, 0, 0, 0), (200.0, 50.0), "Result: 200 \u00d7 50 dots", 199),
      _c_seen['page 2'])
check("Crop window: OK answers the crop of the page chosen, and the page",
      _c_paged == ((0.0, 0.0, 1.0, 0.9), 2), _c_paged)
_c_drive(lambda window: (_c_seen.__setitem__(
    'one page', window.findChild(_CSpin, 'crop_page')), window.accept()))
check("Crop window: a PDF of one page has no Page row, and an untouched OK "
      "answers it whole",
      qt_dialogs.choose_pdf_part(None, pdf_samples.FakePages(1)) == (ImageElement.FULL_CROP, 1)
      and _c_seen['one page'] is None)
_c_drive(lambda window: window.reject())
check("Crop window: Cancel over a PDF's pages answers nothing",
      qt_dialogs.choose_pdf_part(None, pdf_samples.FakePages(3, 2)) is None)

# + Image and Replace Image with a PDF, in a window of their own
check("+ Image and Replace Image offer PDFs alongside pictures",
      '*.pdf' in qt_dialogs.IMAGE_FILTER and '*.png' in qt_dialogs.IMAGE_FILTER)
from zplcore import pdfpage as _qpp
if not _qpp.available():
    print("SKIPPED: adding PDF pages in the Qt window - poppler-utils is not installed")
else:
    _qpdfs = pdf_samples.make(tempfile.mkdtemp(prefix="linuxzpl-qpdf-"))
    _qw = qt_main.ZPLDesignerWindow()
    _qw._save_settings = lambda *a: None
    _qdoc = _qw.document
    _q_file = [None]
    _q_asked = []
    _q_answer = [None]
    def _q_choose_part(parent, pages):
        _q_asked.append((pages.count, pages.page, pages.full(pages.page)))
        return _q_answer[0]
    _q_real = (qt_dialogs.choose_image_file, qt_dialogs.choose_pdf_part)
    qt_dialogs.choose_image_file = lambda parent, title, start_dir=None: _q_file[0]
    qt_dialogs.choose_pdf_part = _q_choose_part
    def _q_add(name, answer=None):
        """+ Image with a sample PDF: (what the Crop window was asked, the
        element added or None, undo entries made)."""
        del _q_asked[:]
        _q_file[0], _q_answer[0] = _qpdfs[name], answer
        before, depth = list(_qdoc.elements), len(_qw._undo_stack)
        _qw.on_add_image()
        added = [el for el in _qdoc.elements if el not in before]
        return (list(_q_asked), added[0] if added else None,
                len(_qw._undo_stack) - depth)
    try:
        _q_asked_, _q_el, _q_steps = _q_add('label')
        check("Qt + Image: a PDF page that fits goes on at its actual size, "
              "with no window first",
              not _q_asked_ and _q_steps == 1
              and (_q_el.width, _q_el.height, _q_el.page) == (812, 1218, 1),
              (_q_asked_, _q_el and (_q_el.width, _q_el.height)))
        _q_asked_, _q_el, _q_steps = _q_add('letter', None)
        check("Qt + Image: a page bigger than the label opens the Crop window "
              "at actual size, and its Cancel adds nothing",
              [(a[0], a[1], tuple(round(v, 6) for v in a[2])) for a in _q_asked_]
              == [(1, 1, (1725.5, 2233.0))] and _q_el is None and _q_steps == 0,
              (_q_asked_, _q_el, _q_steps))
        _q_kept = (0.5 / 8.5, 0.5 / 11, 4.5 / 8.5, 6.5 / 11)
        _q_asked_, _q_el, _q_steps = _q_add('letter', (_q_kept, 1))
        check("Qt + Image: its OK adds the part kept, at its actual size",
              _q_el is not None and _q_el.crop == _q_kept and _q_steps == 1
              and (_q_el.width, _q_el.height) == (812, 1218),
              _q_el and (_q_el.crop, _q_el.width, _q_el.height))
        _q_asked_, _q_el, _q_steps = _q_add('pages', (ImageElement.FULL_CROP, 2))
        check("Qt + Image: a PDF of several pages asks which, and adds that one",
              [a[:2] for a in _q_asked_] == [(3, 1)] and _q_steps == 1
              and (_q_el.page, _q_el.width, _q_el.height) == (2, 609, 406),
              (_q_asked_, _q_el and (_q_el.page, _q_el.width, _q_el.height)))

        # Replace Image in the panel: the box stays, and a page is chosen.
        # Unlocked, so the new page fills the box as it is.
        _qdoc.select(_q_el)
        _qw.properties.sync()
        _qdoc.set_image_locked(_q_el, False)
        _q_el.x, _q_el.y, _q_el.width, _q_el.height = 20, 30, 300, 200
        _qw.canvas.commit()
        _qw.properties.sync()
        del _q_asked[:]
        _q_file[0] = _qpdfs['pages']
        _q_answer[0] = (_ic.crop_from_trims((0, 0, 100, 0), (300.0, 200.0)), 3)
        _q_depth = len(_qw._undo_stack)
        _qw.properties._content.findChild(_PButton, 'replace_image').click()
        app.processEvents()     # the panel rebuilds after the change, not inside it
        _q_name = _qw.properties._content.findChild(_CLabel, 'image_path').text()
        check("Qt Replace Image: a PDF of several pages asks which, measured in the "
              "box, and crops it there as one undo entry",
              [(a[0], a[2]) for a in _q_asked] == [(3, (300.0, 200.0))]
              and (_q_el.page, _q_el.x, _q_el.y, _q_el.width, _q_el.height) == (3, 20, 30, 200, 200)
              and len(_qw._undo_stack) == _q_depth + 1 and _q_name == "pages.pdf, page 3",
              (_q_asked, (_q_el.page, _q_el.x, _q_el.y, _q_el.width, _q_el.height), _q_name))
        del _q_asked[:]
        _q_file[0] = _qpdfs['label']
        _qw.properties._content.findChild(_PButton, 'replace_image').click()
        app.processEvents()
        check("Qt Replace Image: a PDF of one page goes straight into the box, whole",
              not _q_asked and (_q_el.page, _q_el.crop, _q_el.width, _q_el.height)
              == (1, ImageElement.FULL_CROP, 200, 200)
              and _qw.properties._content.findChild(_CLabel, 'image_path').text()
              == "label.pdf", (_q_asked, _q_el.page, _q_el.width))

        # Width, Height and the padlock; Actual Size beside Crop…
        from PySide2.QtWidgets import QAbstractButton as _QLockButton
        _q_panel = _qw.properties._content
        _q_lock = _q_panel.findChild(_QLockButton, 'image_ratio_locked')
        _q_actual = _q_panel.findChild(_PButton, 'actual_size')
        check("Qt: an image has Width and Height, a padlock at their end, and "
              "Actual Size for a PDF page",
              _q_panel.findChild(_CSpin, 'prop_width').value() == 200
              and _q_panel.findChild(_CSpin, 'prop_height').value() == 200
              and _q_lock is not None and _q_lock.isCheckable() and not _q_lock.isChecked()
              and _q_actual is not None and _q_actual.isEnabled())
        _q_depth = len(_qw._undo_stack)
        _q_lock.click()
        _qw.properties.finish_edit()
        app.processEvents()
        check("Qt: pressing the padlock puts a stretched page's height back in shape, "
              "as one undo entry",
              _q_el.ratio_locked and (_q_el.width, _q_el.height) == (200, 300)
              and _q_panel.findChild(_CSpin, 'prop_height').value() == 300
              and len(_qw._undo_stack) == _q_depth + 1,
              ((_q_el.width, _q_el.height), len(_qw._undo_stack) - _q_depth))
        _q_panel.findChild(_CSpin, 'prop_width').setValue(400)
        app.processEvents()
        check("Qt: locked, a typed Width brings the Height along, in its box too",
              (_q_el.width, _q_el.height) == (400, 600)
              and _q_panel.findChild(_CSpin, 'prop_height').value() == 600,
              (_q_el.width, _q_el.height))
        _qw.properties.finish_edit()
        _q_depth = len(_qw._undo_stack)
        _q_actual.click()
        app.processEvents()
        check("Qt: Actual Size puts the page back to its true size, as one undo entry",
              (_q_el.width, _q_el.height) == (812, 1218)
              and len(_qw._undo_stack) == _q_depth + 1, (_q_el.width, _q_el.height))
        _q_lock = _qw.properties._content.findChild(_QLockButton, 'image_ratio_locked')
        _q_lock.click()
        _qw.properties.finish_edit()
        _q_el.width, _q_el.height = 300, 200
        _qw.canvas.commit()
        _qw.properties._content.findChild(_QLockButton, 'image_ratio_locked').click()
        _qw.properties.finish_edit()
        del _q_asked[:]
        _q_file[0], _q_answer[0] = _qpdfs['pages'], (ImageElement.FULL_CROP, 2)
        _qw.properties._content.findChild(_PButton, 'replace_image').click()
        app.processEvents()
        check("Qt Replace Image, locked: the page chosen is measured as wide as the box, "
              "in the shape of the page it opens on (page 1, 2 by 1 inches), and the page "
              "chosen goes in so",
              [a[2] for a in _q_asked] == [(300.0, 150.0)] and _q_el.ratio_locked
              and (_q_el.page, _q_el.width, _q_el.height) == (2, 300, 200),
              (_q_asked, (_q_el.page, _q_el.width, _q_el.height)))
        _q_png = os.path.join(tempfile.mkdtemp(), 'wide.png')
        Image.new('RGB', (400, 100)).save(_q_png)
        _q_pic = _qdoc.add_image_element(_q_png)
        _qw.canvas.commit()
        app.processEvents()
        check("Qt: a new picture comes locked, and has no Actual Size",
              _qw.properties._content.findChild(_QLockButton, 'image_ratio_locked').isChecked()
              and not _qw.properties._content.findChild(_PButton, 'actual_size').isEnabled()
              and (_q_pic.width, _q_pic.height) == (200, 50))

        # Without poppler-utils, a PDF says what to install and adds nothing
        _q_warned = []
        _q_real_available, _q_real_warning = _qpp.available, qt_dialogs.QMessageBox.warning
        _qpp.available = lambda: False
        qt_dialogs.QMessageBox.warning = staticmethod(
            lambda parent, title, text, *a: _q_warned.append(text))
        try:
            _q_asked_, _q_el, _q_steps = _q_add('label')
            _q_file[0] = _qpdfs['label']
            _q_replaced = _qdoc.selected_element.image_path
            _qw.properties._content.findChild(_PButton, 'replace_image').click()
        finally:
            _qpp.available = _q_real_available
            qt_dialogs.QMessageBox.warning = _q_real_warning
        check("Qt: without poppler-utils, a PDF says what to install, and neither "
              "+ Image nor Replace Image changes anything",
              _q_warned == [_qpp.MISSING] * 2 and _q_el is None and _q_steps == 0
              and _qdoc.selected_element.image_path == _q_replaced, _q_warned)

        # An engine given to set_engine that can't draw: its own message
        class _QOff(_qpp.PdfEngine):
            missing = "Turn PDFs on in Settings."
        _q_warned = []
        _qpp.set_engine(_QOff())
        qt_dialogs.QMessageBox.warning = staticmethod(
            lambda parent, title, text, *a: _q_warned.append(text))
        try:
            _q_asked_, _q_el, _q_steps = _q_add('label')
        finally:
            _qpp.set_engine(None)
            qt_dialogs.QMessageBox.warning = _q_real_warning
        check("Qt: with an engine given that can't draw, + Image says that engine's "
              "message, and adds nothing",
              _q_warned == ["Turn PDFs on in Settings."] and _q_el is None and _q_steps == 0,
              _q_warned)

        # A file an image can't draw says why, in the core's words, and
        # neither + Image nor Replace Image changes anything
        _q_bad_dir = tempfile.mkdtemp(prefix="linuxzpl-qbad-")
        _qpdfs['text'] = os.path.join(_q_bad_dir, 'broken.png')
        with open(_qpdfs['text'], 'w') as _f:
            _f.write("not a picture\n")
        _qpdfs['damaged'] = os.path.join(_q_bad_dir, 'damaged.pdf')
        with open(_qpdfs['damaged'], 'wb') as _f:
            _f.write(b'%PDF-1.4\n%%EOF\n')
        _q_warned = []
        _q_real_warning = qt_dialogs.QMessageBox.warning
        qt_dialogs.QMessageBox.warning = staticmethod(
            lambda parent, title, text, *a: _q_warned.append((title, text)))
        try:
            _q_tried = [_q_add(name) for name in ('text', 'damaged', 'locked')]
            _q_replaced = _qdoc.selected_element.image_path
            _q_depth = len(_qw._undo_stack)
            for _name in ('text', 'locked'):
                _q_file[0] = _qpdfs[_name]
                _qw.properties._content.findChild(_PButton, 'replace_image').click()
        finally:
            qt_dialogs.QMessageBox.warning = _q_real_warning
        _q_why = {name: _qdoc.image_problem(_qpdfs[name])
                  for name in ('text', 'damaged', 'locked')}
        check("Qt: a file + Image or Replace Image can't draw says why, titled Image or "
              "PDF, and changes nothing",
              _q_warned == [("Image", _q_why['text']), ("PDF", _q_why['damaged']),
                            ("PDF", _q_why['locked']), ("Image", _q_why['text']),
                            ("PDF", _q_why['locked'])]
              and all(why for why in _q_why.values())
              and _q_tried == [([], None, 0)] * 3
              and _qdoc.selected_element.image_path == _q_replaced
              and len(_qw._undo_stack) == _q_depth, (_q_warned, _q_tried))
    finally:
        qt_dialogs.choose_image_file, qt_dialogs.choose_pdf_part = _q_real

# A barcode that draws a placeholder says why under the title, and stops
# saying so as soon as an edit makes it drawable - both ways by themselves.
from PySide2.QtWidgets import QLineEdit as _PLine
p_qr = pdoc.add_barcode_element()
p_qr.symbology, p_qr.barcode_value = 'qr', 'HA,' + 'x' * 5000
p_qr.sync_box()
pw.canvas.commit()
pdoc.select(p_qr)
pp.sync()
check("a barcode that cannot be drawn says why under the panel's title",
      not pp._problem_row.isHidden()
      and pp._problem.text() == p_qr.blank_reason()
      and pp._problem.text().startswith("QR Code: the data is too long"),
      pp._problem.text())
_prow(_PLine, 'value').setText('HA,12345')
pp.sync()
check("...and an edit that makes it fit hides the line",
      pp._problem_row.isHidden() and p_qr.barcode_value == 'HA,12345')
_prow(_PLine, 'value').setText('HA,' + 'x' * 5000)
pp.sync()
check("...which one that makes it too long again brings back",
      not pp._problem_row.isHidden())
pp.finish_edit()
pdoc.select_many([p_qr, p_oval])
pp.sync()
check("a multi-selection holding it has no such line",
      pp._problem_row.isHidden())
pdoc.select(p_text)
pp.sync()
check("...nor does a text element", pp._problem_row.isHidden())
# Resting the pointer on the placeholder says the same
_p_qr_mid = (p_qr.x + p_qr.width // 2, p_qr.y + p_qr.height // 2)
check("the canvas's tooltip over the placeholder says why, and nothing elsewhere",
      pw.canvas.blank_reason_at(*_p_qr_mid) == p_qr.blank_reason()
      and pw.canvas.blank_reason_at(5, 1200) is None,
      pw.canvas.blank_reason_at(*_p_qr_mid))
from PySide2.QtGui import QHelpEvent
from PySide2.QtWidgets import QToolTip
_p_tip = QHelpEvent(QEvent.ToolTip, QPoint(*_p_qr_mid),
                    pw.canvas.mapToGlobal(QPoint(*_p_qr_mid)))
check("...which a tooltip event over it shows",
      pw.canvas.event(_p_tip) and "too long" in QToolTip.text(), QToolTip.text())
QToolTip.hideText()
pdoc.select(p_qr)
pw.on_delete()
pp.sync()

pdoc.select(p_text)
pw.on_delete()
pp.sync()
check("deleting the element empties the panel", pp._title.text() == "Nothing selected")

# Floating, it waits to be asked for
pp.setFloating(True)
pp.hide()
pdoc.clear_selection()
pw.on_properties()
check("Properties with nothing selected leaves a hidden panel hidden", pp.isHidden())
pdoc.select(p_oval)
pw.on_properties()
check("...and with a selection shows it, on that selection",
      not pp.isHidden() and pp._bound == (p_oval,))
pp.hide()
pw.on_element_double_clicked(p_oval)
check("a double click shows it too", not pp.isHidden())
_p_was_hidden = pp.isHidden()
pw.panel_action.trigger()
_p_toggled = pp.isHidden()
pw.panel_action.trigger()
check("View > Properties Panel hides it, and shows it again",
      pw.panel_action.text() == "Properties &Panel" and not _p_was_hidden
      and _p_toggled and not pp.isHidden())

# The right-click menu runs its own event loop, so the canvas is handed one
# that answers at once with Properties, noting what it offered. A subclass in
# the canvas's namespace, since PySide2 does not see exec_ replaced on QMenu.
pdoc.select_many([p_frame, p_other])
pdoc.group_selected()
pdoc.clear_selection()
pp.hide()
p_offered = []
class _ChoosesProperties(QMenu):
    def exec_(self, *_a):
        p_offered.extend(a.text() for a in self.actions() if a.text())
        return next(a for a in self.actions() if a.text() == "Properties")
p_real_menu = qt_canvas.QMenu
qt_canvas.QMenu = _ChoosesProperties
try:
    centre = QPoint(p_other.x + p_other.width // 2, p_other.y + p_other.height // 2)
    pw.canvas.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Mouse, centre,
                                                 pw.canvas.mapToGlobal(centre)))
finally:
    qt_canvas.QMenu = p_real_menu
check("the right-click menu ends with Properties", p_offered[-1:] == ["Properties"],
      p_offered)
check("...which shows the panel on the selection the right click made",
      not pp.isHidden() and pp._title.text() == "Group of 2", pp._title.text())
check("Edit > Properties is on Alt+Enter",
      pw.properties_action.shortcut() == QKeySequence("Alt+Return"),
      pw.properties_action.shortcut().toString())
pdoc.clear_selection()
pw._update_edit_menu()
p_greyed = not pw.properties_action.isEnabled()
pw._release_edit_menu()
check("the Edit menu greys Properties with nothing selected, and lets go of "
      "it once closed", p_greyed and pw.properties_action.isEnabled())

# Where it was left is where it comes back - and floating, hidden
_p_saver = qt_main.ZPLDesignerWindow()
_p_saver.properties.setFloating(True)
_p_saver._save_settings()
_p_next = qt_main.ZPLDesignerWindow()
check("a panel left floating comes back floating, and hidden until asked for",
      _p_next.properties.isFloating() and _p_next.properties.isHidden())
_p_config = configparser.ConfigParser()
_p_config.read(qt_main._config_path())
_p_config.remove_section('docks')
with open(qt_main._config_path(), 'w') as _p_out:
    _p_config.write(_p_out)
_p_fresh = qt_main.ZPLDesignerWindow()
check("...and with nothing saved it is docked and shown",
      not _p_fresh.properties.isFloating() and not _p_fresh.properties.isHidden())

# --- an editor's rows, apart from the window they are shown in --------------
# The Properties panel shows the same rows the editor windows do, so each
# editor's form is built on its own and says when any row of it changes.

from PySide2.QtWidgets import QSpinBox as _FSpin, QPlainTextEdit as _FText

_ff_frame = EllipseElement(10, 10, 200, 150, 2)
_ff = qt_dialogs.ellipse_form(_ff_frame)
check("a form is built with no window around it",
      _ff.body.window() is _ff.body and _ff.title == "Edit Ellipse")
_ff_heard = []
_ff.on_change(lambda: _ff_heard.append(1))
_ff.body.findChild(_FSpin, 'thickness').setValue(5)
check("a form reports a change to one of its inputs, once", _ff_heard == [1],
      _ff_heard)
check("...and leaves the element alone until it is applied",
      _ff_frame.thickness == 2)
_ff.apply()
check("applying the form writes its rows back", _ff_frame.thickness == 5)

_ff_doc = Document(812, 1218)
_ff_text = _ff_doc.add_text_element("words")
_ff_tf = qt_dialogs.text_form(_ff_text, _ff_doc)
_ff_heard.clear()
_ff_tf.on_change(lambda: _ff_heard.append('text'))
_ff_tf.body.findChild(_FText, 'text').setPlainText("other words")
check("typing in Edit Text's text box is a change", _ff_heard == ['text'], _ff_heard)
_ff_heard.clear()
_ff_parents = []
_ff_real_choose = qt_dialogs.choose_font_family
qt_dialogs.choose_font_family = (
    lambda parent, family=None, title=None: (_ff_parents.append(parent)
                                             or ("DejaVu Sans", "/x/dv.ttf")))
try:
    _ff_buttons = {b.text(): b for b in _ff_tf.body.findChildren(_QPushButton)}
    _ff_buttons["Choose\u2026"].click()
    _ff_buttons["Clear"].click()
finally:
    qt_dialogs.choose_font_family = _ff_real_choose
check("choosing and clearing a font are changes, though no input shows them",
      _ff_heard == ['text', 'text'], _ff_heard)
_ff_dlg = qt_dialogs.edit_text_dialog(None, _ff_text, _ff_doc)
_ff_parents.clear()
qt_dialogs.choose_font_family = (
    lambda parent, family=None, title=None: (_ff_parents.append(parent)
                                             or (None, None)))
try:
    {b.text(): b for b in _ff_dlg.findChildren(_QPushButton)}["Choose\u2026"].click()
finally:
    qt_dialogs.choose_font_family = _ff_real_choose
check("the font chooser is modal to the editor window the rows are in",
      _ff_parents == [_ff_dlg], _ff_parents)
_ff_dlg.reject()

# Typing past the bottom of a wrapped block shrinks its font, and the rows
# show the size it went to. Font 0, since font F's smallest cell is 26.
from PySide2.QtWidgets import QFormLayout as _ShForm

def _qt_row(form, label):
    """The field of the row in `form` labelled `label`."""
    rows = form.rows
    for row in range(rows.rowCount()):
        name = rows.itemAt(row, _ShForm.LabelRole)
        if name is not None and name.widget() and name.widget().text() == label:
            return rows.itemAt(row, _ShForm.FieldRole).widget()
    return None

_sh_text = _ff_doc.add_text_element("aa")
_sh_text.font_code = '0'
_sh_text.block = FieldBlock(150, 2)
_ff_doc.sync_text_width(_sh_text)
_sh_form = qt_dialogs.text_form(_sh_text, _ff_doc)
_sh_height = _sh_form.body.findChild(_QSpinBox, "font_height")
_sh_lines = _sh_form.body.findChild(_QSpinBox, "max_lines")
_sh_form.body.findChild(_FText, 'text').setPlainText(
    "the quick brown fox jumps over the lazy dog " * 3)
_sh_form.apply()
check("Qt: typing past a block's bottom shrinks the font, and the rows show it",
      _sh_text.font_height < 26 and _sh_height.value() == _sh_text.font_height
      and _sh_text.block.max_lines > 2
      and _sh_lines.value() == _sh_text.block.max_lines,
      (_sh_text.font_height, _sh_height.value(), _sh_text.block,
       _sh_lines.value()))
_sh_small = _sh_text.font_height
_sh_form.body.findChild(_FText, 'text').setPlainText("short")
_sh_form.apply()
check("Qt: and deleting text leaves it at that size",
      _sh_text.font_height == _sh_small, (_sh_small, _sh_text.font_height))
_sh_height.setValue(40)
_sh_form.apply()
check("Qt: a font height typed into its row is the user's, overflow or not",
      _sh_text.font_height == 40, _sh_text.font_height)
_ff_doc.elements.remove(_sh_text)

# Clearing a wrapped text's font moves its wrap width, and the row shows it;
# showing the old one, the next change built the block from it again
_cf_text = _ff_doc.add_text_element("New Text\\&dsgdsfgsfd")
_cf_text.font_height, _cf_text.font_width = 60, 40
_ff_doc.set_element_font(_cf_text, FONT, 'DejaVu Sans', 'DEJAVUSA')
_cf_text.block = FieldBlock(400, 2)
_ff_doc.sync_text_width(_cf_text)
_cf_form = qt_dialogs.text_form(_cf_text, _ff_doc)
_cf_wrap = _cf_form.body.findChild(_QSpinBox, "block_width")
next(b for b in _cf_form.body.findChildren(_QPushButton)
     if b.text() == "Clear").click()
_cf_form.apply()
_cf_width = _cf_text.block.wrap_width
check("Qt: clearing a block's font moves its wrap width, and the row shows it",
      _cf_text.font_path is None and _cf_width != 400
      and _cf_wrap.value() == _cf_width,
      (_cf_text.font_path, _cf_width, _cf_wrap.value()))
_cf_form.body.findChild(_FText, 'text').setPlainText("New Text\ndsgdsfg")
_cf_form.apply()
check("Qt: and the next change keeps it",
      _cf_text.block.wrap_width == _cf_width,
      (_cf_text.block.wrap_width, _cf_width))
_ff_doc.elements.remove(_cf_text)

# Deleting text narrows a field block to its widest line, by itself, and the
# Wrap Width row keeps the width it may grow back to
_hg_text = _ff_doc.add_text_element("New Text\\&dsgdsfgsfd")
_hg_text.font_height, _hg_text.font_width = 60, 40
_ff_doc.set_element_font(_hg_text, FONT, 'DejaVu Sans', 'DEJAVUSA')
_hg_text.block = FieldBlock(733, 4)
_ff_doc.sync_text_width(_hg_text)
_hg_form = qt_dialogs.text_form(_hg_text, _ff_doc)
_hg_wrap = _hg_form.body.findChild(_QSpinBox, "block_width")
_hg_typed = _hg_form.body.findChild(_FText, 'text')
_hg_typed.setPlainText("New Text\ndsgdsfg")
_hg_form.apply()
_hg_narrow = _hg_text.block.width
check("Qt: deleting text narrows a field block, and Wrap Width stays",
      _hg_narrow < 300 and _hg_text.width == _hg_narrow
      and _hg_text.block.wrap_width == 733 and _hg_wrap.value() == 733,
      (_hg_text.block, _hg_text.block.limit, _hg_wrap.value()))
_hg_typed.setPlainText("New Text\ndsgdsfgsfd")
_hg_form.apply()
check("Qt: and typing widens it again",
      _hg_narrow < _hg_text.block.width < 733
      and _hg_text.block.wrap_width == 733 and _hg_text.font_height == 60,
      (_hg_text.block, _hg_text.font_height))
_hg_form.body.findChild(_QLineEdit, 'element_id').setText('name')
_hg_form.apply()
check("Qt: given an ID, it prints its whole Wrap Width",
      _hg_text.block.width == 733 and _hg_wrap.value() == 733,
      (_hg_text.block, _hg_wrap.value()))
_ff_doc.elements.remove(_hg_text)

# Typing past the label's edge wraps there, and the font shrinks when the
# lines then run past the bottom, rather than the box running off the label
_he_text = _ff_doc.add_text_element("aa")
_he_text.font_code = '0'
_he_text.font_height, _he_text.font_width = 30, 20
_he_text.block = FieldBlock(700, 2)
_ff_doc.sync_text_width(_he_text)
_he_text.x = _ff_doc.label_width - 212
_he_form = qt_dialogs.text_form(_he_text, _ff_doc)
_he_form.body.findChild(_FText, 'text').setPlainText(
    "the quick brown fox jumps over the lazy dog " * 3)
_he_form.apply()
check("Qt: typing past the label's edge wraps there and shrinks the font",
      _he_text.x + _he_text.width <= _ff_doc.label_width
      and _he_text.font_height < 30 and _he_text.block.wrap_width == 700,
      (box_of(_he_text), _he_text.font_height, _he_text.block,
       _he_text.block.limit))
_ff_doc.elements.remove(_he_text)

# Printer names...: only with a font_names.ini, and its pick is the
# element's printer name on apply.
import shutil as _pn_shutil
check("without a font_names.ini, Edit Text has no Printer names... button",
      _ff_tf.body.findChild(_QPushButton, 'font_names') is None)
_pn_dir = Path(tempfile.mkdtemp())
_pn_shutil.copy('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
                _pn_dir / 'DejaVuSans-Bold.ttf')
(_pn_dir / 'font_names.ini').write_text("DJVBOLD = DejaVuSans-Bold.ttf\n")
_pn_real = qt_dialogs.choose_mapped_font
try:
    zpl_fonts.set_extra_font_dir(str(_pn_dir))
    _pn_text = _ff_doc.add_text_element("named")
    _pn_form = qt_dialogs.text_form(_pn_text, _ff_doc)
    _pn_button = _pn_form.body.findChild(_QPushButton, 'font_names')
    check("with a font_names.ini, Edit Text offers Printer names...",
          _pn_button is not None)
    _font_names_tip = _pn_button.toolTip() if _pn_button else ''
    _pn_entry = zpl_fonts.mapped_fonts()[0]
    qt_dialogs.choose_mapped_font = lambda *_a, **_k: _pn_entry
    _pn_button.click()
    _pn_form.apply()
    check("choosing DJVBOLD there gives the element that printer name",
          _pn_text.printer_font_name == 'DJVBOLD'
          and _pn_text.font_path == _pn_entry.path,
          (_pn_text.printer_font_name, _pn_text.font_path))
finally:
    qt_dialogs.choose_mapped_font = _pn_real
    zpl_fonts.set_extra_font_dir('')
    _pn_shutil.rmtree(_pn_dir, ignore_errors=True)

_ff_pdf = BarcodeElement(0, 0, 10, 'AB', symbology='pdf417')
_ff_bf = qt_dialogs.barcode_form(_ff_pdf)
_ff_heard.clear()
_ff_bf.on_change(lambda: _ff_heard.append('barcode'))
_ff_bf.body.findChild(_QPushButton, 'add_position').click()
check("adding an ^FM position is a change", _ff_heard == ['barcode'], _ff_heard)
_ff_table = _ff_bf.body.findChild(qt_dialogs.QTableWidget, 'positions')
_ff_heard.clear()
_ff_table.cellWidget(_ff_table.rowCount() - 1, 0).setValue(77)
check("...and so is editing the position it added", _ff_heard == ['barcode'],
      _ff_heard)
_ff_heard.clear()
_ff_bf.body.findChild(_QPushButton, 'remove_position').click()
check("removing one is a change", _ff_heard == ['barcode'], _ff_heard)
# ZPL's own ranges in the editors: a 3 dot rule typed into a frame, a bar
# 600 dots tall (2 inches at 300 dpi), and text 600 dots high.
_lim_qframe = FrameElement(10, 10, 400, 40, 2)
_lim_qff = qt_dialogs.frame_form(_lim_qframe)
_lim_qff.body.findChild(qt_dialogs.QSpinBox, 'height').setValue(3)
_lim_qthick = _lim_qff.body.findChild(qt_dialogs.QSpinBox, 'thickness')
_lim_qthick.setValue(2)
_lim_qff.apply()
_lim_qbar = BarcodeElement(0, 0, 100, '1234')
_lim_qbf = qt_dialogs.barcode_form(_lim_qbar)
_lim_qbf.body.findChild(qt_dialogs.QSpinBox, 'bar_height').setValue(600)
_lim_qbf.apply()
check("Qt editors take ZPL's ranges: a frame typed 3 dots tall and solid, "
      "and a bar 600 dots tall",
      (_lim_qframe.height, _lim_qframe.thickness) == (3, 2)
      and _lim_qthick.maximum() == 2 and _lim_qbar.bar_height == 600,
      (_lim_qframe.height, _lim_qframe.thickness, _lim_qthick.maximum(),
       _lim_qbar.bar_height))

_ff_maxi = qt_dialogs.barcode_form(BarcodeElement(0, 0, 10, 'AB', symbology='maxicode'))
_ff_heard.clear()
_ff_maxi.on_change(lambda: _ff_heard.append('insert'))
_ff_maxi.body.findChild(_QPushButton, 'insert_GS').click()
check("an Insert button's escape is a change to the value",
      _ff_heard == ['insert'], _ff_heard)

# An editor window sizes itself to the screen it is on. Asked through
# QWidget.screen(), PySide2 hung the QScreen on the window, and a window later
# swept up by the garbage collector took the application's only screen with
# it: every window opened afterwards aborted the program ("Cannot create
# window: no screens available").
import gc as _sgc
_s_dlg = qt_dialogs.edit_frame_dialog(None, FrameElement())
_s_dlg.findChild(qt_dialogs.QScrollArea).sizeHint()
check("an editor window sizing itself leaves the screen held by nothing of its own",
      not any(isinstance(r, qt_dialogs.QDialog)
              for r in _sgc.get_referrers(QApplication.primaryScreen())))
_s_dlg.reject()

# --- commands that used to lose what they carried ---------------------------

# ^CF: a field with no ^A of its own prints in whatever ^CF last set. Requiring
# an explicit ^A dropped the element altogether.
cf_doc = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^CF0,40,40\n^FO50,50^FDdefault font^FS\n"
    "^FO50,150^A0N,30,30^FDits own^FS\n^XZ")[0]
check("a field using ^CF's font is kept, not dropped",
      [e.text for e in cf_doc.elements] == ['default font', 'its own'],
      [(e.element_type, getattr(e, 'text', None)) for e in cf_doc.elements])
check("and it takes ^CF's font and size",
      (cf_doc.elements[0].font_code, cf_doc.elements[0].font_height,
       cf_doc.elements[0].font_width) == ('0', 40, 40),
      (cf_doc.elements[0].font_code, cf_doc.elements[0].font_height))
bare = zpl_parser.parse_zpl("^XA^PW812^LL1218^FO50,50^FDbare^FS^XZ")[0]
check("with no ^CF at all, ZPL's own default font applies",
      (bare.elements[0].font_code, bare.elements[0].font_height,
       bare.elements[0].font_width) == ('A', 9, 5),
      (bare.elements[0].font_code, bare.elements[0].font_height))
# ^CI used to be reported as a command a save would drop, which it was; it
# is carried now (see the ^CI section further down), so it must not be
check("^CI is no longer reported, now that it is carried",
      workflow.unsupported_commands("^XA^CI28^FO1,1^A0N,9,9^FDx^FS^XZ") == [])
check("^CF is not reported, now that it is honoured",
      workflow.unsupported_commands("^XA^CF0,40^FO1,1^FDx^FS^XZ") == [])

# ^FW: the orientation every field takes when it leaves its own out. The
# manual's own example - after ^FWR, ^A0N,25,20 prints upright and ^A0,25,20
# prints turned - opened with both upright, and a save wrote ^A0N back,
# pinning the second to a turn the file never gave it. A field with no ^A and
# a barcode with no letter defer to it the same way.
fw_doc = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FWR\n"
    "^FO150,90^A0N,25,20^FDZebra Technologies^FS\n"
    "^FO115,75^A0,25,20^FD0123456789^FS\n"
    "^CF0,30,30^FO20,300^FDdefault font^FS\n"
    "^FO200,300^BY2^BC,80^FD12345^FS\n"
    "^FO200,500^BY2^BCN,80^FD12345^FS\n"
    "^FWN^FO20,500^A0,25,20^FDupright^FS\n^XZ")[0]
fw_turns = [e.orientation for e in fw_doc.elements]
check("an ^A that spells its letter keeps it under ^FW", fw_turns[0] == 'N', fw_turns)
check("an ^A that leaves its letter out takes ^FW's", fw_turns[1] == 'R', fw_turns)
check("a field with no ^A takes ^FW's - ^CF has no orientation of its own",
      fw_turns[2] == 'R', fw_turns)
check("a barcode that leaves its letter out takes ^FW's", fw_turns[3] == 'R', fw_turns)
check("and one that spells it keeps it", fw_turns[4] == 'N', fw_turns)
check("^FW is a running default, like ^CF", fw_turns[5] == 'N', fw_turns)
fw_saved = fw_doc.to_zpl()
check("a save spells every turn ^FW gave, and writes no ^FW",
      '^FW' not in fw_saved and '^A0R,25,20\n' in fw_saved
      and '^A0R,30,30\n' in fw_saved and '^BCR,80\n' in fw_saved,
      fw_saved.replace('\n', ' '))
check("and reads back with the same turns",
      [e.orientation for e in zpl_parser.parse_zpl(fw_saved)[0].elements] == fw_turns,
      [e.orientation for e in zpl_parser.parse_zpl(fw_saved)[0].elements])
# a barcode a file never turned goes on writing no letter, so every existing
# fixture still saves byte-identical
for fw_case, fw_prefix in (("no ^FW", ""), ("^FWN", "^FWN")):
    fw_bc = zpl_parser.parse_zpl(
        f"^XA^PW812^LL1218{fw_prefix}^FO50,50^BY2^BC,100^FD123^FS^XZ")[0].elements[0]
    check(f"a ^BC with no letter and {fw_case} still writes none",
          fw_bc.orientation == '' and '^BC,100\n' in fw_bc.to_zpl(),
          (fw_bc.orientation, fw_bc.to_zpl().replace('\n', ' ')))
# only the four letters change it: a bare ^FW, an undefined letter, or the
# x.14 justification on its own all keep the value in force
for fw_spelling in ("^FW", "^FWX", "^FW,1"):
    fw_kept = zpl_parser.parse_zpl(
        f"^XA^PW812^LL1218^FWR{fw_spelling}^FO50,50^A0,25,20^FDx^FS^XZ")[0].elements[0]
    check(f"{fw_spelling} after ^FWR keeps R in force",
          fw_kept.orientation == 'R', fw_kept.orientation)
check("^FW is not reported, now that it is honoured",
      workflow.unsupported_commands("^XA^FWR^FO1,1^FDx^FS^XZ") == [],
      workflow.unsupported_commands("^XA^FWR^FO1,1^FDx^FS^XZ"))

# ^GB's colour and rounding: the colour is a letter, which is why a
# digits-only pattern dropped it and the rounding after it
painted = zpl_parser.parse_zpl("^XA^PW812^LL1218^FO50,50^GB300,200,4,W,5^FS^XZ")[0]
frame = painted.elements[0]
check("^GB's colour and rounding are read",
      (frame.colour, frame.rounding) == ('W', 5), (frame.colour, frame.rounding))
check("and written back",
      "^GB300,200,4,W,5" in frame.to_zpl(), frame.to_zpl().replace('\n', ' '))
plain_frame = Document().add_frame_element()
check("a frame the designer created still writes no colour or rounding",
      f"^GB{plain_frame.width},{plain_frame.height},{plain_frame.thickness}\n"
      in plain_frame.to_zpl(), plain_frame.to_zpl().replace('\n', ' '))
check("rounding 8 is half the shorter side",
      FrameElement(0, 0, 300, 200, 2, 'B', 8).corner_radius() == 100,
      FrameElement(0, 0, 300, 200, 2, 'B', 8).corner_radius())
check("rounding 0 is square", FrameElement(0, 0, 300, 200).corner_radius() == 0)

# the preview draws the frame the canvas draws, rounding and all
rounded = ZPLRenderer(400, 300).render(
    "^XA^PW400^LL300^FO20,20^GB360,260,4,B,8^FS^XZ").convert('L')
check("the preview rounds a rounded frame's corners",
      rounded.getpixel((22, 22)) > 200 and rounded.getpixel((200, 21)) < 100,
      (rounded.getpixel((22, 22)), rounded.getpixel((200, 21))))

# ^FR inverts whatever is already there under a frame's own shape, ignoring
# colour entirely - nothing is behind this one, so it inverts blank (white)
# to black. Coloured 'W' (which an unreversed frame draws as invisible white
# ink) is what tells a correctly-reversed frame apart from one that silently
# fell back to drawing its own colour instead of inverting.
fr_frame = ZPLRenderer(400, 300).render(
    "^XA^PW400^LL300^FO20,20^FR^GB360,260,4,W^FS^XZ").convert('L')
check("the preview draws a ^FR frame as a true invert, ignoring its colour",
      fr_frame.getpixel((200, 21)) < 100, fr_frame.getpixel((200, 21)))
check("^FR reversed on a foreign file writes back after ^GB and still renders",
      ZPLRenderer(400, 300).render(
          "^XA^PW400^LL300^FO20,20^GB360,260,4,W^FR^FS^XZ"
      ).convert('L').getpixel((200, 21)) < 100)

# --- text turns the way barcodes already do ---------------------------------

turned = zpl_parser.parse_zpl("^XA^PW812^LL1218^FO50,50^A0R,40,40^FDturned^FS^XZ")[0]
check("^A's orientation letter is read, not discarded",
      turned.elements[0].orientation == 'R', turned.elements[0].orientation)
check("and written back",
      "^A0R,40,40" in turned.elements[0].to_zpl(),
      turned.elements[0].to_zpl().replace('\n', ' '))
flat = zpl_parser.parse_zpl("^XA^PW812^LL1218^FO50,50^A0N,40,40^FDturned^FS^XZ")[0]
check("a quarter turn transposes the footprint",
      (turned.elements[0].width, turned.elements[0].height)
      == (flat.elements[0].height, flat.elements[0].width),
      ((turned.elements[0].width, turned.elements[0].height),
       (flat.elements[0].width, flat.elements[0].height)))
check("an upright element is unchanged",
      flat.elements[0].orientation == 'N' and not flat.elements[0].rotated())
check("text and barcodes are offered the same turns",
      [c for _l, c in zpl_model.ORIENTATIONS] == ['N', 'R', 'I', 'B'])

# a wrapped block turns with its text
rot_block = Document(812, 1218, dpi=203)
rb = rot_block.add_text_element('one two three four five six')
rb.font_path = FONT
rb.block = FieldBlock(200, 6)
rot_block.sync_text_width(rb)
upright_box = (rb.width, rb.height)
rb.orientation = 'R'
rot_block.sync_text_width(rb)
check("a wrapped block's footprint transposes too",
      (rb.width, rb.height) == (upright_box[1], upright_box[0]),
      (upright_box, (rb.width, rb.height)))

# An image's white dots print nothing: a printer let what was under them show
# through, whichever way the image was recalled, and a ^FR turned over exactly
# what was under its black ones. All three drawings used to paint a white box.
from zplcore import graphic_store
graphic_store.store('R:HALVES.GRF', Image.new('1', (16, 8), 1))
graphic_store.recall('R:HALVES.GRF').paste(0, (0, 0, 8, 8))
_halves = '^GFA,16,16,2,' + 'FF00' * 8
_seen_through, _through_canvas = {}, {}
_over = qt_main.ZPLDesignerWindow()
for _name, _image in (('^GF', _halves), ('^XG', '^XGR:HALVES.GRF,1,1'),
                      ('^IM', '^IMR:HALVES.GRF')):
    for _turned_over in ('', '^FR'):
        _zpl = ("^XA^PW812^LL1218^FO100,96^GB60,4,4^FS"
                f"^FO120,94{_turned_over}{_image}^FS^XZ")
        # In the black half and in the white, on the rule and off it
        _spots = [(123, 98), (123, 95), (133, 98), (133, 95)]
        _drawn = ZPLRenderer(812, 1218).render(_zpl).convert('L')
        _seen_through[_name, _turned_over] = [
            _drawn.getpixel(p) < 100 for p in _spots]
        _over.unsaved_changes = False
        _over.canvas.set_document(zpl_parser.parse_zpl(_zpl)[0])
        _over.canvas.set_zoom(1.0)
        _surface = QImage(812, 1218, QImage.Format_ARGB32)
        _surface.fill(Qt.white)
        _over.canvas.render(_surface)
        _through_canvas[_name, _turned_over] = [
            (_surface.pixel(*p) & 0xFF) < 100 for p in _spots]
_as_printed = {(name, over): [not over, True, True, False]
               for name in ('^GF', '^XG', '^IM') for over in ('', '^FR')}
check("the preview lets what is under an image's white dots show, and ^FR "
      "turns over what is under its black ones",
      _seen_through == _as_printed, _seen_through)
check("and so does the Qt canvas", _through_canvas == _as_printed,
      _through_canvas)
_loaded = ZPLRenderer(812, 1218).render(
    "^XA^PW812^LL1218^FO0,2^GB60,4,4^FS^ILR:HALVES.GRF^XZ").convert('L')
check("an ^IL adds its dots to what is already there",
      [_loaded.getpixel(p) < 100 for p in ((3, 3), (3, 0), (12, 3), (12, 0))]
      == [True, True, True, False])
graphic_store.delete('R:HALVES.GRF')

# ^LR is one ^FR on every field after it, as a printer had it to the dot: the
# preview and the canvas drew nothing for it, and a file with it on for only
# some of its fields was saved with it on for all of them, or none.
_lr_fields = ("^FO20,20^GB100,60,60{0}^FS", "^FO40,30^GB120,20,20{0}^FS",
              "^FO150,20^BY2^BCN,50{0}^FD12^FS",
              "^FO20,60{0}^GFA,8,8,1,FF818181818181FF^FS",
              "^FO30,34^A0N,30,30{0}^FDHELLO^FS", "^FO60,24^GD60,50,4{0}^FS",
              "^FO90,24^GE40,40,6{0}^FS", "^FO24,24^GSN,30,30{0}^FDA^FS",
              "^FO200,30{0}" + _halves + "^FS")
def _lr_label(*turned, before='', after=''):
    return ("^XA^PW812^LL1218" + before + ''.join(
        field.format('^FR' if number in turned else '')
        for number, field in enumerate(_lr_fields)) + after + "^XZ")
def _lr_drawn(zpl):
    return ZPLRenderer(812, 1218).render(zpl).convert('L').tobytes()
_lr_every = range(len(_lr_fields))
_lr_want = _lr_drawn(_lr_label(*_lr_every))
check("^LRY draws every field as ^FR does, and with ^FR too still turns over "
      "once",
      _lr_drawn(_lr_label(before='^LRY')) == _lr_want
      and _lr_drawn(_lr_label(*_lr_every, before='^LRY')) == _lr_want
      and _lr_drawn(_lr_label()) != _lr_want)
def _lr_canvas(zpl):
    _over.unsaved_changes = False
    _over.canvas.set_document(zpl_parser.parse_zpl(zpl)[0])
    _over.canvas.set_zoom(1.0)
    surface = QImage(812, 1218, QImage.Format_ARGB32)
    surface.fill(Qt.white)
    _over.canvas.render(surface)
    return bytes(surface.constBits())
check("and so does the Qt canvas",
      _lr_canvas(_lr_label(before='^LRY')) == _lr_canvas(_lr_label(*_lr_every))
      != _lr_canvas(_lr_label()))
for _zpl, _on, _own, _why in (
        (_lr_label(before='^LRY'), True, [], "over a whole label stays one"),
        (_lr_label(before='^LRY', after='^LRN'), True, [],
         "turned off after the last field does too"),
        (_lr_label().replace('^FO40,30', '^LRY^FO40,30'), False,
         list(_lr_every)[1:], "from the second field on is their ^FR"),
        (_lr_label(before='^LRY').replace('^FO40,30', '^LRN^FO40,30'), False,
         [0], "for the first field is its ^FR"),
        (_lr_label(after='^LRY'), False, [], "after every field turns none")):
    _doc = zpl_parser.parse_zpl(_zpl)[0]
    check(f"an ^LR {_why}, and prints the same once saved",
          _doc.transform.reverse == _on
          and [n for n, _el in enumerate(_doc.elements)
               if _el.reverse_print] == _own
          and _lr_drawn(_doc.to_zpl()) == _lr_drawn(_zpl),
          (_doc.transform.reverse, [_el.reverse_print for _el in _doc.elements]))

# drawn, not merely stored: the ink has to land inside the turned box
def _ink_box(image, element):
    """The bounds of the black ink inside an element's box, or None."""
    xs, ys = [], []
    for y in range(max(0, element.y), min(image.height(), element.y + element.height)):
        for x in range(max(0, element.x), min(image.width(), element.x + element.width)):
            rgb = image.pixel(x, y)
            if (((rgb >> 16) & 0xFF) < 100 and ((rgb >> 8) & 0xFF) < 100
                    and (rgb & 0xFF) < 100):
                xs.append(x)
                ys.append(y)
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None

rw = qt_main.ZPLDesignerWindow()
rw.unsaved_changes = False
rw.on_new()
rw.document.set_label_size(812, 1218)
rt = rw.document.add_text_element('Turned')
rt.x, rt.y = 40, 40
rt.font_path = FONT
rw.document.sync_text_width(rt)
# Unselected: the outline round a selected one covers its outer dots
rw.document.clear_selection()
rw.canvas.set_zoom(1.0)

shapes = {}
for facing in ('N', 'R', 'I', 'B'):
    rt.orientation = facing
    rw.document.sync_text_width(rt)
    rw.canvas.set_zoom(1.0)
    surface = QImage(812, 1218, QImage.Format_ARGB32); surface.fill(Qt.white)
    rw.canvas.render(surface)
    box = _ink_box(surface, rt)
    shapes[facing] = box
    check(f"text at {facing} draws ink inside its own box", box is not None, box)

def _shape(box):
    return (box[2] - box[0], box[3] - box[1]) if box else None

check("turning 90 degrees transposes the drawn ink",
      _shape(shapes['R']) == tuple(reversed(_shape(shapes['N']))),
      (_shape(shapes['N']), _shape(shapes['R'])))
check("and 270 too",
      _shape(shapes['B']) == tuple(reversed(_shape(shapes['N']))),
      (_shape(shapes['N']), _shape(shapes['B'])))
check("upside down keeps the upright shape",
      _shape(shapes['I']) == _shape(shapes['N']),
      (_shape(shapes['N']), _shape(shapes['I'])))
rt.orientation = 'R'
rw.document.sync_text_width(rt)
check("a click inside a turned element still selects it",
      rw.document.element_at(rt.x + 2, rt.y + 2) is rt)

# the preview turns it the same way
def _preview_shape(zpl):
    img = ZPLRenderer(300, 300).render(zpl).convert('L')
    marks = [(x, y) for x in range(300) for y in range(300)
             if img.getpixel((x, y)) < 128]
    if not marks:
        return None
    xs = [x for x, _ in marks]; ys = [y for _, y in marks]
    return (max(xs) - min(xs), max(ys) - min(ys))

up = _preview_shape("^XA^PW300^LL300^FO20,20^A0N,30,30^FDTurn^FS^XZ")
side = _preview_shape("^XA^PW300^LL300^FO20,20^A0R,30,30^FDTurn^FS^XZ")
check("the preview turns text too, transposing its ink",
      up and side and side == tuple(reversed(up)), (up, side))

# --- looking at the label: zoom, fit and the window -------------------------
from zplcore import view as zpl_view

check("zooming in from a fitted scale lands on the next step above it",
      zpl_view.zoom_in(0.62) == 0.67, zpl_view.zoom_in(0.62))
check("zooming out from 1:1 lands on the step below",
      zpl_view.zoom_out(1.0) == 0.75, zpl_view.zoom_out(1.0))
check("the steps stop at both ends",
      (zpl_view.zoom_in(zpl_view.ZOOM_MAX), zpl_view.zoom_out(zpl_view.ZOOM_MIN))
      == (zpl_view.ZOOM_MAX, zpl_view.ZOOM_MIN))
check("a zoom outside the range is clamped into it",
      zpl_view.clamp_zoom(99) == zpl_view.ZOOM_MAX
      and zpl_view.clamp_zoom(0.001) == zpl_view.ZOOM_MIN)

# a fit puts the whole label in view; fit-width is the rule that was there
fitted = zpl_view.fit_scale(500, 400, 812, 1218)
check("fitting the label puts all of it inside the view",
      812 * fitted <= 500 + 1 and 1218 * fitted <= 400 + 1,
      (812 * fitted, 1218 * fitted))
check("fitting the width is the old scale_factor rule",
      abs(zpl_view.fit_width(600, 812)
          - geometry.scale_factor(600, 812)) < 1e-9)

# zooming about the pointer keeps the dot that was under it under it
before, after = 0.5, 1.0
offset = zpl_view.zoom_anchor(pointer_in_canvas=300, pointer_in_view=120,
                              old_scale=before, new_scale=after)
dot_before = 300 / before
dot_after = (offset + 120) / after
check("a zoom about the pointer keeps the same dot under it",
      abs(dot_before - dot_after) <= 1, (dot_before, dot_after))

# the window opens onto the monitor it is opening on, not off the bottom of it
WORK = (0, 0, 1600, 900)
x, y, w, h = zpl_view.place_window(WORK)
check("a first run fits the work area",
      w <= WORK[2] and h <= WORK[3] and x >= 0 and y >= 0, (x, y, w, h))
check("a first run is centred on it",
      abs((x + w // 2) - WORK[2] // 2) <= 1 and abs((y + h // 2) - WORK[3] // 2) <= 1,
      (x, y, w, h))
for saved in ((0, 900, 1900, 1040),        # saved on a bigger monitor
              (1850, 60, 900, 700),        # saved off the right-hand edge
              (-400, -200, 900, 700)):     # saved off the top left
    brought = zpl_view.place_window(WORK, saved=saved)
    check(f"a geometry saved at {saved[:2]} is brought onto this monitor",
          brought[0] >= WORK[0] and brought[1] >= WORK[1]
          and brought[0] + brought[2] <= WORK[0] + WORK[2]
          and brought[1] + brought[3] <= WORK[1] + WORK[3], brought)
kept = zpl_view.place_window(WORK, saved=(120, 60, 1000, 680))
check("a geometry that already fits comes back unchanged",
      kept == (120, 60, 1000, 680), kept)

# --- the canvas under zoom --------------------------------------------------
zw = qt_main.ZPLDesignerWindow()
zw.unsaved_changes = False
zw.on_new()
zcanvas = zw.canvas

zcanvas.set_view_size(500, 400)
zcanvas.set_fit(zpl_view.FIT_LABEL)
check("the canvas defaults to fitting the whole label",
      zcanvas.width() <= 500 and zcanvas.height() <= 400,
      (zcanvas.width(), zcanvas.height()))
check("fitting leaves no zoom pinned", zcanvas.zoom is None)

doc = zw.document
for zoom in (0.25, 1.0, 4.0):
    zcanvas.set_zoom(zoom)
    check(f"at {zoom:g}x the widget is the label at that scale",
          (zcanvas.width(), zcanvas.height())
          == (round(doc.label_width * zoom), round(doc.label_height * zoom)),
          (zcanvas.width(), zcanvas.height()))
    # a pointer at a known dot comes back as that dot
    lx, ly = 200, 300
    back = zcanvas._screen_to_label(int(lx * zoom), int(ly * zoom))
    check(f"at {zoom:g}x a pointer maps back to the dot it was over",
          abs(back[0] - lx) <= 1 and abs(back[1] - ly) <= 1, back)

# a handle is a constant size on screen, or it cannot be grabbed zoomed out
box = FrameElement(100, 100, 200, 150)
check("zoomed out, a handle is grabbable well beyond 8 dots",
      geometry.handle_at_point(100 + 20, 100, box, 0.25) == 'tl',
      geometry.handle_size(0.25))
check("zoomed in, a handle does not swallow the element it resizes",
      geometry.handle_at_point(100 + 6, 100, box, 4.0) is None,
      geometry.handle_size(4.0))
check("at 1:1 the handle radius is what it always was",
      geometry.handle_size(1.0) == geometry.HANDLE_SIZE)

# Ctrl+wheel: the window measures the pointer, zooms, then scrolls. Only an
# axis that actually scrolls can hold the anchor - an axis where the canvas is
# narrower than the view is centred, and there is nothing to offset.
from PySide2.QtCore import QPoint
zw.resize(700, 500)
zw.show()
app.processEvents()
zcanvas.set_zoom(1.0)
app.processEvents()
bar = zw.scroller.verticalScrollBar()
bar.setValue(200)
app.processEvents()
point = QPoint(150, 400)
in_view_y = zcanvas.mapTo(zw.scroller.viewport(), point).y()
dot_before = (bar.value() + in_view_y) / zcanvas._scale()
zw._zoom_at(point, True)
app.processEvents()
dot_after = (bar.value() + in_view_y) / zcanvas._scale()
check("Ctrl+wheel zooms in", zcanvas.zoom > 1.0, zcanvas.zoom)
check("and keeps the dot that was under the pointer under it",
      abs(dot_after - dot_before) <= 2, (dot_before, dot_after))

# The pointer's place in the view has to be read before the zoom moves
# everything. Reading it afterwards is right only by luck - it agrees whenever
# the canvas happens not to move within the view - so the order is asserted
# rather than inferred from a position.
seen = []
real_map_to = zcanvas.mapTo
zcanvas.mapTo = lambda widget, point: (seen.append(zcanvas._scale())
                                       or real_map_to(widget, point))
try:
    scale_before = zcanvas._scale()
    zw._zoom_at(QPoint(150, 400), True)
finally:
    del zcanvas.mapTo
check("the pointer is measured before the zoom, not after",
      seen and all(s == scale_before for s in seen),
      (scale_before, seen, zcanvas._scale()))
zw.hide()

# The label size is entered in inches and stored in dots, so the number of
# decimals it accepts is the resolution a user can actually ask for: at 203 dpi
# a tenth of an inch is 20 dots.
from PySide2.QtWidgets import QDoubleSpinBox

def _drive_label_size(document, dpi, fill):
    def act():
        dialog = next((widget for widget in app.topLevelWidgets()
                       if isinstance(widget, QDialog) and widget.isVisible()), None)
        if dialog is None:
            QTimer.singleShot(50, act)
            return
        fill(dialog)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()

    QTimer.singleShot(100, act)
    return qt_dialogs.label_size_dialog(None, document, dpi)

def _spins(dialog):
    return dialog.findChildren(QDoubleSpinBox)

sized = _drive_label_size(Document(812, 1218, dpi=203), 203,
                          lambda d: (_spins(d)[0].setValue(2.75),
                                     _spins(d)[1].setValue(4.25)))
check("a label size keeps two decimals rather than rounding to one",
      sized[:2] == (558, 863), f"{sized[:2]}, expected (558, 863)")
check("and reports back the inches that were typed, for the settings file",
      sized[2:5] == (203, 2.75, 4.25), sized[2:5])
check("and the label transform, which the dialog also carries",
      sized[5] == zpl_transforms.LabelTransform(), sized[5])
reopened = {}
_drive_label_size(Document(*sized[:2], dpi=203), 203,
                  lambda d: reopened.update(w=round(_spins(d)[0].value(), 2),
                                            h=round(_spins(d)[1].value(), 2)))
check("and shows that size again to the hundredth",
      (reopened['w'], reopened['h']) == (2.75, 4.25), reopened)

# The resolution sits in the same dialog as the inches, because the dots are a
# consequence of both: 4x6in is 812x1218 dots at 203dpi and 1200x1800 at 300.
def _set_dpi(d, text):
    d.findChild(QComboBox).setCurrentText(text)

at300 = _drive_label_size(Document(812, 1218, dpi=203), 203,
                          lambda d: (_spins(d)[0].setValue(4.0),
                                     _spins(d)[1].setValue(6.0),
                                     _set_dpi(d, '300')))
check("the resolution chosen in the dialog is what the inches convert with",
      at300[:3] == (1200, 1800, 300), at300[:3])

# the settings file carries the window geometry beside the printer
import configparser as _cfg
geo_dir = tempfile.mkdtemp()
geo_path = Path(geo_dir) / 'settings.ini'
real_config_path = qt_main._config_path
real_fallback_path = qt_main._fallback_config_path
qt_main._config_path = lambda: geo_path
try:
    zw.saved_geometry = (140, 60, 1000, 680)
    zw._save_settings()
    written = _cfg.ConfigParser(); written.read(geo_path)
    check("the window geometry is written beside the printer settings",
          written.has_section('window') and written.has_section('printer')
          and written.getint('window', 'width') == 1000,
          dict(written['window']) if written.has_section('window') else None)
    zw.saved_geometry = None
    zw._load_settings()
    check("and is read back", zw.saved_geometry == (140, 60, 1000, 680),
          zw.saved_geometry)

    # The label size is remembered too, in inches: dots only mean a physical
    # size once a resolution is fixed, and the resolution beside them is itself
    # a setting that can change between sessions.
    zw.label_inches = (2.75, 4.25)
    zw._save_settings()
    written = _cfg.ConfigParser(); written.read(geo_path)
    check("the label size is persisted in inches, not dots",
          written.getfloat('label', 'width_in') == 2.75
          and written.getfloat('label', 'height_in') == 4.25,
          dict(written['label']) if written.has_section('label') else None)
    zw.label_inches = qt_main.DEFAULT_LABEL_INCHES
    zw._load_settings()
    check("and is read back", zw.label_inches == (2.75, 4.25), zw.label_inches)

    # A hand-edited file must never open the designer onto a one-dot label, or
    # stop it starting at all.
    for bad in ('wide', '0', '900'):
        written.set('label', 'width_in', bad)
        with open(geo_path, 'w') as f:
            written.write(f)
        zw.label_inches = qt_main.DEFAULT_LABEL_INCHES
        zw._load_settings()
        check(f"a label width of {bad!r} falls back rather than being used",
              zw.label_inches == qt_main.DEFAULT_LABEL_INCHES, zw.label_inches)

    # Some Linux environments refuse writes under the user config directory
    # outright. Stand that in with a *file* where the settings directory
    # needs to go, so mkdir(parents=True, exist_ok=True) fails deterministically
    # without touching real permission bits.
    blocked_dir = Path(tempfile.mkdtemp()) / 'blocked'
    blocked_dir.write_text('')
    fallback_path = Path(tempfile.mkdtemp()) / 'settings.ini'
    qt_main._config_path = lambda: blocked_dir / 'settings.ini'
    qt_main._fallback_config_path = lambda: fallback_path
    zw._default_printer = (Connection.network('10.0.0.9', 9100), zw.printer_dpi,
                           zw.printer_font_device)
    zw._save_settings()
    written = _cfg.ConfigParser(); written.read(fallback_path)
    check("a settings file the user config directory won't take is written to the project fallback instead",
          written.has_section('printer') and written.get('printer', 'address') == '10.0.0.9',
          dict(written['printer']) if written.has_section('printer') else None)
    zw.printer_connection = Connection.network(qt_main.DEFAULT_ADDRESS, 9100)
    zw._load_settings()
    check("and is read back from the fallback location",
          zw.printer_connection == Connection.network('10.0.0.9', 9100),
          zw.printer_connection)
finally:
    qt_main._config_path = real_config_path
    qt_main._fallback_config_path = real_fallback_path

# --- Choose Printer: the session's printer, the default only when ticked -
# The DPI is held fixed across the dialogs below so none of them takes the
# rescale-prompt path, which would otherwise open a real (blocking) dialog.
from zplcore.print_settings import PrintSettings as _PS

def _print_window_returns(action='ok', settings=None):
    """Stand in for the Print window: accepted, with the document's own print
    settings unless others are given."""
    def fake(parent, document, current, change_printer):
        return action, settings or _PS.read(document)
    return fake

def _choose_printer_returns(printer, save_default=False):
    """Stand in for Choose Printer: accepted with this printer, and its
    "Save as the default printer" box as given."""
    return lambda *a, **k: (printer, save_default)

real_print_dialog = qt_dialogs.print_dialog
real_choose_printer = qt_dialogs.choose_printer_dialog
session_path = Path(tempfile.mkdtemp()) / 'settings.ini'
qt_main._config_path = lambda: session_path
qt_main._fallback_config_path = lambda: session_path
try:
    zw.printer_connection, zw.printer_dpi = Connection.network('192.168.1.50', 9100), 203
    zw._default_printer = (zw.printer_connection, zw.printer_dpi,
                           zw.printer_font_device)
    zw._save_settings()

    qt_dialogs.choose_printer_dialog = _choose_printer_returns(
        (Connection.network('10.0.0.5', 9200), 203, 'E'))
    try:
        returned = zw.on_choose_printer()
    finally:
        qt_dialogs.choose_printer_dialog = real_choose_printer

    check("Choose Printer changes the printer in effect",
          zw.printer_connection == Connection.network('10.0.0.5', 9200),
          zw.printer_connection)
    check("and answers the printer now in effect",
          returned == (Connection.network('10.0.0.5', 9200), 203, 'E'), returned)

    written = _cfg.ConfigParser(); written.read(session_path)
    check("but, its box unticked, never writes it to the settings file",
          written.get('printer', 'address', fallback=None) == '192.168.1.50',
          dict(written['printer']) if written.has_section('printer') else None)
    check("or makes it the default",
          zw._default_printer[0] == Connection.network('192.168.1.50', 9100),
          zw._default_printer)

    # It opens on the printer in effect - the one every print and printer
    # window is using now - with the persisted one for Use Default.
    seen = {}
    def capture_dialog(parent, printer, dpi, font_device=None, default=None):
        seen['printer'], seen['dpi'] = printer, dpi
        seen['default'] = default
        return None  # cancel, so nothing else about window state changes
    qt_dialogs.choose_printer_dialog = capture_dialog
    try:
        cancelled = zw.on_choose_printer()
    finally:
        qt_dialogs.choose_printer_dialog = real_choose_printer
    check("Choose Printer opens on the printer in effect, not the default",
          seen['printer'] == Connection.network('10.0.0.5', 9200), seen)
    check("and is given the default for Use Default",
          seen['default'][0] == Connection.network('192.168.1.50', 9100), seen)
    check("a cancelled Choose Printer answers None and changes nothing",
          cancelled is None
          and zw.printer_connection == Connection.network('10.0.0.5', 9200),
          (cancelled, zw.printer_connection))

    # Ticked, the same result is kept as the default too.
    qt_dialogs.choose_printer_dialog = _choose_printer_returns(
        (Connection.network('10.0.0.6', 9300), 203, 'E'), save_default=True)
    try:
        zw.on_choose_printer()
    finally:
        qt_dialogs.choose_printer_dialog = real_choose_printer

    written = _cfg.ConfigParser(); written.read(session_path)
    check("while Save as the default printer does persist the new address",
          written.get('printer', 'address', fallback=None) == '10.0.0.6',
          dict(written['printer']) if written.has_section('printer') else None)
    check("and makes it the default Use Default goes back to",
          zw._default_printer[0] == Connection.network('10.0.0.6', 9300),
          zw._default_printer)
finally:
    qt_main._config_path = real_config_path
    qt_main._fallback_config_path = real_fallback_path

# --- quitting must not promote an active session override to the default ---
# closeEvent calls _save_settings() only to persist window geometry, but that
# used to re-save whichever printer was active, silently adopting a session
# override as the new default the moment the app quit.
quit_path = Path(tempfile.mkdtemp()) / 'settings.ini'
qt_main._config_path = lambda: quit_path
qt_main._fallback_config_path = lambda: quit_path
try:
    zw.printer_connection, zw.printer_dpi = Connection.network('192.168.1.70', 9100), 203
    zw._default_printer = (zw.printer_connection, zw.printer_dpi,
                           zw.printer_font_device)
    zw._save_settings()

    qt_dialogs.choose_printer_dialog = _choose_printer_returns(
        (Connection.network('10.0.0.8', 9400), 203, 'E'))
    try:
        zw.on_choose_printer()
    finally:
        qt_dialogs.choose_printer_dialog = real_choose_printer

    # Stand in for what closeEvent does: it never touches _default_printer,
    # it just calls _save_settings() again on the way out.
    zw._save_settings()
    written = _cfg.ConfigParser(); written.read(quit_path)
    check("quitting with a session override active does not promote it to the default",
          written.get('printer', 'address', fallback=None) == '192.168.1.70',
          dict(written['printer']) if written.has_section('printer') else None)
finally:
    qt_main._config_path = real_config_path
    qt_main._fallback_config_path = real_fallback_path

# --- Label Settings persists its own DPI, never a session-overridden address
label_settings_path = Path(tempfile.mkdtemp()) / 'settings.ini'
qt_main._config_path = lambda: label_settings_path
qt_main._fallback_config_path = lambda: label_settings_path
try:
    zw.printer_connection, zw.printer_dpi = Connection.network('192.168.1.80', 9100), 203
    zw._default_printer = (zw.printer_connection, zw.printer_dpi,
                           zw.printer_font_device)
    zw._save_settings()

    qt_dialogs.choose_printer_dialog = _choose_printer_returns(
        (Connection.network('10.0.0.9', 9500), 203, 'E'))
    try:
        zw.on_choose_printer()
    finally:
        qt_dialogs.choose_printer_dialog = real_choose_printer

    qt_dialogs.ask_dpi_rescale = lambda *a, **k: 'keep'
    zw.apply_label_settings(900, 600, 300, 3.0, 2.0)

    check("Label Settings updates the persisted default's DPI",
          zw._default_printer[1] == 300, zw._default_printer)
    check("but leaves the persisted default's address alone",
          zw._default_printer[0].address == '192.168.1.80', zw._default_printer)

    written = _cfg.ConfigParser(); written.read(label_settings_path)
    check("the settings file reflects the new DPI but the original, non-overridden address",
          (written.get('printer', 'address', fallback=None),
           written.get('printer', 'dpi', fallback=None)) == ('192.168.1.80', '300'),
          dict(written['printer']) if written.has_section('printer') else None)
finally:
    qt_main._config_path = real_config_path
    qt_main._fallback_config_path = real_fallback_path

# --- one visit to Label Settings can move the resolution and the size -------
# They interact: reconciling rescales the whole design, label included, and the
# size typed in the dialog then has to win over the one the rescale produced.
lw = qt_main.ZPLDesignerWindow()
lw._save_settings = lambda *a: None
# Pinned rather than left at the default: this check is about a resolution
# that changes, so the one it starts from has to be stated, not inherited.
lw.printer_dpi = lw.document.dpi = 203
lel = lw.document.add_text_element('scaled')
lel.x, lel.y = 100, 200
lw.canvas.commit()
undo_before = len(lw._undo_stack)
qt_dialogs.ask_dpi_rescale = lambda *a, **k: 'rescale'
lw.apply_label_settings(900, 600, 300, 3.0, 2.0)
moved = lw.document.elements[0]
check("the size typed in the dialog wins over the one a rescale produced",
      (lw.document.label_width, lw.document.label_height) == (900, 600),
      (lw.document.label_width, lw.document.label_height))
check("and the rescale still ran, and ran first",
      (moved.x, moved.y) == (round(100 * 300 / 203), round(200 * 300 / 203)),
      (moved.x, moved.y))
check("the document is stamped with the resolution chosen there",
      lw.document.dpi == 300 and lw.printer_dpi == 300,
      (lw.document.dpi, lw.printer_dpi))
check("the whole visit is one undo entry",
      len(lw._undo_stack) == undo_before + 1,
      (undo_before, len(lw._undo_stack)))
check("and the size is remembered for the next new label",
      lw.label_inches == (3.0, 2.0), lw.label_inches)

# Keep Dots leaves the elements alone - but the label still takes the size the
# dialog was accepted on, which is the whole content of that dialog.
kw = qt_main.ZPLDesignerWindow()
kw._save_settings = lambda *a: None
kw.printer_dpi = kw.document.dpi = 203
kel = kw.document.add_text_element('kept')
kel.x, kel.y = 100, 200
qt_dialogs.ask_dpi_rescale = lambda *a, **k: 'keep'
kw.apply_label_settings(900, 600, 300, 3.0, 2.0)
check("Keep Dots leaves the elements where they were",
      (kw.document.elements[0].x, kw.document.elements[0].y) == (100, 200),
      (kw.document.elements[0].x, kw.document.elements[0].y))
check("but the label still takes the size the dialog was accepted on",
      (kw.document.label_width, kw.document.label_height) == (900, 600),
      (kw.document.label_width, kw.document.label_height))

# Copies and the three flips moved to the Print window; the home stays.
_ls_rows = {}
_drive_label_size(Document(812, 1218, dpi=203), 203, lambda d: _ls_rows.update(
    quantity=d.findChild(QSpinBox, 'quantity') is not None,
    flips=[d.findChild(QCheckBox, n) is not None
           for n in ('invert', 'mirror', 'reverse')],
    home=d.findChild(QSpinBox, 'home_x') is not None))
check("Label Settings no longer has Copies or ^PO/^PM/^LR, but keeps Home",
      _ls_rows == {'quantity': False, 'flips': [False] * 3, 'home': True},
      _ls_rows)
_ls_flipped = Document(812, 1218, dpi=203)
_ls_flipped.transform.invert = _ls_flipped.transform.mirror = True
_ls_back = _drive_label_size(_ls_flipped, 203,
                             lambda d: d.findChild(QSpinBox, 'home_x').setValue(25))
check("and a visit to it passes the flips through with the new home",
      _ls_back[5].invert and _ls_back[5].mirror and _ls_back[5].home == (25, 0)
      and len(_ls_back) == 6, _ls_back)

# --- the Print window ------------------------------------------------------
# Every print-time setting saved with the label, and a line naming the
# printer, whose Change... opens Choose Printer. Driven for real: rows
# filled in, a button pressed.
import time
from PySide2.QtWidgets import (QPushButton as _QPB, QLabel as _QLabel,
                               QLineEdit)

_PW_PRINTER = (Connection.network('192.168.1.50', 9100), 203, 'E')
_PW_DEFAULT = (Connection.network('10.0.0.1', 9300), 203, 'R')
# What Change... answers, as Choose Printer would: the printer now in
# effect, or None when it was cancelled. Each call is recorded with the
# window it was asked to open over.
_pw_changes, _pw_change_to = [], [None]

def _pw_change(dialog):
    _pw_changes.append(dialog)
    return _pw_change_to[0]

def _drive_print(document, fill=lambda d: None, button='print'):
    def act():
        dialog = next((widget for widget in app.topLevelWidgets()
                       if isinstance(widget, QDialog) and widget.isVisible()), None)
        if dialog is None:
            QTimer.singleShot(50, act)
            return
        fill(dialog)
        box = dialog.findChild(QDialogButtonBox)
        if button == 'print':
            dialog.findChild(_QPB, 'print').click()
        elif button == 'ok':
            box.button(QDialogButtonBox.Ok).click()
        else:
            box.button(QDialogButtonBox.Cancel).click()

    QTimer.singleShot(100, act)
    return qt_dialogs.print_dialog(None, document, _PW_PRINTER, _pw_change)

def _pw_select(dialog, name, text):
    combo = dialog.findChild(QComboBox, name)
    combo.setCurrentIndex(combo.findText(text))

_pw_doc = zpl_parser.parse_zpl(
    "^XA^PRC,D,A^MD8.25^MMU^MNM,30^MTD^PQ50,10,1,Y^POI^CVY"
    "^FO1,1^A0N,9,9^FDx^FS^XZ")[0]
_pw_seen = {}

def _pw_look(d):
    _pw_seen.update(
        title=d.windowTitle(),
        quantity=d.findChild(QSpinBox, 'quantity').value(),
        pause=d.findChild(QSpinBox, 'pause_count').text(),
        invert=d.findChild(QCheckBox, 'invert').isChecked(),
        validate=d.findChild(QCheckBox, 'code_validation').isChecked(),
        speed=d.findChild(QComboBox, 'print_speed').currentText(),
        mode=d.findChild(QComboBox, 'print_mode').currentText(),
        offset=d.findChild(QSpinBox, 'mark_offset').value(),
        offset_on=d.findChild(QSpinBox, 'mark_offset').isEnabled(),
        notes=[l.text() for l in d.findChildren(_QLabel)
               if l.text().startswith('As written') and l.isVisibleTo(d)],
        line=d.findChild(_QLabel, 'printer_line').text(),
        rows=d.findChild(QLineEdit, 'address'),
        default=d.findChild(_QPB, 'print').isDefault())

_pw_plain = _drive_print(_pw_doc, _pw_look)
check("the Print window shows the label's settings as it carries them",
      (_pw_seen['title'], _pw_seen['quantity'], _pw_seen['pause'],
       _pw_seen['invert'], _pw_seen['validate'], _pw_seen['speed'],
       _pw_seen['mode'], _pw_seen['offset'], _pw_seen['offset_on'])
      == ('Print', 50, '10 labels', True, True, '4 in/s (C)',
          'As written: U', 30, True), _pw_seen)
check("a darkness no box can show is noted beside it, as written",
      _pw_seen['notes'] == ['As written: 8.25'], _pw_seen['notes'])
check("it names the printer in effect, with Print as the default button",
      _pw_seen['line'] == '192.168.1.50:9100, 203 dpi' and _pw_seen['default'],
      _pw_seen)
check("and has no printer rows of its own: Choose Printer holds them",
      _pw_seen['rows'] is None, _pw_seen)
check("Print pressed unchanged gives 'print' and the same settings, no printer",
      len(_pw_plain) == 2 and _pw_plain[0] == 'print'
      and _pw_plain[1] == _PS.read(_pw_doc), _pw_plain)
check("and those settings, applied, change nothing",
      not _pw_plain[1].apply(_pw_doc))

check("Cancel gives None", _drive_print(_pw_doc, button='cancel') is None)

def _pw_edit(d):
    d.findChild(QSpinBox, 'quantity').setValue(5)
    d.findChild(QSpinBox, 'pause_count').setValue(0)
    d.findChild(QCheckBox, 'mirror').setChecked(True)
    d.findChild(QCheckBox, 'cut_on_error').setChecked(False)
    d.findChild(QDoubleSpinBox, 'darkness').setValue(-12.5)
    _pw_select(d, 'print_speed', '6 in/s (D)')
    _pw_select(d, 'print_mode', 'Cutter (C)')
    d.findChild(QCheckBox, 'prepeel').setChecked(True)
    _pw_select(d, 'media_tracking', 'Non-continuous, web sensing (W)')
    _pw_select(d, 'media_type', "Printer's setting")

_pw_edited = _drive_print(_pw_doc, _pw_edit, button='ok')
_pw_set = _pw_edited[1]
check("OK gives 'ok' and every row as edited",
      _pw_edited[0] == 'ok'
      and (_pw_set.quantity, _pw_set.pause_count, _pw_set.mirror,
           _pw_set.cut_on_error, _pw_set.darkness, _pw_set.print_speed,
           _pw_set.print_mode, _pw_set.prepeel, _pw_set.media_tracking,
           _pw_set.media_type)
      == (5, 0, True, False, -12.5, 6, 'C', True, 'W', None), _pw_set)
_pw_target = zpl_parser.parse_zpl(_pw_doc.to_zpl())[0]
_pw_set.apply(_pw_target)
check("and applied, rewrites what changed and keeps the slew and backfeed",
      list(_pw_target.media_settings.items())
      == [('^PR', '6,6,2'), ('^MD', '-12.5'), ('^MM', 'C,Y'), ('^MN', 'W')],
      _pw_target.media_settings)

_pw_chain = {}
def _pw_clear_speed(d):
    _pw_select(d, 'print_speed', "Printer's setting")
    _pw_select(d, 'media_tracking', 'Continuous (N)')
    d.findChild(QCheckBox, 'darkness_set').setChecked(False)
    _pw_chain.update(
        slew=d.findChild(QComboBox, 'slew_speed').isEnabled(),
        backfeed=d.findChild(QComboBox, 'backfeed_speed').isEnabled(),
        darkness=d.findChild(QDoubleSpinBox, 'darkness').isEnabled(),
        offset=d.findChild(QSpinBox, 'mark_offset').isEnabled())

_pw_cleared = _drive_print(_pw_doc, _pw_clear_speed, button='ok')[1]
check("with no print speed, slew and backfeed are greyed out",
      not _pw_chain['slew'] and not _pw_chain['backfeed'], _pw_chain)
check("with the darkness tick clear, so is its box; and the offset off mark "
      "sensing", not _pw_chain['darkness'] and not _pw_chain['offset'],
      _pw_chain)
_pw_target = zpl_parser.parse_zpl(_pw_doc.to_zpl())[0]
_pw_cleared.apply(_pw_target)
check("and the printer's setting, applied, takes ^PR and ^MD out",
      list(_pw_target.media_settings.items())
      == [('^MM', 'U'), ('^MN', 'N'), ('^MT', 'D')], _pw_target.media_settings)

_pw_lines = {}
def _pw_change_printer(d):
    _pw_lines['before'] = d.findChild(_QLabel, 'printer_line').text()
    _pw_change_to[0] = None
    d.findChild(_QPB, 'change_printer').click()
    _pw_lines['cancelled'] = d.findChild(_QLabel, 'printer_line').text()
    _pw_change_to[0] = (_UR_USB_PRINTER, 203, 'E')
    d.findChild(_QPB, 'change_printer').click()
    _pw_lines['changed'] = d.findChild(_QLabel, 'printer_line').text()
    _pw_lines['over'] = _pw_changes[-2:] == [d, d]

_UR_USB_PRINTER = Connection.usb('18J181107685',
                                 'Zebra Technologies ZTC ZT410-203dpi ZPL')
_pw_after_change = _drive_print(_pw_doc, _pw_change_printer, button='cancel')
check("Change... opens Choose Printer over the Print window",
      _pw_lines['over'], _pw_changes)
check("a cancelled Choose Printer leaves the line as it was",
      _pw_lines['cancelled'] == _pw_lines['before'], _pw_lines)
check("and a printer chosen there is named on the line at once",
      _pw_lines['changed']
      == 'Zebra Technologies ZTC ZT410-203dpi ZPL (USB), 203 dpi', _pw_lines)
check("Print cancelled afterwards still gives None: the printer was Choose "
      "Printer's own to change", _pw_after_change is None, _pw_after_change)

# --- the printer rows: a network printer or a USB one ----------------------
# The USB printers present are stood in for, and show_error only records, so
# a refusal does not open a box that waits for a click.
import pty as _ur_pty, tty as _ur_tty, threading as _ur_threading
from PySide2.QtWidgets import (QRadioButton as _QRadio, QWidget as _QW,
                               QLabel as _QL)
from zplcore import local_port as _ur_local, connection as _ur_conn
from qtui.busy import BusyBar as _UrBusy

_ur_real = (_ur_local.list_printers, _ur_local.list_detached,
            qt_dialogs.show_error)
_ur_present, _ur_loose, _ur_errors = [], [], []
_ur_local.list_printers = lambda *a: list(_ur_present)
_ur_local.list_detached = lambda *a: list(_ur_loose)
qt_dialogs.show_error = lambda parent, message: _ur_errors.append(str(message))
_UR_NAME = 'Zebra Technologies ZTC ZT410-203dpi ZPL'
_UR_ZEBRA = Connection.usb('18J181107685', _UR_NAME)
_UR_HERE = [_ur_local.UsbPrinter('/dev/usb/lp2', _UR_NAME, '18J181107685')]

def _ur_drive(open_dialog, fill=lambda d: None, button='ok'):
    """Open a dialog, run `fill` on it once it shows, then press a button."""
    def act():
        dialog = next((widget for widget in app.topLevelWidgets()
                       if isinstance(widget, QDialog) and widget.isVisible()), None)
        if dialog is None:
            QTimer.singleShot(50, act)
            return
        fill(dialog)
        box = dialog.findChild(QDialogButtonBox)
        box.button(QDialogButtonBox.Ok if button == 'ok'
                   else QDialogButtonBox.Cancel).click()
    QTimer.singleShot(100, act)
    return open_dialog()

def _ur_wait(dialog_or_busy, seconds=5):
    """Let a printer call that is out come back."""
    busy = (dialog_or_busy if isinstance(dialog_or_busy, _UrBusy)
            else dialog_or_busy.findChild(_UrBusy))
    until = time.monotonic() + seconds
    while busy is not None and busy.running and time.monotonic() < until:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()

def _ur_shown(dialog):
    return tuple(dialog.findChild(_QW, name).isVisibleTo(dialog)
                 for name in ('address', 'port', 'usb_printer', 'usb_refresh'))

try:
    _ur_present[:] = _UR_HERE
    _ur_seen = {}
    def _ur_switch(d):
        _ur_seen['network'] = _ur_shown(d)
        d.findChild(_QRadio, 'connection_usb').setChecked(True)
        _ur_seen['usb'] = _ur_shown(d)
        combo = d.findChild(QComboBox, 'usb_printer')
        _ur_seen['listed'] = [combo.itemText(i) for i in range(combo.count())]
    _ur_chosen = _ur_drive(lambda: qt_dialogs.choose_printer_dialog(
        None, *_PW_PRINTER, default=_PW_DEFAULT), _ur_switch)
    check("the printer rows show Address and Port for a network printer, and "
          "only the USB Printer list and Refresh once USB is chosen",
          _ur_seen['network'] == (True, True, False, False)
          and _ur_seen['usb'] == (False, False, True, True), _ur_seen)
    check("the USB Printer list names each printer with its node",
          _ur_seen['listed'] == [f'{_UR_NAME} (lp2)'], _ur_seen['listed'])
    check("choosing USB gives that printer, the network address carried",
          _ur_chosen[0] == (_PW_PRINTER[0].as_usb(_UR_ZEBRA.usb_serial, _UR_NAME),
                            203, 'E'), _ur_chosen)
    check("and, its box left alone, not as the default",
          _ur_chosen[1] is False, _ur_chosen)

    _ur_back = {}
    def _ur_switch_back(d):
        _ur_back['usb'] = _ur_shown(d)
        d.findChild(_QRadio, 'connection_network').setChecked(True)
    _ur_net = _ur_drive(lambda: qt_dialogs.choose_printer_dialog(
        None, _PW_PRINTER[0].as_usb(_UR_ZEBRA.usb_serial, _UR_NAME), 203, 'E'),
        _ur_switch_back)
    check("a USB printer opens on the USB rows, and Network gives back the "
          "address it carried",
          _ur_back['usb'] == (False, False, True, True)
          and _ur_net[0] == (_PW_PRINTER[0].as_usb(_UR_ZEBRA.usb_serial, _UR_NAME)
                             .as_network('192.168.1.50', 9100), 203, 'E'), _ur_net)

    _ur_present[:] = []
    _ur_away = Connection.usb('OLD1', 'Zebra old')
    _ur_text = {}
    _ur_kept = _ur_drive(
        lambda: qt_dialogs.choose_printer_dialog(None, _ur_away, 203, 'E'),
        lambda d: _ur_text.update(
            text=d.findChild(QComboBox, 'usb_printer').currentText()))
    check("a USB printer that is not plugged in stays chosen, said to be not "
          "connected", _ur_text['text'] == 'Zebra old (not connected)'
          and _ur_kept[0] == (_ur_away, 203, 'E'), (_ur_text, _ur_kept))

    del _ur_errors[:]
    _ur_none = _ur_drive(
        lambda: qt_dialogs.choose_printer_dialog(None, _PW_PRINTER[0], 203, 'E'),
        lambda d: d.findChild(_QRadio, 'connection_usb').setChecked(True))
    check("USB with no USB printer to choose is refused, saying so",
          _ur_none is None and _ur_errors == [_ur_conn.NO_USB_CHOSEN],
          (_ur_none, _ur_errors))

    _ur_present[:] = _UR_HERE
    _UR_DEFAULT = (Connection.network('10.0.0.1', 9300)
                   .as_usb(_UR_ZEBRA.usb_serial, _UR_NAME), 203, 'R')
    _ur_restored = _ur_drive(
        lambda: qt_dialogs.choose_printer_dialog(None, *_PW_PRINTER,
                                                 default=_UR_DEFAULT),
        lambda d: d.findChild(_QPB, 'use_default').click())
    check("Use Default brings back a USB default printer",
          _ur_restored[0] == _UR_DEFAULT, _ur_restored)

    # Choose Printer itself: its title, and the box that keeps the printer
    # as the default, unticked whenever it opens.
    _ps_seen = {}
    def _ps_tick(d):
        box = d.findChild(QCheckBox, 'save_default')
        _ps_seen.update(title=d.windowTitle(), ticked=box.isChecked(),
                        text=box.text())
        box.setChecked(True)
    _ps_saved = _ur_drive(
        lambda: qt_dialogs.choose_printer_dialog(None, *_PW_PRINTER,
                                                 default=_PW_DEFAULT),
        _ps_tick)
    check("Choose Printer is titled so, with Save as the default printer "
          "unticked when it opens",
          _ps_seen == {'title': 'Choose Printer', 'ticked': False,
                       'text': 'Save as the default printer'}, _ps_seen)
    check("and ticked, OK says to keep the printer as the default",
          _ps_saved == (_PW_PRINTER, True), _ps_saved)
    check("cancelled, it gives None",
          _ur_drive(lambda: qt_dialogs.choose_printer_dialog(
              None, *_PW_PRINTER, default=_PW_DEFAULT), _ps_tick,
              button='cancel') is None)

    # Test Connection by USB: a pty plays the printer, answering ~HI.
    _ur_master, _ur_slave = _ur_pty.openpty()
    _ur_tty.setraw(_ur_slave)
    _ur_present[:] = [_ur_local.UsbPrinter(os.ttyname(_ur_slave), _UR_NAME,
                                           '18J181107685')]
    _ur_heard = []
    def _ur_answer():
        _ur_heard.append(os.read(_ur_master, 64))
        os.write(_ur_master, b'\x02ZT410-200dpi,V75.20.21,8,4096KB\x03\r\n')
    _ur_th = _ur_threading.Thread(target=_ur_answer, daemon=True)
    _ur_th.start()
    _ur_result = {}
    def _ur_test(d):
        d.findChild(_QPB, 'test_connection').click()
        _ur_wait(d)
        _ur_result['text'] = d.findChild(_QL, 'test_result').text()
    _ur_drive(lambda: qt_dialogs.choose_printer_dialog(None, _UR_ZEBRA, 300, 'E'),
              _ur_test, button='cancel')
    _ur_th.join(3)
    os.close(_ur_master); os.close(_ur_slave)
    check("Test Connection opens a USB printer and asks its resolution",
          _ur_heard == [b'~HI'] and _ur_result['text']
          == f"✓ Connected to {_UR_NAME} (USB) — 203 dpi", (_ur_heard, _ur_result))

    _ur_present[:] = []
    _ur_loose[:] = [_ur_local.UsbPrinter('', _UR_NAME, '18J181107685',
                                         '3-1.1.2.1:1.0')]
    _ur_result.clear()
    _ur_drive(lambda: qt_dialogs.choose_printer_dialog(None, _UR_ZEBRA, 203, 'E'),
              _ur_test, button='cancel')
    check("and for one with no usblp driver, says how to give it back",
          _ur_result['text'].startswith(f"✗ {_UR_NAME} (serial number "
                                        "18J181107685) is plugged in")
          and 'echo 3-1.1.2.1:1.0 | sudo tee' in _ur_result['text'], _ur_result)
    _ur_loose[:] = []

    # The managers say what is wrong with a USB port, not "could not reach".
    _ur_ask_version = qt_dialogs.PrinterFirmwareDialog._ask_version
    _ur_said = {}
    for _ur_kind, _ur_make in (
            ('Fonts', lambda: qt_dialogs.PrinterFontsDialog(None, _UR_ZEBRA)),
            ('Graphics', lambda: qt_dialogs.PrinterGraphicsDialog(None, _UR_ZEBRA)),
            ('Objects', lambda: qt_dialogs.PrinterObjectsDialog(None, _UR_ZEBRA))):
        _ur_dlg = _ur_make()
        _ur_wait(_ur_dlg._busy)
        _ur_said[_ur_kind] = _ur_dlg._status.text()
        _ur_dlg.reject()
    _ur_message = (f"{_UR_NAME} (serial number 18J181107685) is not "
                   "connected by USB.")
    check("the printer's managers say a USB printer is not connected, rather "
          "than that it could not be reached",
          _ur_said == {'Fonts': _ur_message, 'Graphics': _ur_message,
                       'Objects': workflow.with_other_printer(_ur_message)},
          _ur_said)

    # Objects, having listed a printer, says where to choose another.
    _ur_real_query = qt_dialogs.printer_objects.query_printer_objects
    qt_dialogs.printer_objects.query_printer_objects = \
        lambda *a, **k: (['E:A.ZPL'], [])
    try:
        _ur_dlg = qt_dialogs.PrinterObjectsDialog(
            None, Connection.network('127.0.0.1', 9))
        _ur_wait(_ur_dlg._busy)
        _ur_listed_status = _ur_dlg._status.text()
        _ur_dlg.reject()
    finally:
        qt_dialogs.printer_objects.query_printer_objects = _ur_real_query
    check("Objects names the printer it listed, then where to choose another",
          _ur_listed_status == workflow.with_other_printer(
              "1 object(s) on 127.0.0.1 \u2014 nothing on R:, B:, A:, Z:"),
          _ur_listed_status)

    # Firmware Update opens on the session's USB printer, wherever it is now.
    _ur_present[:] = [_ur_local.UsbPrinter('/dev/usb/lp1', 'Brother HL', ''),
                      _ur_local.UsbPrinter('/dev/usb/lp4', _UR_NAME,
                                           '18J181107685')]
    # Kept in a name: the dialog's QTimer.singleShot holds this method only
    # weakly, and fires after it is put back - a stub nothing else keeps would
    # be freed by then, and the timer would call freed memory.
    def _ur_no_version(self, *a):
        pass
    qt_dialogs.PrinterFirmwareDialog._ask_version = _ur_no_version
    try:
        _ur_fw = qt_dialogs.PrinterFirmwareDialog(
            None, _PW_PRINTER[0].as_usb(_UR_ZEBRA.usb_serial, _UR_NAME))
        _ur_fw_net = qt_dialogs.PrinterFirmwareDialog(None, _PW_PRINTER[0])
    finally:
        qt_dialogs.PrinterFirmwareDialog._ask_version = _ur_ask_version
    check("Firmware Update opens on the USB printer in use, and on the "
          "network for a network one",
          _ur_fw._local() == _ur_local.LocalPort('/dev/usb/lp4')
          and _ur_fw._connection.itemText(0) == 'Network: 192.168.1.50:9100'
          and _ur_fw_net._local() is None, _ur_fw._connection.currentText())
    _ur_fw.reject(); _ur_fw_net.reject()

    # The window: Quick Print goes down the USB printer's node, and says so.
    with tempfile.TemporaryDirectory() as _ur_dir:
        _ur_fifo = Path(_ur_dir) / 'lp2'
        os.mkfifo(_ur_fifo)
        _ur_present[:] = [_ur_local.UsbPrinter(str(_ur_fifo), _UR_NAME,
                                               '18J181107685')]
        _ur_got = []
        def _ur_read():
            with open(_ur_fifo, 'rb') as f:
                _ur_got.append(f.read())
        _ur_reader = _ur_threading.Thread(target=_ur_read, daemon=True)
        _ur_reader.start()
        uw = qt_main.ZPLDesignerWindow()
        uw._save_settings = lambda *a: None
        uw.on_add_frame()
        uw.printer_connection = _UR_ZEBRA
        uw.quick_print_action.trigger()
        _ur_wait(uw._busy)
        _ur_reader.join(3)
        check("Quick Print sends the label to a USB printer, and says where",
              _ur_got and b'^GB' in _ur_got[0]
              and uw.statusBar().currentMessage() == f"Sent to {_UR_NAME} (USB)",
              (uw.statusBar().currentMessage(), _ur_got[:1]))
        uw.unsaved_changes = False
        uw.close()
finally:
    (_ur_local.list_printers, _ur_local.list_detached,
     qt_dialogs.show_error) = _ur_real

# The window: one undo entry for a visit that changed the label, none for
# one that did not, and Print sends after the settings go on.
pw = qt_main.ZPLDesignerWindow()
pw._save_settings = lambda *a: None
pw.printer_connection, pw.printer_dpi = Connection.network('192.168.1.50', 9100), 203
pw.document.dpi = 203
pw.on_add_frame()
pw.unsaved_changes = False
_pw_undo = len(pw._undo_stack)
_pw_printed = []
pw.on_print = lambda: _pw_printed.append(pw.document.print_quantity)

qt_dialogs.print_dialog = _print_window_returns('print')
try:
    pw.on_print_dialog()
finally:
    qt_dialogs.print_dialog = real_print_dialog
check("Print with nothing changed records no undo entry and leaves the file "
      "saved", len(pw._undo_stack) == _pw_undo and not pw.unsaved_changes,
      (len(pw._undo_stack), pw.unsaved_changes))
check("and prints", _pw_printed == [1], _pw_printed)

_pw_more = _PS.read(pw.document)
_pw_more.quantity, _pw_more.darkness, _pw_more.invert = 3, 4.0, True
qt_dialogs.print_dialog = _print_window_returns('print', _pw_more)
try:
    pw.on_print_dialog()
finally:
    qt_dialogs.print_dialog = real_print_dialog
check("a visit that changes the label is one undo entry and unsaved",
      len(pw._undo_stack) == _pw_undo + 1 and pw.unsaved_changes,
      (len(pw._undo_stack), pw.unsaved_changes))
check("and the settings are on before it prints", _pw_printed == [1, 3],
      _pw_printed)
pw.on_undo()
check("undo takes the visit back",
      (pw.document.print_quantity, pw.document.media_settings,
       pw.document.transform.invert) == (1, {}, False),
      (pw.document.print_quantity, pw.document.media_settings))

qt_dialogs.print_dialog = lambda *a, **k: None
try:
    pw.on_print_dialog()
finally:
    qt_dialogs.print_dialog = real_print_dialog
check("Cancel changes nothing and prints nothing",
      _pw_printed == [1, 3] and pw.document.print_quantity == 1)

# The File action held while its menu is read: PySide2 frees the menu's
# wrapper along with a temporary one.
_pw_file_action = pw.menuBar().actions()[0]
_pw_texts = [a.text() for a in _pw_file_action.menu().actions()]
check("File has Print…, Quick Print and Choose Printer…, in that order",
      [t for t in _pw_texts if t in ('&Print…', '&Quick Print',
                                     '&Choose Printer…')]
      == ['&Print…', '&Quick Print', '&Choose Printer…'], _pw_texts)
_pw_settings_action = next(a for a in pw.menuBar().actions()
                           if a.text() == '&Settings')
_pw_settings_texts = [a.text() for a in _pw_settings_action.menu().actions()]
check("and Settings no longer has Default Printer…: Choose Printer holds it",
      not any('Default Printer' in t for t in _pw_settings_texts),
      _pw_settings_texts)
check("Print… is Ctrl+P, Quick Print Ctrl+Shift+P",
      pw.print_action.shortcut().toString() == 'Ctrl+P'
      and pw.quick_print_action.shortcut().toString() == 'Ctrl+Shift+P')
check("and the busy row withholds both while a job is out",
      pw.print_action in pw._busy._blocked
      and pw.quick_print_action in pw._busy._blocked)

# Quick Print sends at once, with no window. A fresh window, since the one
# above has its on_print stood in for.
qw = qt_main.ZPLDesignerWindow()
qw._save_settings = lambda *a: None
qw.on_add_frame()
_qw_sent, _qw_windows = [], []
def _qw_send(address, port, payload, timeout, read_reply=False, cancel=None):
    _qw_sent.append(payload.decode('utf-8'))
from zplcore import printer_io as _qw_pio
_qw_real_send = _qw_pio.send
_qw_pio.send = _qw_send
qt_dialogs.print_dialog = lambda *a, **k: _qw_windows.append(1)
try:
    qw.quick_print_action.trigger()
    _qw_until = time.monotonic() + 5
    while not _qw_sent and time.monotonic() < _qw_until:
        app.processEvents()
        time.sleep(0.01)
    while qw._busy.running and time.monotonic() < _qw_until:
        app.processEvents()
        time.sleep(0.01)
finally:
    _qw_pio.send = _qw_real_send
    qt_dialogs.print_dialog = real_print_dialog
check("Quick Print sends the label without opening the Print window",
      len(_qw_sent) == 1 and not _qw_windows
      and '^PON' in _qw_sent[0] and '^GB' in _qw_sent[0],
      (_qw_windows, _qw_sent))

# --- the preview draws the design, it does not merely agree with it ---------
# Tall enough for six lines of font F at 40 x 40, whose cell is 52 dots tall
pdoc = Document(400, 400, dpi=203)
pt = pdoc.add_text_element('one two three four five six seven eight')
pt.x, pt.y = 0, 0
pt.font_height = pt.font_width = 40
pt.block = FieldBlock(300, 6, 0, 'C', 0)
pdoc.sync_text_width(pt)
preview = ZPLRenderer(400, 400).render(pdoc.to_zpl()).convert('L')
# Laid out by what the canvas lays it out by - font F's cells, since the
# field has no font file - and drawn in the preview's stand-in face
_pcell = pt.cell(pdoc.font_path, pdoc.dpi)
expected = textraster.raster_block(
    pt.text, ZPLRenderer.DEFAULT_FONT_PATH, _pcell.height, _pcell.width,
    pt.block, gap=_pcell.row_gap, baseline=_pcell.baseline,
    measure=textraster.measurer(None, _pcell.height, _pcell.width,
                                _pcell.row_gap)[0])
def _rows(get, width, height):
    return [y for y in range(height) if any(get(x, y) for x in range(width))]
preview_rows = _rows(lambda x, y: preview.getpixel((x, y)) < 128,
                     expected.width, expected.height)
raster_rows = [y - textraster.headroom(_pcell.height) for y in _rows(
    lambda x, y: expected.getpixel((x, y))[3] >= 128,
    expected.width, expected.height)]
check("the preview puts a block's lines where the canvas does",
      preview_rows == raster_rows,
      (preview_rows[:6], raster_rows[:6]))

# --- an omitted parameter means what ZPL says it means ----------------------

# ^A0N,40 gave 36 x 20, losing the height it did give, while the preview drew
# it at 40: the model and the preview read the same command differently.
partial = zpl_parser.parse_zpl("^XA^PW812^LL1218^FO50,50^A0N,40^FDHg^FS^XZ")[0].elements[0]
check("^A keeps a height given without a width",
      partial.font_height == 40, partial.font_height)
check("and a scalable font with no width stays proportional",
      partial.font_width == 40, partial.font_width)
full = zpl_parser.parse_zpl("^XA^PW812^LL1218^FO50,50^A0N,40,40^FDHg^FS^XZ")[0].elements[0]
check("so ^A0N,40 and ^A0N,40,40 are the same element",
      (partial.width, partial.height) == (full.width, full.height),
      ((partial.width, partial.height), (full.width, full.height)))

# One size given decides the other, through the font's own cell - for a
# bitmap font too, and whatever width ^CF last set. Printed on a 203 dpi
# printer from the console, the ZPL as written: ^ADN,36 came out 90.7 dots
# wide with an H every 24 (font D doubled both ways - the old reading, ^CF's
# width of 5, is 46 wide with an H every 12, which is what this app then
# sent); ^ADN,54 after ^CFD,36,20 came out 136 wide with an H every 36,
# tripled both ways and not ^CF's 20; and a field under ^CF0,89 printed to
# the dot as ^A0N,89,89 did, 203.7 x 65, where this wrote ^A0N,89,5. A
# second label printed each remaining case within a dot of the one spelling
# its sizes out: ^A0N,40 after ^CF0,40,20 as ^A0N,40,40, ^ADN,,20 as
# ^ADN,36,20, and ^GSN,,60 as ^GSN,60,60. A third printed a 0 as a size left
# out, as the manual says it is: after ^CF0,60,60, ^A0N,40,0 and ^A0N,0,40
# came out an H every 24 as ^A0N,40,40 did, ^ADN,36,0 and ^ADN,0,20 the same
# as ^ADN,36,20, and ^A0N,0,0 and ^ADN,0,0 at ^CF's 60,60 - 140 x 45 with an
# H every 37, and 275 wide with an H every 72.
# Each one that leaves a size to the matrix opens ratio-locked, and a locked
# field is written with the height alone - which the printed labels above
# show prints as the sizes spelled out (TextElement.ratio_locked).
def _font_of(zpl):
    """(height, width) of the first field `zpl` holds, and the ^A it saves."""
    _doc = zpl_parser.parse_zpl("^XA^PW812^LL1218" + zpl + "^XZ")[0]
    _el = _doc.elements[0]
    return ((_el.font_height, _el.font_width),
            next(l for l in _doc.to_zpl().splitlines() if l.startswith('^A')))

for zpl, want, written, why in (
        ("^FO50,50^ADN,36^FDHHHH^FS", (36, 20), "^ADN,36",
         "a bitmap height alone magnifies the width as much - printed 90.7 wide"),
        ("^CFD,36,20^FO50,150^ADN,54^FDHHHH^FS", (54, 30), "^ADN,54",
         "and ^CF's width takes no part - printed 136 wide, not 91"),
        ("^CF0,89^FO50,300^FDHHHH^FS", (89, 89), "^A0N,89",
         "a ^CF naming only a height is square in font 0 - printed as ^A0N,89,89"),
        ("^CFD,36,20^CF0,89^FO50,300^FDHHHH^FS", (89, 89), "^A0N,89",
         "even after a ^CF that set a width, as on the printed label"),
        ("^FO50,50^AFN,18^FDHg^FS", (18, 13), "^AFN,18",
         "font F's 18 rounds to one cell, so the width is one cell's 13"),
        ("^CFD,36^FO50,50^FDHg^FS", (36, 20), "^ADN,36",
         "^CF follows the same rule for a bitmap font"),
        ("^CF0,40,20^FO50,50^A0N,40^FDHg^FS", (40, 40), "^A0N,40",
         "an ^A height alone after a ^CF width is square in font 0"),
        ("^FO50,50^ADN,,20^FDHg^FS", (36, 20), "^ADN,36",
         "a width alone decides the height the same way"),
        ("^FO50,50^A0N,,89^FDHg^FS", (89, 89), "^A0N,89",
         "and a scalable font given a width alone is square"),
        ("^CF0,30,30^FO50,50^A0N^FDHg^FS", (30, 30), "^A0N,30,30",
         "^A naming no size at all still takes both from ^CF"),
        ("^CFD,36,20^CFE^FO50,50^FDHg^FS", (36, 20), "^AEN,36,20",
         "a ^CF naming neither size keeps both, in its new font"),
        ("^FO50,50^A0N,40,0^FDHHHH^FS", (40, 40), "^A0N,40",
         "a width of 0 is one left out - printed as ^A0N,40,40"),
        ("^FO50,50^A0N,0,40^FDHHHH^FS", (40, 40), "^A0N,40",
         "and so is a height of 0"),
        ("^FO50,50^ADN,36,0^FDHHHH^FS", (36, 20), "^ADN,36",
         "in a bitmap font too - printed as ^ADN,36,20"),
        ("^FO50,50^ADN,0,20^FDHHHH^FS", (36, 20), "^ADN,36",
         "whichever of its sizes is 0"),
        ("^CF0,60,60^FO50,50^A0N,0,0^FDHHHH^FS", (60, 60), "^A0N,60,60",
         "both 0 are both ^CF's - printed as ^A0N,60,60"),
        ("^CF0,60,60^FO50,50^ADN,0,0^FDHHHH^FS", (60, 60), "^ADN,60,60",
         "in a bitmap font as well - six times as wide, three times as tall")):
    got, saved = _font_of(zpl)
    check(f"{zpl}: {why}", (got, saved) == (want, written), (got, saved))

# The preview reads ^A through the same function, so it draws each 0 as the
# size the printer printed it at - checked against the ^A spelling it out.
def _ink_of(zpl):
    _image = ZPLRenderer(812, 300).render(
        "^XA^PW812^LL300" + zpl + "^XZ").convert('L')
    return ImageOps.invert(_image).point(lambda v: 255 if v > 128 else 0).getbbox()
for _given, _spelled in (("^A0N,0,40", "^A0N,40,40"), ("^ADN,36,0", "^ADN,36,20"),
                         ("^ADN,0,20", "^ADN,36,20"),
                         ("^CF0,60,60^A0N,0,0", "^A0N,60,60"),
                         ("^CF0,60,60^ADN,0,0", "^ADN,60,60")):
    _got = _ink_of(f"^FO50,50{_given}^FDHHHH^FS")
    _want = _ink_of(f"^FO50,50{_spelled}^FDHHHH^FS")
    check(f"the preview draws {_given} as {_spelled}", _got == _want, (_got, _want))

# The width a file leaves out is the one the height gives, which is the one
# a locked field holds: the magnification it names is the height's.
for code, height in (('D', 36), ('D', 54), ('F', 18), ('E', 56), ('A', 30)):
    _h, _w = zpl_fonts.other_size(code, height=height)
    _given = zpl_fonts.bitmap_cell(code, height, _w)
    check(f"^A{code},{height} resolved to width {_w} prints one magnification "
          "both ways",
          _given.height // zpl_fonts._bitmap_base(code)[0]
          == _given.width // zpl_fonts._bitmap_base(code)[1],
          _given)
# At 300 dpi font E's cell is bigger, so the same height is a smaller
# magnification - the resolution the file records has to reach the reader.
# Such a field is ratio-locked, so its width is its height's at the
# document's resolution, which the window gives it from the file before the
# label is shown (workflow, then sync_to_dpi) - as here.
def _opened_at_300(zpl):
    _doc, _dpi = zpl_parser.parse_zpl(zpl)
    _doc.dpi = _dpi
    _doc.sync_to_dpi()
    return _doc.elements[0]
_e300 = _opened_at_300("^XA^PW812^LL1218^FXDESIGNER_DPI:300\n"
                       "^FO50,50^AEN,56^FDHg^FS^XZ")
check("a 300 dpi label resolves font E against its 300 dpi cell",
      (_e300.font_height, _e300.font_width) == (56, 20),
      (_e300.font_height, _e300.font_width))
_cf300 = _opened_at_300("^XA^PW812^LL1218^FXDESIGNER_DPI:300\n"
                        "^CFE,56^FO50,50^FDHg^FS^XZ")
check("and so does a ^CF naming only a height",
      (_cf300.font_height, _cf300.font_width) == (56, 20),
      (_cf300.font_height, _cf300.font_width))

# The preview reads the same two commands with the resolution it has been
# told, so a 300 dpi label's font E is drawn at its 300 dpi cell there too -
# ^A and ^CF each against the ^A that spells the width out.
def _e300_ink(zpl):
    _image = ZPLRenderer(812, 300).render(
        "^XA^PW812^LL300^FXDESIGNER_DPI:300" + zpl + "^XZ").convert('L')
    return ImageOps.invert(_image).point(lambda v: 255 if v > 128 else 0).getbbox()
for _given in ("^FO50,50^AEN,56^FDHHHH^FS", "^CFE,56^FO50,50^FDHHHH^FS"):
    check(f"the preview draws {_given} at 300 dpi as ^AEN,56,20",
          _e300_ink(_given) == _e300_ink("^FO50,50^AEN,56,20^FDHHHH^FS"),
          (_e300_ink(_given), _e300_ink("^FO50,50^AEN,56,20^FDHHHH^FS")))
sizeless = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^CF0,30,30^FO50,50^A0N^FDHg^FS^XZ")[0].elements[0]
check("^A naming no size at all takes both from ^CF",
      (sizeless.font_height, sizeless.font_width) == (30, 30),
      (sizeless.font_height, sizeless.font_width))

# ^GB's width and height both default to the thickness and clamp up to it,
# which is how ZPL spells a rule. Demanding two numbers dropped the element.
for source, want in (("^GB300", (300, 1, 1)), ("^GB,,4", (4, 4, 4)),
                     ("^GB300,0,4", (300, 4, 4)), ("^GB0,200,4", (4, 200, 4))):
    built = zpl_parser.parse_zpl(f"^XA^PW812^LL1218^FO50,50{source}^FS^XZ")[0].elements
    check(f"{source} is a frame of {want[0]}x{want[1]}",
          len(built) == 1 and (built[0].width, built[0].height,
                               built[0].thickness) == want,
          [(e.width, e.height, e.thickness) for e in built])

offside = zpl_parser.parse_zpl("^XA^PW812^LL1218^FO-10,50^A0N,40,40^FDoff^FS^XZ")[0]
check("^FO keeps a negative coordinate instead of dropping the field",
      len(offside.elements) == 1 and offside.elements[0].x == -10,
      [(e.x, e.y) for e in offside.elements])

# measured, not asserted: the preview's ink has to fall inside the box the
# model claims, for a partial ^A and for a field relying on ^CF
def _preview_ink(zpl, width, height):
    """The bounds of the preview's black ink, as (x, y, w, h)."""
    image = ZPLRenderer(width, height).render(zpl).convert('L')
    dots = [(x, y) for y in range(height) for x in range(width)
            if image.getpixel((x, y)) < 128]
    if not dots:
        return None
    xs = [d[0] for d in dots]
    ys = [d[1] for d in dots]
    return (min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)

def _inside(ink, element, slack=2):
    if ink is None:
        return False
    return (ink[0] >= element.x - slack and ink[1] >= element.y - slack
            and ink[0] + ink[2] <= element.x + element.width + slack
            and ink[1] + ink[3] <= element.y + element.height + slack)

# Both are compared against the ^A that spells the same font out in full, not
# merely checked for landing inside the box: ink far too small for a box is
# inside it too, which is how a preview that had stopped reading ^CF at all
# went on passing.
spelled_out = _preview_ink("^XA^PW400^LL300^FO50,50^A0N,40,40^FDHg^FS^XZ", 400, 300)
for name, source in (("a partial ^A", "^FO50,50^A0N,40^FDHg^FS"),
                     ("a ^CF default font", "^CF0,40,40^FO50,50^FDHg^FS")):
    page = f"^XA^PW400^LL300{source}^XZ"
    shown = zpl_parser.parse_zpl(page)[0].elements[0]
    drawn = _preview_ink(page, 400, 300)
    check(f"the preview draws {name} inside the box the model gives it",
          _inside(drawn, shown),
          (drawn, (shown.x, shown.y, shown.width, shown.height)))
    check(f"and draws {name} exactly as the ^A that spells it out",
          drawn == spelled_out, (drawn, spelled_out))

# The two read together: a partial ^A inheriting a width ^CF set. Reading ^A
# against anything but the ^CF in force is a divergence only this combination
# shows, since either command alone comes out right by accident.
# ^A names a character width, and the preview threw it away: ^A0N,40,10 and
# ^A0N,40,80 drew the same 178 dots, where the design said 70 and 560. Compared
# against the element rather than between themselves, so drawing all three
# wrong by the same factor does not pass.
for _cw in (10, 40, 80):
    _page = f"^XA^PW700^LL200^FO50,50^A0N,40,{_cw}^FDHamburg^FS^XZ"
    _modelled = zpl_parser.parse_zpl(_page)[0].elements[0].width
    _drawn = _preview_ink(_page, 700, 200)[2]
    # ink is measured, and a glyph does not reach the end of its own advance,
    # so the last character's side bearing is the slack here
    check(f"the preview draws ^A's character width of {_cw}",
          abs(_drawn - _modelled) <= _modelled * 0.06, (_drawn, _modelled))

check("the preview reads a partial ^A as the model does, not against ^CF's width",
      _preview_ink("^XA^PW400^LL300^CF0,40,20^FO50,50^A0N,40^FDHg^FS^XZ", 400, 300)
      == _preview_ink("^XA^PW400^LL300^FO50,50^A0N,40,40^FDHg^FS^XZ", 400, 300),
      (_preview_ink("^XA^PW400^LL300^CF0,40,20^FO50,50^A0N,40^FDHg^FS^XZ", 400, 300),
       _preview_ink("^XA^PW400^LL300^FO50,50^A0N,40,40^FDHg^FS^XZ", 400, 300)))
for _pair in (("^CFD,36,20^FO50,50^ADN,54^FDHHHH^FS", "^FO50,50^ADN,54,30^FDHHHH^FS"),
              ("^CF0,89^FO50,50^FDHHHH^FS", "^FO50,50^A0N,89,89^FDHHHH^FS")):
    _left, _right = (_preview_ink(f"^XA^PW800^LL300{z}^XZ", 800, 300) for z in _pair)
    check(f"the preview draws {_pair[0]} as {_pair[1]}, as the printer did",
          _left == _right, (_left, _right))

# ^FW in the preview, each case against the command that spells the turn out
# - the same comparison ^CF gets above, and for the same reason: ink that is
# merely inside the box would pass an upright field too.
for fw_name, fw_deferring, fw_spelled in (
        ("an ^A with no letter",
         "^FWR^FO50,50^A0,40,40^FDHg^FS", "^FO50,50^A0R,40,40^FDHg^FS"),
        ("a ^CF field",
         "^FWR^CF0,40,40^FO50,50^FDHg^FS", "^FO50,50^A0R,40,40^FDHg^FS"),
        ("a barcode with no letter",
         "^FWR^FO50,50^BY2^BC,80^FD123^FS", "^FO50,50^BY2^BCR,80^FD123^FS"),
        ("an ^A that keeps its own letter",
         "^FWR^FO50,50^A0N,40,40^FDHg^FS", "^FO50,50^A0N,40,40^FDHg^FS")):
    fw_drawn = _preview_ink(f"^XA^PW400^LL300{fw_deferring}^XZ", 400, 300)
    fw_expected = _preview_ink(f"^XA^PW400^LL300{fw_spelled}^XZ", 400, 300)
    check(f"the preview turns {fw_name} under ^FW as the command spelling it out",
          fw_drawn == fw_expected, (fw_drawn, fw_expected))
check("the preview's turned barcode is not simply the upright one",
      _preview_ink("^XA^PW400^LL300^FWR^FO50,50^BY2^BC,80^FD123^FS^XZ", 400, 300)
      != _preview_ink("^XA^PW400^LL300^FO50,50^BY2^BC,80^FD123^FS^XZ", 400, 300))

# a rule is the case where a zero side used to leave nothing to draw at all
check("the preview draws a ^GB rule at its full thickness",
      _preview_ink("^XA^PW400^LL300^FO50,50^GB300,0,4^FS^XZ", 400, 300)
      == (50, 50, 300, 4),
      _preview_ink("^XA^PW400^LL300^FO50,50^GB300,0,4^FS^XZ", 400, 300))

fw = qt_main.ZPLDesignerWindow()
fw.unsaved_changes = False
fw.on_new()
fw.document.set_label_size(400, 300)
fw.document.elements.append(zpl_parser.parse_zpl(
    "^XA^PW400^LL300^FO50,50^GB300,0,4^FS^XZ")[0].elements[0])
fw.canvas.set_zoom(1.0)
ruled = QImage(400, 300, QImage.Format_ARGB32); ruled.fill(Qt.white)
fw.canvas.render(ruled)
ruled_rows = [y for y in range(300)
              if any((ruled.pixel(x, y) & 0xFFFFFF) < 0x646464 for x in range(400))]
check("and the canvas draws it too, four dots thick",
      len(ruled_rows) == 4 and ruled_rows[0] == 50, ruled_rows)

# --- ^GC, the circle ---------------------------------------------------------
# Every parameter optional, as ^GB's are: the diameter defaults to 3 and is
# held to 3-4095, the thickness defaults to 1, and the colour is a letter.
from zplcore.model import CircleElement

for source, want in (("^GC250,10,B", (250, 10, 'B')), ("^GC", (3, 1, 'B')),
                     ("^GC5000", (4095, 1, 'B')), ("^GC1,3", (3, 3, 'B')),
                     ("^GC100,4,W", (100, 4, 'W'))):
    built = zpl_parser.parse_zpl(f"^XA^PW812^LL1218^FO50,50{source}^FS^XZ")[0].elements
    check(f"{source} is a circle of diameter {want[0]}, thickness {want[1]}, colour {want[2]}",
          len(built) == 1 and isinstance(built[0], CircleElement)
          and (built[0].diameter, built[0].thickness, built[0].colour) == want
          and built[0].width == built[0].height == want[0],
          [(type(e).__name__, getattr(e, 'diameter', None),
            getattr(e, 'thickness', None), getattr(e, 'colour', None)) for e in built])
check("^GC is not reported as dropped, now that it is modelled",
      workflow.unsupported_commands("^XA^FO50,50^GC250,10,B^FS^XZ") == [],
      workflow.unsupported_commands("^XA^FO50,50^GC250,10,B^FS^XZ"))

_made_circle = Document().add_circle_element()
check("a circle the designer created writes ^GC with no colour",
      _made_circle.to_zpl()
      == f"^FO{_made_circle.x},{_made_circle.y}\n^GC150,2\n^FS\n",
      _made_circle.to_zpl().replace('\n', ' '))
check("its box is its diameter",
      (_made_circle.width, _made_circle.height) == (150, 150),
      (_made_circle.width, _made_circle.height))
check("a white circle is written back white",
      "^GC100,4,W\n" in zpl_parser.parse_zpl(
          "^XA^FO50,50^GC100,4,W^FS^XZ")[0].elements[0].to_zpl())
_fr_circle = zpl_parser.parse_zpl("^XA^FO50,50^GC100,4^FR^FS^XZ")[0].elements[0]
check("a ^FR after the ^GC reverses the circle, and is written before it",
      _fr_circle.reverse_print and "^FR\n^GC100,4\n" in _fr_circle.to_zpl(),
      _fr_circle.to_zpl().replace('\n', ' '))
_typed_circle = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FT50,250^GC100,4^FS^XZ")[0].elements[0]
check("^FT gives a circle the dot at its bottom left, as it does a frame",
      (_typed_circle.y, _typed_circle.y + _typed_circle.height) == (151, 251)
      and "^FT50,250\n" in _typed_circle.to_zpl(),
      (_typed_circle.y, _typed_circle.to_zpl().replace('\n', ' ')))
_hidden_doc = Document(400, 400)
_hidden_circle = _hidden_doc.add_circle_element()
_hidden_circle.print_enabled = False
_hidden_back = zpl_parser.parse_zpl(_hidden_doc.to_zpl())[0].elements
check("a hidden circle survives a round trip, still hidden",
      len(_hidden_back) == 1 and isinstance(_hidden_back[0], CircleElement)
      and not _hidden_back[0].print_enabled and _hidden_back[0].diameter == 150,
      [(type(e).__name__, e.print_enabled) for e in _hidden_back])

# the preview draws the circle through the frame's own drawing
_ring_zpl = "^XA^PW400^LL400^FO50,50^GC250,10,B^FS^XZ"
_ring = ZPLRenderer(400, 400).render(_ring_zpl).convert('L')
check("the preview draws ^GC as a ring: ink at the top, none in the corner or the middle",
      _ring.getpixel((175, 52)) < 100 and _ring.getpixel((52, 52)) > 200
      and _ring.getpixel((175, 175)) > 200,
      (_ring.getpixel((175, 52)), _ring.getpixel((52, 52)), _ring.getpixel((175, 175))))
check("and its ink fills exactly the box the model claims",
      _preview_ink(_ring_zpl, 400, 400) == (50, 50, 250, 250),
      _preview_ink(_ring_zpl, 400, 400))
_disc = ZPLRenderer(400, 400).render(
    "^XA^PW400^LL400^FO50,50^GC120,60^FS^XZ").convert('L')
check("a border as thick as the radius fills the circle",
      _disc.getpixel((110, 110)) < 100, _disc.getpixel((110, 110)))
_cutout = ZPLRenderer(400, 400).render(
    "^XA^PW400^LL400^FO50,50^GC250,125^FS^FO100,100^GC150,6,W^FS^XZ").convert('L')
check("a white circle shows only over black, as a white frame does",
      _cutout.getpixel((175, 102)) > 200 and _cutout.getpixel((175, 90)) < 100,
      (_cutout.getpixel((175, 102)), _cutout.getpixel((175, 90))))
_fr_ring = ZPLRenderer(400, 400).render(
    "^XA^PW400^LL400^FO50,50^GC250,125^FS^FO100,100^FR^GC150,6,W^FS^XZ").convert('L')
check("^FR inverts under the circle's own ring, ignoring its colour",
      _fr_ring.getpixel((175, 102)) > 200 and _fr_ring.getpixel((175, 175)) < 100,
      (_fr_ring.getpixel((175, 102)), _fr_ring.getpixel((175, 175))))

cw = qt_main.ZPLDesignerWindow()
cw.unsaved_changes = False
cw.on_new()
cw.document.set_label_size(400, 400)
cw.document.elements.append(CircleElement(50, 50, 250, 10))
cw.canvas.set_zoom(1.0)
ringed = QImage(400, 400, QImage.Format_ARGB32); ringed.fill(Qt.white)
cw.canvas.render(ringed)

def _dark(x, y):
    return (ringed.pixel(x, y) & 0xFFFFFF) < 0x646464

check("and the canvas draws the same ring",
      _dark(175, 52) and not _dark(52, 52) and not _dark(175, 175),
      (_dark(175, 52), _dark(52, 52), _dark(175, 175)))

# a circle has one size, so every drag and scale has to leave it one
for handle, dx, dy, want in (('mr', 40, 10, (100, 100, 190)),
                             ('bm', 10, 40, (100, 100, 190)),
                             ('br', 40, 10, (100, 100, 160)),
                             ('tl', 40, 10, (140, 140, 110)),
                             ('ml', 40, 10, (140, 100, 110)),
                             ('tm', 10, 40, (100, 140, 110))):
    _c = CircleElement(100, 100, 150, 70)
    geometry.resize_by_handle(Document(400, 400), _c, handle, dx, dy)
    check(f"resizing a circle by {handle} keeps it round, from the edge left alone",
          (_c.x, _c.y, _c.diameter) == want and _c.width == _c.height == _c.diameter
          and _c.thickness <= _c.diameter // 2,
          (_c.x, _c.y, _c.width, _c.height, _c.diameter, _c.thickness))
_c = CircleElement(300, 300, 90)
geometry.resize_by_handle(Document(400, 400), _c, 'mr', 500, 0)
check("and a drag past the label edge stops at the label",
      _c.width == _c.height == _c.diameter and _c.x + _c.width <= 400
      and _c.y + _c.height <= 400,
      (_c.x, _c.y, _c.diameter))

def _circle_pair():
    """A circle and a frame, joint box (40, 40, 180, 140), grouped and selected."""
    d = Document(400, 400)
    c, f = CircleElement(40, 40, 60), FrameElement(140, 120, 80, 60)
    d.elements.extend([c, f])
    d.select_many([c, f]); d.group_selected(); d.select(c)
    return d, c, f

d, _c, _f = _circle_pair()
geometry.resize_by_handle(d, d.resize_target(), 'br', 180, 140)   # exactly x2
check("a group scaled x2 doubles its circle",
      (_c.x, _c.y, _c.diameter, _c.width, _c.height) == (40, 40, 120, 120, 120),
      box_of(_c))
d, _c, _f = _circle_pair()
geometry.resize_by_handle(d, d.resize_target(), 'mr', 180, 0)
check("a group stretched along one axis keeps its circle round, at the smaller factor",
      _c.width == _c.height == _c.diameter == 60 and _f.width == 160,
      (box_of(_c), box_of(_f)))

_rescaled = Document()
_rc = _rescaled.add_circle_element()
_rescaled.rescale(300 / 203)
check("a change of resolution scales the diameter and the thickness",
      (_rc.diameter, _rc.width, _rc.height, _rc.thickness) == (222, 222, 222, 3),
      (_rc.diameter, _rc.width, _rc.height, _rc.thickness))
_shrunk = Document(400, 400)
_sc = _shrunk.add_circle_element()
_shrunk.set_label_size(200, 400)
check("a label shrunk under a circle leaves a smaller circle, not an oval",
      (_sc.x, _sc.width, _sc.height, _sc.diameter) == (100, 100, 100, 100),
      (_sc.x, _sc.width, _sc.height, _sc.diameter))

# the editor: one diameter, a thickness held under its radius
_edited = CircleElement(50, 50, 150, 2)
_circle_accepted = []
_circle_dialog = qt_dialogs.edit_circle_dialog(
    None, _edited, on_accept=lambda: _circle_accepted.append(True))
_circle_dialog.findChild(QSpinBox, 'diameter').setValue(80)
_circle_dialog.findChild(QSpinBox, 'thickness').setValue(60)
_circle_dialog.findChild(QComboBox, 'colour').setCurrentIndex(1)
_circle_dialog.findChild(QCheckBox, 'reverse_print').setChecked(True)
_circle_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
check("Edit Circle writes a round box, a thickness under the radius, the colour and ^FR",
      _circle_accepted
      and (_edited.diameter, _edited.width, _edited.height, _edited.thickness,
           _edited.colour, _edited.reverse_print) == (80, 80, 80, 40, 'W', True),
      (_edited.diameter, _edited.width, _edited.height, _edited.thickness,
       _edited.colour, _edited.reverse_print))
_small = CircleElement(50, 50, 3, 1)
_small_dialog = qt_dialogs.edit_circle_dialog(None, _small)
_small_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
check("a 3-dot circle from a file is still 3 dots after its editor is accepted",
      _small.diameter == 3, _small.diameter)
_cancelled = CircleElement(50, 50, 150, 2)
_cancel_dialog = qt_dialogs.edit_circle_dialog(None, _cancelled)
_cancel_dialog.findChild(QSpinBox, 'diameter').setValue(90)
_cancel_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel).click()
check("and Cancel leaves the circle alone", _cancelled.diameter == 150,
      _cancelled.diameter)

# --- ^GD, the diagonal line --------------------------------------------------
# Every parameter optional, as ^GB's are: the thickness defaults to 1, the
# sides to the thickness and are held to 3-32000, and the colour and the
# direction are letters - the direction also spelled as the slash it draws.
from zplcore.model import DiagonalLineElement

for source, want in (("^GD330,183,10,,R", (330, 183, 10, 'B', 'R')),
                     ("^GD100,50,4,W,L", (100, 50, 4, 'W', 'L')),
                     ("^GD100,50,4,,/", (100, 50, 4, 'B', 'R')),
                     ("^GD100,50,4,,\\", (100, 50, 4, 'B', 'L')),
                     ("^GD", (3, 3, 1, 'B', 'R')), ("^GD,,5", (5, 5, 5, 'B', 'R')),
                     ("^GD300", (300, 3, 1, 'B', 'R')),
                     ("^GD40000,1,2", (32000, 3, 2, 'B', 'R'))):
    built = zpl_parser.parse_zpl(f"^XA^PW812^LL1218^FO50,50{source}^FS^XZ")[0].elements
    check(f"{source} is a diagonal line {want}",
          len(built) == 1 and isinstance(built[0], DiagonalLineElement)
          and (built[0].width, built[0].height, built[0].thickness,
               built[0].colour, built[0].direction) == want,
          [(type(e).__name__, box_of(e), getattr(e, 'thickness', None),
            getattr(e, 'colour', None), getattr(e, 'direction', None)) for e in built])
check("^GD is not reported as dropped, now that it is modelled",
      workflow.unsupported_commands("^XA^FO50,50^GD100,50,4^FS^XZ") == [],
      workflow.unsupported_commands("^XA^FO50,50^GD100,50,4^FS^XZ"))

def _diagonal_written(source):
    return zpl_parser.parse_zpl(
        f"^XA^PW812^LL1218^FO50,50{source}^FS^XZ")[0].elements[0].to_zpl()

check("the manual's own ^GD comes back without the defaults it spelled",
      "^GD330,183,10\n" in _diagonal_written("^GD330,183,10,,R"),
      _diagonal_written("^GD330,183,10,,R").replace('\n', ' '))
check("a white, left-leaning line is written back as it was read",
      "^GD100,50,4,W,L\n" in _diagonal_written("^GD100,50,4,W,L"))
check("a backslash is written back as the L it means",
      "^GD100,50,4,B,L\n" in _diagonal_written("^GD100,50,4,,\\"),
      _diagonal_written("^GD100,50,4,,\\").replace('\n', ' '))
_made_diagonal = Document().add_diagonal_element()
check("a line the designer created writes ^GD with no colour or direction",
      _made_diagonal.to_zpl()
      == f"^FO{_made_diagonal.x},{_made_diagonal.y}\n^GD200,150,4\n^FS\n",
      _made_diagonal.to_zpl().replace('\n', ' '))
_fr_diagonal = zpl_parser.parse_zpl("^XA^FO50,50^GD100,50,4^FR^FS^XZ")[0].elements[0]
check("a ^FR after the ^GD reverses the line, and is written before it",
      _fr_diagonal.reverse_print and "^FR\n^GD100,50,4\n" in _fr_diagonal.to_zpl(),
      _fr_diagonal.to_zpl().replace('\n', ' '))
_typed_diagonal = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FT50,250^GD100,50,4^FS^XZ")[0].elements[0]
check("^FT gives a diagonal the dot at its bottom left, as it does a frame",
      (_typed_diagonal.y, _typed_diagonal.y + _typed_diagonal.height) == (201, 251)
      and "^FT50,250\n" in _typed_diagonal.to_zpl(),
      (_typed_diagonal.y, _typed_diagonal.to_zpl().replace('\n', ' ')))
_unplaced = zpl_parser.parse_zpl("^XA^FO10,20^FS^GD100,50,4^FS^XZ")[0].elements
check("a ^GD with no ^FO of its own opens at the last origin",
      len(_unplaced) == 1 and box_of(_unplaced[0]) == (10, 20, 100, 50),
      [box_of(e) for e in _unplaced])
_kept_doc = Document(400, 400)
_hidden_diagonal = _kept_doc.add_diagonal_element()
_hidden_diagonal.print_enabled = False
_kept_doc.add_frame_element()
_kept_doc.select_many(_kept_doc.elements); _kept_doc.group_selected()
_kept_back = zpl_parser.parse_zpl(_kept_doc.to_zpl())[0].elements
check("a hidden, grouped diagonal survives a round trip, still hidden and grouped",
      isinstance(_kept_back[0], DiagonalLineElement)
      and not _kept_back[0].print_enabled and _kept_back[0].group == (1,)
      and _kept_back[1].group == (1,),
      [(type(e).__name__, e.print_enabled, e.group) for e in _kept_back])

# Where each row of a ^GD starts, from its box's left edge, as a ZT410 drew it
# into its memory. The left end of the row's run goes from corner to corner,
# so the line reaches past the box by the length of the run, which is never
# under 2 dots.
_gd_starts = {
    (50, 30, 'L'): [1, 3, 4, 6, 8, 9, 11, 13, 14, 16, 18, 19, 21, 23, 24, 26, 28,
                    29, 31, 33, 34, 36, 38, 39, 41, 43, 44, 46, 48, 49],
    (33, 17, 'R'): [32, 30, 28, 26, 24, 22, 20, 18, 16, 14, 12, 10, 8, 6, 4, 2, 1],
    (100, 50, 'L'): list(range(2, 101, 2)),
    (200, 20, 'R'): list(range(190, -1, -10)),
    (3, 3, 'R'): [2, 1, 0],
    (20, 150, 'R'): [20] * 7 + [19] * 8 + [18] * 7 + [17] * 8 + [16] * 7 + [15] * 8}
_off = {}
for (_w, _h, _lean), _starts in _gd_starts.items():
    for _t, _run in ((1, 2), (2, 2), (3, 3), (10, 10)):
        _rows = geometry.diagonal_rows(DiagonalLineElement(0, 0, _w, _h, _t, 'B', _lean))
        _line = ZPLRenderer(400, 300).render(
            f"^XA^PW400^LL300^FO50,50^GD{_w},{_h},{_t},B,{_lean}^FS^XZ").convert('1')
        _shown = [ImageOps.invert(_line.crop((0, 50 + y, 400, 51 + y)).convert('L')).getbbox()
                  for y in range(len(_starts))]
        if (len(_rows) != _h or _rows[:len(_starts)] != [(x, _run) for x in _starts]
                or _shown != [(50 + x, 0, 50 + x + _run, 1) for x in _starts]):
            _off[_w, _h, _lean, _t] = (_rows[:5], _shown[:5])
check("a diagonal line is drawn on the dots a printer put it on", not _off, _off)

# the preview: a run of `thickness` dots on every row, corner to corner
def _runs(image, x0, x1, rows):
    """For each row, the (first, last) dark column between x0 and x1."""
    runs = []
    for y in rows:
        dark = [x for x in range(x0, x1) if image.getpixel((x, y)) < 128]
        runs.append((dark[0], dark[-1]) if dark else None)
    return runs

_leaning_zpl = "^XA^PW400^LL300^FO50,50^GD200,100,10^FS^XZ"
_leaning = ZPLRenderer(400, 300).render(_leaning_zpl).convert('L')
check("the preview leans ^GD right: its runs run from the bottom-left up to the top-right",
      _runs(_leaning, 0, 400, (149, 50)) == [(50, 59), (248, 257)],
      _runs(_leaning, 0, 400, (149, 50)))
check("with every row exactly as thick as the line",
      all(run is not None and run[1] - run[0] + 1 == 10
          for run in _runs(_leaning, 0, 400, range(50, 150))),
      [run for run in _runs(_leaning, 0, 400, range(50, 150))
       if run is None or run[1] - run[0] + 1 != 10])
check("and its ink as tall as its box, and past the right of it by the line",
      _preview_ink(_leaning_zpl, 400, 300) == (50, 50, 208, 100),
      _preview_ink(_leaning_zpl, 400, 300))
_backslash = ZPLRenderer(400, 300).render(
    "^XA^PW400^LL300^FO50,50^GD200,100,10,,L^FS^XZ").convert('L')
check("and leans an L the other way, top-left down to bottom-right",
      _runs(_backslash, 0, 400, (50, 149)) == [(52, 61), (250, 259)],
      _runs(_backslash, 0, 400, (50, 149)))
_solid = ZPLRenderer(400, 300).render(
    "^XA^PW400^LL300^FO50,50^GD100,100,100^FS^XZ").convert('L')
check("a line as thick as its box is wide still leans across it, as printed",
      _runs(_solid, 0, 400, (50, 100, 149))
      == [(149, 248), (99, 198), (50, 149)],
      _runs(_solid, 0, 400, (50, 100, 149)))
_slashed = ZPLRenderer(400, 300).render(
    "^XA^PW400^LL300^FO50,50^GB200,100,100^FS"
    "^FO50,50^GD200,100,10,W^FS^XZ").convert('L')
check("a white line shows only over black, cutting through a solid box",
      _slashed.getpixel((54, 149)) > 200 and _slashed.getpixel((54, 50)) < 100,
      (_slashed.getpixel((54, 149)), _slashed.getpixel((54, 50))))
_fr_line = ZPLRenderer(400, 300).render(
    "^XA^PW400^LL300^FO50,50^GB100,100,100^FS"
    "^FO50,50^FR^GD200,100,10,W^FS^XZ").convert('L')
check("^FR inverts under the line's own run, ignoring its colour",
      _fr_line.getpixel((54, 149)) > 200 and _fr_line.getpixel((252, 50)) < 100
      and _fr_line.getpixel((100, 50)) < 100,
      (_fr_line.getpixel((54, 149)), _fr_line.getpixel((252, 50)),
       _fr_line.getpixel((100, 50))))

dw = qt_main.ZPLDesignerWindow()
dw.unsaved_changes = False
dw.on_new()
dw.document.set_label_size(400, 300)
dw.document.elements.append(DiagonalLineElement(50, 50, 200, 100, 10))
dw.canvas.set_zoom(1.0)
slashed = QImage(400, 300, QImage.Format_ARGB32); slashed.fill(Qt.white)
dw.canvas.render(slashed)

def _slash_dark(x, y):
    return (slashed.pixel(x, y) & 0xFFFFFF) < 0x646464

check("and the canvas draws the same line, the other two corners empty",
      _slash_dark(64, 145) and _slash_dark(253, 51)
      and not _slash_dark(55, 55) and not _slash_dark(245, 145),
      (_slash_dark(64, 145), _slash_dark(253, 51),
       _slash_dark(55, 55), _slash_dark(245, 145)))

# the thickness is a run along each row, so it is held to the width and
# scales with it
_narrowed = DiagonalLineElement(100, 100, 200, 150, 150)
geometry.resize_by_handle(Document(400, 400), _narrowed, 'mr', -120, 0)
check("narrowing a diagonal by its handle holds the thickness to the new width",
      (_narrowed.width, _narrowed.thickness) == (80, 80),
      (_narrowed.width, _narrowed.thickness))
d = Document(400, 400)
_gd, _gf = DiagonalLineElement(40, 40, 60, 60, 10), FrameElement(140, 120, 80, 60)
d.elements.extend([_gd, _gf])
d.select_many([_gd, _gf]); d.group_selected(); d.select(_gd)
geometry.resize_by_handle(d, d.resize_target(), 'mr', 180, 0)      # x2 across
check("a group stretched across scales a diagonal's thickness with its width",
      (box_of(_gd), _gd.thickness) == ((40, 40, 120, 60), 20),
      (box_of(_gd), _gd.thickness))
_rescaled_line = Document()
_rl = _rescaled_line.add_diagonal_element()
_rescaled_line.rescale(300 / 203)
check("a change of resolution scales the box and the thickness",
      (_rl.width, _rl.height, _rl.thickness) == (296, 222, 6),
      (_rl.width, _rl.height, _rl.thickness))

# the editor: a thickness held to the width, the colour, the direction, ^FR
_edited_line = DiagonalLineElement(50, 50, 200, 150, 4)
_line_accepted = []
_line_dialog = qt_dialogs.edit_diagonal_dialog(
    None, _edited_line, on_accept=lambda: _line_accepted.append(True))
_line_dialog.findChild(QSpinBox, 'width').setValue(60)
_line_dialog.findChild(QSpinBox, 'height').setValue(90)
_line_dialog.findChild(QSpinBox, 'thickness').setValue(100)
_line_dialog.findChild(QComboBox, 'colour').setCurrentIndex(1)
_line_dialog.findChild(QComboBox, 'direction').setCurrentIndex(1)
_line_dialog.findChild(QCheckBox, 'reverse_print').setChecked(True)
_line_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
check("Edit Diagonal Line writes the box, a thickness held to the width, "
      "the colour, the direction and ^FR",
      _line_accepted
      and (box_of(_edited_line), _edited_line.thickness, _edited_line.colour,
           _edited_line.direction, _edited_line.reverse_print)
      == ((50, 50, 60, 90), 60, 'W', 'L', True),
      (box_of(_edited_line), _edited_line.thickness, _edited_line.colour,
       _edited_line.direction, _edited_line.reverse_print))
check("and the line it leaves is written that way",
      "^FR\n^GD60,90,60,W,L\n" in _edited_line.to_zpl(),
      _edited_line.to_zpl().replace('\n', ' '))
_tiny_line = DiagonalLineElement(50, 50, 3, 3, 1)
_tiny_dialog = qt_dialogs.edit_diagonal_dialog(None, _tiny_line)
_tiny_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
_wide_line = DiagonalLineElement(50, 50, 1500, 40, 20)
_wide_dialog = qt_dialogs.edit_diagonal_dialog(None, _wide_line)
_wide_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
check("a line from a file keeps its size through an editor accepted unchanged",
      box_of(_tiny_line)[2:] == (3, 3) and box_of(_wide_line)[2:] == (1500, 40),
      (box_of(_tiny_line), box_of(_wide_line)))
_kept_line = DiagonalLineElement(50, 50, 200, 150, 4)
_kept_dialog = qt_dialogs.edit_diagonal_dialog(None, _kept_line)
_kept_dialog.findChild(QComboBox, 'direction').setCurrentIndex(1)
_kept_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel).click()
check("and Cancel leaves the line alone", _kept_line.direction == 'R',
      _kept_line.direction)

# + Diagonal, and a double-click onto its editor
dw.on_new()
_before = len(dw._undo_stack)
dw.on_add_diagonal()
_added_line = dw.document.selected_element
check("+ Diagonal adds a selected line and one undo entry",
      isinstance(_added_line, DiagonalLineElement)
      and len(dw._undo_stack) == _before + 1,
      (type(_added_line).__name__, len(dw._undo_stack) - _before))
dw.on_element_double_clicked(_added_line)
check("and the Properties panel shows Edit Diagonal Line's rows for it",
      dw.properties._bound == (_added_line,)
      and dw.properties._title.text() == "Diagonal Line",
      dw.properties._title.text())

# --- ^GE, the ellipse -------------------------------------------------------
# Every parameter optional, as ^GD's are: the thickness defaults to 1, the
# sides to the thickness and are held to 3-4095, and the colour is a letter.
for source, want in (("^GE300,100,10,B", (300, 100, 10, 'B')),
                     ("^GE", (3, 3, 1, 'B')), ("^GE,,4", (4, 4, 4, 'B')),
                     ("^GE300", (300, 3, 1, 'B')),
                     ("^GE5000,1,2,W", (4095, 3, 2, 'W'))):
    built = zpl_parser.parse_zpl(f"^XA^PW812^LL1218^FO50,50{source}^FS^XZ")[0].elements
    check(f"{source} is an ellipse {want}",
          len(built) == 1 and isinstance(built[0], EllipseElement)
          and (built[0].width, built[0].height, built[0].thickness,
               built[0].colour) == want,
          [(type(e).__name__, box_of(e), getattr(e, 'thickness', None),
            getattr(e, 'colour', None)) for e in built])
check("^GE is not reported as dropped, now that it is modelled",
      workflow.unsupported_commands("^XA^FO50,50^GE300,100,10^FS^XZ") == [],
      workflow.unsupported_commands("^XA^FO50,50^GE300,100,10^FS^XZ"))

def _ellipse_written(source):
    return zpl_parser.parse_zpl(
        f"^XA^PW812^LL1218^FO50,50{source}^FS^XZ")[0].elements[0].to_zpl()

check("the manual's own ^GE comes back without the colour it spelled",
      "^GE300,100,10\n" in _ellipse_written("^GE300,100,10,B"),
      _ellipse_written("^GE300,100,10,B").replace('\n', ' '))
check("a white ellipse is written back white",
      "^GE100,50,4,W\n" in _ellipse_written("^GE100,50,4,W"))
_made_ellipse = Document().add_ellipse_element()
check("an ellipse the designer created writes ^GE with no colour",
      _made_ellipse.to_zpl()
      == f"^FO{_made_ellipse.x},{_made_ellipse.y}\n^GE200,150,2\n^FS\n",
      _made_ellipse.to_zpl().replace('\n', ' '))
_fr_ellipse = zpl_parser.parse_zpl("^XA^FO50,50^GE100,50,4^FR^FS^XZ")[0].elements[0]
check("a ^FR after the ^GE reverses the ellipse, and is written before it",
      _fr_ellipse.reverse_print and "^FR\n^GE100,50,4\n" in _fr_ellipse.to_zpl(),
      _fr_ellipse.to_zpl().replace('\n', ' '))
_typed_ellipse = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FT50,250^GE100,50,4^FS^XZ")[0].elements[0]
check("^FT gives an ellipse the dot at its bottom left, as it does a frame",
      (_typed_ellipse.y, _typed_ellipse.y + _typed_ellipse.height) == (201, 251)
      and "^FT50,250\n" in _typed_ellipse.to_zpl(),
      (_typed_ellipse.y, _typed_ellipse.to_zpl().replace('\n', ' ')))
_unplaced = zpl_parser.parse_zpl("^XA^FO10,20^FS^GE100,50,4^FS^XZ")[0].elements
check("a ^GE with no ^FO of its own opens at the last origin",
      len(_unplaced) == 1 and box_of(_unplaced[0]) == (10, 20, 100, 50),
      [box_of(e) for e in _unplaced])
_unended = zpl_parser.parse_zpl(
    "^XA^FO10,10^GE100,50,2^FO200,200^FDnext^FS^XZ")[0].elements
check("a ^GE that never saw ^FS ends at the next ^FO",
      [type(e).__name__ for e in _unended] == ['EllipseElement', 'TextElement']
      and box_of(_unended[0]) == (10, 10, 100, 50),
      [(type(e).__name__, box_of(e)) for e in _unended])
_kept_doc = Document(400, 400)
_hidden_ellipse = _kept_doc.add_ellipse_element()
_hidden_ellipse.print_enabled = False
_kept_doc.add_frame_element()
_kept_doc.select_many(_kept_doc.elements); _kept_doc.group_selected()
_kept_back = zpl_parser.parse_zpl(_kept_doc.to_zpl())[0].elements
check("a hidden, grouped ellipse survives a round trip, still hidden and grouped",
      isinstance(_kept_back[0], EllipseElement)
      and not _kept_back[0].print_enabled and _kept_back[0].group == (1,)
      and _kept_back[1].group == (1,),
      [(type(e).__name__, e.print_enabled, e.group) for e in _kept_back])

# How thick a border a ZT410 put on each side of a shape, drawn into its memory
# and read back: a dot over the thickness for a circle or an ellipse and never
# under 3, never under 2 for a rounded box, and as asked for a square one. The
# preview, and the Qt canvas, against each across the middle and down it.
_borders = {'^GC20,1': 3, '^GC31,2': 3, '^GC30,3': 4, '^GC60,5': 6,
            '^GC100,8': 9, '^GC150,12': 13, '^GC190,50': 51,
            '^GE100,40,1': 3, '^GE100,40,2': 3, '^GE100,40,5': 6,
            '^GE190,150,20': 21, '^GE190,150,50': 51,
            '^GB100,60,1,B,2': 2, '^GB100,60,1,B,8': 2, '^GB100,60,2,B,8': 2,
            '^GB100,60,5,B,8': 5, '^GB100,60,12,B,2': 12, '^GB100,60,1': 1,
            '^GB40,20,2': 2}
_off = {}
_bordered = qt_main.ZPLDesignerWindow()
_bordered.unsaved_changes = False
for _shape, _want in _borders.items():
    _zpl = f"^XA^PW812^LL1218^FO60,60{_shape}^FS^XZ"
    _doc = zpl_parser.parse_zpl(_zpl)[0]
    _el = _doc.elements[0]
    _bordered.canvas.set_document(_doc)
    _bordered.canvas.set_zoom(1.0)
    _surface = QImage(812, 1218, QImage.Format_ARGB32)
    _surface.fill(Qt.white)
    _bordered.canvas.render(_surface)
    _drawn = ZPLRenderer(812, 1218).render(_zpl).convert('L')
    _mid = (60 + _el.width // 2, 60 + _el.height // 2)
    for _where, _dark in (
            ('preview', lambda x, y: _drawn.getpixel((x, y)) < 128),
            ('canvas', lambda x, y: (_surface.pixel(x, y) & 0xFF) < 128)):
        _got = [next(i for i in range(200) if not _dark(*at(i))) for at in (
            lambda i: (60 + i, _mid[1]), lambda i: (59 + _el.width - i, _mid[1]),
            lambda i: (_mid[0], 60 + i), lambda i: (_mid[0], 59 + _el.height - i))]
        if _got != [_want] * 4:
            _off[_shape, _where] = (_want, _got)
check("a border is as thick as a printer made it, in the preview and on the "
      "Qt canvas", not _off, _off)
check("and is still the thickness asked for in the file",
      "^GC150,12\n" in zpl_parser.parse_zpl(
          "^XA^FO60,60^GC150,12^FS^XZ")[0].to_zpl())

# the ring: the outer box inset by the border, until it meets in the middle
check("an ellipse's hole is its box inset by its border on every side",
      geometry.ellipse_hole(EllipseElement(0, 0, 200, 100, 10)) == (11, 11, 178, 78),
      geometry.ellipse_hole(EllipseElement(0, 0, 200, 100, 10)))
check("and there is none once the border reaches half the shorter side",
      geometry.ellipse_hole(EllipseElement(0, 0, 200, 100, 50)) is None,
      geometry.ellipse_hole(EllipseElement(0, 0, 200, 100, 50)))

# the preview cuts the same ring
_oval_zpl = "^XA^PW400^LL300^FO50,50^GE200,100,10^FS^XZ"
_oval = ZPLRenderer(400, 300).render(_oval_zpl).convert('L')
check("the preview draws ^GE as a ring, its border deep at the ends of both axes",
      _runs(_oval, 0, 400, (100,)) == [(50, 249)]
      and [_oval.getpixel((150, y)) < 128 for y in (50, 60, 61)] == [True, True, False]
      and [_oval.getpixel((x, 100)) < 128 for x in (60, 61, 238, 239)]
      == [True, False, False, True],
      (_runs(_oval, 0, 400, (100,)),
       [_oval.getpixel((150, y)) for y in (50, 60, 61)],
       [_oval.getpixel((x, 100)) for x in (60, 61, 238, 239)]))
check("with nothing in the corners of its box or the middle",
      _oval.getpixel((52, 52)) > 200 and _oval.getpixel((150, 100)) > 200,
      (_oval.getpixel((52, 52)), _oval.getpixel((150, 100))))
check("and its ink fills exactly the box the model claims",
      _preview_ink(_oval_zpl, 400, 300) == (50, 50, 200, 100),
      _preview_ink(_oval_zpl, 400, 300))
_solid_oval = ZPLRenderer(400, 300).render(
    "^XA^PW400^LL300^FO50,50^GE200,100,50^FS^XZ").convert('L')
check("a border as thick as half the shorter side fills the ellipse",
      _solid_oval.getpixel((150, 100)) < 100 and _solid_oval.getpixel((52, 52)) > 200,
      (_solid_oval.getpixel((150, 100)), _solid_oval.getpixel((52, 52))))
_white_oval = ZPLRenderer(400, 300).render(
    "^XA^PW400^LL300^FO50,50^GE200,100,50^FS"
    "^FO75,75^GE150,50,4,W^FS^XZ").convert('L')
check("a white ellipse shows only over black, as a white frame does",
      _white_oval.getpixel((150, 76)) > 200 and _white_oval.getpixel((150, 90)) < 100,
      (_white_oval.getpixel((150, 76)), _white_oval.getpixel((150, 90))))
_fr_oval = ZPLRenderer(400, 300).render(
    "^XA^PW400^LL300^FO50,50^GB100,100,100^FS"
    "^FO50,50^FR^GE200,100,10,W^FS^XZ").convert('L')
check("^FR inverts under the ellipse's own ring, ignoring its colour",
      _fr_oval.getpixel((54, 100)) > 200 and _fr_oval.getpixel((245, 100)) < 100
      and _fr_oval.getpixel((100, 100)) < 100,
      (_fr_oval.getpixel((54, 100)), _fr_oval.getpixel((245, 100)),
       _fr_oval.getpixel((100, 100))))

ew = qt_main.ZPLDesignerWindow()
ew.unsaved_changes = False
ew.on_new()
ew.document.set_label_size(400, 300)
ew.document.elements.append(EllipseElement(50, 50, 200, 100, 10))
ew.canvas.set_zoom(1.0)
ovalled = QImage(400, 300, QImage.Format_ARGB32); ovalled.fill(Qt.white)
ew.canvas.render(ovalled)

def _oval_dark(x, y):
    return (ovalled.pixel(x, y) & 0xFFFFFF) < 0x646464

check("and the canvas draws the same ring, the corners and the middle empty",
      _oval_dark(150, 54) and _oval_dark(54, 100) and _oval_dark(245, 100)
      and not _oval_dark(52, 52) and not _oval_dark(150, 100),
      (_oval_dark(150, 54), _oval_dark(54, 100), _oval_dark(245, 100),
       _oval_dark(52, 52), _oval_dark(150, 100)))

# two sides, each free, and a border held under half the shorter of them
_squashed = EllipseElement(100, 100, 200, 150, 70)
geometry.resize_by_handle(Document(400, 400), _squashed, 'bm', 0, -100)
check("squashing an ellipse by its handle holds the thickness under half its height",
      (box_of(_squashed), _squashed.thickness) == ((100, 100, 200, 50), 25),
      (box_of(_squashed), _squashed.thickness))

def _ellipse_pair():
    """An ellipse and a frame, joint box (40, 40, 180, 140), grouped and selected."""
    d = Document(400, 400)
    e, f = EllipseElement(40, 40, 60, 40, 4), FrameElement(140, 120, 80, 60)
    d.elements.extend([e, f])
    d.select_many([e, f]); d.group_selected(); d.select(e)
    return d, e, f

d, _e, _f = _ellipse_pair()
geometry.resize_by_handle(d, d.resize_target(), 'br', 180, 140)   # exactly x2
check("a group scaled x2 doubles its ellipse and the border",
      (box_of(_e), _e.thickness) == ((40, 40, 120, 80), 8),
      (box_of(_e), _e.thickness))
d, _e, _f = _ellipse_pair()
geometry.resize_by_handle(d, d.resize_target(), 'mr', 180, 0)
check("a group stretched along one axis stretches the ellipse into a longer oval, "
      "its border by the smaller factor",
      (box_of(_e), _e.thickness) == ((40, 40, 120, 40), 4),
      (box_of(_e), _e.thickness))
_rescaled_oval = Document()
_ro = _rescaled_oval.add_ellipse_element()
_rescaled_oval.rescale(300 / 203)
check("a change of resolution scales the box and the thickness",
      (_ro.width, _ro.height, _ro.thickness) == (296, 222, 3),
      (_ro.width, _ro.height, _ro.thickness))

# the editor: two sides, a thickness held under half the shorter, colour, ^FR
_edited_oval = EllipseElement(50, 50, 200, 150, 2)
_oval_accepted = []
_oval_dialog = qt_dialogs.edit_ellipse_dialog(
    None, _edited_oval, on_accept=lambda: _oval_accepted.append(True))
_oval_dialog.findChild(QSpinBox, 'width').setValue(60)
_oval_dialog.findChild(QSpinBox, 'height').setValue(90)
_oval_dialog.findChild(QSpinBox, 'thickness').setValue(100)
_oval_dialog.findChild(QComboBox, 'colour').setCurrentIndex(1)
_oval_dialog.findChild(QCheckBox, 'reverse_print').setChecked(True)
_oval_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
check("Edit Ellipse writes the box, a thickness under half the shorter side, "
      "the colour and ^FR",
      _oval_accepted
      and (box_of(_edited_oval), _edited_oval.thickness, _edited_oval.colour,
           _edited_oval.reverse_print) == ((50, 50, 60, 90), 30, 'W', True),
      (box_of(_edited_oval), _edited_oval.thickness, _edited_oval.colour,
       _edited_oval.reverse_print))
check("and the ellipse it leaves is written that way",
      "^FR\n^GE60,90,30,W\n" in _edited_oval.to_zpl(),
      _edited_oval.to_zpl().replace('\n', ' '))
_tiny_oval = EllipseElement(50, 50, 3, 3, 1)
_tiny_dialog = qt_dialogs.edit_ellipse_dialog(None, _tiny_oval)
_tiny_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
_wide_oval = EllipseElement(50, 50, 1500, 40, 20)
_wide_dialog = qt_dialogs.edit_ellipse_dialog(None, _wide_oval)
_wide_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
check("an ellipse from a file keeps its size through an editor accepted unchanged",
      (box_of(_tiny_oval)[2:], _tiny_oval.thickness) == ((3, 3), 1)
      and (box_of(_wide_oval)[2:], _wide_oval.thickness) == ((1500, 40), 20),
      (box_of(_tiny_oval), _tiny_oval.thickness,
       box_of(_wide_oval), _wide_oval.thickness))
_kept_oval = EllipseElement(50, 50, 200, 150, 2)
_kept_dialog = qt_dialogs.edit_ellipse_dialog(None, _kept_oval)
_kept_dialog.findChild(QSpinBox, 'width').setValue(90)
_kept_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel).click()
check("and Cancel leaves the ellipse alone", _kept_oval.width == 200,
      _kept_oval.width)

# + Ellipse, and a double-click onto its editor
ew.on_new()
_before = len(ew._undo_stack)
ew.on_add_ellipse()
_added_oval = ew.document.selected_element
check("+ Ellipse adds a selected ellipse and one undo entry",
      isinstance(_added_oval, EllipseElement)
      and len(ew._undo_stack) == _before + 1,
      (type(_added_oval).__name__, len(ew._undo_stack) - _before))
ew.on_element_double_clicked(_added_oval)
check("and the Properties panel shows Edit Ellipse's rows for it",
      ew.properties._bound == (_added_oval,)
      and ew.properties._title.text() == "Ellipse",
      ew.properties._title.text())

# --- ^GS, the graphic symbol ------------------------------------------------
# A symbol from the printer's GS font, chosen by the field data: A (R), B (C),
# C TM, D UL, E CSA. It used to be dropped by the parser - and drawn by the
# preview as nine-dot text reading "A", the opposite mistake. GS is a bitmap
# font: h and w are kept as written, and print as the 24 dot cell at the whole
# magnification each rounds to.

def _symbol(source, header="^PW812^LL1218"):
    built = zpl_parser.parse_zpl(f"^XA{header}^FO50,50{source}^FS^XZ")[0].elements
    return built[0] if len(built) == 1 else built

_gs = _symbol("^GSN,50,50^FDA")
check("^GSN,50,50^FDA is a graphic symbol in a 48 dot cell, the whole "
      "magnification 50 rounds to",
      isinstance(_gs, GraphicSymbolElement)
      and (_gs.text, _gs.font_height, _gs.font_width, box_of(_gs))
      == ('A', 50, 50, (50, 50, 48, 48)),
      _gs if isinstance(_gs, list) else (_gs.text, box_of(_gs)))
check("and is written back as it came",
      _gs.to_zpl() == "^FO50,50\n^GSN,50,50\n^FDA^FS\n",
      _gs.to_zpl().replace('\n', ' '))
check("^GS is not reported as dropped, now that it is modelled",
      workflow.unsupported_commands("^XA^FO50,50^GSN,50,50^FDA^FS^XZ") == [],
      workflow.unsupported_commands("^XA^FO50,50^GSN,50,50^FDA^FS^XZ"))

# The manual's own example: a bare ^GS after ^CF takes ^CF's two sizes, and a
# save writes them, since ^CF is folded in on the way in.
_manual_gs = zpl_parser.parse_zpl(
    "^XA^CFD,18,10^FO50,50^FDZEBRA PROGRAMMING^FS"
    "^FO50,75^FDLANGUAGE II (ZPL II )^FS^FO280,75^GS^FDC^FS^XZ")[0].elements
check("the manual's bare ^GS^FDC takes ^CF's height and width",
      isinstance(_manual_gs[2], GraphicSymbolElement)
      and (_manual_gs[2].text, _manual_gs[2].font_height,
           _manual_gs[2].font_width) == ('C', 18, 10)
      and "^GSN,18,10\n^FDC^FS" in _manual_gs[2].to_zpl(),
      [(type(e).__name__, getattr(e, 'font_height', None),
        getattr(e, 'font_width', None)) for e in _manual_gs])
# A 0 in ^GS is a size left out, as ^A's is - printed on the fourth label.
for source, want in (("^GSN,40", (40, 40)), ("^GSN,,30", (30, 30)),
                     ("^GS,20,10", (20, 10)), ("^GSN,0,40", (40, 40))):
    _sized = _symbol(source + "^FDA")
    check(f"{source} is sized {want} under the default font",
          (_sized.font_height, _sized.font_width) == want,
          (_sized.font_height, _sized.font_width))
_turned_gs = _symbol("^GS,40,30^FDAB", header="^PW812^LL1218^FWR")
check("a ^GS that leaves its orientation out turns the way ^FW says, its box "
      "transposed",
      (_turned_gs.orientation, box_of(_turned_gs)) == ('R', (50, 50, 48, 50))
      and "^GSR,40,30\n" in _turned_gs.to_zpl(),
      (_turned_gs.orientation, box_of(_turned_gs)))
check("and a letter that is not a quarter turn is ^FW's too",
      _symbol("^GSX,40,40^FDA", header="^FWI").orientation == 'I',
      _symbol("^GSX,40,40^FDA", header="^FWI").orientation)
check("a cell per character with the font's gap between, so ^FDAB at x1 is "
      "two 24 dot cells and a 2 dot gap",
      _symbol("^GSN,40,30^FDAB").width == 50, _symbol("^GSN,40,30^FDAB").width)
check("a ^GS with no data is no field, as a text field with none is not",
      _symbol("^GSN,40,40") == [], _symbol("^GSN,40,40"))
_typed_gs = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FT50,250^GSN,40,40^FDA^FS^XZ")[0].elements[0]
check("^FT names the bottom of the symbol's cell, not Table 33's three "
      "quarters: 48 below ^GSN,40,40's top",
      (_typed_gs.y, _typed_gs.typeset) == (203, 48)
      and _typed_gs.to_zpl().startswith("^FT50,250\n"),
      (_typed_gs.y, _typed_gs.typeset, _typed_gs.to_zpl().replace('\n', ' ')))
# The same label: ^FT50,250^GSN,48,48^FDA, then ^FT^A0N,40,40^FDX with both
# coordinates left out. The (R)'s top printed at 203.2 and the X's bottom at
# 250.4, so the whole 48 dot cell sits on the baseline; and the X's ink began
# at 102.2, so the pen moved on past the cell and the 4 dot gap after it.
_pen_gs = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FT50,250^GSN,48,48^FDA^FS^FT^A0N,40,40^FDX^FS^XZ")[0]
check("a printed ^FT^GS: its cell's top 48 above the baseline, and the next "
      "field's ^FT point past the cell and its gap",
      (_pen_gs.elements[0].y, geometry.typeset_point(_pen_gs.elements[1]))
      == (203, (102, 250)),
      (_pen_gs.elements[0].y, geometry.typeset_point(_pen_gs.elements[1])))
_fr_gs = _symbol("^GSN,40,40^FR^FDA")
check("^FR reverses the symbol, and is written just before its data",
      _fr_gs.reverse_print and "^GSN,40,40\n^FR\n^FDA^FS" in _fr_gs.to_zpl(),
      _fr_gs.to_zpl().replace('\n', ' '))
check("^FV stays ^FV",
      "^FVB^FS" in _symbol("^GSN,40,40^FVB").to_zpl(),
      _symbol("^GSN,40,40^FVB").to_zpl().replace('\n', ' '))
_hex_gs = _symbol("^FH^GSN,40,40^FD_43")
check("^FH escapes are decoded to the letter drawn, and written back raw",
      _hex_gs.glyphs() == 'C' and "^FH_^FD_43^FS" in _hex_gs.to_zpl(),
      (_hex_gs.glyphs(), _hex_gs.to_zpl().replace('\n', ' ')))
_kept_doc = Document(400, 400)
_hidden_gs = _kept_doc.add_graphic_symbol_element('B')
_hidden_gs.print_enabled = False
_kept_doc.add_frame_element()
_kept_doc.select_many(_kept_doc.elements); _kept_doc.group_selected()
_kept_back = zpl_parser.parse_zpl(_kept_doc.to_zpl())[0].elements
check("a hidden, grouped symbol survives a round trip, still hidden and grouped",
      isinstance(_kept_back[0], GraphicSymbolElement)
      and _kept_back[0].text == 'B'
      and not _kept_back[0].print_enabled and _kept_back[0].group == (1,),
      [(type(e).__name__, e.print_enabled, e.group) for e in _kept_back])

# the raster every drawing path blits, against a 203 dpi printer: ^GSN,30,30,
# ^GSN,60,60 and ^GSN,90,90^FDABCDE printed at x1, x3 and x4 of a 24 dot cell,
# each symbol 26 dots on from the last at each step - 104.2 apart at x4 - with
# the (R) and (C) 15 across in the cell's top left, the TM 19 x 10 there too,
# the UL mark the whole cell and the CSA mark 22 of its 24 across. The
# strokes are this designer's own; the boxes they fill are the printer's, to
# within one of its dots at each step.
_PRINTED_GS = {'A': (15, 15), 'B': (15, 15), 'C': (19, 10), 'D': (24, 24),
               'E': (22, 24)}
for _size, _times in ((30, 1), (60, 3), (90, 4)):
    _row = graphic_symbols.raster('ABCDE', _size, _size).getchannel('A')
    check(f"^GSN,{_size},{_size}^FDABCDE prints five {24 * _times} dot cells, "
          f"{26 * _times} apart",
          _row.size == (5 * 24 * _times + 4 * 2 * _times, 24 * _times), _row.size)
    for _index, _code in enumerate('ABCDE'):
        _left = _index * 26 * _times
        _ink = _row.crop((_left, 0, _left + 24 * _times, 24 * _times)).point(
            lambda v: 255 if v >= 128 else 0).getbbox()
        _want = tuple(side * _times for side in _PRINTED_GS[_code])
        check(f"...its {_code} inks {_want[0]} x {_want[1]} at the cell's top "
              f"left, as printed",
              _ink is not None and _ink[:2] == (0, 0)
              and abs(_ink[2] - _want[0]) <= _times
              and abs(_ink[3] - _want[1]) <= _times,
              (_ink, _want))
# A second label: ^GSN,24,72^FDABCDE printed each cell three times across and
# once down - the (R) 44.7 x 14.9, the UL mark 71.7 x 23.7, each symbol 77.7
# on from the last - so an h and a w that round to different magnifications
# stretch the cell, as a bitmap font's are.
_wide = graphic_symbols.raster('ABCDE', 24, 72).getchannel('A')
_wide_inks = [_wide.crop((i * 78, 0, i * 78 + 72, 24)).point(
    lambda v: 255 if v >= 128 else 0).getbbox() for i in range(5)]
check("^GSN,24,72^FDABCDE prints 72 x 24 cells, 78 apart, the (R) 45 x 15 and "
      "the UL 72 x 24 at their tops left",
      _wide.size == (5 * 72 + 4 * 6, 24)
      and abs(_wide_inks[0][2] - 45) <= 3 and abs(_wide_inks[0][3] - 15) <= 1
      and _wide_inks[3] == (0, 0, 72, 24),
      (_wide.size, _wide_inks))
check("the magnification stops at x10, as the bitmap fonts' does",
      graphic_symbols.raster('A', 1000, 1000).size == (240, 240),
      graphic_symbols.raster('A', 1000, 1000).size)
_icon_ink = graphic_symbols.icon('A').getchannel('A').getbbox()
check("a menu's (R) is centred in its icon, not left at the cell's top left",
      graphic_symbols.icon('A').size == (24, 24)
      and abs(_icon_ink[0] - (24 - _icon_ink[2])) <= 1
      and abs(_icon_ink[1] - (24 - _icon_ink[3])) <= 1, _icon_ink)
check("a character that is not A to E is a blank cell",
      graphic_symbols.raster('Z', 48, 48).getchannel('A').getbbox() is None
      and graphic_symbols.raster('AZ', 48, 48).getchannel('A').crop(
          (52, 0, 100, 48)).getbbox() is None,
      graphic_symbols.raster('Z', 48, 48).getchannel('A').getbbox())
check("an h and a w that round to different magnifications stretch the cell, "
      "as ^GS's do",
      graphic_symbols.raster('A', 40, 80).size == (72, 48),
      graphic_symbols.raster('A', 40, 80).size)

# the preview draws the symbol - not the letter as text - in every direction
check("the preview draws ^GSN,50,50^FDA as a symbol, not a nine-dot 'A': a (R) "
      "30 across, 15 at x2",
      _preview_ink("^XA^PW400^LL300^FO50,50^GSN,50,50^FDA^FS^XZ", 400, 300)
      == (50, 50, 30, 30),
      _preview_ink("^XA^PW400^LL300^FO50,50^GSN,50,50^FDA^FS^XZ", 400, 300))
for turn in 'NRIB':
    for code, _shown, _name in graphic_symbols.SYMBOLS:
        zpl = f"^XA^PW400^LL300^FO50,50^GS{turn},60,30^FD{code}C^FS^XZ"
        placed = zpl_parser.parse_zpl(zpl)[0].elements[0]
        ink = _preview_ink(zpl, 400, 300)
        check(f"the preview's ^GS{turn} {code} lies inside the box the canvas shows",
              _inside(ink, placed, slack=1), (ink, box_of(placed)))
_inverted_gs = ZPLRenderer(400, 300).render(
    "^XA^PW400^LL300^FO50,50^GB100,100,100^FS"
    "^FO50,50^GSN,100,100^FR^FDB^FS^XZ").convert('L')
check("^FR inverts under the symbol's own ink: its ring is white over black, "
      "and the gap inside it stays black",
      _inverted_gs.getpixel((54, 80)) > 200 and _inverted_gs.getpixel((62, 80)) < 100,
      (_inverted_gs.getpixel((54, 80)), _inverted_gs.getpixel((62, 80))))

# the canvas blits the same raster
gw = qt_main.ZPLDesignerWindow()
gw.unsaved_changes = False
gw.on_new()
gw.document.set_label_size(400, 300)
_drawn_gs = GraphicSymbolElement(50, 50, 'A', 96, 96)
gw.document.elements.append(_drawn_gs)
gw.canvas.set_zoom(1.0)
_gs_image = QImage(400, 300, QImage.Format_ARGB32); _gs_image.fill(Qt.white)
gw.canvas.render(_gs_image)
_gs_alpha = graphic_symbols.raster('A', 96, 96).getchannel('A')
_agree = sum(((_gs_image.pixel(50 + x, 50 + y) & 0xFF) < 128)
             == (_gs_alpha.getpixel((x, y)) >= 128)
             for y in range(96) for x in range(96))
check("the Qt canvas draws the symbol the raster holds",
      _agree / (96 * 96) > 0.97, _agree / (96 * 96))

# a new one, and the sizes a drag or a scale asks for
_made_gs = Document().add_graphic_symbol_element('D')
check("+ Symbol's UL adds a ^GS 48 dots square, the cell doubled, so the file "
      "names the size it prints",
      _made_gs.to_zpl() == f"^FO{_made_gs.x},{_made_gs.y}\n^GSN,48,48\n^FDD^FS\n"
      and box_of(_made_gs)[2:] == (48, 48),
      _made_gs.to_zpl().replace('\n', ' '))
_dragged_gs = GraphicSymbolElement(100, 100, 'AB', 36, 36)
geometry.resize_by_handle(Document(400, 400), _dragged_gs, 'br', 40, 20)
check("a drag short of the next magnification keeps the one there is",
      (_dragged_gs.font_height, _dragged_gs.font_width, box_of(_dragged_gs))
      == (48, 48, (100, 100, 100, 48)),
      (_dragged_gs.font_height, _dragged_gs.font_width, box_of(_dragged_gs)))
geometry.resize_by_handle(Document(400, 400), _dragged_gs, 'br', 60, 30)
check("dragging a corner asks for the largest magnification whose cells fit, "
      "and writes h and w as that many cells",
      (_dragged_gs.font_height, _dragged_gs.font_width, box_of(_dragged_gs))
      == (72, 72, (100, 100, 150, 72)),
      (_dragged_gs.font_height, _dragged_gs.font_width, box_of(_dragged_gs)))
_dragged_up = GraphicSymbolElement(100, 100, 'A', 40, 30, orientation='R')
geometry.resize_by_handle(Document(400, 400), _dragged_up, 'bm', 0, 30)
check("a turned symbol's height is its run, so the bottom handle widens it",
      (_dragged_up.font_height, _dragged_up.font_width, box_of(_dragged_up))
      == (48, 48, (100, 100, 48, 48)),
      (_dragged_up.font_height, _dragged_up.font_width, box_of(_dragged_up)))
_dragged_top = GraphicSymbolElement(100, 100, 'A', 40, 40)
geometry.resize_by_handle(Document(400, 400), _dragged_top, 'tl', -30, -30)
check("and a top-left drag grows it up and left, the far corner held",
      box_of(_dragged_top) == (76, 76, 72, 72), box_of(_dragged_top))
_rescaled_gs = Document()
_rg = _rescaled_gs.add_graphic_symbol_element()
_rescaled_gs.rescale(300 / 203)
check("a change of resolution scales h and w, and the box is the cell they "
      "round to",
      (_rg.font_height, _rg.font_width, _rg.width, _rg.height) == (71, 71, 72, 72),
      (_rg.font_height, _rg.font_width, _rg.width, _rg.height))
_clamped = Document(400, 400)
_cg = _clamped.add_graphic_symbol_element('A')
_cg.font_height = _cg.font_width = 200; _cg.sync_box()
_clamped.set_label_size(150, 400)
check("a label shrunk under a symbol leaves smaller symbols, not a box that "
      "only claims to be smaller",
      _cg.x + _cg.width <= 150 and _cg.width == _cg.font_width,
      (box_of(_cg), _cg.font_width))
_snap_doc = Document()
_sg = _snap_doc.add_graphic_symbol_element('A')
_saved = _snap_doc.snapshot()
_sg.text = 'E'
_snap_doc.restore(_saved)
check("undo puts a symbol's letter back",
      _snap_doc.elements[0].text == 'A', _snap_doc.elements[0].text)

# the editor: which symbol, h, w, orientation and ^FR
_edited_gs = GraphicSymbolElement(50, 50, 'A', 36, 36)
_gs_accepted = []
_gs_dialog = qt_dialogs.edit_graphic_symbol_dialog(
    None, _edited_gs, on_accept=lambda: _gs_accepted.append(True))
_gs_combo = _gs_dialog.findChild(QComboBox, 'symbol')
check("Edit Symbol offers the five", _gs_combo.count() == 5, _gs_combo.count())
_gs_combo.setCurrentIndex(2)
_gs_dialog.findChild(QSpinBox, 'font_height').setValue(60)
_gs_dialog.findChild(QSpinBox, 'font_width').setValue(30)
_gs_dialog.findChild(QComboBox, 'orientation').setCurrentIndex(1)
_gs_dialog.findChild(QCheckBox, 'reverse_print').setChecked(True)
_gs_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
check("Edit Symbol writes the symbol, both sizes, the turn and ^FR",
      _gs_accepted
      and (_edited_gs.text, _edited_gs.font_height, _edited_gs.font_width,
           _edited_gs.orientation, _edited_gs.reverse_print, box_of(_edited_gs))
      == ('C', 60, 30, 'R', True, (50, 50, 72, 24)),
      (_edited_gs.text, _edited_gs.font_height, _edited_gs.font_width,
       _edited_gs.orientation, _edited_gs.reverse_print, box_of(_edited_gs)))
check("and the symbol it leaves is written that way",
      "^GSR,60,30\n^FR\n^FDC^FS" in _edited_gs.to_zpl(),
      _edited_gs.to_zpl().replace('\n', ' '))
_pair_gs = GraphicSymbolElement(50, 50, 'AB', 5, 7000)
_pair_dialog = qt_dialogs.edit_graphic_symbol_dialog(None, _pair_gs)
check("data that is not one of the five is offered first, as written",
      _pair_dialog.findChild(QComboBox, 'symbol').count() == 6
      and _pair_dialog.findChild(QComboBox, 'symbol').currentText()
      == "As written: AB",
      _pair_dialog.findChild(QComboBox, 'symbol').currentText())
_pair_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
check("so a symbol from a file keeps its data and sizes through an editor "
      "accepted unchanged",
      (_pair_gs.text, _pair_gs.font_height, _pair_gs.font_width) == ('AB', 5, 7000),
      (_pair_gs.text, _pair_gs.font_height, _pair_gs.font_width))
_kept_gs = GraphicSymbolElement(50, 50, 'A', 36, 36)
_kept_gs_dialog = qt_dialogs.edit_graphic_symbol_dialog(None, _kept_gs)
_kept_gs_dialog.findChild(QComboBox, 'symbol').setCurrentIndex(4)
_kept_gs_dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel).click()
check("and Cancel leaves the symbol alone", _kept_gs.text == 'A', _kept_gs.text)

# + Symbol, its five actions, and a double-click onto its editor
gw.on_new()
check("+ Symbol offers the five, each with its picture beside its name",
      [a.text() for a in gw.symbol_actions]
      == [name for _code, _shown, name in graphic_symbols.SYMBOLS]
      and all(not a.icon().isNull() for a in gw.symbol_actions),
      [a.text() for a in gw.symbol_actions])
_before = len(gw._undo_stack)
gw.symbol_actions[4].trigger()
_added_gs = gw.document.selected_element
check("choosing CSA adds a selected ^GS^FDE and one undo entry",
      isinstance(_added_gs, GraphicSymbolElement) and _added_gs.text == 'E'
      and len(gw._undo_stack) == _before + 1,
      (type(_added_gs).__name__, getattr(_added_gs, 'text', None),
       len(gw._undo_stack) - _before))
gw.on_element_double_clicked(_added_gs)
check("and the Properties panel shows Edit Symbol's rows for it",
      gw.properties._bound == (_added_gs,)
      and gw.properties._title.text() == "Symbol",
      gw.properties._title.text())

# --- ^FT names a baseline where ^FO names a top -----------------------------

typeset = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FT50,150^A0N,40,40^FDHg^FS^XZ")[0]
check("^FT opens a field, where it used to drop the whole label",
      len(typeset.elements) == 1, len(typeset.elements))
typed = typeset.elements[0]
check("and its y is a baseline, so the box sits above it",
      typed.y + typed.typeset == 150, (typed.y, typed.typeset))
check("written back as the ^FT it came from, at the same y",
      "^FT50,150" in typed.to_zpl(), typed.to_zpl().replace('\n', ' '))

typed_frame = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FT50,250^GB300,200,4^FS^XZ")[0].elements[0]
check("^FT gives everything but text the dot at its bottom left",
      (typed_frame.y, typed_frame.y + typed_frame.height) == (51, 251),
      (typed_frame.y, typed_frame.height))

# the baseline is where the file said, not merely somewhere above the y
baseline_page = "^XA^PW400^LL300^FT50,150^A0N,40,40^FDHxy^FS^XZ"
baseline_ink = _preview_ink(baseline_page, 400, 300)
sat_on = baseline_ink[1] + textraster.baseline_offset(40)
check("the preview puts the baseline on the y ^FT named",
      abs(sat_on - 150) <= 1, (sat_on, baseline_ink))

rescaled = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FT50,300^GB300,200,4^FS^XZ")[0]
rescaled.rescale(1.5)
check("rescaling carries the ^FT offset with the dots",
      "^FT75,450" in rescaled.elements[0].to_zpl(),
      rescaled.elements[0].to_zpl().replace('\n', ' '))

# --- the field origin is printer state, not part of one field ---------------

# The manual's own ^IS example (page 243), as printed there. Its border has no
# ^FO before it, and ARTICLE# has none of its own: it prints at the ^FO15,180
# an empty field before it set. Both used to be dropped without a word.
_is_example = ("^XA\n^LH10,15^FWN^BY3,3,85^CFD,36\n^GB430,750,4^FS\n"
               "^FO10,170^GB200,144,2^FS\n^FO10,318^GB410,174,2^FS\n"
               "^FO212,170^GB206,144,2^FS\n^FO10,498^GB200,120,2^FSR\n"
               "^FO212,498^GB209,120,2^FS\n^FO4,150^GB422,10,10^FS\n"
               "^FO135,20^A0,70,60\n^FDZEBRA^FS\n"
               "^FO80,100^A0,40,30\n^FDTECHNOLOGIES CORP^FS\n"
               "^FO15,180^CFD,18,10^FS\n^FDARTICLE#^FS\n"
               "^FO218,180\n^FDLOCATION^FS\n^FO15,328\n^FDDESCRIPTION^FS\n"
               "^FO15,508\n^FDREQ.NO.^FS\n^FO220,508\n^FDWORK NUMBER^FS\n"
               "^FO15,630^AD,36,20\n^FDCOMMENTS:^FS\n^XZ")
_isd = zpl_parser.parse_zpl(_is_example)[0]
check("the manual's ^IS example opens with all 15 of its fields",
      len(_isd.elements) == 15, len(_isd.elements))
_border = _isd.elements[0]
check("the border with no ^FO is at 0,0, plus ^LH",
      isinstance(_border, FrameElement)
      and (_border.x, _border.y, _border.width) == (10, 15, 430),
      (type(_border).__name__, _border.x, _border.y))
_article = [e for e in _isd.elements
            if getattr(e, 'text', None) == 'ARTICLE#']
check("ARTICLE# prints at the origin an earlier, empty field set",
      len(_article) == 1 and (_article[0].x, _article[0].y) == (25, 195)
      and _article[0].font_code == 'D',
      [(e.x, e.y, e.font_code) for e in _article])
_is_saved = _isd.to_zpl()
check("and saves every one with its origin spelled out, stably",
      zpl_parser.parse_zpl(_is_saved)[0].to_zpl() == _is_saved
      and len(zpl_parser.parse_zpl(_is_saved)[0].elements) == 15)
check("the preview draws the border where the model has it",
      _preview_ink("^XA^GB100,80,4^FS^XZ", 200, 200)
      == _preview_ink("^XA^FO0,0^GB100,80,4^FS^XZ", 200, 200) == (0, 0, 100, 80),
      _preview_ink("^XA^GB100,80,4^FS^XZ", 200, 200))

# Page 127's spelling: an omitted coordinate is 0, not a reason to drop the field
_qr = zpl_parser.parse_zpl("^XA^BY,,1^FO,20,20^BQ,2,10^FDMM,Atest^FS^XZ")[0]
check("^FO,20,20 opens a field at 0,20",
      len(_qr.elements) == 1 and isinstance(_qr.elements[0], BarcodeElement)
      and (_qr.elements[0].x, _qr.elements[0].y) == (0, 20),
      [(type(e).__name__, e.x, e.y) for e in _qr.elements])

# A barcode command before its ^FO belongs to the field the ^FO places. Ending
# the field at the ^FO kept the ^FD and lost the ^BC: nine-dot text.
_early = zpl_parser.parse_zpl("^XA^BCN,80^FO10,10^FD123^FS^XZ")[0]
check("a ^BC ahead of its ^FO is still a barcode, at the ^FO",
      len(_early.elements) == 1
      and isinstance(_early.elements[0], BarcodeElement)
      and (_early.elements[0].x, _early.elements[0].y) == (10, 10),
      [(type(e).__name__, e.x, e.y) for e in _early.elements])
check("and the preview draws the same barcode",
      _preview_ink("^XA^BCN,80^FO10,10^FD123^FS^XZ", 300, 200)
      == _preview_ink("^XA^FO10,10^BCN,80^FD123^FS^XZ", 300, 200),
      _preview_ink("^XA^BCN,80^FO10,10^FD123^FS^XZ", 300, 200))

# A field that lost its ^FS still ends at the next ^FO
_unended = zpl_parser.parse_zpl("^XA^FO10,10^FDA^FO20,20^FDB^FS^XZ")[0]
check("a field with data ends at the next ^FO, as before",
      [(e.x, e.y, e.text) for e in _unended.elements]
      == [(10, 10, 'A'), (20, 20, 'B')],
      [(e.x, e.y, e.text) for e in _unended.elements])

_two = zpl_parser.parse_zpl(
    "^XA^FO50,60^FDa^FS^XZ\n^XA^GB40,40,2^FS^XZ")[0]
check("^XA puts the field origin back at 0,0",
      (_two.elements[1].x, _two.elements[1].y) == (0, 0),
      [(e.x, e.y) for e in _two.elements])

_homed = zpl_parser.parse_zpl("^XA^FO10,10^FDa^FS^LH30,40^FDb^FS^XZ")[0]
check("a field with no ^FO takes the ^LH in force when it opens",
      (_homed.elements[1].x, _homed.elements[1].y) == (40, 50),
      [(e.x, e.y) for e in _homed.elements])

# ^FN#^FD with no origin is a value for the fields of that number - a recall
# call is nothing else - so it must not also become a field of its own.
_values = "^XA^XFR:SAMPLE.GRF^FN1^FDhello^FS^XZ"
check("an origin-less ^FN value is not drawn as a field",
      zpl_parser.parse_zpl(_values)[0].elements == []
      and _preview_ink(_values, 200, 200) is None,
      zpl_parser.parse_zpl(_values)[0].elements)

# "Once a value for ^A@ is defined, it represents that font until a new font
# name is specified by ^A@."
_named_font = zpl_parser.parse_zpl(
    "^XA^FO0,0^A@N,30,30,E:FOO.TTF^FDa^FS"
    "^FO0,50^A@N,20,20^FDb^FS^FO0,90^A0N,20,20^FDc^FS^XZ")[0]
check("an ^A@ with no path goes on meaning the last one named",
      [e.printer_font_spec for e in _named_font.elements]
      == ['E:FOO.TTF', 'E:FOO.TTF', None],
      [e.printer_font_spec for e in _named_font.elements])

# --- ^FT with a coordinate left out follows the last field ------------------

# The manual's own example (page 200), as printed there: after the first, each
# field strings along the baseline from where the one before it ended.
CHAIN = ("^XA\n^FT10,200^A0N,30,20^FDACME ^FS\n^FT^GS^FDC^FS\n"
         "^FT^A0N,30,20^FDSummer ^FS\n^FT^A0N,60,50^FDClearance ^FS\n"
         "^FT^A0N,120,100^FDSale ^FS\n^XZ")


def _chained(zpl=CHAIN):
    return zpl_parser.parse_zpl(zpl)[0]


def _pen(element):
    """How far an upright field moves the pen along: a line's width, and a
    ^GS's run and the gap after its last symbol, as a printer showed."""
    if isinstance(element, GraphicSymbolElement):
        return element.advance()
    return element.width


def _ends(elements):
    """Where each element's ^FT point is, and where the one before it ends,
    for an upright line: its right end on its baseline."""
    return [(geometry.typeset_point(after),
             (before.x + _pen(before), geometry.typeset_point(before)[1]))
            for before, after in zip(elements, elements[1:])]


_chain = _chained()
_links = _chain.elements
check("the manual's ^FT example opens with all five of its fields",
      [e.element_type for e in _links]
      == ['text', 'graphic_symbol', 'text', 'text', 'text'],
      [e.element_type for e in _links])
check("each after the first starts where the one before it ends",
      all(at == end for at, end in _ends(_links)), _ends(_links))
check("all on the first one's baseline, so none is above the label",
      [geometry.typeset_point(e)[1] for e in _links] == [200] * 5
      and min(e.y for e in _links) >= 0,
      [(e.y, geometry.typeset_point(e)) for e in _links])
_chain_zpl = _chain.to_zpl()
check("a save leaves out the coordinates the file left out",
      _chain_zpl.count("^FT\n") == 4 and "^FT10,200\n" in _chain_zpl,
      _chain_zpl.replace('\n', ' '))
check("and opens again with every field where it was",
      [(e.x, e.y) for e in _chained(_chain_zpl).elements]
      == [(e.x, e.y) for e in _links])

# The preview reads the file for itself, so it has to string the fields the
# same way the model does: against the same label with each one written where
# the model put it.
_page = CHAIN.replace("^XA\n", "^XA^PW600^LL300\n", 1)
_pinned = _chained(_page)
for _link in _pinned.elements:
    _link.follows = None
_pinned_zpl = _pinned.to_zpl()
check("the preview strings them where the model does, dot for dot",
      "^FT\n" not in _pinned_zpl
      and ZPLRenderer(600, 300).render(_page).tobytes()
      == ZPLRenderer(600, 300).render(_pinned_zpl).tobytes()
      == ZPLRenderer(600, 300).render(_chained(_page).to_zpl()).tobytes(),
      _pinned_zpl.replace('\n', ' '))
# ...and after a box, a bar code, and a line turned down the label, which
# carry on along the way they read
_mixed = ("^XA^PW600^LL400^FT20,100^A0N,30,30^FDAB^FS^FT^GB40,20,20^FS"
          "^FT^A0N,30,30^FDCD^FS^FT^BY2^BCN,40^FD12^FS"
          "^FT^A0R,30,30^FDEF^FS^FT^A0R,30,30^FDGH^FS^XZ")
_mixed_doc = _chained(_mixed)
for _link in _mixed_doc.elements:
    _link.follows = None
check("and after a box, a bar code and turned text too",
      len(_mixed_doc.elements) == 6
      and ZPLRenderer(600, 400).render(_mixed).tobytes()
      == ZPLRenderer(600, 400).render(_mixed_doc.to_zpl()).tobytes(),
      _mixed_doc.to_zpl().replace('\n', ' '))
_ef, _gh = _chained(_mixed).elements[4:]
check("a line turned to R is followed down the label, not across it",
      (_gh.x, _gh.y) == (_ef.x, _ef.y + _ef.height),
      [(e.x, e.y, e.width, e.height) for e in (_ef, _gh)])
_ab, _box, _cd = _chained(_mixed).elements[:3]
check("a box placed by ^FT leaves the pen at its other end, as a printer did",
      geometry.typeset_point(_box) == (_ab.x + _ab.width, 100)
      and geometry.typeset_point(_cd) == (_box.x + 40, 100),
      [geometry.typeset_point(e) for e in (_ab, _box, _cd)])

# What a 203 dpi printer made of each thing the manual leaves open, printed
# from the console as tests/fixtures/ft_chain_rules.zpl, in dots off the scan
_rules = _chained((FIXTURES / 'ft_chain_rules.zpl').read_text())
(_fo, _next, _text, _frame, _after, _xonly, _y, _yonly, _x, _rot,
 _ated) = _rules.elements
check("after ^FO text the pen is at its right end, on its baseline",
      geometry.typeset_point(_next) == (_fo.x + _fo.width, 70),
      geometry.typeset_point(_next))
# "after" printed with its baseline on the box's top edge and its a 1.4 dots
# right of the box's left edge: not after the box, nor after "text"
check("after an ^FO box the pen is at the box's ^FO, as printed",
      geometry.typeset_point(_after) == (300, 120),
      geometry.typeset_point(_after))
check("^FT400 took the baseline before it, and ^FT,420 the x it ended at",
      geometry.typeset_point(_y) == (400, 260)
      and geometry.typeset_point(_x) == (_yonly.x + _yonly.width, 420),
      [geometry.typeset_point(e) for e in (_y, _x)])
check("and ATED carried on down the label from the end of ROT",
      (_ated.x, _ated.y) == (_rot.x, _rot.y + _rot.height),
      [(e.x, e.y, e.width, e.height) for e in (_rot, _ated)])
_rules_zpl = _rules.to_zpl()
check("the label saves its bare ^FTs bare",
      _rules_zpl.count("^FT\n") == 3 and "^FT400\n" in _rules_zpl
      and "^FT,420\n" in _rules_zpl
      and _chained(_rules_zpl).to_zpl() == _rules_zpl,
      _rules_zpl.replace('\n', ' '))
for _link in _rules.elements:
    _link.follows = None
check("and the preview puts every field where the model does",
      ZPLRenderer(812, 1218).render(
          (FIXTURES / 'ft_chain_rules.zpl').read_text()).tobytes()
      == ZPLRenderer(812, 1218).render(_rules.to_zpl()).tobytes(),
      _rules.to_zpl().replace('\n', ' '))

# A field turned by ^A is placed from the baseline in its own frame, turned
# with it. The same printer, sent ^FT100,500^A0R,40,40^FDROTATED^FS, put its
# first character from y = 502.5 and its ink from x = 97.7 to 129.5, running
# down the label: the baseline down the label at x, the run from y.
_turned_src = "^XA^PW812^LL1218^FT100,500^A0R,40,40^FDROTATED^FS^XZ"
_turned = zpl_parser.parse_zpl(_turned_src)[0]
_rotated = _turned.elements[0]
check("^FT at R puts the baseline down the label at x, and the run from y",
      (_rotated.x, _rotated.y)
      == (100 - (_rotated.width - _rotated.typeset), 500)
      and geometry.typeset_point(_rotated) == (100, 500)
      and "^FT100,500\n" in _turned.to_zpl(),
      (_rotated.x, _rotated.y, _rotated.width, _rotated.typeset))
_printed = ZPLRenderer(812, 1218).render(_turned_src).convert('L').point(
    lambda v: 255 if v < 128 else 0).getbbox()
check("and the preview draws it within 3 dots of where it printed",
      _printed is not None and abs(_printed[0] - 97.7) <= 3
      and abs(_printed[2] - 1 - 129.5) <= 3 and abs(_printed[1] - 502.5) <= 3,
      _printed)
_turned_canvas = qt_canvas.DesignCanvas(_turned)
_turned_canvas.set_zoom(1.0)
_turned_canvas.resize(812, 1218)
_surface = QImage(812, 1218, QImage.Format_ARGB32); _surface.fill(Qt.white)
_turned_canvas.render(_surface)
_drawn = _ink_box(_surface, _rotated)
# The canvas starts its ink a few dots along the run, as it does upright
check("so does the canvas, across the label, and within 5 dots down it",
      _drawn is not None and abs(_drawn[0] - 97.7) <= 3
      and abs(_drawn[2] - 129.5) <= 3 and abs(_drawn[1] - 502.5) <= 5,
      _drawn)

# Tables 45-48 draw where ^FT names at each turn: where the first baseline
# starts - its left end upright, its top at R, its right end at I, its
# bottom at B - or where it ends when right justified
_charted = {'N': (lambda e, b: (e.x, e.y + b),
                  lambda e, b: (e.x + e.width, e.y + b)),
            'R': (lambda e, b: (e.x + e.width - b, e.y),
                  lambda e, b: (e.x + e.width - b, e.y + e.height)),
            'I': (lambda e, b: (e.x + e.width, e.y + e.height - b),
                  lambda e, b: (e.x, e.y + e.height - b)),
            'B': (lambda e, b: (e.x + b, e.y + e.height),
                  lambda e, b: (e.x + b, e.y))}
for _facing, (_left_point, _right_point) in _charted.items():
    _found = []
    for _justify, _point in (('', _left_point), (',1', _right_point)):
        _src = (f"^XA^PW812^LL1218^FT300,400{_justify}^A0{_facing},40,40"
                "^FDTurned^FS^XZ")
        _doc = zpl_parser.parse_zpl(_src)[0]
        _el = _doc.elements[0]
        _back = zpl_parser.parse_zpl(_doc.to_zpl())[0].elements[0]
        _ink = ZPLRenderer(812, 1218).render(_src).convert('L').point(
            lambda v: 255 if v < 128 else 0).getbbox()
        _found.append(
            _point(_el, _el.typeset) == (300, 400)
            and geometry.typeset_point(_el) == (300, 400)
            and (_back.x, _back.y, _back.width, _back.height)
            == (_el.x, _el.y, _el.width, _el.height)
            and _ink is not None and _ink[0] >= _el.x - 1
            and _ink[1] >= _el.y - 1 and _ink[2] <= _el.x + _el.width + 1
            and _ink[3] <= _el.y + _el.height + 1)
    check(f"^FT at {_facing} names the charts' point, left and right "
          "justified, saves back there, and the preview draws inside the box",
          all(_found), _found)

# At R the baseline gap lies across the label, so a stretch across it
# stretches the gap with the font's height
_stretched = zpl_parser.parse_zpl(_turned_src)[0]
_wide = _stretched.elements[0]
geometry.scale_element(_stretched, _wide, 0, 0, 2.0, 1.0)
check("a field turned to R stretched across the label keeps its baseline "
      "in proportion",
      (_wide.font_height, _wide.typeset) == (80, 60),
      (_wide.font_height, _wide.typeset))

# Where a printer put text in its bitmap fonts, font 0 and P to V, ^GS symbols
# and blocks, at every turn, by ^FO and by ^FT (tests/fixtures/placed_text.json).
# The upright ^FO gives where the ink is in the field's box, so everything else
# is where the box went, to the dot whatever letters this machine draws.
import json as _json
_placed_text = _json.loads(
    (Path(__file__).parent / 'fixtures' / 'placed_text.json').read_text())

def _placed(command, body):
    """A field at 400,400, by `command` and its justification, on its own."""
    named, _comma, justify = command.partition(',')
    return (f"^{named}400,400{',' + justify if justify else ''}{body}^FS")

_off, _resaved = {}, []
for _field, _commands in _placed_text['ink'].items():
    _upright = zpl_parser.parse_zpl("^XA^PW800^LL800" + _placed(
        'FO', _field.format(o='N')) + "^XZ")[0].elements[0]
    _l, _t, _r, _b = _commands.get('FO', {}).get('N') or _placed_text['ink'][
        _field.replace('^FB100,3,4', '^FB100,1')]['FO']['N']
    _ink = (_l + 400 - _upright.x, _t + 400 - _upright.y, _r - _l, _b - _t)
    for _command, _turns_at in _commands.items():
        # A right justified ^TB has its lines at the other side of it
        _moved_ink = ',1' in _command and '^TB' in _field
        for _turn, _want in _turns_at.items():
            _zpl = "^XA^PW800^LL800" + _placed(
                _command, _field.format(o=_turn)) + "^XZ"
            _doc = zpl_parser.parse_zpl(_zpl)[0]
            _el = _doc.elements[0]
            _saved = _placed(_command, '').replace('^FS', '')
            if _saved + '\n' not in _doc.to_zpl():
                _resaved.append((_command, _turn, _field, _doc.to_zpl()))
            if _moved_ink:
                continue
            _run, _stack = geometry.frame_size(_el)
            # A ^TB in fonts P to V stands on another baseline by ^FT, or
            # turned, than by an upright ^FO
            _lower = (_el.baseline() - _upright.baseline()
                      if '^TB' in _field else 0)
            _x, _y, _w, _h = geometry._turned_rects(
                [(_ink[0], _ink[1] + _lower, *_ink[2:])], _run, _stack,
                _turn)[0]
            _x += _el.x - 400
            _y += _el.y - 400
            _got = [_x, _y, _x + _w, _y + _h]
            if _got != _want:
                _off[_field, _command, _turn] = (_got, _want)
check(f"text, symbols and blocks go where a printer put them "
      f"({len(_placed_text['ink'])} fields, every turn, by ^FO and ^FT)",
      not _off, _off)
check("and each is written back at the point it came from",
      not _resaved, _resaved)

_off = {}
for _field, _commands in _placed_text['pen'].items():
    for _command, _turns_at in _commands.items():
        for _turn, _want in _turns_at.items():
            _doc = zpl_parser.parse_zpl(
                "^XA^PW800^LL800" + _placed(_command, _field.format(o=_turn))
                + "^FT^GB4,4,4^FS^XZ")[0]
            _doc.follow_chains()
            _got = [v - 400 for v in geometry.typeset_point(_doc.elements[1])]
            if _got != _want:
                _off[_field, _command, _turn] = (_got, _want)
check("and the field after one starts where a printer started it",
      not _off, _off)

# ...and after everything else: bar codes, boxes, images and right justified
# blocks (tests/fixtures/pen.json)
_pens = _json.loads((Path(__file__).parent / 'fixtures' / 'pen.json').read_text())
from zplcore import graphic_store
graphic_store.store('R:LZT1.GRF', Image.new('1', (32, 8), 0))
_off, _tried = {}, 0
for _field, _commands in _pens['fields'].items():
    for _command, _turns_at in _commands.items():
        for _turn, _want in _turns_at.items():
            _tried += 1
            _zpl = ("^XA^PW900^LL900" + _placed(_command, _field.format(o=_turn))
                    + "^FS^FT^FR^GB9,9,9^FS^XZ")
            _doc = zpl_parser.parse_zpl(_zpl)[0]
            _doc.follow_chains()
            _x, _y = geometry.typeset_point(_doc.elements[-1])
            _by_fo_qr = '^BQ' in _field and _command.startswith('FO')
            _got = [_x - 400, _y - (0 if _by_fo_qr else 400)]
            # The preview against the same with the point spelled out
            _same = (ZPLRenderer(900, 900).render(_zpl).tobytes()
                     == ZPLRenderer(900, 900).render(
                         _zpl.replace("^FT^FR", f"^FT{_x},{_y}^FR")).tobytes())
            if _got != _want or not _same:
                _off[_field, _command, _turn] = (_got, _want, _same)
graphic_store.delete('R:LZT1.GRF')
check(f"a field after any other starts where a printer started it "
      f"({_tried} of them), in the preview too", not _off, _off)
_dots = '^FO300,120^GFA,32,32,4,' + 'F0' * 32 + '^FS'
_after_dots = [_chained("^XA^FO50,40^A0N,30,30^FDAB^FS" + _between
                        + "^FT^A0N,30,30^FDCD^FS^XZ").elements[-1]
               for _between in ('', _dots)]
check("a ^GF placed by ^FO leaves the pen where it was, as a printer did",
      _after_dots[0].x > 50 and (_after_dots[0].x, _after_dots[0].y)
      == (_after_dots[1].x, _after_dots[1].y),
      [(e.x, e.y) for e in _after_dots])

# Fonts P to V are font 0 at sizes of their own, at each magnification of each
# (tests/fixtures/font0_sizes.json)
_sizes = _json.loads(
    (Path(__file__).parent / 'fixtures' / 'font0_sizes.json').read_text())
_off = [(_code, _times, _char, _want)
        for _code, _by_char in _sizes['advance'].items()
        for _char, _wants in _by_char.items()
        for _times, _want in enumerate(_wants, 1)
        if _want is not None and TextElement(
            0, 0, _char, 1, zpl_fonts.matrix(_code)[1] * _times,
            font_code=_code).printed_width() != _want]
check("a character in fonts P to V is as wide as a printer has it, at every "
      "magnification: all but three of 547, and those by a dot",
      len(_off) == 3 and all(_times >= 4 for _c, _times, _h, _w in _off), _off)
_off = []
for _code in 'PQRSTUV':
    for _times in range(1, 11):
        _h, _w = zpl_fonts.matrix(_code)
        _one, _two = (TextElement(0, 0, _text, _h * _times, _w,
                                  font_code=_code, direction=_way)
                      for _text, _way in (('H', 'H'), ('HH', 'V')))
        _depth = _one.character_layout()[1][1]
        _got = (_one.baseline(), _depth - 1,
                _two.character_layout()[1][1] - _depth)
        _want = tuple(_sizes[_what][_code][_times - 1]
                      for _what in ('foot', 'depth', 'row'))
        if _got != _want:
            _off.append((_code, _times, _got, _want))
check("and stands on its own baseline, in a frame of its own depth, its "
      "columns' rows font 0's height apart", not _off, _off)

def _fixed(code, height, width, block=None, text='HH', **more):
    el = TextElement(50, 50, text, height, width, font_code=code, **more)
    el.block = block
    return el

check("its size is the nearest whole magnification of its matrix each way",
      [_fixed('T', *_hw).cell()[:2] for _hw in
       ((48, 42), (71, 62), (72, 63), (1, 1), (9999, 9999), (48, 84))]
      == [(46, 39), (46, 39), (95, 79), (46, 39), (471, 400), (46, 79)],
      [_fixed('T', *_hw).cell()[:2] for _hw in ((71, 62), (72, 63), (1, 1))])
# ^AP,60 by itself has letters 49 dots high; in a ^FB a printer drew them 34,
# and ten times P each line smaller than the one before
_plain, _wrapped = (_fixed('P', 60, 54, _b).cell()
                    for _b in (None, FieldBlock(400, 2, 0, 'L', 0)))
check("a ^FB in one is font 0's, its lines that size apart, with the letters "
      "rounded to the font's own sizes once more",
      _plain.letters == ((49, 49),) and _wrapped[:2] == (49, 49)
      and _wrapped.baseline is None
      and set(_wrapped.letters) == {(34, 49)}, (_plain, _wrapped))
_shrinks = _fixed('P', 200, 180, FieldBlock(800, 6, 0, 'L', 0)).cell().letters
check("and once more again for every line, until that changes nothing",
      [_h for _h, _w in _shrinks][:6] == [129, 97, 81, 64, 49, 34]
      and [_w for _h, _w in _shrinks][:5] == [146, 130, 114, 98, 81],
      _shrinks)

def _ink_of(zpl, width=832, height=600):
    """The preview's ink, where a printer has solid dots."""
    drawn = ImageOps.invert(ZPLRenderer(width, height, 203).render(
        f"^XA^PW{width}^LL{height}{zpl}^XZ").convert('L'))
    return drawn.point(lambda v: 255 if v > 140 else 0).getbbox()

def _near(got, want):
    return got and all(abs(a - b) <= 2 for a, b in zip(got, want))

# As captured: the extent of each field's ink
_off = [(_zpl, _ink_of(_zpl), _want) for _zpl, _want in (
    ('^FO20,20^APN,60,54^FB780,3,3,L^FDHg HM\\&two^FS', (21, 31, 153, 109)),
    ('^FO20,20^AQN,84,72^FB780,3,3,L^FDHg HM\\&two^FS', (21, 37, 199, 143)),
    ('^FO20,20^AUN,236,106^FB780,3,3,L^FDHg HM\\&two^FS', (22, 57, 291, 371)),
    ('^FO10,10^APN,120,18^FB800,6,0,L^FDHH\\&HH\\&HH\\&HH\\&HH\\&HH^FS',
     (11, 21, 28, 567)),
    ('^FO100,100^AVN,80,71^TBN,71,130^FDH H H^FS', (104, 112, 135, 230)),
    ('^FT100,230^AVN,80,71^TBN,71,130^FDH H H^FS', (104, 100, 135, 230)),
    ) if not _near(_ink_of(_zpl), _want)]
check("the preview draws a block in one as a printer does", not _off, _off)
_off = [(_font, _ink_of(f"^FO150,300{_font}^BY2^BCN,60,Y,N^FDHEH12^FS"), _want)
        for _font, _want in (('^APN,40,36', (150, 300, 330, 391)),
                             ('^APN,60,54', (150, 300, 330, 402)),
                             ('^ATN,48,42', (150, 300, 330, 396)),
                             ('^AVN,80,71', (150, 300, 330, 416)))
        if not _near(_ink_of(
            f"^FO150,300{_font}^BY2^BCN,60,Y,N^FDHEH12^FS"), _want)]
check("and a Code 128's line in one, which is font 0's as a block's are",
      not _off, _off)

# Sizing one: only a whole magnification prints, so that is what is written
check("a width dragged to is the magnification nearest it",
      [_fixed('T', 48, 42).font_width_for(_w) for _w in (10, 48, 70, 75, 142)]
      == [42, 42, 42, 84, 126],
      [_fixed('T', 48, 42).font_width_for(_w) for _w in (10, 48, 70, 75, 142)])
check("and a column's height, by its rows",
      [_fixed('T', 48, 42, direction='V').font_height_for(_h)
       for _h in (40, 86, 135, 176, 263)] == [48, 48, 96, 96, 144],
      [_fixed('T', 48, 42, direction='V').font_height_for(_h)
       for _h in (40, 86, 135, 176, 263)])
check("a height alone gives the width of the same magnification",
      [zpl_fonts.other_size('T', height=_h) for _h in (48, 100, 20)]
      == [(48, 42), (100, 84), (20, 42)]
      and zpl_fonts.other_size('T', width=84) == (96, 84))
_doc = Document()
_doc.set_label_size(812, 400)
_shrunk = _fixed('T', 144, 126, FieldBlock(300, 2, 0, 'L', 0), 'HHHH HHHH HHH')
_doc.elements.append(_shrunk)
_doc.sync_text_width(_shrunk)
check("text shrunk to its block is written at a size that prints",
      _doc.shrink_to_block(_shrunk)
      and (_shrunk.font_height, _shrunk.font_width) == (48, 42),
      (_shrunk.font_height, _shrunk.font_width))

# How a printer broke the text of a block into lines and where each one went
# (tests/fixtures/block_lines.json): long words, runs of spaces, \& and every
# justification, with and without an indent, many of them written at random.
_block_lines = _json.loads(
    (Path(__file__).parent / 'fixtures' / 'block_lines.json').read_text())

def _captured(field):
    """A captured field at 400,400 as the app reads it: its element, and the
    blank font 0 leaves either side of an H."""
    el = zpl_parser.parse_zpl(
        f"^XA^PW800^LL800^FO400,400{field}^FS^XZ")[0].elements[0]
    return el, *_block_lines['margins'].get(
        re.match(r'\^A[^^]*', field)[0], (0, 0))

def _lines_laid(field):
    """[[top, left, right]] of a block's lines, their ink as it was captured;
    None for the right of one that ends in a hyphen, whose glyph is its own
    affair."""
    el, before, after = _captured(field)
    cell = el.cell(None, 203)
    across, _face = textraster.measurer(el.face(None), cell.height,
                                        cell.width, cell.row_gap)
    laid = {}
    for row, (line, ending) in enumerate(textraster.wrap_marked(
            el.text, el.face(None), cell.height, cell.width, el.block,
            cell.row_gap)):
        for piece, x in textraster.placements(line, across, el.block, ending,
                                              cell.row_gap):
            piece = piece.rstrip(' ')
            if piece:
                laid.setdefault(el.block.row_top(cell.height, row), []).append(
                    (x + before, round(x + across(piece)) - after
                     if piece[-1] == 'H' else None))
    return [[top, min(x for x, _end in ends),
             None if any(end is None for _x, end in ends)
             else max(end for _x, end in ends)] for top, ends in laid.items()]

def _spaced(field):
    """The ink of a field with no block, as it was captured."""
    el, before, after = _captured(field)
    places, _size, _ends, across, cell = el.character_layout(None, 203)
    inked = [(x, y, across(piece)) for piece, x, y in places if piece != ' ']
    return [el.x - 400 + min(x for x, _y, _w in inked) + before,
            el.y - 400 + min(y for _x, y, _w in inked),
            el.x - 400 + max(x + w for x, _y, w in inked) - after,
            el.y - 400 + max(y for _x, y, _w in inked)
            + textraster.cell_baseline(cell)]

def _lines_off(got, want):
    return (len(got) != len(want)
            or any(a[:2] != b[:2] or a[2] not in (None, b[2])
                   for a, b in zip(got, want)))

_off = {_field: (_lines_laid(_field), _want)
        for _field, _want in _block_lines['lines'].items()
        if _lines_off(_lines_laid(_field), _want)}
check(f"a block's text breaks into lines where a printer broke it, each where "
      f"it put it ({len(_block_lines['lines'])} blocks)",
      len(_block_lines['lines']) > 500 and not _off,
      (len(_off), dict(list(_off.items())[:5])))
_moved = []
for _body in ('^A0N,30,30^FB400,9,4,L^FDone two \\&three', '^A0N,30,30^FB400,9'
              ',4,C,20^FDone two  three \\&four', '^AFN,26,13^FB319,9,4,L^FDthe'
              '\\&supercalifragilistic', '^ADN,18,10^FB165,9,4,J,30^FDone two '
              'three four  five\\&six', '^A0N,30,30^FPH,4^FB295,9,4,R^FD12345678'
              '90 the  Hello x i  Hello i '):
    _doc = zpl_parser.parse_zpl(f"^XA^PW800^LL800^FO20,20{_body}^FS^XZ")[0]
    _el = _doc.elements[0]
    _cell = _el.cell(None, 203)
    _breaks = [textraster.breaks(_el.text, _el.face(None), _cell.height,
                                 _cell.width, _el.block, _cell.row_gap)]
    _width = _el.block.width
    _doc.hug_block(_el)
    _breaks.append(textraster.breaks(_el.text, _el.face(None), _cell.height,
                                     _cell.width, _el.block, _cell.row_gap))
    if _breaks[0] != _breaks[1] or _el.block.width >= _width:
        _moved.append((_body, _width, _el.block.width, _breaks))
check("a block narrowed to its text still breaks where it did, hyphens and "
      "spaces before a \\& included", not _moved, _moved)
_off = {_field: (_spaced(_field), _want)
        for _field, _want in _block_lines['spaces'].items()
        if any(abs(_a - _b) > 1 for _a, _b in zip(_spaced(_field), _want))}
check("and ^FP's gap follows every character but a space, which goes down a "
      f"column by its width ({len(_block_lines['spaces'])} fields)",
      not _off, _off)

# The frame a field is placed by can start before its characters do, so one
# dragged to the edge may have no ^FO that puts it there. It is written so that
# it prints there all the same.
_off = []
for _body in ('^AFI,26,13^FDHH', '^AFB,26,13^FDHH', '^GSI,48,48^FDA',
              '^GSB,48,48^FDA', '^A0R,30,30^FB100,5^FDHH',
              '^AFI,26,13^FB100,5^FDHH', '^A0I,30,30^FPH,9^FDHH'):
    _doc = zpl_parser.parse_zpl(
        f"^XA^PW800^LL800^FO400,400{_body}^FS^XZ")[0]
    _el = _doc.elements[0]
    _el.x = _el.y = 0
    _zpl = _doc.to_zpl()
    _back = zpl_parser.parse_zpl(_zpl)[0].elements[0]
    if box_of(_back) != box_of(_el) or re.search(r'\^F[OT][^^]*-', _zpl):
        _off.append((_body, box_of(_el), box_of(_back), _zpl))
check("a turned field at the very edge of the label is written where it is",
      not _off, _off)
_grow = zpl_parser.parse_zpl(
    "^XA^PW800^LL800^FO300,300^A0R,30,30^FB60,5^FDHH^FS^XZ")[0]
_el = _grow.elements[0]
_was = _el.x + _el.width
_el.text = 'HH HH HH'
_grow.sync_text_width(_el)
check("a line more in a block turned to R leaves the first one where it was",
      (_el.x + _el.width, _el.width) == (_was, 90)
      and "^FO300,300\n" in _grow.to_zpl(),
      (_was, box_of(_el), _grow.to_zpl()))

# An edit that changes how tall a field is moves the line its ^FT names, so
# the point written has to be found from the field as it is now. Written from
# where the line used to be, the field opened somewhere else than it was left.
_moved = []
for _body in ('^GB50,40,3', '^GC40,3', '^GE50,40,3', '^GD50,40,3',
              '^GFA,8,8,2,F00FF00FF00FFFFF', '^BCN,40,N^FD123',
              *(f'^GS{_t},40,40^FDA' for _t in 'NRIB'),
              *(f'^A0{_t},30,30^FDHello' for _t in 'NRIB'),
              '^AFN,26,13^FDHello', '^A0R,30,30^FB150,2^FDHello there'):
    for _place in ('', ',1'):
        _sized = zpl_parser.parse_zpl(
            f'^XA^PW800^LL800^FT300,300{_place}{_body}^FS^XZ')[0]
        _el = _sized.elements[0]
        _was = box_of(_el)
        geometry.resize_by_handle(_sized, _el, 'br', 60, 60)
        _back = box_of(zpl_parser.parse_zpl(_sized.to_zpl())[0].elements[0])
        if box_of(_el) == _was or _back != box_of(_el):
            _moved.append((_body, _place, _was, box_of(_el), _back))
check("a field placed by ^FT opens where it was left after being resized",
      not _moved, _moved)

_grown = zpl_parser.parse_zpl(
    '^XA^PW800^LL800^FT100,300^A0N,30,30^FDAB^FS^FT^A0N,30,30^FDCD^FS'
    '^FT^A0N,30,30^FDEF^FS^XZ')[0]
_cd = _grown.elements[1]
_cd.font_height = 60
_grown.sync_text_width(_cd)
_grown.follow_chains()
_back = zpl_parser.parse_zpl(_grown.to_zpl())[0]
check("so does one that follows another, and the field after it",
      [box_of(e) for e in _back.elements] == [box_of(e) for e in _grown.elements],
      ([box_of(e) for e in _back.elements],
       [box_of(e) for e in _grown.elements], _grown.to_zpl()))

# The third label, tests/fixtures/ft_turned.zpl, printed from the console on
# the same printer, with tick marks at each ^FT's own coordinates. Measured
# in dots off a 300 ppi scan, registered on its two rules: each field's
# baseline, and the end of its run its ^FT names, at every turn. The run's
# end sits in from the ticks by the glyph's side bearing, as upright.
_label3_src = (FIXTURES / 'ft_turned.zpl').read_text()
_label3 = _chained(_label3_src)
_words = {e.text: e for e in _label3.elements if e.element_type == 'text'}
_label3_ink = ZPLRenderer(812, 1218).render(_label3_src).convert('L').point(
    lambda v: 255 if v < 128 else 0)


def _label3_edges(x0, y0, x1, y1):
    """The preview's ink inside a window clear of the ticks, as absolute
    left, top, right and bottom edges."""
    box = _label3_ink.crop((x0, y0, x1, y1)).getbbox()
    return (x0 + box[0], y0 + box[1], x0 + box[2], y0 + box[3])


# word: (window, (edge, printed) for its baseline, and for the end its ^FT
# names), edges numbered left, top, right, bottom
_label3_printed = {
    'LEFT': ((95, 80, 200, 126), (3, 120.9), (0, 103.6)),
    'TILE': ((95, 245, 140, 340), (0, 100.5), (1, 251.7)),
    'LIFE': ((340, 245, 405, 290), (1, 250.1), (2, 397.6)),
    'FILE': ((610, 280, 655, 345), (2, 650.7), (3, 337.1)),
    'HILT': ((95, 470, 140, 565), (0, 100.3), (3, 559.3)),
    'FELT': ((295, 445, 400, 490), (1, 449.6), (0, 301.7)),
    'HEFT': ((610, 445, 655, 550), (2, 651.1), (1, 450.8)),
    'TELL': ((255, 245, 320, 290), (1, 250.4), None),
    'HELL': ((610, 185, 655, 262), (2, 650.6), None),
}
_off = {}
for _word, (_window, *_marks) in _label3_printed.items():
    _edges = _label3_edges(*_window)
    _off[_word] = [round(_edges[edge] - printed, 1)
                   for edge, printed in filter(None, _marks)]
check("the third label: at N, R, I and B, left and right justified, the "
      "preview puts each baseline and each run's named end within 2 dots of "
      "the print",
      all(abs(miss) <= 2 for misses in _off.values() for miss in misses),
      _off)
# TELL carried on leftward from LIFE and HELL up the label from FILE, each on
# its leader's baseline: the gap between the two words printed 2.7 and 3.4
# dots, and the chain puts each follower's ^FT at its leader's end. The gap is
# the two letters' own side margins, which are the stand-in's
_life, _tell = _words['LIFE'], _words['TELL']
_file, _hell = _words['FILE'], _words['HELL']
_gaps = (_label3_edges(_life.x, 245, 405, 290)[0]
         - _label3_edges(240, 245, _life.x, 290)[2],
         _label3_edges(610, _file.y, 655, 345)[1]
         - _label3_edges(610, 170, 655, _file.y)[3])
check("a line at I is followed leftward along its baseline, and one at B up "
      "the label, as printed",
      geometry.typeset_point(_tell) == (_life.x, 250)
      and geometry.typeset_point(_hell) == (650, _file.y)
      and abs(_gaps[0] - 2.7) <= 2 and abs(_gaps[1] - 3.4) <= 2,
      (geometry.typeset_point(_tell), geometry.typeset_point(_hell), _gaps))
_label3_zpl = _label3.to_zpl()
check("and the third label saves its two bare ^FTs bare",
      _label3_zpl.count("^FT\n") == 2
      and _chained(_label3_zpl).to_zpl() == _label3_zpl,
      _label3_zpl.replace('\n', ' '))

# The fourth label, tests/fixtures/gs_turned_sizes.zpl, printed from the
# console on the same printer: the ^GS cases no print had settled, with the
# third label's two rules and tick marks at each turned ^FT's coordinates.
# The UL mark throughout, since it fills its whole cell. Measured in dots off
# a 300 ppi scan, registered on the rules, each tick within a dot of where
# the file put it:
# - a ^GS turned by its own o and placed by ^FT turned its frame about the
#   point, as text does - its cell from x = 249.6 and y = 149.6 down at R,
#   hanging below the line at I and standing left of it at B - where keeping
#   the offset down the label had drawn each 48 dots away;
# - the X after each, placed by a bare ^FT, carried on along the symbol's
#   run, past its cell and the gap after it;
# - a 0 in ^GS is a size left out, as ^A's is: ^GSN,0,48 and ^GSN,48,0 printed
#   as ^GSN,48,48 beside them, and ^GSN,0,0 as ^CF0,72,72's 72;
# - ^FT stands the magnified cell on its line, not h: ^GSN,40, ,30 and ,60
#   each printed level with ^GSN,48, ,24 and ,72.
_gs4_src = (FIXTURES / 'gs_turned_sizes.zpl').read_text()
_gs4 = _chained(_gs4_src)
_gs4_ink = ZPLRenderer(812, 1218).render(_gs4_src).convert('L').point(
    lambda v: 255 if v < 128 else 0)
# what: (a window clear of the ticks and the rest, the printed left, top,
# right and bottom edges)
_gs4_printed = {
    'N': ((75, 95, 129, 155), (79.8, 103.1, 127.3, 151.0)),
    'X after N': ((130, 95, 170, 155), (132.1, 120.2, 152.4, 150.3)),
    'R': ((245, 140, 305, 200), (249.6, 149.6, 297.8, 198.1)),
    'X after R': ((245, 200, 305, 240), (249.6, 202.9, 280.1, 222.8)),
    'I': ((470, 190, 575, 255), (473.0, 199.5, 521.2, 248.0)),
    'X after I': ((430, 190, 470, 240), (447.9, 199.5, 468.2, 230.3)),
    'B': ((645, 200, 705, 255), (653.6, 202.9, 701.9, 250.8)),
    'X after B': ((660, 160, 712, 199), (670.6, 177.6, 700.5, 197.5)),
    '^GSN,0,48': ((50, 330, 120, 420), (59.4, 340.3, 107.6, 388.2)),
    '^GSN,48,0': ((250, 330, 320, 420), (259.7, 340.3, 308.0, 388.2)),
    '^GSN,0,0': ((450, 330, 545, 420), (460.1, 339.6, 532.8, 412.1)),
    '^FT^GSN,40': ((50, 480, 120, 570), (60.1, 513.3, 107.6, 561.1)),
    '^FT^GSN,30': ((250, 480, 300, 570), (260.4, 536.5, 284.2, 561.1)),
    '^FT^GSN,60': ((390, 470, 485, 570), (400.3, 488.6, 472.3, 560.4)),
}
_gs4_off = {}
for _what, ((_x0, _y0, _x1, _y1), _edges) in _gs4_printed.items():
    _box = _gs4_ink.crop((_x0, _y0, _x1, _y1)).getbbox()
    if _box is None:            # drawn somewhere else entirely
        _gs4_off[_what] = [float('inf')]
        continue
    _drawn = (_x0 + _box[0], _y0 + _box[1], _x0 + _box[2], _y0 + _box[3])
    _gs4_off[_what] = [round(d - e, 1) for d, e in zip(_drawn, _edges)]
check("the fourth label: turned ^FT symbols, the fields after them, 0 sizes "
      "and ^FT heights between cells, the preview puts every edge within 2 "
      "dots of the print",
      all(abs(miss) <= 2 for misses in _gs4_off.values() for miss in misses),
      _gs4_off)
_gs4_marks = [e for e in _gs4.elements if e.element_type == 'graphic_symbol']
_gs4_after = [e for e in _gs4.elements if e.element_type == 'text']
check("and the canvas turns an ^FT symbol's frame about its point, as text's",
      [box_of(e) for e in _gs4_marks[:4]]
      == [(80, 103, 48, 48), (250, 150, 48, 48), (473, 200, 48, 48),
          (653, 203, 48, 48)],
      [box_of(e) for e in _gs4_marks[:4]])
check("and strings each bare ^FT after one 52 dots on along its run",
      [geometry.typeset_point(e) for e in _gs4_after]
      == [(132, 150), (250, 202), (468, 200), (700, 198)],
      [geometry.typeset_point(e) for e in _gs4_after])
check("and reads ^GS's 0 as a size left out, as ^A's",
      [(e.font_height, e.font_width) for e in _gs4_marks[4:10:2]]
      == [(48, 48), (48, 48), (72, 72)],
      [(e.font_height, e.font_width) for e in _gs4_marks[4:10:2]])
_gs4_zpl = _gs4.to_zpl()
check("and the fourth label saves its four bare ^FTs bare",
      _gs4_zpl.count("^FT\n") == 4
      and _chained(_gs4_zpl).to_zpl() == _gs4_zpl,
      _gs4_zpl.replace('\n', ' '))
# Not printed, and not printable on the 203 dpi printer these labels go to:
# at 300 dpi GS is taken to keep its 24 dot cell, as fonts A-D, F and G do.
_gs_300 = ZPLRenderer(400, 300, dpi=300).render(
    "^XA^FO50,50^GSN,48,48^FDD^FS^XZ").convert('L').point(
    lambda v: 255 if v < 128 else 0).getbbox()
check("not printed: at 300 dpi a ^GSN,48,48 UL is still a 48 dot cell",
      _gs_300 == (50, 50, 98, 98), _gs_300)

# One coordinate left out follows on that axis alone
_axes = _chained("^XA^FT10,200^A0N,30,30^FDAB^FS^FT,300^A0N,30,30^FDCD^FS"
                 "^FT500^A0N,30,30^FDEF^FS^FT,,1^A0N,30,30^FDGH^FS^XZ")
_ab, _cd, _ef, _gh = _axes.elements
check("^FT,300 follows across, on the baseline it gave",
      geometry.typeset_point(_cd) == (_ab.x + _ab.width, 300),
      geometry.typeset_point(_cd))
check("^FT500 stands where it said, on the baseline before it",
      geometry.typeset_point(_ef) == (500, 300), geometry.typeset_point(_ef))
check("^FT,,1 follows, right justified from the end of the one before",
      _gh.justify == 1 and _gh.x + _gh.width == _ef.x + _ef.width
      and geometry.typeset_point(_gh) == (_ef.x + _ef.width, 300),
      (_gh.justify, geometry.typeset_point(_gh)))
_axes_zpl = _axes.to_zpl()
check("each written back leaving out what it left out",
      all(f"{given}\n" in _axes_zpl
          for given in ("^FT10,200", "^FT,300", "^FT500", "^FT,,1")),
      _axes_zpl.replace('\n', ' '))

_bare = _chained("^XA^FT20,100^A0N,30,30^FDAB^FS^FT^A0N,30,30^FDCD^FS"
                 "^A0N,30,30^FDEF^FS^XZ")
check("a field with no origin after one that follows follows too",
      all(at == end for at, end in _ends(_bare.elements))
      and _bare.to_zpl().count("^FT\n") == 2, _ends(_bare.elements))

_home = _chained("^XA^LH30,40^FT^A0N,30,30^FDAB^FS^XZ")
_home_zpl = _home.to_zpl()
check("a first field that follows nothing is at the label's own corner, "
      "whatever ^LH says, as a printer had it",
      geometry.typeset_point(_home.elements[0]) == (0, 0)
      and "^LH30,40\n" in _home_zpl and "^FT\n" in _home_zpl,
      (geometry.typeset_point(_home.elements[0]), _home_zpl.replace('\n', ' ')))
check("and a save does not pull the home up over its box",
      _chained(_home_zpl).to_zpl() == _home_zpl)

# A file whose Summer is hidden: the printer is never sent it, so Clearance
# follows the ™ in front of it
_blob = base64.b64encode(b"^FT\n^A0N,30,20\n^FDSummer ^FS\n").decode()
_hidden = _chained(CHAIN.replace("^FT^A0N,30,20^FDSummer ^FS\n",
                                 f"^FXDESIGNER_NOPRINT:{_blob}\n"))
check("a hidden field is not followed: the printer is never sent it",
      not _hidden.elements[2].print_enabled
      and geometry.typeset_point(_hidden.elements[3])
      == (_hidden.elements[1].x + _pen(_hidden.elements[1]), 200),
      geometry.typeset_point(_hidden.elements[3]))

# Editing and moving
_edit = _chained()
_edit.elements[0].text = "ACME CORPORATION "
_edit.sync_text_width(_edit.elements[0])
_edit.follow_chains()
check("lengthening a field moves the ones strung after it",
      all(at == end for at, end in _ends(_edit.elements))
      and geometry.typeset_point(_edit.elements[1])[0]
      > geometry.typeset_point(_links[1])[0],
      _ends(_edit.elements))
check("which are still written following it",
      _edit.to_zpl().count("^FT\n") == 4)

_moved = _chained()
_summer = _moved.elements[2]
_was = geometry.typeset_point(_summer)
geometry.move_element(_moved, _summer, 5, 0)
_moved.follow_chains()
check("a follower moved on its own stays where it was put",
      geometry.typeset_point(_summer) == (_was[0] + 5, 200),
      geometry.typeset_point(_summer))
check("written there across, its baseline still following",
      f"^FT{_was[0] + 5}\n" in _moved.to_zpl(),
      _moved.to_zpl().replace('\n', ' '))
check("and the fields after it follow it to its new place",
      all(at == end for at, end in _ends(_moved.elements[2:])),
      _ends(_moved.elements[2:]))
_moved.elements[0].text = "ACME CORPORATION "
_moved.sync_text_width(_moved.elements[0])
_moved.follow_chains()
check("it no longer moves with the field before it, across",
      geometry.typeset_point(_summer)[0] == _was[0] + 5,
      geometry.typeset_point(_summer))
geometry.move_element(_moved, _summer, 0, 5)
_moved.follow_chains()
check("moved down as well, it is written with both coordinates",
      f"^FT{_was[0] + 5},205\n" in _moved.to_zpl(),
      _moved.to_zpl().replace('\n', ' '))

# A follower follows one field, not whichever comes before it. Once that one
# stops coming right before it, following the new one would move it - and
# after a first field brought to front, deleted or hidden, the rest went to
# the label's corner, above the top edge.
def _stays_put(doc, before):
    """Whether every field is still where it was, and the one that lost its
    leader is written there."""
    return ([geometry.typeset_point(e) for e in doc.elements if e in before]
            == [before[e] for e in doc.elements if e in before])


for _edit_name, _edit in (
        ("brought to front", lambda d: (d.select(d.elements[0]),
                                        d.bring_to_front())),
        ("deleted", lambda d: (d.select(d.elements[0]), d.remove_selected())),
        ("hidden", lambda d: setattr(d.elements[0], 'print_enabled', False))):
    _lost = _chained()
    _points = {e: geometry.typeset_point(e) for e in _lost.elements}
    _tm = _lost.elements[1]
    _before_edit = _lost.snapshot()
    _edit(_lost)
    _lost_zpl = _lost.to_zpl()
    check(f"the field the others follow {_edit_name}, none of them moves",
          _stays_put(_lost, _points),
          [(getattr(e, 'text', '?'), geometry.typeset_point(e))
           for e in _lost.elements])
    check(f"and the one it led is written where it is, the rest still following",
          _tm.follows is None and "^FT63,200\n" in _lost_zpl
          and _lost_zpl.count("^FT\n") == 3, _lost_zpl.replace('\n', ' '))
    _lost.restore(_before_edit)
    _lost.follow_chains()
    check(f"and an undo puts the chain back",
          _lost.to_zpl() == _chain_zpl, _lost.to_zpl().replace('\n', ' '))

_between = _chained()
_wedge = _between.add_frame_element()
_between.elements.insert(1, _between.elements.pop())
_between_zpl = _between.to_zpl()
check("a field put between a follower and its leader leaves it where it is",
      _between.elements[2].follows is None and "^FT63,200\n" in _between_zpl
      and _between_zpl.count("^FT\n") == 3, _between_zpl.replace('\n', ' '))

_dragged = _chained()
geometry.move_selection(_dragged, _dragged.elements, 30, 40)
_dragged_zpl = _dragged.to_zpl()
check("dragged along with the field before it, a follower goes on following",
      _dragged_zpl.count("^FT\n") == 4 and "^FT40,240\n" in _dragged_zpl,
      _dragged_zpl.replace('\n', ' '))

_scaled_chain = _chained()
_scaled_chain.rescale(1.5)
_scaled_zpl = _scaled_chain.to_zpl()
check("a rescale keeps the chain, on the scaled baseline",
      _scaled_zpl.count("^FT\n") == 4 and "^FT15,300\n" in _scaled_zpl
      and all(at == end for at, end in _ends(_scaled_chain.elements)),
      (_scaled_zpl.replace('\n', ' '), _ends(_scaled_chain.elements)))

_pinned_then_scaled = _chained()
_was = geometry.typeset_point(_pinned_then_scaled.elements[2])
geometry.move_element(_pinned_then_scaled, _pinned_then_scaled.elements[2],
                      5, 0)
_pinned_then_scaled.rescale(1.5)
check("one moved off the chain before a rescale is scaled where it was put",
      f"^FT{round((_was[0] + 5) * 1.5)}\n" in _pinned_then_scaled.to_zpl(),
      _pinned_then_scaled.to_zpl().replace('\n', ' '))

_undone = _chained()
_before_edit = _undone.snapshot()
_undone.elements[0].text = "ACME CORPORATION "
_undone.sync_text_width(_undone.elements[0])
_undone.follow_chains()
_undone.restore(_before_edit)
_undone.follow_chains()
check("an undo puts the followers back after the field as it was",
      [(e.x, e.y) for e in _undone.elements] == [(e.x, e.y) for e in _links]
      and _undone.to_zpl() == _chain_zpl)

_copied = _chained()
_copied.select(_copied.elements[3])
_shown = geometry.typeset_point(_copied.elements[3])
check("a copy of a follower is written where it is shown",
      f"^FT{_shown[0]},{_shown[1]}\n" in _copied.copy_zpl(),
      _copied.copy_zpl().replace('\n', ' '))
_copied.duplicate_selected()
check("and so is a duplicate, while the original goes on following",
      _copied.elements[-1].follows is None
      and _copied.to_zpl().count("^FT\n") == 4)
_copied.select(_copied.elements[0])
_copied.duplicate_selected()
_copied.select(_copied.elements[0])
_copied.remove_selected()
_copied.follow_chains()
check("a copy of the field the others follow is not that field to them",
      _copied.elements[0].follows is None
      and _copied.to_zpl().count("^FT\n") == 3,
      _copied.to_zpl().replace('\n', ' '))

# The canvas catches a follower up as it paints, whatever edited the field
# before it
_painted_chain = _chained()
_chain_canvas = qt_canvas.DesignCanvas(_painted_chain)
_chain_canvas.set_view_size(812, 1218)
_chain_canvas.set_zoom(1.0)
_painted_chain.elements[0].text = "ACME CORPORATION "
_painted_chain.sync_text_width(_painted_chain.elements[0])
_chain_target = QImage(812, 1218, QImage.Format_ARGB32)
_chain_canvas.render(_chain_target)
check("the Qt canvas strings the followers along as it paints",
      all(at == end for at, end in _ends(_painted_chain.elements)),
      _ends(_painted_chain.elements))

# --- a symbology this designer cannot draw is not text ----------------------

# ^B3, ^BE and ^BQ are no longer in this list - they draw for real now, checked
# below - and nor is ^GS, the symbol font, which is an element of its own now
# (see "^GS, the graphic symbol"), and nor are ^BD, MaxiCode (see "^BD, UPS
# MaxiCode"), or ^BF, MicroPDF417. ^B4 Code 49 still does not, and ^BW is no
# ZPL command at all - a ^B the printer has never heard of must not become
# text either.
for symbology, source in (("^B4", "^B4N,6,200^FDdata^FS"),
                          ("^BW", "^BWN,8,3^FDdata^FS")):
    page = f"^XA^PW812^LL1218^FO50,50{source}^XZ"
    read = zpl_parser.parse_zpl(page)[0]
    check(f"{symbology} is dropped, not turned into text",
          not read.elements, [e.element_type for e in read.elements])
    check(f"and {symbology} is named as a command a save would drop",
          symbology in workflow.unsupported_commands(page),
          workflow.unsupported_commands(page))

check("the preview draws nothing for one still unsupported either",
      _preview_ink("^XA^PW400^LL300^FO50,50^B4N,6,200^FDdata^FS^XZ",
                   400, 300) is None,
      _preview_ink("^XA^PW400^LL300^FO50,50^B4N,6,200^FDdata^FS^XZ", 400, 300))

check("the preview draws a MicroPDF417 for real, where the canvas does",
      _preview_ink("^XA^PW400^LL400^FO50,50^BY2^BFN,4,33^FDHELLO^FS^XZ",
                   400, 400) == (50, 50, 99 * 2, 4 * 4),
      _preview_ink("^XA^PW400^LL400^FO50,50^BY2^BFN,4,33^FDHELLO^FS^XZ",
                   400, 400))

check("the preview draws a QR code for real, at the magnification the command gives",
      _preview_ink("^XA^PW400^LL400^FO50,50^BQ,2,4^FDMM,AAC-42^FS^XZ", 400, 400)
      == (50, 50 + 9, 21 * 4, 21 * 4),
      _preview_ink("^XA^PW400^LL400^FO50,50^BQ,2,4^FDMM,AAC-42^FS^XZ", 400, 400))

check("but the preview draws ^B3 for real, the same as the canvas would",
      _preview_ink("^XA^PW400^LL300^FO50,50^B3N,N,60,Y,N^FD123ABC^FS^XZ",
                   400, 300) is not None,
      _preview_ink("^XA^PW400^LL300^FO50,50^B3N,N,60,Y,N^FD123ABC^FS^XZ", 400, 300))

check("a ^BC is still a barcode",
      [e.element_type for e in zpl_parser.parse_zpl(
          "^XA^PW812^LL1218^FO50,50^BY3^BCN,100^FD12345^FS^XZ")[0].elements]
      == ['barcode'])

# --- ^GF in the encodings real labels carry ---------------------------------

from zplcore import graphics as zpl_graphics

def _run_length(raw, bytes_per_row):
    """ZPL ASCII run-length, so the decoder is fed data it has to match."""
    out = []
    for start in range(0, len(raw), bytes_per_row):
        digits = raw[start:start + bytes_per_row].hex().upper()
        row, i = [], 0
        while i < len(digits):
            char, run = digits[i], 1
            while i + run < len(digits) and digits[i + run] == char:
                run += 1
            left = run
            while left >= 20:
                take = min(400, left - left % 20)
                row.append('ghijklmnopqrstuvwxyz'[take // 20 - 1])
                left -= take
            if left:
                row.append('GHIJKLMNOPQRSTUVWXY'[left - 1])
            row.append(char)
            i += run
        out.append(''.join(row))
    return ''.join(out)

# Ground truth: the logo this designer itself wrote into a fixture, whose
# correct bytes are known without reading a word of the compression format.
_logo = re.search(r'\^GFA,(\d+),(\d+),(\d+),([0-9A-Fa-f]+)',
                  open(FIXTURES / 'sample_203dpi.zpl').read())
GF_TOTAL, GF_BPR = int(_logo.group(1)), int(_logo.group(3))
GF_TRUTH = bytes.fromhex(_logo.group(4))

GF_FORMS = {
    'plain hex': _logo.group(4),
    ':Z64:': ':Z64:' + base64.b64encode(zlib.compress(GF_TRUTH)).decode() + ':ABCD',
    ':B64:': ':B64:' + base64.b64encode(GF_TRUTH).decode() + ':ABCD',
    'run-length': _run_length(GF_TRUTH, GF_BPR),
}
for name, data in GF_FORMS.items():
    decoded = zpl_graphics.decode(f"A,{GF_TOTAL},{GF_TOTAL},{GF_BPR},{data}")
    check(f"^GF as {name} decodes to the very same bitmap",
          decoded is not None and decoded[0] == GF_TRUTH,
          f"{len(decoded[0]) if decoded else None} vs {len(GF_TRUTH)} bytes")
    page = (f"^XA^PW812^LL1218^FO50,50"
            f"^GFA,{GF_TOTAL},{GF_TOTAL},{GF_BPR},{data}^FS^XZ")
    read = zpl_parser.parse_zpl(page)[0]
    check(f"and opens as one image, {name}",
          [(e.element_type, e.width, e.height) for e in read.elements]
          == [('image', GF_BPR * 8, len(GF_TRUTH) // GF_BPR)],
          [(e.element_type, e.width, e.height) for e in read.elements])

check(":Z64: is worth using: it is far shorter than the hex",
      len(GF_FORMS[':Z64:']) < len(GF_FORMS['plain hex']) / 4,
      f"{len(GF_FORMS[':Z64:'])} vs {len(GF_FORMS['plain hex'])} characters")

# the run-length table, case by case, so it can be read against the manual
for source, width, expected in (("MF", 4, "FFFFFFF0"),
                                ("hKF", 32, "F" * 45 + "0" * 19),
                                ("FF,", 4, "FF000000"),
                                ("00!", 4, "00FFFFFF"),
                                ("FF00FF00:", 4, "FF00FF00FF00FF00")):
    got = zpl_graphics.decode_data(source, width)
    check(f"run-length {source!r} expands to {expected}",
          got is not None and got.hex().upper() == expected,
          got.hex().upper() if got else None)
check("a repeat with no row above it is not decodable",
      zpl_graphics.decode_data(":FF", 4) is None)
check("a character that is not hex is not decodable",
      zpl_graphics.decode_data("FF@0", 4) is None)

# what cannot be read is named, rather than leaving the label short an image
for name, params in (('^GFB', "B,40,40,4,binary"),
                     ('^GFC', "C,40,40,4,binary"),
                     ('^GFA', "A,40,40,4,:Z64:####:AB"),
                     ('^GFA', "A,40,40,4,:B64:not base64 at all:AB")):
    page = f"^XA^PW812^LL1218^FO50,50^GF{params}^FS^XZ"
    check(f"{name} is named when it cannot be read: {params[:14]}",
          workflow.unsupported_commands(page) == [name],
          workflow.unsupported_commands(page))
check("a ^GF that can be read is not named",
      workflow.unsupported_commands(
          f"^XA^FO1,1^GFA,{GF_TOTAL},{GF_TOTAL},{GF_BPR},{GF_FORMS[':Z64:']}^FS^XZ") == [])

# the preview draws the same ink for every encoding, not just the one we write
_gf_ink = {}
for name, data in GF_FORMS.items():
    _gf_ink[name] = _preview_ink(
        f"^XA^PW400^LL300^FO10,10^GFA,{GF_TOTAL},{GF_TOTAL},{GF_BPR},{data}^FS^XZ",
        400, 300)
check("the preview draws every encoding the same",
      len(set(map(str, _gf_ink.values()))) == 1 and _gf_ink['plain hex'] is not None,
      _gf_ink)

# --- ^BY is a default, and it applies across fields -------------------------
# "It stays in effect until another ^BY command is encountered" - ZPL manual
# p142, where ^BYw,r,h is also defined. The parser read it only inside an open
# field and only its first parameter, so a ^BY at the top of a format - the
# manual's own placement, and what most generators emit - was dropped outright.
# Nothing was said either, because ^BY is listed in workflow.MODELLED.

def _saved(zpl):
    """The commands a load-then-save leaves, minus the frame every file has."""
    out = zpl_parser.parse_zpl(zpl)[0].to_zpl().split('\n')
    return ' '.join(l for l in out if l.strip() and not l.startswith('^FX')
                    and l not in ('^XA', '^XZ', '^PW812', '^LL1218'))

check("a ^BY inside the field still works",
      '^BY3' in _saved("^XA^FO50,50^BY3^BCN,100^FD123^FS^XZ"),
      _saved("^XA^FO50,50^BY3^BCN,100^FD123^FS^XZ"))

# The case that was silently wrong: the barcode printed at half the width.
leading = _saved("^XA^BY4^FO50,50^BCN,100^FD123456^FS^XZ")
check("a ^BY before the first ^FO is not dropped", '^BY4' in leading, leading)
before = zpl_parser.parse_zpl("^XA^BY4^FO50,50^BCN,100^FD123456^FS^XZ")[0].elements[0]
inside = zpl_parser.parse_zpl("^XA^FO50,50^BY4^BCN,100^FD123456^FS^XZ")[0].elements[0]
check("and the two spellings print the same width",
      before.printed_width() == inside.printed_width() == 404,
      (before.printed_width(), inside.printed_width()))

two = _saved("^XA^BY4^FO50,50^BCN,100^FD1^FS^FO50,300^BCN,100^FD2^FS^XZ")
check("one ^BY reaches every barcode after it", two.count('^BY4') == 2, two)
carried = _saved("^XA^FO50,50^BY4^BCN,100^FD1^FS^FO50,300^BCN,100^FD2^FS^XZ")
check("including from inside an earlier field", carried.count('^BY4') == 2, carried)
overridden = _saved("^XA^BY4^FO50,50^BCN,100^FD1^FS^BY2^FO50,300^BCN,100^FD2^FS^XZ")
check("and a later ^BY changes only what follows it",
      overridden.count('^BY4') == 1 and overridden.count('^BY2') == 1, overridden)

# ^BY's third parameter is the height a ^BC that gives none inherits
check("^BY's h supplies a ^BC with no height of its own",
      '^BCN,150' in _saved("^XA^FO50,50^BY3,3.0,150^BCN^FD12345^FS^XZ"),
      _saved("^XA^FO50,50^BY3,3.0,150^BCN^FD12345^FS^XZ"))
check("a ^BC's own height still wins over it",
      '^BCN,80' in _saved("^XA^BY3,3.0,150^FO50,50^BCN,80^FD12345^FS^XZ"),
      _saved("^XA^BY3,3.0,150^FO50,50^BCN,80^FD12345^FS^XZ"))
check("and with no ^BY anywhere the designer's own height is used",
      f"^BCN,{zpl_parser.DESIGNER_BAR_HEIGHT}" in _saved("^XA^FO50,50^BCN^FD1^FS^XZ"),
      _saved("^XA^FO50,50^BCN^FD1^FS^XZ"))

# Each parameter is optional and keeps its previous value, the ^CF rule
kept = _saved("^XA^BY2,2.5,150^FO50,50^BY3^BCN^FD1^FS^XZ")
check("a bare ^BY3 keeps the ratio and height already set",
      '^BY3,2.5' in kept and '^BCN,150' in kept, kept)

# The ratio has no effect on a fixed-ratio symbology, so it is carried, not
# modelled - but carried means a save does not quietly drop it.
check("a ratio a file gave comes back",
      '^BY2,2.5' in _saved("^XA^FO50,50^BY2,2.5^BCN,80^FD1^FS^XZ"),
      _saved("^XA^FO50,50^BY2,2.5^BCN,80^FD1^FS^XZ"))
check("and the default ratio is trimmed, so existing files do not move",
      _saved("^XA^FO50,50^BY2,3.0^BCN,80^FD1^FS^XZ").count('^BY2 ') == 1,
      _saved("^XA^FO50,50^BY2,3.0^BCN,80^FD1^FS^XZ"))

# The fixture: ^BY at the top, two barcodes, neither giving a height.
shared = (FIXTURES / 'shared_barcode.zpl').read_text()
bars = zpl_parser.parse_zpl(shared)[0].elements
check("the fixture's two barcodes both inherit the leading ^BY",
      len(bars) == 2 and all(b.module_width == 3 and b.bar_height == 120
                             and abs(b.ratio - 2.5) < 1e-9 for b in bars),
      [(b.module_width, b.bar_height, b.ratio) for b in bars])
check("which is 402 dots wide, not the 268 a dropped ^BY drew",
      bars[0].printed_width() == 402, bars[0].printed_width())
check("and nothing in it is reported as unsupported",
      workflow.unsupported_commands(shared) == [],
      workflow.unsupported_commands(shared))

# The preview has to agree, or the canvas and the printer part company
ink = _preview_ink(shared.replace('^PW406', '^PW500').replace('^LL406', '^LL500'),
                   500, 500)
check("the preview draws the inherited width too",
      ink is not None and ink[2] >= 400, ink)


def _qr_modules():
    """A ^BQ's magnification is ^BY's module width from there on, and stops at
    10. Each row is what a ZT410 drew for the last field: the module width,
    and how far it runs from its ^FO."""
    code = '^FO20,600^BCN,60,N^FDA^FS'
    off = []
    for zpl, module, run in (
            ('^FO20,20^BQN,2,6^FDQA,A^FS' + code, 6, 276),
            ('^FO20,20^BQN,2,3^FDQA,A^FS' + code, 3, 138),
            ('^FO20,20^BQN,2,6^FS' + code, 6, 276),
            ('^BY3^FO20,20^BQN,2,6^FDQA,A^FS' + code, 6, 276),
            ('^BY3^FO20,20^BQN,2^FDQA,A^FS' + code, 2, 92),
            ('^BY4^FO20,20^BQN,2,0^FS' + code, 2, 92),
            ('^BY4^FO20,20^BQN,2,x^FS' + code, 2, 92),
            ('^FO20,20^BQN,2,20^FS' + code, 10, 460),
            ('^FO20,20^BQN,2,6^FDQA,A^FS^BY3' + code, 3, 138),
            ('^FO20,20^BQN,2,6^FDQA,A^FS^BY,3' + code, 6, 276),
            ('^BY3^FO20,600^BQN,2,6^BCN,60,N^FDA^FS', 6, 276),
            # nothing but the width, and nothing but a ^BQ
            ('^BY2,2^FO20,20^BQN,2,3^FDQA,A^FS'
             '^FO20,600^B3N,N,60,N^FDA^FS', 3, 114),
            ('^BY3^FO20,20^BXN,6,200^FDA^FS' + code, 3, 138),
            ('^BY3^FO20,20^B0N,6^FDA^FS' + code, 3, 138),
            # the code itself, and the two others with a size of their own
            ('^BY4^FO20,600^BQN,2^FDQA,A^FS', 2, 42),
            ('^FO20,600^BQN,2,11^FDQA,A^FS', 10, 210),
            ('^FO20,600^BQN,2,200^FDQA,A^FS', 10, 210),
            ('^FO20,600^B0N,30^FDA^FS', 10, 150),
            ('^FO20,600^BXN,30,200^FDA^FS', 30, 300)):
        zpl = f'^XA^PW812^LL1218{zpl}^XZ'
        document = zpl_parser.parse_zpl(zpl)[0]
        last = document.elements[-1]
        ink = ZPLRenderer(812, 1218).render(
            zpl.replace('^FO20,20^', '^FO20,2000^')).convert('L').point(
                lambda v: 255 * (v < 128)).getbbox()
        saved = zpl_parser.parse_zpl(document.to_zpl())[0].elements[-1]
        got = (last.module_width, last.width, ink and ink[2] - ink[0],
               saved.module_width)
        if got != (module, run, run, module):
            off.append((zpl, got, (module, run)))
    return off


_qr_off = _qr_modules()
check("a QR code's magnification is the module width of the bar codes after "
      "it, and no more than 10, as a ZT410 draws them",
      _qr_off == [], _qr_off[:3])


def _qr_largest():
    """A drag, a resize with others and a change of resolution stop a QR code
    where a printer does, and leave the rest alone."""
    got = []
    for command in ('^BQN,2,8^FDQA,A', '^B0N,8^FDA', '^BXN,8,200^FDA'):
        zpl = f'^XA^PW812^LL1218^FO20,20{command}^FS^XZ'
        dragged = zpl_parser.parse_zpl(zpl)[0]
        dragged.select(dragged.elements[0])
        geometry.resize_by_handle(dragged, dragged.resize_target(), 'br',
                                  400, 400)
        rescaled = zpl_parser.parse_zpl(zpl)[0]
        rescaled.rescale(600 / 203)
        got.append((dragged.elements[0].module_width,
                    rescaled.elements[0].module_width))
    return got


check("dragging or rescaling a QR code or an Aztec code stops at 10 dots a "
      "module, and a Data Matrix goes on",
      _qr_largest()[:2] == [(10, 10)] * 2 and min(_qr_largest()[2]) > 20,
      _qr_largest())


def _module_rows():
    """Where the Module Width row stops: one element's, then with another."""
    bars, code, matrix = (
        BarcodeElement(0, 0, 60, '1', symbology=name)
        for name in ('code128', 'qr', 'datamatrix'))
    row = _lim_rows['module_width']
    return [row.limits(None, chosen)[1]
            for chosen in ([bars], [matrix], [code], [bars, code])]


check("the row for it stops there too, with one chosen or several",
      _module_rows() == [100, 100, 10, 10], _module_rows())
_qr_form = qt_dialogs.barcode_form(
    zpl_parser.parse_zpl('^XA^FO20,20^BXN,30,200^FDA^FS^XZ')[0].elements[0])
_qr_spin = _qr_form.body.findChild(_QSpinBox, 'module_width')
_qr_seen = [(_qr_spin.value(), _qr_spin.maximum())]
_qr_kind = next(c for c in _qr_form.body.findChildren(_QComboBox)
                if c.findData('qr') >= 0)
_qr_kind.setCurrentIndex(_qr_kind.findData('qr'))
_qr_seen.append((_qr_spin.value(), _qr_spin.maximum()))
check("Qt: a 30 dot Data Matrix opens at 30, and made a QR code goes to 10",
      _qr_seen == [(30, 100), (10, 10)], _qr_seen)



# --- stored formats: ^FN as a real variable field ---------------------------
# A ^DF template is a normal design whose variable fields carry ^FN instead of
# ^FD. Those fields used to vanish, and a ^FN barcode field was handed the
# string "123456789" by a fallback meant for newly created barcodes - so the
# designer invented label content and wrote it to disk.

from zplcore import fields as zpl_fields

# The manual's canonical example, p51, kept verbatim: it is ground truth for
# what a stored format is, published rather than inferred.
_stored = (FIXTURES / 'stored_format.zpl').read_text()
_doc = zpl_parser.parse_zpl(_stored)[0]
check("a ^DF names the format the file describes",
      _doc.stored_format == 'R:SAMPLE.GRF', _doc.stored_format)
check("the manual's template opens as all fourteen of its fields",
      len(_doc.elements) == 14, len(_doc.elements))
check("and its five ^FN fields - one of them a ^B3 barcode - are numbered, not dropped",
      [e.field_number for e in _doc.elements
       if getattr(e, 'field_number', None) is not None] == [1, 2, 3, 4, 5],
      [getattr(e, 'field_number', None) for e in _doc.elements])
check("^FN4 is the barcode, Code 39 read straight off the manual's own ^B3",
      [e.element_type for e in _doc.elements if getattr(e, 'field_number', None) == 4]
      == ['barcode'],
      [(e.element_type, e.symbology) for e in _doc.elements
       if getattr(e, 'field_number', None) == 4])
_saved = _doc.to_zpl()
check("every ^FN is written back",
      [l for l in _saved.split('\n') if '^FN' in l]
      == ['^FN1^FS', '^FN2^FS', '^FN3^FS', '^FN4^FS', '^FN5^FS'],
      [l for l in _saved.split('\n') if '^FN' in l])
check("and the ^DF comes straight after the ^XA, as ZPL requires",
      _saved.split('\n')[:2] == ['^XA', '^DFR:SAMPLE.GRF^FS'],
      _saved.split('\n')[:2])

# The defect that mattered most: a value that appears nowhere in the source.
check("no ^FN field is handed an invented value",
      '123456789' not in _saved, 
      [l for l in _saved.split('\n') if '123456789' in l])
_bc = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO50,50^BY3^BCN,100^FN4^FS^XZ")[0].elements[0]
check("a ^FN barcode field is a barcode with no value of its own",
      _bc.element_type == 'barcode' and _bc.barcode_value == ''
      and _bc.field_number == 4,
      (_bc.element_type, _bc.barcode_value, _bc.field_number))

# A recall call is data, not geometry. Opening one used to empty the file.
_recall = (FIXTURES / 'recall_format.zpl').read_text()
_rdoc = zpl_parser.parse_zpl(_recall)[0]
check("an ^XF is recorded", _rdoc.recalls == ['R:SAMPLE.GRF'], _rdoc.recalls)
check("nothing is drawn for it, because the geometry is on the printer",
      not _rdoc.elements, [e.element_type for e in _rdoc.elements])
check("all five of its values are read",
      _rdoc.fields.pairs() == [(1, 'Acme Printing'), (2, '14042'),
                               (3, 'Screw'), (4, '12345678'),
                               (5, 'Macks Fabricating')],
      _rdoc.fields.pairs())
_rsaved = _rdoc.to_zpl()
check("and the whole call is written back rather than emptied",
      '^XFR:SAMPLE.GRF' in _rsaved
      and all(f'^FN{n}^FD' in _rsaved for n in (1, 2, 3, 4, 5)),
      _rsaved)

# ZPL's sharing rule: "the data in that field prints for any other field
# containing the same ^FN value."
_named = (FIXTURES / 'named_fields.zpl').read_text()
_ndoc = zpl_parser.parse_zpl(_named)[0]
_shown = [_ndoc.display_text(e) for e in _ndoc.elements]
check("a field with no value shows the name it gave itself",
      _shown[0] == '\u00abCustomer\u00bb', _shown)
check("one ^FN value reaches every field sharing the number",
      _shown[1] == 'A-1000' and _shown[2] == 'A-1000', _shown)
check("an unnamed, unvalued field still shows its number",
      zpl_fields.FieldTable().display(4) == '\u00abFN4\u00bb',
      zpl_fields.FieldTable().display(4))
check("and none of the four is reported as unsupported",
      workflow.unsupported_commands(_named) == [],
      workflow.unsupported_commands(_named))
check("the prompt round-trips in the quotes that make it a prompt",
      '^FN1"Customer"^FS' in _ndoc.to_zpl(),
      [l for l in _ndoc.to_zpl().split('\n') if '^FN1' in l])

# ZPL has no escape for a prompt (^FH serves field data only), so a ^, ~ or "
# in one is a space from the moment it is set. Written raw, Ship ^ To reopened
# with no name, Ship^To ran ^TO, and Ship "A" To came back as Ship.
_prompt_cases = (('Ship ^ To', 'Ship   To'), ('Ship^To', 'Ship To'),
                 ('Ship "A" To', 'Ship  A  To'), ('a~b', 'a b'))
_prompt_bad = []
for _typed, _kept in _prompt_cases:
    _named_el = TextElement(50, 50, '', field_number=1)
    _named_el.field_prompt = _typed
    _pdoc = Document(); _pdoc.elements.append(_named_el)
    _pzpl = _pdoc.to_zpl()
    _pback = zpl_parser.parse_zpl(_pzpl)[0]
    if (_named_el.field_prompt != _kept
            or [e.field_prompt for e in _pback.elements] != [_kept]
            or f'^FN1"{_kept}"^FS' not in _pzpl
            or '^TO' in [c for c, _ in zpl_parser.tokenise(_pzpl)]):
        _prompt_bad.append((_typed, _named_el.field_prompt, _pzpl))
check("a ^, ~ or \" set in a prompt is a space, which saves and reopens intact",
      not _prompt_bad, _prompt_bad)
check("no prompt stays no prompt, and an empty one empty",
      TextElement(0, 0, '').field_prompt is None
      and TextElement(0, 0, '', field_prompt='').field_prompt == '')

# ^FV is ^FD for a field the printer clears after printing. Its text used to
# disappear entirely, element and all.
_fv = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO50,50^A0N,30,30^FVvariable^FS^XZ")[0].elements
check("^FV no longer loses the field it carries",
      len(_fv) == 1 and _fv[0].text == 'variable',
      [(e.element_type, getattr(e, 'text', None)) for e in _fv])

# And it is written back as ^FV. Saving it as ^FD turned a field the printer
# clears after each label into one that persists, which changes what the
# second label of a run prints - silently, since ^FV is modelled.
def _fv_saved(zpl):
    return zpl_parser.parse_zpl(zpl)[0].to_zpl()

_fvz = _fv_saved("^XA^PW812^LL1218^FO50,50^A0N,30,30^FVvariable^FS^XZ")
check("^FV is written back as ^FV, not ^FD",
      '^FVvariable^FS' in _fvz and '^FD' not in _fvz, _fvz)
_fdz = _fv_saved("^XA^PW812^LL1218^FO50,50^A0N,30,30^FDfixed^FS^XZ")
check("and ^FD is still written as ^FD",
      '^FDfixed^FS' in _fdz and '^FV' not in _fdz, _fdz)
_fvn = _fv_saved('^XA^PW812^LL1218^FO50,50^A0N,30,30^FN1"Lot"^FVabc^FS^XZ')
check("a numbered ^FV field keeps ^FV beside its ^FN",
      '^FN1"Lot"^FVabc^FS' in _fvn, _fvn)
_fvh = _fv_saved("^XA^PW812^LL1218^FO50,50^A0N,30,30^FH^FVa_41b^FS^XZ")
check("^FH still precedes a ^FV it escapes",
      '^FH_^FVa_41b^FS' in _fvh, _fvh)
_fvb = _fv_saved("^XA^PW812^LL1218^FO50,50^BY2^BCN,80^FV12345^FS^XZ")
check("a barcode's ^FV is kept too", '^FV12345^FS' in _fvb, _fvb)
_fvr = _fv_saved("^XA^XFR:SAMPLE.GRF^FN1^FVabc^FS^FN2^FDdef^FS^XZ")
check("a recall call's ^FN#^FV pair keeps ^FV, and its ^FD pair ^FD",
      '^FN1^FVabc^FS' in _fvr and '^FN2^FDdef^FS' in _fvr, _fvr)
_fv_png = ZPLRenderer(400, 200).render(
    "^XA^PW400^LL200^FO20,20^A0N,40,40^FVSHOWN^FS^XZ").convert('L')
_fd_png = ZPLRenderer(400, 200).render(
    "^XA^PW400^LL200^FO20,20^A0N,40,40^FDSHOWN^FS^XZ").convert('L')
check("the preview draws a ^FV field exactly as it draws ^FD",
      _fv_png.tobytes() == _fd_png.tobytes()
      and _fv_png.getextrema()[0] < 128, _fv_png.getextrema())

# The box has to match what is drawn, or a visible placeholder cannot be
# clicked on the element it belongs to.
_ph = zpl_parser.parse_zpl(
    "^XA^PW406^LL203^FO20,20^A0N,30,30^FN2\"Part number\"^FS^XZ")[0]
check("a placeholder's box is measured from what the canvas shows",
      _ph.elements[0].width > 100, _ph.elements[0].width)

# The one deliberate divergence: the canvas shows the placeholder because it
# answers "what am I editing"; the preview draws nothing because it answers
# "what will print", and an unfilled ^FN prints nothing.
_unfilled = "^XA^PW300^LL200^FO20,20^A0N,30,30^FN2\"Part number\"^FS^XZ"
check("the preview draws no ink for an unfilled ^FN",
      _preview_ink(_unfilled, 300, 200) is None,
      _preview_ink(_unfilled, 300, 200))
_filled = ("^XA^PW300^LL200^FO20,20^A0N,30,30^FN2\"Part number\"^FS"
           "^FN2^FDFilled^FS^XZ")
check("and draws the value once something supplies one",
      _preview_ink(_filled, 300, 200) is not None,
      _preview_ink(_filled, 300, 200))

# Undo holds whole documents, so a shared field table would rewrite every entry
# on the stack - the trap a text element's block already avoids.
_udoc = zpl_parser.parse_zpl(_named)[0]
_usnap = _udoc.snapshot()
_udoc.fields.set_value(7, 'CHANGED')
_udoc.restore(_usnap)
check("an undo snapshot does not share the field table",
      _udoc.fields.value(7) == 'A-1000', _udoc.fields.value(7))

# A recall call's pair keeps its own ^FH. Dropping it saved
# ^FN1^FH^FDa_5Eb as ^FN1^FDa_5Eb, which prints the escape as "_5E".
_hex_recall = zpl_parser.parse_zpl(
    "^XA^XFE:FMT.ZPL^FS^FN1^FH^FDa_5Eb_41^FS^FN2^FDplain^FS^XZ")[0]
check("a recall pair's ^FH is read with it, its caret's escape as a caret",
      _hex_recall.fields.indicator(1) == '_'
      and _hex_recall.fields.value(1) == 'a^b_41'
      and _hex_recall.fields.text(1) == 'a^bA'
      and _hex_recall.fields.indicator(2) is None,
      (_hex_recall.fields.indicator(1), _hex_recall.fields.value(1),
       _hex_recall.fields.text(1)))
check("and written back with it, a pair without one as it was",
      '^FN1^FH_^FDa_5Eb_41^FS' in _hex_recall.to_zpl()
      and '^FN2^FDplain^FS' in _hex_recall.to_zpl(), _hex_recall.to_zpl())
_hex_first = zpl_parser.parse_zpl(
    "^XA^XFE:FMT.ZPL^FS^FH#^FN1^FV#41^FS^FN2^FDb^FS^XZ")[0]
check("a ^FH ahead of the pair's ^FN is the pair's too, and ends with it",
      _hex_first.fields.indicator(1) == '#'
      and _hex_first.fields.indicator(2) is None
      and '^FN1^FH#^FV#41^FS' in _hex_first.to_zpl(),
      (_hex_first.fields.indicator(1), _hex_first.fields.indicator(2),
       _hex_first.to_zpl()))
_caret_pair = zpl_fields.FieldTable()
_caret_pair.set_value(3, 'x^y~z')
check("a pair whose value holds ^ or ~ is written with them escaped",
      _caret_pair.to_zpl() == '^FN3^FH_^FDx_5Ey_7Ez^FS\n', _caret_pair.to_zpl())
_hex_copy = _hex_recall.fields.copy()
_hex_other = _hex_recall.fields.copy()
_hex_other.set_indicator(1, '#')
check("a copy keeps the indicators, and equality sees them",
      _hex_copy == _hex_recall.fields and _hex_copy.indicator(1) == '_'
      and _hex_other != _hex_recall.fields,
      (_hex_copy.indicator(1), _hex_other.indicator(1)))
# A field filled from a pair that has a ^FH of its own reads the value under
# it: on the canvas, in the preview, and once fill_template has made it an
# ordinary field.
_hex_tmpl = ("^XA^PW300^LL200^FO20,20^A0N,30,30^FN1^FS"
             "^FN1^FH^FD_41_5E^FS^XZ")
_hex_tdoc = zpl_parser.parse_zpl(_hex_tmpl)[0]
check("the canvas shows a pair's value decoded under the pair's ^FH",
      _hex_tdoc.display_text(_hex_tdoc.elements[0]) == 'A^',
      _hex_tdoc.display_text(_hex_tdoc.elements[0]))
_hex_plain = "^XA^PW300^LL200^FO20,20^A0N,30,30^FH^FDA_5E^FS^XZ"
check("and so does the preview",
      ZPLRenderer(300, 200).render(_hex_tmpl).convert('L').tobytes()
      == ZPLRenderer(300, 200).render(_hex_plain).convert('L').tobytes()
      and _preview_ink(_hex_tmpl, 300, 200) is not None)
workflow.fill_template(_hex_tdoc, [])
check("fill_template hands the field the pair's ^FH along with its value",
      _hex_tdoc.elements[0].hex_indicator == '_'
      and '^FH_^FD_41_5E^FS' in _hex_tdoc.to_zpl(), _hex_tdoc.to_zpl())


# --- stored graphics: ^IM, ^XG, ^IL, ^IS -------------------------------------
# The graphic counterpart of the stored-format family above. ^DG's role -
# putting a named image into printer storage - is played here by ^IS, which
# saves everything a format has drawn so far; ^XG, ^IM and ^IL each recall one
# back. None of the four existed at all before this: a label using any of them
# had its image silently absent on screen and silently dropped on save.
#
# Unlike ^DF/^XF, resolution is real within one session: zplcore.graphic_store
# is a plain module-level dict, so parsing a file with ^IS actually captures a
# renderable image, and a later ^XG/^IM/^IL - in the same file or a different
# one parsed afterwards - can recall the real pixels rather than only a
# placeholder. Each block below clears the store first, so one case's ^IS
# cannot leak into another's expectations.

from zplcore import graphic_store

_sg_save = (FIXTURES / 'stored_graphic_save.zpl').read_text()
_sg_recall = (FIXTURES / 'stored_graphic_recall.zpl').read_text()
_sg_load = (FIXTURES / 'stored_graphic_load.zpl').read_text()

# Cold session: nothing has been parsed yet, so a recall or a load has
# nothing to resolve - and must still round-trip exactly, not vanish.
graphic_store.clear()
_cold_recall = zpl_parser.parse_zpl(_sg_recall)[0]
check("a cold ^XG/^IM resolve to nothing yet",
      all(e.resolve() is None for e in _cold_recall.elements),
      [e.resolve() for e in _cold_recall.elements])
_cold_saved = _cold_recall.to_zpl()
check("and the file still round-trips exactly, unresolved",
      '^XGR:LOGO.GRF,2,2' in _cold_saved and '^IMR:LOGO.GRF' in _cold_saved
      and '^GF' not in _cold_saved,
      _cold_saved)

_cold_load = zpl_parser.parse_zpl(_sg_load)[0]
check("a cold ^IL is recorded but resolves to nothing",
      _cold_load.image_load == 'R:LOGO.GRF'
      and graphic_store.recall(_cold_load.image_load) is None,
      _cold_load.image_load)
check("and it round-trips right after ^XA, ahead of the fields it underlies",
      _cold_load.to_zpl().split('\n')[:2] == ['^XA', '^ILR:LOGO.GRF'],
      _cold_load.to_zpl().split('\n')[:2])

check("none of the four commands are reported as unsupported",
      workflow.unsupported_commands(_sg_save) == []
      and workflow.unsupported_commands(_sg_recall) == []
      and workflow.unsupported_commands(_sg_load) == [],
      (workflow.unsupported_commands(_sg_save),
       workflow.unsupported_commands(_sg_recall),
       workflow.unsupported_commands(_sg_load)))

# Warm session: parsing the save fixture first captures a real image under
# R:LOGO.GRF, so parsing the recall/load fixtures afterwards resolves for real.
graphic_store.clear()
_sg_save_doc = zpl_parser.parse_zpl(_sg_save)[0]
check("^IS is recorded for round-tripping",
      _sg_save_doc.image_saves == ['R:LOGO.GRF,Y'], _sg_save_doc.image_saves)
check("and it captures a real image into this session's store",
      graphic_store.recall('R:LOGO.GRF') is not None,
      graphic_store.recall('R:LOGO.GRF'))
check("^IS round-trips after the elements it captured",
      _sg_save_doc.to_zpl().endswith('^ISR:LOGO.GRF,Y^FS\n^XZ'),
      _sg_save_doc.to_zpl())

_warm_recall = zpl_parser.parse_zpl(_sg_recall)[0]
_xg, _im = _warm_recall.elements
check("a warm ^XG now resolves to the real image",
      _xg.resolve() is not None, _xg.resolve())
check("magnified by the factor it named",
      (_xg.width, _xg.height) == (_xg.resolve().width * 2, _xg.resolve().height * 2),
      (_xg.width, _xg.height, _xg.resolve().size))
check("a warm ^IM resolves too, unmagnified",
      _im.resolve() is not None and (_im.width, _im.height) == _im.resolve().size,
      (_im.width, _im.height, _im.resolve() and _im.resolve().size))
check("saving a resolved ^XG/^IM still writes the reference, never the pixels",
      '^GF' not in _warm_recall.to_zpl(), _warm_recall.to_zpl())

_warm_load = zpl_parser.parse_zpl(_sg_load)[0]
check("a warm ^IL resolves to the real image too",
      graphic_store.recall(_warm_load.image_load) is not None,
      graphic_store.recall(_warm_load.image_load))

# The preview renderer never repeats the capture itself - see
# zplcore/renderer.py - it only recalls what the parser already stored, so
# this exercises that same warm-then-forgotten store rather than parsing again.
check("the preview draws real ink for a resolved ^XG",
      _preview_ink(_sg_recall, 812, 1218) is not None,
      _preview_ink(_sg_recall, 812, 1218))
graphic_store.clear()
check("and no ink at all once the session forgets the source",
      _preview_ink(_sg_recall, 812, 1218) is None,
      _preview_ink(_sg_recall, 812, 1218))

# --- ^A@ in a renderer nothing registered a font on ---------------------------
# Parsing finds a downloaded font's file by its printer name and registers it on
# the renderer it is given. One that was given nothing - an ^IS snapshot, the
# Open window's preview, Label.render() - drew the text in DejaVu Sans at a full
# font width per character, so the renderer looks the name up itself.
def _da_zpl(name, rest=''):
    return ("^XA^PW900^LL120^FO20,20^A@N,60,60,E:" + name
            + ".TTF^FDIllinois 111^FS" + rest + "^XZ")

def _da_ink(image):
    return ImageOps.invert(image.convert('L')).getbbox()

_da_registered = ZPLRenderer(900, 120)
_da_registered.register_font('DEJAVUSA', FONT)
_da_want = _da_registered.render(_da_zpl('DEJAVUSA'))
_da_element = zpl_parser.parse_zpl(_da_zpl('DEJAVUSA'))[0].elements[0]
_da_bare = ZPLRenderer(900, 120)
_da_got = _da_bare.render(_da_zpl('DEJAVUSA'))
check("a renderer with no font registered draws ^A@ in the installed one",
      _da_got.tobytes() == _da_want.tobytes(),
      (_da_ink(_da_got), _da_ink(_da_want)))
check("which is as wide as the element's own box",
      0 <= _da_element.x + _da_element.width - _da_ink(_da_got)[2] <= 10,
      (_da_ink(_da_got), _da_element.x + _da_element.width))
check("and registers nothing by it", _da_bare.font_registry == {},
      _da_bare.font_registry)

_da_missing = ZPLRenderer(900, 120).render(_da_zpl('NOSUCHXX'))
check("a font that is not installed is drawn in DejaVu Sans, at its width",
      _da_missing.tobytes() == _da_want.tobytes(),
      (_da_ink(_da_missing), _da_ink(_da_want)))
_da_other = ZPLRenderer(900, 120)
if _bf_mono:
    _da_registered.register_font('MONO', _bf_mono)
    _da_other.register_font('NOSUCHXX', _bf_mono)
    check("and in the file registered for its name, when there is one",
          _da_other.render(_da_zpl('NOSUCHXX')).tobytes()
          == _da_registered.render(_da_zpl('MONO')).tobytes()
          != _da_want.tobytes())
_da_other.register_font('NOSUCHXX', FONT)

# The names are looked up once a label, and again for the next one, so a name
# font_names.ini comes to give is not held to what it was before
_da_asked = []
_da_lookup = zpl_fonts.file_for_printer_name
try:
    zpl_fonts.file_for_printer_name = lambda name: _da_asked.append(name)
    _da_other.render(_da_zpl('NOSUCHXX'))
    check("a registered font wins, with no lookup", _da_asked == [], _da_asked)
    _da_twice = _da_zpl('DEJAVUSA', '^FO20,60^A@N,20,20^FDagain^FS')
    _da_bare.render(_da_twice)
    check("a name is looked up once a label, found or not",
          _da_asked == ['DEJAVUSA'], _da_asked)
    _da_bare.render(_da_twice)
    check("and again for the next label", _da_asked == ['DEJAVUSA'] * 2,
          _da_asked)
finally:
    zpl_fonts.file_for_printer_name = _da_lookup

zpl_parser.parse_zpl(_da_zpl('DEJAVUSA', '^ISR:SNAP.GRF,Y^FS'))
_da_snap = graphic_store.recall('R:SNAP.GRF')
check("an ^IS snapshot holds the text in its own font",
      _da_ink(_da_snap) == _da_ink(_da_want), _da_ink(_da_snap))
graphic_store.clear()

with tempfile.TemporaryDirectory() as _da_dir:
    _da_path = os.path.join(_da_dir, 'font.zpl')
    with open(_da_path, 'w') as _da_file:
        _da_file.write(_da_zpl('DEJAVUSA'))
    check("and so does the preview of a file not opened yet",
          ZPLRenderer(900, 120).render_from_file(_da_path).tobytes()
          == _da_want.tobytes())

# graphic_store.key() normalisation: device is not distinguished, and a bare
# or partial spec still resolves - see FUNCTIONAL_SPEC.md section 18.
check("device prefix is not distinguished",
      graphic_store.key('R:SAMPLE.GRF') == graphic_store.key('E:SAMPLE.GRF'),
      (graphic_store.key('R:SAMPLE.GRF'), graphic_store.key('E:SAMPLE.GRF')))
check("case does not matter",
      graphic_store.key('r:sample.grf') == graphic_store.key('R:SAMPLE.GRF'),
      graphic_store.key('r:sample.grf'))
check("a bare name defaults to a .GRF extension",
      graphic_store.key('R:SAMPLE') == 'SAMPLE.GRF', graphic_store.key('R:SAMPLE'))
check("no name at all is not an error",
      graphic_store.key('') == 'UNKNOWN.GRF', graphic_store.key(''))
graphic_store.clear()

# graphic_store.items(): what a "Printer Graphics" manager lists - every
# stored (name.ext, image) pair, sorted so both frontends' lists agree with
# each other and with repeated calls.
check("items() is empty before anything is stored",
      graphic_store.items() == [], graphic_store.items())
graphic_store.store('R:B.GRF', Image.new('RGB', (3, 3)))
graphic_store.store('E:A.GRF', Image.new('RGB', (5, 5)))
check("items() lists every stored image, sorted by key",
      [k for k, _img in graphic_store.items()] == ['A.GRF', 'B.GRF'],
      graphic_store.items())
graphic_store.clear()
check("and clear() empties it",
      graphic_store.items() == [], graphic_store.items())

# graphic_store.delete(): the UI-level counterpart of ^ID, which this app
# does not parse from ZPL - see FUNCTIONAL_SPEC.md section 18.
graphic_store.store('R:LOGO.GRF', Image.new('RGB', (7, 7)))
check("delete() removes a stored image and says it was there",
      graphic_store.delete('R:LOGO.GRF') is True, graphic_store.recall('R:LOGO.GRF'))
check("recall() finds nothing afterwards",
      graphic_store.recall('R:LOGO.GRF') is None, graphic_store.recall('R:LOGO.GRF'))
check("deleting again says there was nothing to delete",
      graphic_store.delete('R:LOGO.GRF') is False, graphic_store.delete('R:LOGO.GRF'))
graphic_store.store('E:SAMPLE.GRF', Image.new('RGB', (2, 2)))
check("delete() normalises its spec the same way store()/recall() do",
      graphic_store.delete('e:sample.grf') is True, graphic_store.items())
graphic_store.clear()

# --- a stored graphic's box is the size the printer prints it ----------------
graphic_store.store('R:HELPLOGO.GRF', Image.new('1', (30, 20), 0))
_sb_doc = Document(812, 1218, dpi=203)
_sb = _sb_doc.add_stored_graphic_element(device_spec='R:HELPLOGO.GRF')
check("a stored graphic this session has takes the graphic's own size",
      (_sb.width, _sb.height) == (30, 20), (_sb.width, _sb.height))
_sb_form = qt_dialogs.stored_graphic_form(_sb)
_sb_form.body.findChild(qt_dialogs.QSpinBox, 'mag_x').setValue(2)
_sb_form.body.findChild(qt_dialogs.QSpinBox, 'mag_y').setValue(3)
_sb_form.apply()
check("...and its magnification: the box follows the panel's Magnification rows",
      (_sb.width, _sb.height) == (60, 60), (_sb.width, _sb.height))
geometry.resize_by_handle(_sb_doc, _sb, 'br', 31, 5)
check("a handle asks for the nearest whole magnification, and the box snaps to it",
      (_sb.mag_x, _sb.mag_y, _sb.width, _sb.height) == (3, 3, 90, 60),
      (_sb.mag_x, _sb.mag_y, _sb.width, _sb.height))
geometry.resize_by_handle(_sb_doc, _sb, 'br', 2000, 2000)
check("...no more than 10 times", (_sb.mag_x, _sb.mag_y) == (10, 10),
      (_sb.mag_x, _sb.mag_y))
_sb.mag_x = _sb.mag_y = 2
_sb.sync_box()
_sb_doc.select(_sb)
_sb_frame = _sb_doc.add_frame_element()
_sb_doc.select_many([_sb, _sb_frame]); _sb_doc.group_selected()
_sb_box = geometry.selection_bounds([_sb, _sb_frame])
geometry.resize_by_handle(_sb_doc, _sb_doc.resize_target(), 'br', _sb_box[2], _sb_box[3])
check("a group scaled twice over doubles its magnifications",
      (_sb.mag_x, _sb.mag_y, _sb.width, _sb.height) == (4, 4, 120, 80),
      (_sb.mag_x, _sb.mag_y, _sb.width, _sb.height))
_sb_doc.ungroup_selected()
_sb_form = qt_dialogs.stored_graphic_form(_sb)
_sb_cmd = _sb_form.body.findChild(qt_dialogs.QComboBox, 'command')
_sb_cmd.setCurrentIndex(_sb_cmd.findData('IM'))
_sb_form.apply()
_sb_doc.select(_sb)
check("an ^IM prints the graphic at its own size, and offers no handles",
      (_sb.width, _sb.height) == (30, 20) and not _sb.resizable
      and _sb_doc.resize_target() is None, (_sb.width, _sb.height, _sb.resizable))

_sb_wait = _sb_doc.add_stored_graphic_element(device_spec='R:NOTYET.GRF')
geometry.resize_by_handle(_sb_doc, _sb_wait, 'br', 17, 9)
check("a graphic not yet seen keeps a placeholder box, which its handles size",
      (_sb_wait.width, _sb_wait.height) == (217, 209) and _sb_wait.resizable,
      (_sb_wait.width, _sb_wait.height))
_sb_snap = _sb_doc.snapshot()
graphic_store.store('R:NOTYET.GRF', Image.new('1', (40, 10), 0))
check("once the session has it, the document's stored graphics are sized from it",
      _sb_doc.sync_stored_graphics() and (_sb_wait.width, _sb_wait.height) == (40, 10),
      (_sb_wait.width, _sb_wait.height))
_sb_doc.restore(_sb_snap)
_sb_back = [e for e in _sb_doc.elements if getattr(e, 'device_spec', '') == 'R:NOTYET.GRF'][0]
check("...and an undo past that moment keeps the size it now knows",
      (_sb_back.width, _sb_back.height) == (40, 10), (_sb_back.width, _sb_back.height))

# Learning a graphic re-sizes the label's stored graphics without touching
# the undo history or the unsaved flag: the box is not in the file.
_sb_win = qt_main.ZPLDesignerWindow()
_sb_win._save_settings = lambda *a: None
_sb_late = _sb_win.document.add_stored_graphic_element(device_spec='R:LATER.GRF')
_sb_win.canvas.commit()
_sb_win.unsaved_changes = False
_sb_undo = len(_sb_win._undo_stack)
graphic_store.store('R:LATER.GRF', Image.new('1', (24, 16), 0))
_sb_win._graphics_changed()
check("Qt: a graphic stored in Printer > Graphics re-sizes the field that names "
      "it, as no change to the label",
      (_sb_late.width, _sb_late.height) == (24, 16)
      and not _sb_win.unsaved_changes and len(_sb_win._undo_stack) == _sb_undo,
      (_sb_late.width, _sb_late.height, _sb_win.unsaved_changes))

# Drawn dot for dot, as the printer repeats a magnified dot: a black dot and
# a white one, magnified 10 times, meet at a hard edge with no grey between.
graphic_store.store('R:EDGE.GRF', Image.frombytes('1', (2, 1), bytes([0b01000000])))
_sb_win.document.elements[:] = []
_sb_edge = _sb_win.document.add_stored_graphic_element(device_spec='R:EDGE.GRF')
_sb_edge.mag_x = _sb_edge.mag_y = 10
_sb_edge.sync_box()
_sb_edge.x, _sb_edge.y = 0, 0
_sb_win.document.clear_selection()
# At 3x, so the row sampled, half way down, is well clear of the outline
_sb_win.canvas.set_zoom(3.0)
_sb_scale = _sb_win.canvas._scale()
_sb_img = QImage(int(40 * _sb_scale) + 4, int(20 * _sb_scale) + 4, QImage.Format_ARGB32)
_sb_img.fill(Qt.white)
_sb_win.canvas.render(_sb_img)
_sb_row = [QColor(_sb_img.pixel(x, int(5 * _sb_scale))).lightness()
           for x in range(int(2 * _sb_scale), int(18 * _sb_scale))]
check("Qt draws a magnified stored graphic dot for dot, not smoothed",
      _sb_row and set(_sb_row) <= {0, 255} and 0 in _sb_row and 255 in _sb_row,
      sorted(set(_sb_row))[:6])
_sb_win.unsaved_changes = False
_sb_win.close(); _sb_win.deleteLater()
graphic_store.clear()

# graphic_store.split_device_spec(): a `d:o.x` spec taken apart for an
# editor's separate fields - moved here from zplcore/model.py so the network
# builders below can use it without a circular import.
check("split_device_spec: no colon defaults to device R",
      graphic_store.split_device_spec('LOGO.GRF') == ('R', 'LOGO', 'GRF'),
      graphic_store.split_device_spec('LOGO.GRF'))
check("split_device_spec: an explicit device is upper-cased, name/ext are not",
      graphic_store.split_device_spec('e:sample.png') == ('E', 'sample', 'png'),
      graphic_store.split_device_spec('e:sample.png'))
check("split_device_spec: missing name/ext default to UNKNOWN/GRF",
      graphic_store.split_device_spec('B:') == ('B', 'UNKNOWN', 'GRF'),
      graphic_store.split_device_spec('B:'))

# zplcore.graphics.encode(): the encode-side counterpart of decode_data(),
# extracted from ImageElement.to_zpl() so the ~DG builder below can reuse the
# same packer rather than a second, untested one - see zplcore/graphics.py.
# The existing ^GFA checks earlier in this file already guard to_zpl()'s
# output stayed byte-identical after that extraction.
mono = Image.new('1', (8, 1))
for x in range(4):
    mono.putpixel((x, 0), 0)      # black
for x in range(4, 8):
    mono.putpixel((x, 0), 255)    # white
check("graphics.encode(): MSB-first, a set bit is black",
      zpl_graphics.encode(mono, 1) == 'F0', zpl_graphics.encode(mono, 1))
padded = Image.new('1', (5, 1), 0)   # all black, narrower than one byte
check("graphics.encode(): a short row pads white up to bytes_per_row",
      zpl_graphics.encode(padded, 1) == 'F8', zpl_graphics.encode(padded, 1))

# graphic_store.build_graphic_upload(): the ~DG payload Store sends to the
# real printer - same bitmap graphics.encode() already produces, so this
# only needs to check the header and that the two agree on the data.
upload_img = Image.new('RGB', (16, 8), (0, 0, 0))
upload_payload = graphic_store.build_graphic_upload('R:LOGO.GRF', upload_img)
check("build_graphic_upload(): ~DG header names device, object and sizes",
      upload_payload.startswith(b'~DGR:LOGO.GRF,16,2,'), upload_payload[:24])
upload_hex = upload_payload.decode('ascii').split(',', 3)[-1]
check("build_graphic_upload()'s hex is exactly graphics.encode()'s own output",
      upload_hex == zpl_graphics.encode(upload_img.convert('1'), 2), upload_hex)
check("and it decodes back via the existing graphics.decode_data()",
      zpl_graphics.decode_data(upload_hex, 2) == b'\xff' * 16,
      zpl_graphics.decode_data(upload_hex, 2))

# graphic_store.parse_hg_reply(): real hardware answers ^HG not with a
# self-contained image file but with the same shape a ~DG upload writes,
# minus the device/extension - name,total,bytes_per_row, a newline, then
# the bitmap itself. Round-trip through graphics.encode() the way the
# printer's own reply would be shaped, and confirm the pixels survive.
rt_src = Image.new('1', (16, 2), 255)
for x in range(8):
    rt_src.putpixel((x, 0), 0)   # top row half black, bottom row all white
rt_bpr = 2
rt_hex = zpl_graphics.encode(rt_src, rt_bpr)
rt_reply = f'~DGPHOTO,{rt_bpr * 2},{rt_bpr},\r\n{rt_hex}'.encode('ascii')
rt_out = graphic_store.parse_hg_reply(rt_reply)
check("parse_hg_reply(): reconstructs the ~DG-echoed bitmap",
      rt_out is not None and rt_out.size == (16, 2), rt_out)
check("parse_hg_reply(): round-tripped pixels match the source",
      rt_out is not None
      and list(rt_out.convert('L').getdata()) == list(rt_src.convert('L').getdata()),
      rt_out and list(rt_out.convert('L').getdata()))
check("parse_hg_reply(): a reply that isn't ~DG-shaped falls through as None",
      graphic_store.parse_hg_reply(b'\x0a\x05\x01\x01\x01\x00garbage') is None,
      graphic_store.parse_hg_reply(b'\x0a\x05\x01\x01\x01\x00garbage'))

# printer_objects.build_object_upload(): the CISDFCRC16 payload Store sends
# for an arbitrary file - unlike fonts/graphics, case is preserved exactly
# (see the module docstring), and validation is deliberately skipped via
# "0000"/"0000" rather than a guessed checksum algorithm.
from zplcore import printer_objects
obj_payload = printer_objects.build_object_upload('privkey', 'nrd', b'hello')
check("build_object_upload(): CISDFCRC16 header, CRC/checksum both 0000",
      obj_payload.startswith(b'! CISDFCRC16\r\n0000\r\nprivkey.nrd\r\n00000005\r\n0000\r\n'),
      obj_payload)
check("build_object_upload(): case preserved, not forced to upper",
      b'privkey.nrd' in obj_payload and b'PRIVKEY.NRD' not in obj_payload,
      obj_payload)
check("build_object_upload(): the data itself follows the header verbatim",
      obj_payload.endswith(b'hello'), obj_payload)

# graphic_store.DEVICE_NAMES / device_name(): what a device letter means in
# words, for the Memory column of the Printer Objects list and the device
# choices in the stored-graphic editors. Names come from the ZPL manual's
# Table 67; the point of the checks below is that nothing here ever invents
# a memory type for a letter it does not know.
_unnamed = sorted({d for d in printer_objects.DEVICES
                   if d not in graphic_store.DEVICE_NAMES}
                  | {d for d in graphic_store.DEVICES
                     if d not in graphic_store.DEVICE_NAMES})
check("every device Objects and Graphics list has a human-readable name",
      _unnamed == [], _unnamed)
check("device_name(): R: is DRAM, E: is Flash, per the manual's Table 67",
      (graphic_store.device_name('R:LABEL.ZPL'),
       graphic_store.device_name('E:SAMPLE.GRF')) == ("DRAM", "Flash"),
      (graphic_store.device_name('R:LABEL.ZPL'),
       graphic_store.device_name('E:SAMPLE.GRF')))
check("device_name(): Z: is named read-only Zebra content, not left as 'Z:'",
      graphic_store.device_name('Z:INDEX.WML') == "Zebra read-only",
      graphic_store.device_name('Z:INDEX.WML'))
# split_device_spec() defaults a prefix-less spec to 'R', which is right for
# a filename and wrong for a memory column - device_name must not inherit it.
check("device_name(): a spec with no device prefix is blank, not 'DRAM'",
      graphic_store.device_name('SAMPLE.GRF') == "",
      graphic_store.device_name('SAMPLE.GRF'))
check("device_name(): an unknown letter comes back as itself, not a guess",
      graphic_store.device_name('D:THING.DAT') == "D:",
      graphic_store.device_name('D:THING.DAT'))
# The stored-graphic device combos are generated from the same map, so their
# codes - the half that reaches the ZPL - must be untouched by that.
check("STORED_GRAPHIC_DEVICES still offers R/E/B/A, in that order",
      tuple(code for _label, code in zpl_model.STORED_GRAPHIC_DEVICES)
      == ('R', 'E', 'B', 'A'),
      zpl_model.STORED_GRAPHIC_DEVICES)
check("STORED_GRAPHIC_DEVICES labels name real memory types, no placeholders",
      not any("memory)" in label
              for label, _code in zpl_model.STORED_GRAPHIC_DEVICES),
      zpl_model.STORED_GRAPHIC_DEVICES)

# printer_objects.download_printer_object(): a printer answering a .TTF
# retrieval with total silence (blocked to protect font distribution
# rights - see zplcore/fonts.py) must not be treated as broken for every
# other object afterward - each retrieval is judged on its own reply, and
# every request in this module uses a short (5s) timeout so a silent one
# fails fast rather than blocking or tying up the caller.
import inspect
from zplcore import printer_io as zpl_printer_io

_dpo_calls = []
def _fake_dpo_send(address, port, payload, timeout, read_reply=False, cancel=None):
    _dpo_calls.append((address, port, payload, timeout, read_reply))
    return b'' if b'FIRST.TTF' in payload else b'second-object-bytes'

_real_send = zpl_printer_io.send
zpl_printer_io.send = _fake_dpo_send
try:
    _dpo_raised = False
    try:
        printer_objects.download_printer_object(Connection.network('10.0.0.1', 9100), 'E:FIRST.TTF')
    except printer_objects.ObjectNotRetrievable:
        _dpo_raised = True
    _dpo_second = printer_objects.download_printer_object(
        Connection.network('10.0.0.1', 9100), 'E:SECOND.GRF')
finally:
    zpl_printer_io.send = _real_send

check("download_printer_object(): an empty reply raises ObjectNotRetrievable",
      _dpo_raised, _dpo_raised)
check("download_printer_object(): a later object is still attempted, not skipped",
      len(_dpo_calls) == 2, _dpo_calls)
check("download_printer_object(): the second attempt succeeds with real data",
      _dpo_second == b'second-object-bytes', _dpo_second)
check("download_printer_object(): every attempt uses the short 5s timeout",
      _dpo_calls[0][3] == 5 and _dpo_calls[1][3] == 5, _dpo_calls)
check("delete_printer_object(): defaults to the same 5s timeout",
      inspect.signature(printer_objects.delete_printer_object)
      .parameters['timeout'].default == 5)
check("upload_printer_object(): defaults to the same 5s timeout",
      inspect.signature(printer_objects.upload_printer_object)
      .parameters['timeout'].default == 5)

# printer_io.CancelToken / Cancelled: the one way a dialog abandons a call
# that is out on a worker thread. Cancelled must not be an OSError, or the
# query functions would turn a cancel into "printer unreachable".
import socket, threading, time
from zplcore import graphic_store as zpl_graphic_store

check("Cancelled is not an OSError, so query_* can't swallow it",
      not issubclass(zpl_printer_io.Cancelled, OSError))

def _raise_cancelled(*a, **k):
    raise zpl_printer_io.Cancelled("x")
zpl_printer_io.send = _raise_cancelled
try:
    try:
        _q = printer_objects.query_printer_objects(Connection.network('10.0.0.1', 9100))
        _q_outcome = f"returned {_q!r}"
    except zpl_printer_io.Cancelled:
        _q_outcome = "raised Cancelled"
finally:
    zpl_printer_io.send = _real_send
check("a cancel propagates out of query_printer_objects rather than becoming None",
      _q_outcome == "raised Cancelled", _q_outcome)

# How all three device queries decide a printer is unreachable. Nothing
# covered this before, which is how the rule drifted between them unnoticed:
# silence on the first device (R:) used to condemn the whole query, so a
# printer with nothing on R: reported itself unreachable while answering
# perfectly well on E:.
def _hw_reply(device, entries):
    """A ^HW listing in the shape a real printer sends one."""
    body = ''.join(f"* {device}:{name}    {size}          \r\n"
                   for name, size in entries)
    return (f"\r\n- DIR {device}:*.* \r\n{body}"
            f"\r\n-  66119680 bytes free {device}: ONBOARD FLASH \r\n"
            ).encode('ascii')

def _only_e_answers(_a, _p, payload, _t, read_reply=False, cancel=None):
    """A printer whose R: says nothing at all, but whose E: has objects.

    PANORAMIC.GRF and BLUETOOTH.WML are both over 8 characters - the
    boundary a regex capped at 8 characters used to slide forward by one
    and truncate, same as a real printer's E:BLUETOOTH.WML once did. One of
    each extension, so both query_printer_graphics' GRF-only filter and
    query_printer_objects' unfiltered listing are each checked against a
    name their own old regex would have corrupted.
    """
    if b'^HWE:' in payload:
        return _hw_reply('E', [('LOGO.GRF', 4488), ('ANI.TTF', 120404),
                               ('PANORAMIC.GRF', 9001), ('BLUETOOTH.WML', 1234)])
    return b''

def _nothing_answers(*a, **k):
    return b''

def _empty_listing(_a, _p, payload, _t, read_reply=False, cancel=None):
    device = payload.split(b'^HW')[1][:1].decode()
    return _hw_reply(device, [])

_attempts = []
def _dead_host(_a, _p, payload, _t, read_reply=False, cancel=None):
    _attempts.append(payload)
    raise OSError("no route to host")

for _label, _query, _devices, _wanted in (
        ("query_printer_graphics", zpl_graphic_store.query_printer_graphics,
         zpl_graphic_store.DEVICES, ['E:LOGO.GRF', 'E:PANORAMIC.GRF']),
        ("query_printer_objects", printer_objects.query_printer_objects,
         printer_objects.DEVICES,
         ['E:ANI.TTF', 'E:BLUETOOTH.WML', 'E:LOGO.GRF', 'E:PANORAMIC.GRF'])):
    zpl_printer_io.send = _only_e_answers
    try:
        _found = _query(Connection.network('10.0.0.1', 9100))
    finally:
        zpl_printer_io.send = _real_send
    check(f"{_label}(): silence on R: is not an unreachable printer",
          _found is not None and _found[0] == _wanted, _found)
    check(f"{_label}(): and every drive that gave nothing is named",
          _found is not None and _found[1] == [d for d in _devices if d != 'E'],
          _found)

    zpl_printer_io.send = _nothing_answers
    try:
        _silent = _query(Connection.network('10.0.0.1', 9100))
    finally:
        zpl_printer_io.send = _real_send
    check(f"{_label}(): None only when no device answered at all",
          _silent is None, _silent)

    zpl_printer_io.send = _empty_listing
    try:
        _none_stored = _query(Connection.network('10.0.0.1', 9100))
    finally:
        zpl_printer_io.send = _real_send
    check(f"{_label}(): a printer that lists nothing is empty, not unreachable",
          _none_stored is not None and _none_stored[0] == [], _none_stored)
    check(f"{_label}(): a drive that answers but holds nothing is not unreadable",
          _none_stored is not None and _none_stored[1] == [], _none_stored)

    # The fast path: a host that cannot be connected to at all must still
    # cost one attempt, not one timeout per device.
    _attempts.clear()
    zpl_printer_io.send = _dead_host
    try:
        _dead = _query(Connection.network('10.0.0.1', 9100))
    finally:
        zpl_printer_io.send = _real_send
    check(f"{_label}(): a dead host is one attempt, not one per device",
          _dead is None and len(_attempts) == 1, (_dead, len(_attempts)))

# cancel= is threaded through every wrapper the same way timeout= is.
_fwd = []
def _capture_send(address, port, payload, timeout, read_reply=False, cancel=None):
    _fwd.append(cancel)
    return b'~DGX,1,1,\r\n00'
_sentinel = object()
zpl_printer_io.send = _capture_send
try:
    printer_objects.download_printer_object(Connection.network('h', 1), 'E:A.B', cancel=_sentinel)
    zpl_fonts.query_printer_fonts(Connection.network('h', 1), cancel=_sentinel)
    zpl_graphic_store.delete_printer_graphic(Connection.network('h', 1), 'R:A.GRF', cancel=_sentinel)
    zpl_printer_io.send_command('h', 1, '~HS', cancel=_sentinel)
finally:
    zpl_printer_io.send = _real_send
check("cancel= reaches printer_io.send from objects, fonts, graphics and the console",
      # Seven, not four: query_printer_fonts asks each of the four devices in
      # turn now, the way query_printer_graphics already did.
      _fwd == [_sentinel] * 7, _fwd)

# The real thing: a listener that accepts and never answers, cancelled from
# another thread, must let send() out promptly with Cancelled - not after
# its 10s timeout.
_srv = socket.socket(); _srv.bind(('127.0.0.1', 0)); _srv.listen(1)
_srv_port = _srv.getsockname()[1]
_token = zpl_printer_io.CancelToken()
_outcome = {}
def _blocked_send():
    try:
        zpl_printer_io.send('127.0.0.1', _srv_port, b'hi', 10, read_reply=True,
                            cancel=_token)
        _outcome['r'] = 'returned'
    except zpl_printer_io.Cancelled:
        _outcome['r'] = 'cancelled'
    except Exception as e:
        _outcome['r'] = f'other {e!r}'
_worker = threading.Thread(target=_blocked_send, daemon=True); _worker.start()
_conn, _ = _srv.accept()
_t0 = time.monotonic()
while _token._sock is None and time.monotonic() - _t0 < 2:
    time.sleep(0.01)
_t0 = time.monotonic()
_token.cancel()
_worker.join(2)
_took = time.monotonic() - _t0
_conn.close(); _srv.close()
check("cancel() unblocks a recv() stuck on a silent printer",
      not _worker.is_alive() and _outcome.get('r') == 'cancelled', (_outcome, _took))
check("and does so promptly, not after the timeout", _took < 1, f"{_took:.2f}s")

# A token cancelled before the call never opens a socket: with nothing
# listening, an attempt would surface as ConnectionRefusedError instead.
_dead = socket.socket(); _dead.bind(('127.0.0.1', 0)); _dead_port = _dead.getsockname()[1]; _dead.close()
_pre = zpl_printer_io.CancelToken(); _pre.cancel()
try:
    zpl_printer_io.send('127.0.0.1', _dead_port, b'x', 5, cancel=_pre)
    _pre_outcome = 'returned'
except zpl_printer_io.Cancelled:
    _pre_outcome = 'Cancelled'
except Exception as e:
    _pre_outcome = type(e).__name__
check("a pre-cancelled token raises Cancelled before connecting", _pre_outcome == 'Cancelled', _pre_outcome)

# workflow's pre-print font check, now in three pieces the frontends chain:
# what's missing (network), the prompt wording (pure), the uploads (network).
class _FontDoc:
    def __init__(self, sources): self._s = sources
    def font_sources(self): return self._s
_real_qpf, _real_upload = zpl_fonts.query_printer_fonts, zpl_fonts.upload_font
try:
    zpl_fonts.query_printer_fonts = lambda *a, **k: None
    check("missing_printer_fonts(): None when the printer could not be asked",
          workflow.missing_printer_fonts(_FontDoc({'E:ARIAL.TTF': '/a.ttf'}), Connection.network('h', 1)) is None)
    zpl_fonts.query_printer_fonts = lambda *a, **k: ({'E:ARIAL.TTF'}, [])
    check("missing_printer_fonts(): nothing missing when the printer has them all",
          workflow.missing_printer_fonts(_FontDoc({'e:arial.ttf': '/a.ttf'}), Connection.network('h', 1)) == ({}, {}, []))
    _m = workflow.missing_printer_fonts(_FontDoc(
        {'E:ARIAL.TTF': '/a.ttf', 'E:ROBOTO.TTF': '/r.ttf', 'E:MYSTERY.TTF': None}),
        Connection.network('h', 1))
    check("missing_printer_fonts(): missing vs uploadable (only those with a source file)",
          _m == ({'E:ROBOTO.TTF': '/r.ttf', 'E:MYSTERY.TTF': None},
                 {'E:ROBOTO.TTF': '/r.ttf'}, []), _m)
    # The check the whole device design turns on: the right font on the wrong
    # drive is not the font the label asked for. Matching on the bare name
    # would call this present and let the print fall back to a substitute.
    zpl_fonts.query_printer_fonts = lambda *a, **k: ({'R:ARIAL.TTF'}, [])
    _wrong = workflow.missing_printer_fonts(_FontDoc({'E:ARIAL.TTF': '/a.ttf'}), Connection.network('h', 1))
    check("missing_printer_fonts(): a font on another drive does not satisfy the label",
          _wrong == ({'E:ARIAL.TTF': '/a.ttf'}, {'E:ARIAL.TTF': '/a.ttf'}, []), _wrong)
    zpl_fonts.query_printer_fonts = lambda *a, **k: ({'R:ARIAL.TTF'}, [])
    check("missing_printer_fonts(): and on the drive it does name, it is present",
          workflow.missing_printer_fonts(_FontDoc({'R:ARIAL.TTF': '/a.ttf'}), Connection.network('h', 1)) == ({}, {}, []))

    # A drive that could not be read leaves its fonts unjudged. Calling them
    # missing would offer to upload them - to the very drive that is failing -
    # on no evidence that they are not already there.
    zpl_fonts.query_printer_fonts = lambda *a, **k: ({'E:ARIAL.TTF'}, ['B'])
    _unknown = workflow.missing_printer_fonts(
        _FontDoc({'B:CYRI_UB.TTF': '/c.ttf', 'E:ROBOTO.TTF': '/r.ttf'}),
        Connection.network('h', 1))
    check("missing_printer_fonts(): a font on an unreadable drive is unknown, not missing",
          _unknown == ({'E:ROBOTO.TTF': '/r.ttf'}, {'E:ROBOTO.TTF': '/r.ttf'},
                       ['B']), _unknown)
    _calls = []
    def _fake_qpf(*a, **k):
        _calls.append('asked'); return (set(), [])
    zpl_fonts.query_printer_fonts = _fake_qpf
    check("missing_printer_fonts(): a label with only built-in fonts never asks the printer",
          workflow.missing_printer_fonts(_FontDoc({}), Connection.network('h', 1)) == ({}, {}, [])
          and _calls == [], _calls)

    _t, _d = workflow.font_problem_prompt(None)
    check("font_problem_prompt(None): the could-not-ask wording",
          'could not be asked' in _t and 'substitute' in _d, (_t, _d))
    # A drive that went unchecked is said so, rather than leaving a reader to
    # assume every drive was looked at.
    _t, _du = workflow.font_problem_prompt({'E:ROBOTO.TTF': '/r.ttf'}, ['B', 'A'])
    check("font_problem_prompt(): names the drives that could not be checked",
          'B:, A: could not be read' in _du and 'not checked' in _du, _du)
    _t, _dn = workflow.font_problem_prompt({'E:ROBOTO.TTF': '/r.ttf'})
    check("font_problem_prompt(): and says nothing about drives when all were read",
          'could not be read' not in _dn, _dn)

    _t, _d = workflow.font_problem_prompt(
        {'E:ROBOTO.TTF': '/r.ttf', 'B:MYSTERY.TTF': None})
    check("font_problem_prompt(): lists each font, flagging the ones with no source",
          'E:ROBOTO.TTF' in _d and 'B:MYSTERY.TTF   (source file unknown)' in _d, _d)
    check("font_problem_prompt(): names the drive a font is wanted on, not an assumed E:",
          'B:MYSTERY.TTF' in _d and 'E:MYSTERY.TTF' not in _d, _d)

    _uploaded, _progress = [], []
    def _fake_upload(printer, path, name, device='E', timeout=30, cancel=None):
        _uploaded.append((name, path, cancel))
    zpl_fonts.upload_font = _fake_upload
    workflow.upload_fonts({'E:B.TTF': '/b', 'E:A.TTF': '/a'}, Connection.network('h', 1),
                          _progress.append, cancel=_sentinel)
    check("upload_fonts(): uploads each font in name order, reporting each, passing cancel through",
          _uploaded == [('A', '/a', _sentinel), ('B', '/b', _sentinel)]
          and _progress == ['Uploading E:A.TTF...', 'Uploading E:B.TTF...'], (_uploaded, _progress))
    # Each font goes to the drive its own spec names, not all to one.
    _devices = []
    def _device_upload(printer, path, name, device='E', timeout=30, cancel=None):
        _devices.append((device, name))
    zpl_fonts.upload_font = _device_upload
    workflow.upload_fonts({'R:ONE.TTF': '/1', 'B:TWO.TTF': '/2'}, Connection.network('h', 1))
    check("upload_fonts(): each font goes to the drive its own spec names",
          sorted(_devices) == [('B', 'TWO'), ('R', 'ONE')], _devices)
    def _failing_upload(printer, path, name, device='E', timeout=30, cancel=None):
        raise OSError("boom")
    zpl_fonts.upload_font = _failing_upload
    try:
        workflow.upload_fonts({'A': '/a'}, Connection.network('h', 1)); _up_err = None
    except OSError as e:
        _up_err = str(e)
    check("upload_fonts(): a failure names the font", _up_err == "Upload of A failed: boom", _up_err)
    def _cancelled_upload(printer, path, name, device='E', timeout=30, cancel=None):
        raise zpl_printer_io.Cancelled("x")
    zpl_fonts.upload_font = _cancelled_upload
    try:
        workflow.upload_fonts({'A': '/a'}, Connection.network('h', 1)); _up_err = 'returned'
    except zpl_printer_io.Cancelled:
        _up_err = 'Cancelled'
    except Exception as e:
        _up_err = type(e).__name__
    check("upload_fonts(): a cancel passes through, not reported as a failed upload",
          _up_err == 'Cancelled', _up_err)
finally:
    zpl_fonts.query_printer_fonts, zpl_fonts.upload_font = _real_qpf, _real_upload

# qtui.busy.BusyBar: the worker thread's result must land back on the GUI
# thread, with the bar hidden again and the blocked buttons restored to the
# state they had - not blindly enabled.
from qtui.busy import BusyBar
from PySide2.QtWidgets import QPushButton
_bb_btn, _bb_off = QPushButton("a"), QPushButton("b")
_bb_off.setEnabled(False)
_bb_msgs, _bb_got = [], []
_bb = BusyBar((_bb_btn, _bb_off), _bb_msgs.append)
def _bb_work(cancel):
    _bb.report("halfway")
    return 42
_bb.run(_bb_work, lambda r, e: _bb_got.append((r, e)))
check("BusyBar.run(): shows the bar and disables the blocked buttons while out",
      _bb.running and not _bb.isHidden() and not _bb_btn.isEnabled())
_t0 = time.monotonic()
while not _bb_got and time.monotonic() - _t0 < 3:
    app.processEvents(); time.sleep(0.01)
check("BusyBar.run(): the result comes back on the GUI thread",
      _bb_got == [(42, None)], _bb_got)
check("BusyBar.report(): progress text lands on the message target", _bb_msgs == ['halfway'], _bb_msgs)
check("BusyBar: afterwards the bar hides and each button is restored to its prior state",
      not _bb.running and _bb.isHidden() and _bb_btn.isEnabled() and not _bb_off.isEnabled())
_bb_got.clear()
_bb.run(lambda c: (_ for _ in ()).throw(ValueError("nope")), lambda r, e: _bb_got.append((r, type(e).__name__)))
_t0 = time.monotonic()
while not _bb_got and time.monotonic() - _t0 < 3:
    app.processEvents(); time.sleep(0.01)
check("BusyBar.run(): an exception in the worker arrives as `error`", _bb_got == [(None, 'ValueError')], _bb_got)


# --- ^SN, ^SF, ^FC: the other ways a printer supplies a field's value -------
# ^SN (serialization) and ^FC (real-time clock) used to be dropped entirely,
# silently, with nothing on screen suggesting a field was ever dynamic - the
# same "vanishes or invents data" trap ^FN alone used to fall into. ^SF, the
# deprecated predecessor to ^SN, is kept only as an opaque, unparsed
# passthrough so a file carrying one still round-trips.

# The finding's own example: a literal '001' the printer increments by 1 each
# label, with leading zeros restored.
_sn = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO50,50^A0N,30,30^FD001^SN001,1,Y^FS^XZ")[0]
_sne = _sn.elements[0]
check("^SN's start, increment and leading-zero flag are all read",
      (_sne.serial_start, _sne.serial_increment, _sne.serial_leading_zero)
      == ('001', 1, True),
      (_sne.serial_start, _sne.serial_increment, _sne.serial_leading_zero))
check("the canvas shows the real value plus a marker it auto-increments",
      _sn.display_text(_sne) == '001«+1»', _sn.display_text(_sne))
check("^SN round-trips byte-identical",
      '^FD001^SN001,1,Y^FS' in _sn.to_zpl(), _sn.to_zpl())
check("^SN is no longer reported as unsupported",
      workflow.unsupported_commands(_sn.to_zpl()) == [],
      workflow.unsupported_commands(_sn.to_zpl()))

# ^SN with no ^FD of its own - its first parameter is the only value the file
# gives this field, so it must not vanish for want of a literal.
_sn_bare = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO50,90^A0N,20,20^SN5,2,N^FS^XZ")[0]
check("a bare ^SN with no ^FD still produces a visible element",
      len(_sn_bare.elements) == 1 and _sn_bare.elements[0].text == '',
      [(e.element_type, getattr(e, 'text', None)) for e in _sn_bare.elements])
check("and shows its own start value, not an empty box",
      _sn_bare.display_text(_sn_bare.elements[0]) == '5«+2»',
      _sn_bare.display_text(_sn_bare.elements[0]))

# ^SN's starting value is field data too - the manual names ^SN among the
# commands ^FH serves - so a ^ or ~ in it is escaped like the ^FD's. Raw,
# ^SNA^1,1,N read as ^SNA and lost the increment and leading zeros.
_sn_caret = TextElement(0, 0, 'A^1')
_sn_caret.serial_start, _sn_caret.serial_increment = 'A^1', 1
check("a ^ in a serial field's start is escaped in its ^SN as in its ^FD",
      '^FH_^FDA_5E1^SNA_5E1,1,N^FS' in _sn_caret.to_zpl(), _sn_caret.to_zpl())
_sn_shared = TextElement(0, 0, 'x_y')
_sn_shared.serial_start, _sn_shared.serial_increment = '5~', 2
check("one ^FH covers both, so a ^FH_ only the start needs escapes the ^FD's _",
      '^FH_^FDx_5Fy^SN5_7E,2,N^FS' in _sn_shared.to_zpl(), _sn_shared.to_zpl())
_sn_back = zpl_parser.parse_zpl(
    "^XA^FO1,1^A0N,30,30^FH^FDA_5E1^SNA_5E1,3,Y^FS^XZ")[0]
_sn_back_el = _sn_back.elements[0]
check("read back, the start's escape is the caret, and the increment and "
      "leading zeros are kept",
      (_sn_back_el.serial_start, _sn_back_el.serial_increment,
       _sn_back_el.serial_leading_zero) == ('A^1', 3, True)
      and _sn_back.display_text(_sn_back_el) == 'A^1«+3»'
      and '^FH_^FDA_5E1^SNA_5E1,3,Y^FS' in _sn_back.to_zpl(),
      (_sn_back_el.serial_start, _sn_back.display_text(_sn_back_el)))
_sn_hex = zpl_parser.parse_zpl("^XA^FO1,1^A0N,30,30^FH^SN_411,1,N^FS^XZ")[0]
check("a bare ^SN's own escapes are decoded where it is shown",
      _sn_hex.display_text(_sn_hex.elements[0]) == 'A1«+1»',
      _sn_hex.display_text(_sn_hex.elements[0]))

# What a serial number prints on the first label, as a ZT410 printed each: its
# ^SN's start whatever ^FD is ahead of it, 1 with none given, and without
# leading zeros asked for, spaces for them in the last run of up to 12 digits
def _sn_doc(field, font='^A0N,30,30'):
    return zpl_parser.parse_zpl(
        f"^XA^PW812^LL400^FO20,20{font}{field}^FS^XZ")[0]
_sn_prints = {
    '^SN001,1,Y': '001', '^SN001,1,N': '  1', '^SN001': '  1', '^SN': '1',
    '^SN,2,Y': '1', '^FDab^SN5,1,N': '5', '^FV7^SN5,1,N': '5',
    '^FD001^SN001,1,N': '  1', '^FD^SN001,1,Y': '001', '^SN000,1,N': '  0',
    '^SN007AB,1,N': '  7AB', '^SNab 0012 x,1,N': 'ab   12 x',
    '^SN0.50,1,N': '0.50', '^SN12-007,1,N': '12-  7', '^SN0a00,1,N': '0a 0',
    '^SNabc,1,N': 'abc', '^SN 001,1,Y': ' 001', '^FH^SN_4101,1,Y': 'A01',
    '^SN000000000012,1,N': '          12',
    '^SN0000000000012,1,N': '0000000000012'}
check("a serial number is read as the printer prints it",
      {f: _sn_doc(f).elements[0].printed_data() for f in _sn_prints}
      == _sn_prints,
      {f: _sn_doc(f).elements[0].printed_data() for f in _sn_prints})
def _sn_preview(zpl):
    return ZPLRenderer(812, 400, 203).render(zpl).tobytes()
_sn_wrong = [f for f, p in _sn_prints.items()
             if _sn_preview(f"^XA^PW812^LL400^FO20,20^A0N,30,30{f}^FS^XZ")
             != _sn_preview(f"^XA^PW812^LL400^FO20,20^A0N,30,30^FD{p}^FS^XZ")
             or _sn_preview(_sn_doc(f).to_zpl())
             != _sn_preview(f"^XA^PW812^LL400^FO20,20^A0N,30,30^FD{p}^FS^XZ")]
check("and the preview draws it so, of the file and of a save of it",
      _sn_wrong == [], _sn_wrong)
check("the canvas shows the same, with its step after it",
      [_sn_doc(f).display_text(_sn_doc(f).elements[0]) for f in
       ('^SN001,1,N', '^SN,2,Y', '^FDab^SN5,1,N')]
      == ['  1«+1»', '1«+2»', '5«+1»'])
check("a save keeps the number where the file has it, and one with no start",
      [_sn_doc(f).to_zpl().split('\n')[-2] for f in
       ('^SN001,1,Y', '^FDab^SN5,1,N', '^SN,2,Y')]
      == ['^FD^SN001,1,Y^FS', '^FDab^SN5,1,N^FS', '^FD^SN1,2,Y^FS'],
      [_sn_doc(f).to_zpl().split('\n')[-2] for f in
       ('^SN001,1,Y', '^FDab^SN5,1,N', '^SN,2,Y')])
_sn_bars = '^BY2^BCN,60,Y,N,N'
check("a bar code's serial number is in its bars, in the design and the preview",
      _sn_doc('^SN001,1,Y', _sn_bars).elements[0].encoded_value() == '001'
      and _sn_doc('^FD12^SN034,1,N', _sn_bars).elements[0].encoded_value()
      == ' 34'
      and _sn_preview(_sn_doc('^SN001,1,Y', _sn_bars).to_zpl())
      == _sn_preview(_sn_doc('^FD001', _sn_bars).to_zpl()))

# The same "don't invent data" rule ^FN already enforces for a barcode.
_sn_bc = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO50,50^BY3^BCN,100^SN1,1,Y^FS^XZ")[0].elements[0]
check("a ^SN barcode field is a barcode with no invented value",
      _sn_bc.element_type == 'barcode' and _sn_bc.barcode_value == ''
      and _sn_bc.serial_start == '1',
      (_sn_bc.element_type, _sn_bc.barcode_value, _sn_bc.serial_start))

# ^FC, with the manual's own default trigger characters - the third of which,
# a bare ~, the tokenizer used to swallow because it looks like the start of a
# tilde command.
_fc = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO50,50^A0N,30,30^FC%,#,~^FD%m/%d/%y^FS^XZ")[0]
_fce = _fc.elements[0]
check("^FC's three trigger characters all survive, tilde included",
      _fce.clock_chars == ('%', '#', '~'), _fce.clock_chars)
check("the canvas wraps the format string rather than showing it as fixed text",
      _fc.display_text(_fce) == '«%m/%d/%y»', _fc.display_text(_fce))
check("^FC round-trips byte-identical, tilde and all",
      '^FC%,#,~^FD%m/%d/%y^FS' in _fc.to_zpl(), _fc.to_zpl())
check("^FC is no longer reported as unsupported",
      workflow.unsupported_commands(_fc.to_zpl()) == [],
      workflow.unsupported_commands(_fc.to_zpl()))

# Only the primary trigger character has a default - the manual gives b and c
# "Default: none". Defaulting them to characters registered two indicators
# the file never asked for, so "Part number #" (the manual's own ^DF example)
# printed its # as a clock substitution instead of a literal character.
_fc_one = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO20,20^A0N,20,20^FC%^FDPart number #%d^FS^XZ")[0]
_fc_one_out = _fc_one.to_zpl()
check("a file registering only the primary indicator keeps # a plain character",
      '^FC%^FD' in _fc_one_out and '^FC%,#' not in _fc_one_out,
      _fc_one_out)
check("a single indicator round-trips as one, not padded to three",
      '^FC%^FD' in _fc_one_out, _fc_one_out)

_fc_two = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO20,20^A0N,20,20^FC%,{^FDx^FS^XZ")[0]
check("two indicators round-trip as two",
      '^FC%,{^FD' in _fc_two.to_zpl(), _fc_two.to_zpl())

_fc_gap = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO20,20^A0N,20,20^FC%,,#^FDx^FS^XZ")[0]
check("a gap between indicators stays a gap, proving the trim is trailing-only",
      '^FC%,,#^FD' in _fc_gap.to_zpl(), _fc_gap.to_zpl())

# The designer's own path: neither editor ever sets clock_chars, so a
# newly-created clock field must not inherit the two absent indicators either.
_fc_new = TextElement(50, 50, "%m/%d/%y")
_fc_new.clock_format = True
check("a clock field created in the designer writes one indicator, not three",
      _fc_new.data_zpl().startswith('^FC%^FD'), _fc_new.data_zpl())

# Custom trigger characters, none of which happen to be the tilde that catches
# the default set.
_fc_custom = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO50,50^A0N,30,30^FC*,&,!^FDtest^FS^XZ")[0].elements[0]
check("custom ^FC trigger characters are read as given",
      _fc_custom.clock_chars == ('*', '&', '!'), _fc_custom.clock_chars)

# The tokenizer fix, checked directly: a lone ~ inside ^FC's own params must
# not be mistaken for the start of a genuine tilde command, and a genuine
# tilde command right after must still split out on its own.
_tokens = zpl_parser.tokenise("^FC%,#,~^FD%m/%d/%y^FS~JR")
check("^FC keeps its trailing tilde parameter",
      ('^FC', '%,#,~') in _tokens, _tokens)
check("a real tilde command straight after still tokenises on its own",
      ('~JR', '') in _tokens, _tokens)

# ^SF is deprecated and not modelled - only preserved, so a file carrying one
# does not lose it on the next save.
_sf = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO50,50^A0N,30,30^FDABC^SF1,999^FS^XZ")[0]
_sfe = _sf.elements[0]
check("^SF's params are kept, unparsed",
      _sfe.serial_field_raw == '1,999', _sfe.serial_field_raw)
check("^SF round-trips byte-identical",
      '^FDABC^SF1,999^FS' in _sf.to_zpl(), _sf.to_zpl())
check("^SF is no longer reported as unsupported either",
      workflow.unsupported_commands(_sf.to_zpl()) == [],
      workflow.unsupported_commands(_sf.to_zpl()))

# ^FH: a hex indicator marking indicatorXX escapes in the ^FD that follows.
# decode_hex() is the pure substitution, checked directly first.
check("decode_hex: a well-formed escape is substituted",
      zpl_fields.decode_hex('_48ello', '_') == 'Hello',
      zpl_fields.decode_hex('_48ello', '_'))
check("decode_hex: a custom indicator character works the same way",
      zpl_fields.decode_hex('~48ello', '~') == 'Hello',
      zpl_fields.decode_hex('~48ello', '~'))
check("decode_hex: a non-hex second digit leaves the escape literal",
      zpl_fields.decode_hex('_4Zello', '_') == '_4Zello',
      zpl_fields.decode_hex('_4Zello', '_'))
check("decode_hex: a lone trailing indicator is left as-is",
      zpl_fields.decode_hex('abc_', '_') == 'abc_',
      zpl_fields.decode_hex('abc_', '_'))
check("decode_hex: no indicator is a no-op",
      zpl_fields.decode_hex('_48ello', None) == '_48ello',
      zpl_fields.decode_hex('_48ello', None))
check("read_hex_indicator: bare ^FH defaults to underscore",
      zpl_fields.read_hex_indicator('') == '_',
      zpl_fields.read_hex_indicator(''))
check("read_hex_indicator: ^FH's own character is read as given",
      zpl_fields.read_hex_indicator('~') == '~',
      zpl_fields.read_hex_indicator('~'))

# End to end: the literal stays raw for storage and round-tripping, and is
# only decoded where it is actually turned into pixels or bars.
_fh = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO50,50^A0N,30,30^FH_^FD_48ello^FS^XZ")[0]
_fhe = _fh.elements[0]
check("^FH's indicator is read onto the element",
      _fhe.hex_indicator == '_', _fhe.hex_indicator)
check("the stored literal stays raw, not decoded",
      _fhe.text == '_48ello', _fhe.text)
check("display_text() decodes the hex escape",
      _fhe.display_text() == 'Hello', _fhe.display_text())
check("^FH round-trips byte-identical",
      '^FH_^FD_48ello^FS' in _fh.to_zpl(), _fh.to_zpl())
check("^FH is no longer reported as unsupported",
      workflow.unsupported_commands(_fh.to_zpl()) == [],
      workflow.unsupported_commands(_fh.to_zpl()))

# A barcode's value is decoded the same way, through the one method both
# canvases already draw bars and the interpretation line from.
_fh_bc = BarcodeElement(50, 50, barcode_value='_48ello', hex_indicator='_')
check("a barcode's encoded_value() decodes its hex escape too",
      _fh_bc.encoded_value() == 'Hello', _fh_bc.encoded_value())

# The print-preview renderer is a second, independent interpreter, so it is
# checked separately: a ^FH-escaped field must render pixel-identical to the
# plain field it decodes to.
_fh_escaped = ZPLRenderer(300, 150).render(
    "^XA^PW300^LL150^FO20,20^A0N,30,30^FH_^FD_48ello^FS^XZ").convert('L')
_fh_plain = ZPLRenderer(300, 150).render(
    "^XA^PW300^LL150^FO20,20^A0N,30,30^FDHello^FS^XZ").convert('L')
check("the renderer decodes ^FH the same way the model does",
      list(_fh_escaped.getdata()) == list(_fh_plain.getdata()))

# A ^ or ~ typed into field data would end the field or run as a command
# (~JR resets the printer), so it is written as the ^FH escape for itself.
_esc = zpl_fields.escape_characters
_cmd = zpl_fields.COMMAND_CHARACTERS
check("escape_characters: ^ and ~ become escapes under a ^FH_ supplied for them",
      _esc('a^b~c', _cmd) == ('a_5Eb_7Ec', '_'), _esc('a^b~c', _cmd))
check("escape_characters: a supplied _ also escapes the underscores already there",
      _esc('a_b^c', _cmd) == ('a_5Fb_5Ec', '_'), _esc('a_b^c', _cmd))
check("escape_characters: a field's own indicator is used, its escapes left alone",
      _esc('#41^', _cmd, '#') == ('#41#5E', '#'), _esc('#41^', _cmd, '#'))
check("escape_characters: nothing to escape gives the text and no indicator back",
      _esc('a_b', _cmd) == ('a_b', None) and _esc('', _cmd) == ('', None),
      (_esc('a_b', _cmd), _esc('', _cmd)))
check("escape_characters: an indicator that is one of them starts escapes, "
      "so it is not escaped",
      _esc('~41^', _cmd, '~') == ('~41~5E', '~'), _esc('~41^', _cmd, '~'))

_caret = TextElement(50, 50, 'Smith ^ Sons ~JR')
check("text holding ^ and ~ is written with them as ^FH escapes",
      '^FH_^FDSmith _5E Sons _7EJR^FS' in _caret.to_zpl()
      and _caret.text == 'Smith ^ Sons ~JR', _caret.to_zpl())
check("an underscore in it is escaped too",
      '^FH_^FDa_5Fb_5E^FS' in TextElement(0, 0, 'a_b^').to_zpl(),
      TextElement(0, 0, 'a_b^').to_zpl())
_caret_own = TextElement(0, 0, 'a^b'); _caret_own.hex_indicator = '#'
check("a field with its own ^FH escapes under that indicator, no second ^FH",
      '^FH#^FDa#5Eb^FS' in _caret_own.to_zpl()
      and _caret_own.to_zpl().count('^FH') == 1, _caret_own.to_zpl())
check("text with neither gets no ^FH",
      '^FH' not in TextElement(0, 0, 'Smith_Sons').to_zpl(),
      TextElement(0, 0, 'Smith_Sons').to_zpl())
_caret_doc = Document(); _caret_doc.elements.append(_caret)
_caret_saved = _caret_doc.to_zpl()
_caret_back = zpl_parser.parse_zpl(_caret_saved)[0]
check("it reads back as one field showing what was typed",
      len(_caret_back.elements) == 1
      and _caret_back.display_text(_caret_back.elements[0]) == 'Smith ^ Sons ~JR',
      [(type(e).__name__, _caret_back.display_text(e))
       for e in _caret_back.elements])
check("and saving that again writes the same file",
      _caret_back.to_zpl() == _caret_saved, (_caret_saved, _caret_back.to_zpl()))
check("reopened, the literal is what was typed, so the editor shows ^ and ~",
      _caret_back.elements[0].text == 'Smith ^ Sons ~JR'
      and _caret_back.elements[0].hex_indicator == '_',
      (_caret_back.elements[0].text, _caret_back.elements[0].hex_indicator))
_caret_bc = BarcodeElement(50, 50, barcode_value='A^B')
_caret_bc.mode = 'A'
check("a barcode's value is escaped the same way and still encodes the caret",
      '^FH_^FDA_5EB^FS' in _caret_bc.to_zpl()
      and _caret_bc.encoded_value() == 'A^B', _caret_bc.to_zpl())
_caret_fn = TextElement(0, 0, 'a~b')
_caret_fn.field_number, _caret_fn.field_prompt = 3, 'Name'
check("a numbered field's ^FH goes ahead of its ^FN",
      '^FH_^FN3"Name"^FDa_7Eb^FS' in _caret_fn.to_zpl(), _caret_fn.to_zpl())

# Read back, the escape for a ^ or ~ is the character again: that is how
# the model holds one, and data_zpl() writes the escape again.
_unesc = zpl_fields.unescape_characters
check("unescape_characters: the escapes for ^ and ~ are the characters, "
      "lower-case digits too",
      _unesc('a_5Eb_7ec', _cmd, '_') == 'a^b~c', _unesc('a_5Eb_7ec', _cmd, '_'))
check("unescape_characters: every other escape stays as written, and is read "
      "whole, so _5F5E is an underscore's escape and then 5E",
      _unesc('_41_5F5E', _cmd, '_') == '_41_5F5E', _unesc('_41_5F5E', _cmd, '_'))
check("unescape_characters: no indicator, nothing to read",
      _unesc('a_5Eb', _cmd, None) == 'a_5Eb', _unesc('a_5Eb', _cmd, None))
check("unescape_characters: an indicator that is one of them keeps its own escape",
      _unesc('~5E~7E', _cmd, '~') == '^~7E', _unesc('~5E~7E', _cmd, '~'))
_lower = zpl_parser.parse_zpl("^XA^FO1,1^A0N,30,30^FH^FDa_5eb^FS^XZ")[0]
check("a file's escaped caret loads as a caret and is written back as the escape",
      _lower.elements[0].text == 'a^b'
      and '^FH_^FDa_5Eb^FS' in _lower.to_zpl(),
      (_lower.elements[0].text, _lower.to_zpl()))
_lower_fv = zpl_parser.parse_zpl("^XA^FO1,1^A0N,30,30^FH#^FVx#7Ey^FS^XZ")[0]
check("^FV data under its own indicator is read the same way",
      _lower_fv.elements[0].text == 'x~y'
      and '^FH#^FVx#7Ey^FS' in _lower_fv.to_zpl(),
      (_lower_fv.elements[0].text, _lower_fv.to_zpl()))
_cc_text = zpl_parser.parse_zpl(
    "^XA^CC//FO50,50/A0N,40,40/FDCtrl^Alt/FS/CC^^XZ")[0].elements[0].text
check("a ^CC label's literal caret is a caret in the editor too",
      _cc_text == 'Ctrl^Alt', _cc_text)

# add_time_element is its own creation path - the "+ Time" button - rather
# than a mode of add_text_element, and has to size its box against the
# wrapped marker like any other clock field does.
_time_doc = Document()
_time_el = _time_doc.add_time_element()
check("add_time_element makes a clock field, not a mode of a text one",
      _time_el.clock_format and _time_el.text == '%m/%d/%y',
      (_time_el.clock_format, _time_el.text))
check("its box is measured from the wrapped marker, not the bare format string",
      _time_el.width > _time_el.printed_width(None, _time_el.text),
      (_time_el.width, _time_el.printed_width(None, _time_el.text)))

# The time editor takes the same font, direction and wrap rows as Edit Text.
def _drive_time_dialog(element, document, fill):
    accepted = []
    dialog = qt_dialogs.edit_time_dialog(
        None, element, document, on_accept=lambda: accepted.append(True))
    fill(dialog)
    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
    return bool(accepted)

_tf_dlg = qt_dialogs.edit_time_dialog(None, _time_el, _time_doc)
check("the time editor offers font, direction, gap and wrap fields",
      all(_tf_dlg.findChild(w, n) is not None for w, n in (
          (QComboBox, 'direction'), (QSpinBox, 'char_gap'),
          (QCheckBox, 'wrap'), (QComboBox, 'block_kind'),
          (QSpinBox, 'block_width'), (QComboBox, 'justification'))))
_tf_dlg.reject()


def _tf_fill(dialog):
    dialog.findChild(QCheckBox, 'wrap').setChecked(True)
    dialog.findChild(QSpinBox, 'block_width').setValue(300)
    dialog.findChild(QComboBox, 'justification').setCurrentIndex(1)
    dialog.findChild(QSpinBox, 'char_gap').setValue(0)


_drive_time_dialog(_time_el, _time_doc, _tf_fill)
_tf_zpl = _time_el.to_zpl()
check("a wrapped, centred clock field is written as ^FB before ^FC",
      isinstance(_time_el.block, FieldBlock) and _time_el.block.width == 300
      and _time_el.block.justification == 'C'
      and _tf_zpl.index('^FB300') < _tf_zpl.index('^FC')
      and '^FC%^FD%m/%d/%y^FS' in _tf_zpl, _tf_zpl)
_tf_back = zpl_parser.parse_zpl(_time_doc.to_zpl())[0]
_tf_els = [e for e in _tf_back.elements if getattr(e, 'clock_format', False)]
check("and it round-trips with its block",
      len(_tf_els) == 1 and isinstance(_tf_els[0].block, FieldBlock)
      and _tf_els[0].block.width == 300 and _tf_els[0].text == '%m/%d/%y')
_tf_dlg = qt_dialogs.edit_time_dialog(None, _time_el, _time_doc)
check("reopened, the time editor shows the block",
      _tf_dlg.findChild(QCheckBox, 'wrap').isChecked()
      and _tf_dlg.findChild(QSpinBox, 'block_width').value() == 300)
_tf_dlg.reject()
_drive_time_dialog(_time_el, _time_doc, lambda dialog: dialog.findChild(
    QCheckBox, 'wrap').setChecked(False))
check("unticking wrap removes the block and keeps the clock field",
      _time_el.block is None and _time_el.clock_format
      and _time_el.text == '%m/%d/%y')

# Likewise, add_serial_element is its own creation path - the "+ Serial"
# button - rather than a mode of add_text_element.
_serial_doc = Document()
_serial_el = _serial_doc.add_serial_element()
check("add_serial_element makes a serial field, not a mode of a text one",
      (_serial_el.serial_increment, _serial_el.serial_start, _serial_el.text)
      == (1, '1', '1'),
      (_serial_el.serial_increment, _serial_el.serial_start, _serial_el.text))
check("its box is measured from the wrapped marker, not the bare start value",
      _serial_el.width > _serial_el.printed_width(None, _serial_el.text),
      (_serial_el.width, _serial_el.printed_width(None, _serial_el.text)))

# The serial editor takes the same font, direction and wrap rows as Edit Text.
_sr_dlg = qt_dialogs.edit_serial_dialog(None, _serial_el, _serial_doc)
check("the serial editor offers font, direction, gap and wrap fields",
      all(_sr_dlg.findChild(w, n) is not None for w, n in (
          (QComboBox, 'direction'), (QSpinBox, 'char_gap'),
          (QCheckBox, 'wrap'), (QComboBox, 'block_kind'))))
_sr_dlg.reject()
_sr_dlg = qt_dialogs.edit_serial_dialog(None, _serial_el, _serial_doc)
_sr_dlg.findChild(QSpinBox, 'char_gap').setValue(7)
_sr_dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
_sr_zpl = _serial_el.to_zpl()
check("OK writes the gap as ^FP and keeps the ^SN",
      _serial_el.char_gap == 7 and '^FPH,7' in _sr_zpl
      and '^SN1,1,N' in _sr_zpl, _sr_zpl)

# A file may have the number in its ^SN alone, or other data in the ^FD. The
# row shows what prints, and an edit elsewhere leaves both as they are.
def _sr_edit(field, start=None, off=False):
    doc = zpl_parser.parse_zpl(f"^XA^FO9,9^A0N,30,30{field}^FS^XZ")[0]
    dialog = qt_dialogs.edit_serial_dialog(None, doc.elements[0], doc)
    row = dialog.findChild(QLineEdit, 'serial_start')
    shown = row.text()
    if start is None:
        dialog.findChild(QSpinBox, 'char_gap').setValue(7)
    else:
        row.setText(start)
    if off:
        dialog.findChild(QCheckBox, 'serial_format').setChecked(False)
    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
    return shown, doc.to_zpl().split('\n')[-2]
check("Start Value shows the number an ^SN has alone, and an edit keeps it",
      _sr_edit('^SN001,1,Y') == ('001', '^FD^SN001,1,Y^FS')
      and _sr_edit('^FDab^SN5,1,N') == ('5', '^FDab^SN5,1,N^FS'),
      (_sr_edit('^SN001,1,Y'), _sr_edit('^FDab^SN5,1,N')))
check("typing another changes what prints, wherever the file has it",
      [_sr_edit(f, '020')[1] for f in ('^SN001,1,Y', '^FD001^SN001,1,Y')]
      == ['^FD^SN020,1,Y^FS', '^FD020^SN020,1,Y^FS'],
      [_sr_edit(f, '020')[1] for f in ('^SN001,1,Y', '^FD001^SN001,1,Y')])
check("and clearing Serial leaves the number as plain text",
      _sr_edit('^SN001,1,Y', off=True)[1] == '^FD001^FS',
      _sr_edit('^SN001,1,Y', off=True))
def _sr_bars(field, value=None):
    doc = zpl_parser.parse_zpl(f"^XA^FO9,9^BCN,60{field}^FS^XZ")[0]
    dialog = qt_dialogs.edit_barcode_dialog(None, doc.elements[0])
    row = dialog.findChild(QLineEdit, 'value')
    shown = row.text()
    if value is not None:
        row.setText(value)
    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
    return shown, doc.to_zpl().split('\n')[-2]
check("a bar code's value row shows its serial number, and changes what prints",
      (_sr_bars('^SN001,1,Y'), _sr_bars('^SN001,1,Y', '020')[1],
       _sr_bars('^FD12^SN12,1,N', '34')[1])
      == (('001', '^FD^SN001,1,Y^FS'), '^FD^SN020,1,Y^FS', '^FD34^SN34,1,N^FS'),
      (_sr_bars('^SN001,1,Y'), _sr_bars('^SN001,1,Y', '020')[1],
       _sr_bars('^FD12^SN12,1,N', '34')[1]))

# And add_numbered_element is its own creation path too now - the
# "+ Numbered" button - rather than a mode of add_text_element. No literal
# by default: inventing one would be the same trap a newly-created ^FN
# barcode used to fall into, so the box has to be measured from the
# placeholder it shows instead of an empty string.
_numbered_doc = Document()
_numbered_el = _numbered_doc.add_numbered_element(7, 'Batch')
check("add_numbered_element makes a numbered field with no invented literal",
      (_numbered_el.field_number, _numbered_el.field_prompt, _numbered_el.text)
      == (7, 'Batch', ''),
      (_numbered_el.field_number, _numbered_el.field_prompt, _numbered_el.text))
check("its box is measured from the placeholder, not an empty literal",
      _numbered_el.width > 0, _numbered_el.width)

# The numbered editor takes the same font, direction and wrap rows as Edit Text.
_nm_dlg = qt_dialogs.edit_numbered_dialog(None, _numbered_el, _numbered_doc)
check("the numbered editor offers font, direction, gap and wrap fields",
      all(_nm_dlg.findChild(w, n) is not None for w, n in (
          (QComboBox, 'direction'), (QSpinBox, 'char_gap'),
          (QCheckBox, 'wrap'), (QComboBox, 'block_kind'))))
_nm_dlg.reject()
_nm_dlg = qt_dialogs.edit_numbered_dialog(None, _numbered_el, _numbered_doc)
_nm_dlg.findChild(QSpinBox, 'char_gap').setValue(7)
_nm_dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
_nm_zpl = _numbered_el.to_zpl()
check("OK writes the gap as ^FP and keeps the ^FN",
      _numbered_el.char_gap == 7 and '^FPH,7' in _nm_zpl
      and '^FN7"Batch"' in _nm_zpl, _nm_zpl)
_nm_dlg = qt_dialogs.edit_numbered_dialog(None, _numbered_el, _numbered_doc)
_nm_dlg.findChild(QCheckBox, 'wrap').setChecked(True)
_nm_dlg.findChild(QSpinBox, 'block_width').setValue(300)
_nm_dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
_nm_zpl = _numbered_el.to_zpl()
_nm_back = [e for e in zpl_parser.parse_zpl(_numbered_doc.to_zpl())[0].elements
            if getattr(e, 'field_number', None) == 7]
check("a wrapped numbered field writes ^FB before its ^FN and round-trips",
      '^FB300' in _nm_zpl and _nm_zpl.index('^FB300') < _nm_zpl.index('^FN7')
      and len(_nm_back) == 1 and isinstance(_nm_back[0].block, FieldBlock),
      _nm_zpl)

# An ID for Label.fill is an ^FX comment on the element, and every editor of an
# element that carries data has an ID row.
_nmx_el = _numbered_doc.add_text_element('Plain')
check("an element starts with no ID", _nmx_el.element_id == '')
_nmx_el.comments = ('keep me',)
_nmx_el.element_id = ' cust^omer '
check("an ID drops carets and edge blanks and keeps other comments",
      _nmx_el.element_id == 'cust omer' and 'keep me' in _nmx_el.comments)
_nmx_el.element_id = 'second'
check("setting an ID again replaces it, never adds one",
      [c for c in _nmx_el.comments if c.startswith('id:')] == ['id:second'])
_nmx_doc = zpl_parser.parse_zpl(
    "^XA^FO10,10^FXid:first^A0N,30,30^FDa^FS^FO10,60^A0N,30,30^FDb^FS^XZ")[0]
_nmx_back = zpl_parser.parse_zpl(_nmx_doc.to_zpl())[0]
check("the first element's ID stays on it through a save, not the label",
      _nmx_back.elements[0].element_id == 'first' and not _nmx_back.comments,
      (_nmx_back.elements[0].comments, _nmx_back.comments))
_nmx_el.element_id = ''
check("an emptied ID removes the tag", _nmx_el.comments == ('keep me',))

_nm_dlg = qt_dialogs.edit_numbered_dialog(None, _numbered_el, _numbered_doc)
_nm_dlg.findChild(_QLineEdit, 'element_id').setText('batch_no')
_nm_dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
check("the numbered editor's ID row gives the element its ID",
      _numbered_el.element_id == 'batch_no' and 'id:batch_no' in _numbered_doc.to_zpl())
for _label, _dlg, _el in (
        ("text", qt_dialogs.edit_text_dialog, _numbered_doc.add_text_element('T')),
        ("clock", qt_dialogs.edit_time_dialog, _numbered_doc.add_text_element('%H')),
        ("serial", qt_dialogs.edit_serial_dialog, _numbered_doc.add_text_element('1')),
        ("barcode", qt_dialogs.edit_barcode_dialog, BarcodeElement(0, 0, 80, 'AB')),
        ("symbol", qt_dialogs.edit_graphic_symbol_dialog, GraphicSymbolElement(0, 0, 'A'))):
    _args = (None, _el) if _label in ("barcode", "symbol") else (None, _el, _numbered_doc)
    _d = _dlg(*_args)
    _d.findChild(_QLineEdit, 'element_id').setText('n_' + _label)
    _d.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
    check(f"the {_label} editor has a ID row that gives the element its ID",
          _el.element_id == 'n_' + _label, _el.comments)
    _d = _dlg(*_args)
    check(f"the {_label} editor shows the ID it has",
          _d.findChild(_QLineEdit, 'element_id').text() == 'n_' + _label)
    _d.reject()
_nm_dlg = qt_dialogs.edit_numbered_dialog(None, _numbered_el, _numbered_doc)
_nm_dlg.findChild(QCheckBox, 'wrap').setChecked(False)
_nm_dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
check("unticking wrap removes the block and keeps the ^FN",
      _numbered_el.block is None and _numbered_el.field_number == 7)


# --- the commands that move or flip a whole label ---------------------------
# ^LH and ^LS displace every field: a label carrying one was drawn where its ^FO
# said and printed somewhere else, and a save dropped the command, so it then
# printed where the canvas had been showing it all along.

def _saved_body(zpl):
    out = zpl_parser.parse_zpl(zpl)[0].to_zpl().split('\n')
    return ' '.join(l for l in out if l.strip() and not l.startswith('^FX')
                    and l not in ('^XA', '^XZ', '^PW812', '^LL1218'))

_lh = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^LH100,100^FO50,50^A0N,30,30^FDx^FS^XZ")[0]
check("^LH lands the element where it will print",
      (_lh.elements[0].x, _lh.elements[0].y) == (150, 150),
      (_lh.elements[0].x, _lh.elements[0].y))
check("and comes back out of a save unchanged",
      _saved_body("^XA^PW812^LL1218^LH100,100^FO50,50^A0N,30,30^FDx^FS^XZ")
      == '^LH100,100 ^FO50,50 ^A0N,30,30 ^FDx^FS',
      _saved_body("^XA^PW812^LL1218^LH100,100^FO50,50^A0N,30,30^FDx^FS^XZ"))

# ^LS shifts fields left, so it subtracts where ^LH adds
_ls = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^LS30^FO50,50^A0N,30,30^FDx^FS^XZ")[0]
check("^LS shifts a field to the left", _ls.elements[0].x == 20, _ls.elements[0].x)
_both = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^LH100,100^LS30^FO50,50^A0N,30,30^FDx^FS^XZ")[0]
check("and the two compose, ^LS against ^LH",
      (_both.elements[0].x, _both.elements[0].y) == (120, 150),
      (_both.elements[0].x, _both.elements[0].y))

# A shift goes the other way for the fields after a ^POI, and only for those: the
# label is turned end for end once they are placed. Each x is where a ZT410 put
# the box, before the turn. A save writes one ^LS and one ^PO, so it has to put
# the difference into each ^FO.
_BOX, _BOX2 = '^FO50,50^GB40,30,30^FS', '^FO300,300^GB40,30,30^FS'
_turned_wrong = []
for _body, _at in ((f'^POI^LS25{_BOX}', [75]), (f'^LS25^POI{_BOX}', [75]),
                   (f'^POI^LS-25{_BOX}', [25]), (f'^PMY^LS25{_BOX}', [25]),
                   (f'^LS25{_BOX}^POI', [25]),
                   (f'^POI^LS25{_BOX}^PON{_BOX2}', [75, 275]),
                   (f'{_BOX}^LS25^POI{_BOX2}', [50, 325]),
                   (f'^LS25{_BOX}^POI{_BOX2}', [25, 325]),
                   (f'^LH100,100^POI^LS25{_BOX}', [175])):
    _zpl = f"^XA^PW832^LL600{_body}^XZ"
    _turned = zpl_parser.parse_zpl(_zpl)[0]
    _out = _turned.to_zpl()
    _again = zpl_parser.parse_zpl(_out)[0]
    if ([e.x for e in _turned.elements] != _at
            or [e.x for e in _again.elements] != _at
            or ZPLRenderer(832, 600).render(_zpl).tobytes()
            != ZPLRenderer(832, 600).render(_out).tobytes()):
        _turned_wrong.append((_body, _at, [e.x for e in _turned.elements], _out))
check("printed: ^LS shifts the fields after a ^POI to the right, and a save and "
      "the preview agree", not _turned_wrong, _turned_wrong)
_kept_shift = [
    (z, _saved_body(f"^XA^PW812^LL1218{z}^GB40,30,30^FS^XZ").split(' ')[:-2])
    for z in ('^LS30^FO50,50', '^LS60^FO50,50', '^LS-25^FO50,50',
              '^LH100,100^LS30^FO50,50')]
check("a ^LS and the ^FO after it are saved as the file has them, with no ^LH "
      "made up and no ^FO below 0",
      all(''.join(out) == z for z, out in _kept_shift), _kept_shift)
_flip_doc = zpl_parser.parse_zpl(f"^XA^PW832^LL600^LS25{_BOX}^XZ")[0]
_flip_doc.transform.invert = True
check("inverting a label with a shift leaves its fields where they are on it",
      zpl_parser.parse_zpl(_flip_doc.to_zpl())[0].elements[0].x == 25,
      _flip_doc.to_zpl())

# ^LT registers the label against the media; it does not lay fields out on it
_lt = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^LT10^FO50,50^A0N,30,30^FDx^FS^XZ")[0]
check("^LT moves nothing on the label",
      (_lt.elements[0].x, _lt.elements[0].y) == (50, 50),
      (_lt.elements[0].x, _lt.elements[0].y))
check("but is still written back rather than dropped",
      '^LT10' in _saved_body("^XA^PW812^LL1218^LT10^FO50,50^A0N,30,30^FDx^FS^XZ"),
      _saved_body("^XA^PW812^LL1218^LT10^FO50,50^A0N,30,30^FDx^FS^XZ"))

# "This command affects only fields that come after it"
_running = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO10,10^A0N,30,30^FDa^FS"
    "^LH100,100^FO50,50^A0N,30,30^FDb^FS^XZ")[0]
check("a ^LH part-way through leaves the fields before it alone",
      [(e.x, e.y) for e in _running.elements] == [(10, 10), (150, 150)],
      [(e.x, e.y) for e in _running.elements])
check("and no ^FO is written back negative, which ZPL has no room for",
      all(not part.startswith('-')
          for line in _running.to_zpl().split('\n') if line.startswith('^FO')
          for part in line[3:].split(',')),
      [l for l in _running.to_zpl().split('\n') if l.startswith('^FO')])

# The three flips round-trip, and the preview applies the two that are whole-
# image operations.
_flips = _saved_body("^XA^PW812^LL1218^POI^PMY^LRY^FO50,50^A0N,30,30^FDx^FS^XZ")
check("^PO, ^PM and ^LR all survive a save",
      '^POI' in _flips and '^PMY' in _flips and '^LRY' in _flips, _flips)
check("and none of the six is reported as unsupported any more",
      workflow.unsupported_commands(
          "^XA^LH1,1^LS1^LT1^POI^PMY^LRY^FO1,1^A0N,30,30^FDx^FS^XZ") == [])

# Printing must not depend on the printer already being clean of a previous
# job's ^LH/^LS/^PO/^PM/^LR - these are sticky at the printer and outlive the
# job that set them, so the print path asks to_zpl to say so even when one is
# at ZPL's own default. ^LH and ^LS were left out until a ZT410 drew a label
# 30 dots right and 20 down after another job's ^LH30,20, and 25 left after
# its ^LS25.
_lt_default = zpl_transforms.LabelTransform()
check("to_zpl(explicit_flips=True) states all five even at default, and no ^LT",
      _lt_default.to_zpl(explicit_flips=True)
      == "^LH0,0\n^LS0\n^PON\n^PMN\n^LRN\n",
      _lt_default.to_zpl(explicit_flips=True))
check("and the save path is unchanged: still nothing at default",
      _lt_default.to_zpl() == "", _lt_default.to_zpl())

_lt_flipped = zpl_transforms.LabelTransform()
_lt_flipped.invert = _lt_flipped.mirror = _lt_flipped.reverse = True
check("an already-flipped label states the flip, not both forms",
      _lt_flipped.to_zpl(explicit_flips=True)
      == "^LH0,0\n^LS0\n^POI\n^PMY\n^LRY\n",
      _lt_flipped.to_zpl(explicit_flips=True))

_print_doc = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO50,50^A0N,30,30^FDx^FS^XZ")[0]
check("Document.to_zpl(explicit_flips=True) threads through to the transform",
      all(tok in _print_doc.to_zpl(explicit_flips=True)
          for tok in ('^LH0,0', '^LS0', '^PON', '^PMN', '^LRN')),
      _print_doc.to_zpl(explicit_flips=True))
_print_home = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^LH30,20^LS5^FO50,50^A0N,30,30^FDx^FS^XZ")[0]
check("a label with a home and a shift of its own prints with those, once",
      [l for l in _print_home.to_zpl(explicit_flips=True).split('\n')
       if l[:3] in ('^LH', '^LS')] == ['^LH30,20', '^LS5'],
      _print_home.to_zpl(explicit_flips=True))
check("and a template stored on the printer states them after its ^DF",
      re.search(r'\^DFE:T\.ZPL\^FS\n(?s:.*)\^LH0,0\n\^LS0\n',
                workflow.build_template_upload(_print_doc, 'E', 'T')) is not None,
      workflow.build_template_upload(_print_doc, 'E', 'T')[:120])
check("but Document.to_zpl() (the save path) is untouched",
      not any(tok in _print_doc.to_zpl()
              for tok in ('^LH', '^LS', '^PON', '^PMN', '^LRN', '^POI',
                          '^PMY', '^LRY')),
      _print_doc.to_zpl())

_plain = _preview_ink("^XA^PW300^LL200^FO20,20^A0N,30,30^FDHg^FS", 300, 200)
check("the preview moves the ink by ^LH",
      _preview_ink("^XA^PW300^LL200^LH100,50^FO20,20^A0N,30,30^FDHg^FS", 300, 200)
      == (_plain[0] + 100, _plain[1] + 50, _plain[2], _plain[3]),
      _preview_ink("^XA^PW300^LL200^LH100,50^FO20,20^A0N,30,30^FDHg^FS", 300, 200))
check("^POI turns the finished label end for end",
      _preview_ink("^XA^PW300^LL200^POI^FO20,20^A0N,30,30^FDHg^FS", 300, 200)
      == (300 - _plain[0] - _plain[2], 200 - _plain[1] - _plain[3],
          _plain[2], _plain[3]),
      _preview_ink("^XA^PW300^LL200^POI^FO20,20^A0N,30,30^FDHg^FS", 300, 200))
check("and ^PMY mirrors it left to right",
      _preview_ink("^XA^PW300^LL200^PMY^FO20,20^A0N,30,30^FDHg^FS", 300, 200)
      == (300 - _plain[0] - _plain[2], _plain[1], _plain[2], _plain[3]),
      _preview_ink("^XA^PW300^LL200^PMY^FO20,20^A0N,30,30^FDHg^FS", 300, 200))
check("^LT moves the preview no more than it moves the model",
      _preview_ink("^XA^PW300^LL200^LT10^FO20,20^A0N,30,30^FDHg^FS", 300, 200)
      == _plain)

# A value left out, or that is no number, leaves what was in force, where these
# two read it as 0. Each place is where a ZT410 drew ^FO50,50.
_kept_wrong = []
for _head, _at in (('^LH30,20^LH', (80, 70)), ('^LH30,20^LH,50', (80, 100)),
                   ('^LH30,20^LH50', (100, 70)), ('^LH30,20^LHx,y', (80, 70)),
                   ('^LH30,20^LHx,50', (80, 100)),
                   ('^LH30,20^LH-10,5', (80, 55)),
                   ('^LH30,20^LH 40 , 50', (90, 100)),
                   ('^LH30,20^LH40x,50', (90, 100)),
                   ('^LH30,20^LH+40,50', (90, 100)),
                   ('^LS25^LS', (25, 50)), ('^LS25^LSx', (25, 50)),
                   ('^LS25^LS0', (50, 50)), ('^LS25^LS30x', (20, 50)),
                   ('^LS25^LS+30', (20, 50)), ('^LS-25', (75, 50))):
    _zpl = f"^XA^PW400^LL300{_head}^FO50,50^GB40,30,30^FS^XZ"
    _kept = zpl_parser.parse_zpl(_zpl)[0]
    _again = zpl_parser.parse_zpl(_kept.to_zpl())[0].elements[0]
    _drawn = ImageOps.invert(ZPLRenderer(400, 300).render(_zpl).convert('L'))
    _places = [(_kept.elements[0].x, _kept.elements[0].y),
               _drawn.getbbox()[:2], (_again.x, _again.y)]
    if _places != [_at] * 3:
        _kept_wrong.append((_head, _at, _places))
check("printed: a ^LH or ^LS value left out keeps the last one, on the canvas, "
      "in the preview and after a save", not _kept_wrong, _kept_wrong)
_kept_flags = [
    (z, getattr(zpl_parser.parse_zpl(f"^XA{z}^XZ")[0].transform, name))
    for z, name in (('^LRY^LR', 'reverse'), ('^LRY^LRX', 'reverse'),
                    ('^POI^PO', 'invert'), ('^POI^POX', 'invert'),
                    ('^PMY^PM', 'mirror'), ('^LRY^LRn', 'reverse'),
                    ('^POI^PON', 'invert'), ('^PMY^PMN', 'mirror'))]
check("printed: and so does a ^LR, ^PO or ^PM with no letter it knows",
      [on for _z, on in _kept_flags] == [True] * 5 + [False] * 3, _kept_flags)

# ^FX runs only to the next caret, so prose naming a command becomes that
# command. Junk parameters must not pass themselves off as an origin of 0,0.
_prose = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FX see ^LH for details^LH20,100"
    "^FO0,0^A0N,30,30^FDx^FS^XZ")[0]
check("prose naming ^LH in a comment does not become the origin",
      _prose.transform.home == (20, 100)
      and (_prose.elements[0].x, _prose.elements[0].y) == (20, 100),
      (_prose.transform.home, (_prose.elements[0].x, _prose.elements[0].y)))

# An ^FX the author wrote is content: a save keeps it, near where it was.
_noted = zpl_parser.parse_zpl(
    "^XA^FXSHIPPING LABEL^PW400^LL400^FO10,10^GB20,20,1^FS"
    "^FXsender\n^FO50,50^FXinside^A0N,30,30^FDx^FS"
    "^FO90,90^ZZ1^FS^FXorphan^FO70,70^GB5,5,1^FS^FXthe end^XZ")[0]
_noted_out = _noted.to_zpl()
check("a comment ahead of every field is the label's, written after ^XA",
      _noted.comments == ['SHIPPING LABEL']
      and _noted_out.startswith("^XA\n^FXSHIPPING LABEL\n"), _noted_out)
check("a comment ahead of or inside a field travels with that element",
      _noted.elements[1].comments == ('sender', 'inside')
      and "^FXsender\n^FXinside\n^FO50,50" in _noted_out,
      [e.comments for e in _noted.elements])
check("a field that builds nothing does not swallow the comment after it",
      _noted.elements[2].comments == ('orphan',),
      [e.comments for e in _noted.elements])
check("a comment after the last field is written before ^XZ",
      _noted.trailing_comments == ['the end']
      and _noted_out.endswith("^FXthe end\n^XZ"), _noted_out)
check("designer keys are not taken for comments",
      not any('DESIGNER' in c for c in _noted.comments + _noted.trailing_comments)
      and _noted_out.count('^FXDESIGNER_DPI') == 1, _noted_out)
check("a label with comments saves the same twice",
      zpl_parser.parse_zpl(_noted_out)[0].to_zpl() == _noted_out)
_hidden_note = zpl_parser.parse_zpl(
    "^XA^PW400^LL400^FO1,1^GB5,5,1^FS"
    "^FXhidden one\n^FXDESIGNER_GROUP:1\n^FXDESIGNER_NOPRINT:"
    + base64.b64encode(b"^FO10,10^GB20,20,1^FS\n").decode()
    + "\n^FXDESIGNER_GROUP:1\n^FO30,30^GB9,9,1^FS^XZ")[0]
_hidden_out = _hidden_note.to_zpl()
check("a hidden grouped element keeps its comment ahead of its markers",
      "^FXhidden one\n^FXDESIGNER_GROUP:1\n^FXDESIGNER_NOPRINT:" in _hidden_out
      and [(e.comments, e.group, e.print_enabled)
           for e in zpl_parser.parse_zpl(_hidden_out)[0].elements]
      == [((), None, True), (('hidden one',), (1,), False),
          ((), (1,), True)], _hidden_out)
check("a label that is only a note is still empty",
      zpl_parser.parse_zpl("^XA^FX only a note^XZ")[0].is_empty())

# The fixtures, as whole files
_home_raw = (FIXTURES / 'label_home.zpl').read_text()
_home_doc = zpl_parser.parse_zpl(_home_raw)[0]
check("the preprinted-stock fixture places every field below the header",
      [(e.x, e.y) for e in _home_doc.elements]
      == [(20, 100), (20, 140), (20, 180), (20, 260)],
      [(e.x, e.y) for e in _home_doc.elements])
check("and writes its ^LH back with the ^FO it came in with",
      '^LH20,100' in _home_doc.to_zpl() and '^FO0,0' in _home_doc.to_zpl(),
      [l for l in _home_doc.to_zpl().split('\n') if l.startswith(('^LH', '^FO'))])
_flip_raw = (FIXTURES / 'flipped_label.zpl').read_text()
_flip_doc = zpl_parser.parse_zpl(_flip_raw)[0]
check("the flipped fixture keeps both flips",
      _flip_doc.transform.invert and _flip_doc.transform.mirror,
      (_flip_doc.transform.invert, _flip_doc.transform.mirror))
check("and neither fixture reports anything unsupported",
      workflow.unsupported_commands(_home_raw) == []
      and workflow.unsupported_commands(_flip_raw) == [])

# Undo holds whole documents, so a shared transform would rewrite every entry
_tdoc = zpl_parser.parse_zpl(_home_raw)[0]
_tsnap = _tdoc.snapshot()
_tdoc.transform.home = (999, 999)
_tdoc.restore(_tsnap)
check("an undo snapshot does not share the transform",
      _tdoc.transform.home == (20, 100), _tdoc.transform.home)

# --- ^PQ: print quantity -----------------------------------------------------
# The most common command this designer had never modelled: a label saying
# "print 5 copies" opened and saved (or printed) came back saying "print 1".

_pq = zpl_parser.parse_zpl("^XA^PQ5,2,1,Y,N^XZ")[0]
check("^PQ sets quantity, pause count, replicates and both flags",
      (_pq.print_quantity, _pq.print_pause_count, _pq.print_replicates,
       _pq.print_override_pause, _pq.print_cut_on_error)
      == (5, 2, 1, True, False),
      (_pq.print_quantity, _pq.print_pause_count, _pq.print_replicates,
       _pq.print_override_pause, _pq.print_cut_on_error))

_no_pq = zpl_parser.parse_zpl("^XA^XZ")[0]
check("a format with no ^PQ defaults to one copy and no options",
      (_no_pq.print_quantity, _no_pq.print_pause_count,
       _no_pq.print_replicates, _no_pq.print_override_pause,
       _no_pq.print_cut_on_error)
      == (1, 0, 0, False, True))
check("and writes back no ^PQ line at all", '^PQ' not in _no_pq.to_zpl())

check("a quantity on its own round-trips as just ^PQ5",
      '^PQ5' in zpl_parser.parse_zpl("^XA^PQ5^XZ")[0].to_zpl().split('\n'))
check("a later parameter forces the earlier ones to be spelled too",
      '^PQ1,3' in zpl_parser.parse_zpl("^XA^PQ1,3^XZ")[0].to_zpl().split('\n'))
check("and every parameter round-trips together",
      '^PQ5,2,1,Y' in zpl_parser.parse_zpl("^XA^PQ5,2,1,Y^XZ")[0].to_zpl().split('\n'))
# The fifth, cut-on-error, defaults to Y: dropping an N sent the printer back to
# cutting after every voided RFID label.
check("cut-on-error N survives a save",
      '^PQ50,10,5,Y,N' in
      zpl_parser.parse_zpl("^XA^PQ50,10,5,Y,N^XZ")[0].to_zpl().split('\n'))
check("and on its own forces the four before it to be spelled",
      '^PQ1,0,0,N,N' in
      zpl_parser.parse_zpl("^XA^PQ1,0,0,N,N^XZ")[0].to_zpl().split('\n'))
check("while an explicit Y, the default, is trimmed away",
      '^PQ5' in zpl_parser.parse_zpl("^XA^PQ5,0,0,N,Y^XZ")[0].to_zpl().split('\n'))

check("^PQ is no longer reported as something a save would drop",
      workflow.unsupported_commands("^XA^PQ5,1,0,Y^XZ") == [])

# --- ^CV: code validation ----------------------------------------------------
# A switch asking the printer to check each barcode's data as it prints. It
# says nothing about where anything sits, so there is nothing to draw - but a
# file carrying it was met with the "does not understand" dialog and lost it
# on save. The manual's own example, with the EAN-13 that is valid.

_cv_example = "^XA^CVY^FO50,50^BEN,100,Y,N^FD9782345678907^FS^XZ"
_cv = zpl_parser.parse_zpl(_cv_example)[0]
check("^CVY turns code validation on", _cv.code_validation is True)
check("^CVN, a bare ^CV and no ^CV at all leave it off",
      not zpl_parser.parse_zpl("^XA^CVN^XZ")[0].code_validation
      and not zpl_parser.parse_zpl("^XA^CV^XZ")[0].code_validation
      and not zpl_parser.parse_zpl("^XA^XZ")[0].code_validation)
check("the switch is read wherever it appears, and the last one wins",
      zpl_parser.parse_zpl(
          "^XA^CVN^FO1,1^BCN,50^FD1^FS^CVY^XZ")[0].code_validation is True)

check("^CVY round-trips through a save", '^CVY' in _cv.to_zpl().split('\n'))
check("and is written before the barcodes it checks",
      _cv.to_zpl().index('^CVY') < _cv.to_zpl().index('^FO'))
check("a format that never said ^CV writes none back",
      '^CV' not in zpl_parser.parse_zpl("^XA^XZ")[0].to_zpl())
check("nor does one that said ^CVN, which is ZPL's own default",
      '^CV' not in zpl_parser.parse_zpl("^XA^CVN^XZ")[0].to_zpl())

# Sticky at the printer "from format to format", like ^PO/^PM/^LR, so the
# print path has to say so even when it is off.
_cv_plain = zpl_parser.parse_zpl("^XA^PW812^LL1218^FO50,50^A0N,30,30^FDx^FS^XZ")[0]
check("printing states ^CVN for a label that does not validate",
      '^CVN' in _cv_plain.to_zpl(explicit_flips=True).split('\n'),
      _cv_plain.to_zpl(explicit_flips=True))
check("and ^CVY for one that does",
      '^CVY' in _cv.to_zpl(explicit_flips=True).split('\n'))
check("while the save path goes on writing nothing at default",
      '^CV' not in _cv_plain.to_zpl())

check("^CV is no longer reported as something a save would drop",
      workflow.unsupported_commands(_cv_example) == [])
_cv_raw = (FIXTURES / 'code_validation.zpl').read_text()
check("the fixture reads as one barcode and reports nothing",
      len(zpl_parser.parse_zpl(_cv_raw)[0].elements) == 1
      and zpl_parser.parse_zpl(_cv_raw)[0].code_validation
      and workflow.unsupported_commands(_cv_raw) == [])

# The manual's second label is a QR code spelled ^BQN2,3, with the comma after
# the orientation missing (page 161). The orientation is one letter, so the 2
# is the model and the 3 the magnification. Reading "N2" as the orientation
# opened the symbol at the default magnification, and a save wrote that back.
_cv_qr = zpl_parser.parse_zpl(
    "^XA^CVY^FO50,50^BQN2,3^FDHM,BQRCODE-22^FS^XZ")[0].elements[0]
check("the manual's ^BQN2,3 reads as orientation N, model 2, magnification 3",
      (_cv_qr.orientation, _cv_qr.qr_model, _cv_qr.module_width)
      == ('N', 2, 3),
      (_cv_qr.orientation, _cv_qr.qr_model, _cv_qr.module_width))
check("and a save writes the comma it was missing",
      '^BQN,2,3' in _cv_qr.to_zpl().split('\n'), _cv_qr.to_zpl())
check("the same holds for any barcode command: ^BCN100 is 100 dots tall",
      zpl_parser.parse_zpl(
          "^XA^FO0,0^BCN100^FD123^FS^XZ")[0].elements[0].bar_height == 100)

check("^CV draws nothing in the preview",
      _preview_ink("^XA^PW300^LL200^CVY^FO20,20^A0N,30,30^FDHg^FS", 300, 200)
      == _preview_ink("^XA^PW300^LL200^FO20,20^A0N,30,30^FDHg^FS", 300, 200))

# --- ^CI, ^CW, ^FL: encoding and font identity ------------------------------
# Which bytes mean which glyphs: the encoding the field data is in, a letter
# assigned to a downloaded font, and a font linked to another for the glyphs
# it lacks. None of them draws anything, and all three were met with the
# "does not understand" dialog and lost on save - after which a ^CI28 file's
# UTF-8 text printed as CP850 mojibake.

def _header(zpl):
    """The lines a save writes ahead of the first field."""
    out = zpl_parser.parse_zpl(zpl)[0].to_zpl().split('\n')
    return out[:next((i for i, l in enumerate(out) if l.startswith('^FO')),
                     len(out))]

check("^CI28 is carried as the encoding",
      zpl_parser.parse_zpl("^XA^CI28^XZ")[0].encoding == '28')
check("and a remap table rides along verbatim - the manual's own example",
      zpl_parser.parse_zpl(
          "^XA^CI0,21,36^FO100,200^A0N50,50^FD$0123^FS^XZ")[0].encoding
      == '0,21,36')
check("a bare ^CI, one that names no number, and no ^CI at all carry nothing",
      zpl_parser.parse_zpl("^XA^CI^XZ")[0].encoding is None
      and zpl_parser.parse_zpl("^XA^CIx^XZ")[0].encoding is None
      and zpl_parser.parse_zpl("^XA^XZ")[0].encoding is None)
check("the first ^CI wins: a trailing reset is not what the fields were "
      "written under",
      zpl_parser.parse_zpl(
          "^XA^CI28^FO1,1^A0N,9,9^FDx^FS^CI0^XZ")[0].encoding == '28')

check("an ASCII label under ^CI6 goes on carrying it, at the top",
      '^CI6' in _header("^XA^CI6^FO1,1^A0N,9,9^FD[x]^FS^XZ"),
      _header("^XA^CI6^FO1,1^A0N,9,9^FD[x]^FS^XZ"))
check("a label holding non-ASCII is written ^CI28 - the bytes are UTF-8",
      '^CI28' in _header("^XA^FO1,1^A0N,9,9^FDGrüße^FS^XZ"),
      _header("^XA^FO1,1^A0N,9,9^FDGrüße^FS^XZ"))
_ci6_edited = _header("^XA^CI6^FO1,1^A0N,9,9^FDGrüße^FS^XZ")
check("whatever the file said: ^CI6 with non-ASCII in it becomes ^CI28",
      '^CI28' in _ci6_edited and '^CI6' not in _ci6_edited, _ci6_edited)
check("a plain ASCII label saves with no ^CI, byte-identical to before",
      '^CI' not in _cv_plain.to_zpl())
check("but printing states ^CI28 for it - sticky at the printer like ^CV",
      '^CI28' in _cv_plain.to_zpl(explicit_flips=True).split('\n'))
check("and states the file's own ^CI when it carried one",
      '^CI6' in zpl_parser.parse_zpl(
          "^XA^CI6^FO1,1^A0N,9,9^FDx^FS^XZ")[0].to_zpl(
              explicit_flips=True).split('\n'))
_hidden_unicode = zpl_parser.parse_zpl("^XA^FO1,1^A0N,9,9^FDGrüße^FS^XZ")[0]
_hidden_unicode.elements[0].print_enabled = False
check("a hidden non-ASCII element does not force ^CI28: it does not print",
      '^CI' not in _hidden_unicode.to_zpl(), _hidden_unicode.to_zpl())

# A ZT410 leaves every \ and ~ out of a QR code whose data is all ASCII under
# ^CI28, which printing states, and keeps them under ^CI0. It has a cent sign for
# a \ in text under both, and in the line of text under a bar code under every
# ^CI, until ^CI0's own \, at 31, is put where that is. So such a field is written
# under ^CI0 with that done, and it is undone, and ^CI28 stated again, after it
_ON, _OFF = ['^CI0,31,92'], ['^CI0,92,92', '^CI28']
def _sent(zpl, printing=True):
    """What a label becomes, saved or sent: its lines but for the set-up."""
    _doc = zpl_parser.parse_zpl(f"^XA{zpl}^XZ")[0]
    _out = _doc.to_zpl(explicit_flips=printing)
    if zpl_parser.parse_zpl(_out)[0].to_zpl(explicit_flips=printing) != _out:
        return ['read back as something else', _out]
    return [_l for _l in _out.split('\n') if _l.startswith(
        ('^CI', '^BQ', '^FD', '^FH', '^FN', '^BX', '^FXDESIGNER_NOPRINT'))]

_wifi = '^FO9,9^BQN,2,5^FDQA,WIFI:S:a\\;b;;^FS'
check("a QR code with a backslash is printed under ^CI0, the rest under ^CI28",
      _sent(_wifi + '^FO9,300^A0N,20,20^FDcaf\u00e9^FS')
      == ['^CI28'] + _ON + ['^BQN,2,5', '^FDQA,WIFI:S:a\\;b;;^FS'] + _OFF
      + ['^FDcaf\u00e9^FS'],
      _sent(_wifi + '^FO9,300^A0N,20,20^FDcaf\u00e9^FS'))
check("one with a ~ too, however it is typed",
      _sent('^FO9,9^BQN,2,5^FH^FDQA,x.y/_7En^FS')
      == ['^CI28'] + _ON + ['^BQN,2,5', '^FH_^FDQA,x.y/_7En^FS'] + _OFF,
      _sent('^FO9,9^BQN,2,5^FH^FDQA,x.y/_7En^FS'))
check("but not one that loses nothing, nor another kind of bar code",
      [_sent(_f).count('^CI0,31,92') for _f in (
          '^FO9,9^BQN,2,5^FDQA,https://x.y/?a=b_c^FS',
          '^FO9,9^BQN,2,5^FDQA,caf\u00e9\\^FS',
          '^FO9,9^BXN,5,200^FDa\\b^FS')] == [0, 0, 0])
check("nor under a ^CI the label gives that keeps them",
      _sent('^CI0' + _wifi)[0] == '^CI0' and '^CI0,31,92' not in _sent('^CI0' + _wifi),
      _sent('^CI0' + _wifi))
check("a save does so only where it writes ^CI28 itself",
      '^CI0,31,92' not in _sent(_wifi, False) and '^CI28' not in _sent(_wifi, False)
      and _sent('^CI28' + _wifi, False)[:2] == ['^CI28', '^CI0,31,92'],
      (_sent(_wifi, False), _sent('^CI28' + _wifi, False)))
check("one whose bytes are counted by hand loses other punctuation as well",
      [zpl_qr.loses_characters(_d) for _d in (
          'QM,B0005a,b;c', 'QM,B0005a,bcd', 'QA,a,b;c', 'a\\b', 'QA,ab',
          'D0102C1,QA,a~b', '')]
      == [True, False, False, True, False, True, False],
      [zpl_qr.loses_characters(_d) for _d in (
          'QM,B0005a,b;c', 'QM,B0005a,bcd', 'QA,a,b;c', 'a\\b', 'QA,ab',
          'D0102C1,QA,a~b', '')])
_two = zpl_parser.parse_zpl(f"^XA{_wifi}^XZ")[0]
_two.elements[0].print_enabled = False
check("one that is not printed is kept as it was, and nothing goes round it",
      '^CI0,31,92' not in _two.to_zpl(explicit_flips=True))

_path = '^FO9,9^A0N,40,40^FDC:\\dir^FS'
check("text with a backslash is printed under ^CI0, the rest under ^CI28",
      _sent(_path + '^FO9,99^A0N,40,40^FDab^FS')
      == ['^CI28'] + _ON + ['^FDC:\\dir^FS'] + _OFF + ['^FDab^FS'],
      _sent(_path + '^FO9,99^A0N,40,40^FDab^FS'))
_plain_text = [
    '^A0N,40,40^FDcaf\u00e9\\b^FS',             # ^CI0 has not the bytes of
    '^A0N,40,40^FH^FDcaf_C3_A9\\b^FS',
    '^AEN,28,15^FDa\\b^FS', '^AHN,21,13^FDA\\B^FS',     # print one anyway
    '^A0N,30,30^FB200,2^FDa\\&b\\c^FS',         # a new line, and one dropped
    '^A0N,40,40^FDA\\1^SNA\\1,1,N^FS',          # none does whatever is done
    '^FC%,{,#^A0N,40,40^FDa\\%Y^FS']
check("but not one beside a letter ^CI0 would spell otherwise, in a font that "
      "prints one anyway, that no backslash prints in, or that nothing would help",
      [_f for _f in _plain_text if '^CI0,31,92' in _sent('^FO9,9' + _f)] == [],
      [_sent('^FO9,9' + _f) for _f in _plain_text])
check("a block's is where the printer finds one, and a ^CW'd E is not font E",
      ['^CI0,31,92' in _sent(_f) for _f in (
          '^FO9,9^A0N,30,30^FB200,2^FDa\\\\b^FS',
          '^FO9,9^A0N,30,30^TBN,200,60^FDa\\&b^FS',
          '^CWE,E:MINE.TTF^FO9,9^AEN,28,15^FDa\\b^FS',
          '^FO9,9^A@N,30,30,E:MINE.TTF^FDa\\b^FS')] == [True] * 4)
check("the line under a Code 128 has ^CI0's cent sign turned to a backslash, "
      "and turned back",
      _sent('^FO9,9^BY2^BCN,60,Y,N,N,A^FDC:\\\\dir^FS' + '^FO9,99^A0N,40,40^FDab^FS')
      == ['^CI28'] + _ON + ['^FDC:\\\\dir^FS'] + _OFF + ['^FDab^FS'],
      _sent('^FO9,9^BY2^BCN,60,Y,N,N,A^FDC:\\\\dir^FS^FO9,99^A0N,40,40^FDab^FS'))
check("but not with no line, no backslash in it, or in font E",
      [_f for _f in ('^BCN,60,N^FDa\\b^FS', '^BCN,60,Y,N,N,A^FDa\\b^FS',
                     '^AEN,28,15^BCN,60^FDa\\b^FS')
       if '^CI0,31,92' in _sent('^FO9,9^BY2' + _f)] == [])
check("nor is any of it done under a ^CI of the label's own, or in a save "
      "that writes none",
      [_sent(_c + _path)[:2] for _c in ('^CI0', '^CI13', '^CI27')]
      == [[_c, '^FDC:\\dir^FS'] for _c in ('^CI0', '^CI13', '^CI27')]
      and _sent(_path, False) == ['^FDC:\\dir^FS']
      and _sent('^CI28' + _path, False)[:2] == ['^CI28', '^CI0,31,92'],
      [_sent(_c + _path) for _c in ('^CI0', '^CI13', '^CI27')])
_grouped = zpl_parser.parse_zpl(
    f'^XA^FXmine^FXDESIGNER_GROUP:1\n{_path}^FXDESIGNER_GROUP:1\n{_wifi}^XZ')[0]
_grouped_out = _grouped.to_zpl(explicit_flips=True)
check("a comment and a group marker stay directly in front of their field",
      '^CI0,31,92\n^FX' in _grouped_out
      and [_e.group for _e in zpl_parser.parse_zpl(_grouped_out)[0].elements]
      == [_e.group for _e in _grouped.elements], _grouped_out)
check("a recall's data does not say what it is for, so with a backslash it "
      "has what any field needs, and a QR code's switches with a ~ what that does",
      _sent('^XFE:A.ZPL^FS^FN1^FDa\\b^FS^FN2^FH^FDQA,a_7Eb^FS^FN3^FDab^FS'
            '^FN4^FDcaf\u00e9\\^FS')
      == ['^CI28'] + _ON + ['^FN1^FDa\\b^FS'] + _OFF
      + _ON + ['^FN2^FH_^FDQA,a_7Eb^FS'] + _OFF
      + ['^FN3^FDab^FS', '^FN4^FDcaf\u00e9\\^FS'],
      _sent('^XFE:A.ZPL^FS^FN1^FDa\\b^FS^FN2^FH^FDQA,a_7Eb^FS^FN3^FDab^FS'
            '^FN4^FDcaf\u00e9\\^FS'))

_cw = zpl_parser.parse_zpl(
    "^XA^CWQ,E:MYFONT.TTF^FO20,20^AQN,30,30^FDx^FS^XZ")[0]
check("^CW is carried by letter, verbatim",
      _cw.font_identifiers == {'Q': 'Q,E:MYFONT.TTF'}, _cw.font_identifiers)
check("and the ^A that calls the letter still writes the letter",
      '^AQN,30,30' in _cw.to_zpl().split('\n'), _cw.to_zpl())
check("a letter assigned twice keeps its place and takes the last",
      list(zpl_parser.parse_zpl(
          "^XA^CWQ,E:ONE.TTF^CWA,R:TWO.FNT^CWQ,R:THREE.FNT^XZ"
      )[0].font_identifiers.items())
      == [('Q', 'Q,R:THREE.FNT'), ('A', 'A,R:TWO.FNT')])
check("the manual's built-in replacement round-trips as it was",
      '^CWA,R:MYFONT.FNT' in _saved_body("^XA^CWA,R:MYFONT.FNT^XZ"),
      _saved_body("^XA^CWA,R:MYFONT.FNT^XZ"))
check("a ^CW with no letter is ignored",
      zpl_parser.parse_zpl("^XA^CW^XZ")[0].font_identifiers == {}
      and zpl_parser.parse_zpl("^XA^CW,E:X.TTF^XZ")[0].font_identifiers == {})

_fl_example = "^XA^FLE:ANMDJ.TTF,E:SWISS721.TTF,1^FS^XZ"
check("^FL round-trips with the ^FS the manual gives it",
      '^FLE:ANMDJ.TTF,E:SWISS721.TTF,1^FS' in _saved_body(_fl_example),
      _saved_body(_fl_example))
check("and two of them keep their order - an unlink after a link is not "
      "the same as neither",
      zpl_parser.parse_zpl(
          "^XA^FLE:A.TTF,E:B.TTF,1^FS^FLE:A.TTF,E:B.TTF,0^FS^FL^XZ"
      )[0].font_links == ['E:A.TTF,E:B.TTF,1', 'E:A.TTF,E:B.TTF,0'])

_identity_raw = (FIXTURES / 'font_identity.zpl').read_text()
_identity = zpl_parser.parse_zpl(_identity_raw)[0]
_identity_lines = _identity.to_zpl().split('\n')
check("the fixture reads as one text element reading Grüße",
      len(_identity.elements) == 1 and _identity.elements[0].text == 'Grüße')
check("and writes all three back ahead of ^PW and the first field",
      _identity_lines.index('^CI28') < _identity_lines.index('^PW406')
      and _identity_lines.index('^CWQ,E:MYFONT.TTF') < _identity_lines.index('^PW406')
      and (_identity_lines.index('^FLE:ANMDJ.TTF,E:SWISS721.TTF,1^FS')
           < _identity_lines.index('^PW406')),
      _identity_lines)
check("none of the three is reported as something a save would drop",
      workflow.unsupported_commands(_identity_raw) == []
      and workflow.unsupported_commands("^XA^CWA,R:MYFONT.FNT^XZ") == []
      and workflow.unsupported_commands(_fl_example) == []
      and workflow.unsupported_commands(
          "^XA^CI0,21,36^FO100,200^A0N50,50^FD$0123^FS^XZ") == [])
check("a format that is only a ^CW is not empty - it is the manual's example",
      not zpl_parser.parse_zpl("^XA^CWA,R:MYFONT.FNT^XZ")[0].is_empty()
      and not zpl_parser.parse_zpl(_fl_example)[0].is_empty())

check("^CI, ^CW and ^FL draw nothing in the preview",
      _preview_ink("^XA^PW300^LL200^CI28^CWQ,E:X.TTF^FLE:A.TTF,E:B.TTF,1^FS"
                   "^FO20,20^A0N,30,30^FDHg^FS", 300, 200)
      == _preview_ink("^XA^PW300^LL200^FO20,20^A0N,30,30^FDHg^FS", 300, 200))

# A file that is not UTF-8 used to fail to open outright - every read was
# open(..., encoding='utf-8'). It is read by the ^CI it declares now, and a
# save then converts it to UTF-8 with ^CI28, which prints the same glyphs.
_decode = zpl_parser.decode_file
check("a UTF-8 file decodes as itself, with no code page to report",
      _decode('^XA^FDGrüße^FS^XZ'.encode('utf-8')) == ('^XA^FDGrüße^FS^XZ', None))
check("a UTF-8 BOM - the manual's alternative to ^CI28 - is dropped, not kept "
      "as a stray character ahead of ^XA",
      _decode(b'\xef\xbb\xbf' + '^XA^FDx^FS^XZ'.encode('utf-8'))
      == ('^XA^FDx^FS^XZ', None))
check("a UTF-16 file is read by its BOM",
      _decode('^XA^FDGrüße^FS^XZ'.encode('utf-16')) == ('^XA^FDGrüße^FS^XZ', None))
check("a ^CI0 file with é as the CP850 byte 0x82 opens as é and says so",
      _decode(b'^XA^CI0^FO1,1^A0N,9,9^FDcaf\x82^FS^XZ')
      == ('^XA^CI0^FO1,1^A0N,9,9^FDcafé^FS^XZ', 'cp850'))
check("no ^CI at all reads as ^CI0 - the power-up value a printer would use",
      _decode(b'^XA^FDcaf\x82^FS^XZ') == ('^XA^FDcafé^FS^XZ', 'cp850'))
check("a ^CI27 file with é as the CP1252 byte 0xE9 opens as é",
      _decode(b'^XA^CI27^FDcaf\xe9^FS^XZ') == ('^XA^CI27^FDcafé^FS^XZ', 'cp1252'))
check("a ^CI15 file reads as Shift-JIS",
      _decode(b'^XA^CI15^FD\x93\xfa\x96\x7b^FS^XZ') == ('^XA^CI15^FD日本^FS^XZ', 'shift_jis'))
_refused = []
for _bad in (b'^XA^CI16^FDcaf\xe9^FS^XZ', b'^XA^CI28^FDcaf\xe9^FS^XZ'):
    try:
        _decode(_bad)
    except ValueError as e:
        _refused.append(str(e))
check("a table-driven ^CI16, or a ^CI28 that is not UTF-8, is refused by "
      "name rather than guessed at",
      len(_refused) == 2 and '^CI16' in _refused[0] and '^CI28' in _refused[1],
      _refused)

_cp850_doc = zpl_parser.parse_zpl(
    _decode(b'^XA^CI0^FO1,1^A0N,9,9^FDcaf\x82^FS^XZ')[0])[0]
check("and once open, such a file carries its ^CI0 and its é",
      _cp850_doc.encoding == '0' and _cp850_doc.elements[0].text == 'café')
check("so a save converts it: UTF-8 bytes under ^CI28, the same glyphs",
      '^CI28' in _cp850_doc.to_zpl().split('\n')
      and '^CI0' not in _cp850_doc.to_zpl()
      and 'caf\xc3\xa9'.encode('latin-1') in _cp850_doc.to_zpl().encode('utf-8'),
      _cp850_doc.to_zpl())

_cp850_path = os.path.join(tmp, 'cp850.zpl')
with open(_cp850_path, 'wb') as f:
    f.write(b'^XA^PW300^LL200^CI0^FO20,20^A0N,30,30^FDcaf\x82^FS^XZ')
check("read_file() reads from disk the same way",
      zpl_parser.read_file(_cp850_path)
      == ('^XA^PW300^LL200^CI0^FO20,20^A0N,30,30^FDcafé^FS^XZ', 'cp850'))
check("and the file-chooser preview renders such a file rather than failing",
      ZPLRenderer(300, 200).render_from_file(_cp850_path).size == (300, 200))
check("the notice names the code page and what a save will do",
      'cp850' in workflow.decoded_notice('cp850')[0]
      and '^CI28' in workflow.decoded_notice('cp850')[1])

# --- ^PR, ^MD, ^MM, ^MN, ^MT: print and media settings ---------------------
# The printer's speed, darkness, print mode, media tracking and media type -
# what a generator's header sets ahead of the first field. None draws
# anything, and all five were met with the "does not understand" dialog and
# lost on save, after which the printer ran the label on whatever it had last
# been told.

_media = zpl_parser.parse_zpl(
    "^XA^PR6,6,2^MD-9^MMC,Y^MNM,20^MTD^FO1,1^A0N,9,9^FDx^FS^XZ")[0]
check("each of the five is carried verbatim, in the order it came",
      list(_media.media_settings.items())
      == [('^PR', '6,6,2'), ('^MD', '-9'), ('^MM', 'C,Y'), ('^MN', 'M,20'),
          ('^MT', 'D')], _media.media_settings)
check("a second ^MD keeps the first one's place and takes its value - two "
      "^MDs do not add up",
      list(zpl_parser.parse_zpl(
          "^XA^MD-6^PR4^FO1,1^A0N,9,9^FDx^FS^MD2^XZ"
      )[0].media_settings.items()) == [('^MD', '2'), ('^PR', '4')])
check("one with no value is ignored, as the printer ignores it, and does not "
      "wipe out an earlier one",
      zpl_parser.parse_zpl("^XA^MD10^MD^MM^XZ")[0].media_settings
      == {'^MD': '10'})

_media_header = _header(
    "^XA^PR6,6,2^MD-9^MMC,Y^MNM,20^MTD^PW812^LL1218"
    "^FO1,1^A0N,9,9^FDx^FS^XZ")
check("a save writes them back ahead of ^PW, one line each, as spelled",
      _media_header[_media_header.index('^PR6,6,2'):
                    _media_header.index('^PW812')]
      == ['^PR6,6,2', '^MD-9', '^MMC,Y', '^MNM,20', '^MTD'], _media_header)
check("a format that carried none writes none - existing files unchanged",
      not any(l[:3] in zpl_parser.MEDIA_SETTINGS
              for l in _cv_plain.to_zpl().split('\n')))
_media_lines = [l for l in _media.to_zpl(explicit_flips=True).split('\n')
                if l[:3] in zpl_parser.MEDIA_SETTINGS]
check("printing sends the same lines - none of the five has an off to state",
      _media_lines == ['^PR6,6,2', '^MD-9', '^MMC,Y', '^MNM,20', '^MTD'],
      _media_lines)
check("and adds none for a label that carried none",
      not any(l[:3] in zpl_parser.MEDIA_SETTINGS
              for l in _cv_plain.to_zpl(explicit_flips=True).split('\n')))
check("a label with them saves the same twice",
      zpl_parser.parse_zpl(_media.to_zpl())[0].to_zpl() == _media.to_zpl())

# ZebraDesigner's own shape: a set-up format of its own ahead of the label,
# then ^MMT at the top of it. What is still left behind is still named.
_designer_header = (
    "^XA~TA000~JSN^LT0^MNW^MTT^PON^PMN^LH0,0^JMA^PR6,6~SD15^JUS^LRN^CI0^XZ"
    "^XA^MMT^PW812^LL1218^LS0^FT10,40^A0N,30,30^FDx^FS^PQ1,0,1,Y^XZ")
check("a generator's set-up header keeps all four of its settings",
      [l for l in _header(_designer_header) if l[:3] in zpl_parser.MEDIA_SETTINGS]
      == ['^MNW', '^MTT', '^PR6,6', '^MMT'], _header(_designer_header))
check("and is warned about only for what a save still drops",
      workflow.unsupported_commands(_designer_header)
      == ['~TA', '~JS', '^JM', '~SD', '^JU'],
      workflow.unsupported_commands(_designer_header))

_media_raw = (FIXTURES / 'media_settings.zpl').read_text()
_media_doc = zpl_parser.parse_zpl(_media_raw)[0]
_media_fixture_lines = _media_doc.to_zpl().split('\n')
check("the fixture reads as one text element and reports nothing",
      len(_media_doc.elements) == 1
      and _media_doc.elements[0].text == 'SHIP TO'
      and workflow.unsupported_commands(_media_raw) == [])
check("and writes all five back ahead of ^PW and the first field",
      _media_fixture_lines[_media_fixture_lines.index('^MMT'):
                           _media_fixture_lines.index('^PW812')]
      == ['^MMT', '^MNW', '^MTT', '^PR6,6', '^MD10'], _media_fixture_lines)
check("a format that is only a print rate is not empty",
      not zpl_parser.parse_zpl("^XA^PR6,6^XZ")[0].is_empty())

check("^PR, ^MD, ^MM, ^MN and ^MT draw nothing in the preview",
      _preview_ink("^XA^PW300^LL200^PR2^MD30^MMC^MNN^MTD"
                   "^FO20,20^A0N,30,30^FDHg^FS", 300, 200)
      == _preview_ink("^XA^PW300^LL200^FO20,20^A0N,30,30^FDHg^FS", 300, 200))

# --- printer_io.send_command(): the console's text-in/text-out wrapper -----
# It should encode the command as UTF-8, pass it through to send() with
# nothing added but a line ending when it has none (read_reply always on,
# since a console has no other way to know whether anything came back), and
# decode whatever comes back the same way - including a reply that isn't
# valid UTF-8, which must not raise.
from zplcore import printer_io

_sc_calls = []
def _fake_send(address, port, payload, timeout, read_reply=False, cancel=None):
    _sc_calls.append((address, port, payload, timeout, read_reply))
    return b'ok: \xff\xfe'  # deliberately invalid UTF-8

_real_send = printer_io.send
printer_io.send = _fake_send
try:
    _sc_reply = printer_io.send_command('10.0.0.1', 9100, '~HS')
finally:
    printer_io.send = _real_send

check("send_command(): encodes the command as UTF-8, ends it, and asks for a reply",
      _sc_calls == [('10.0.0.1', 9100, b'~HS\r\n', 5, True)], _sc_calls)
check("send_command(): a non-UTF-8 reply decodes with replacement chars, not a raise",
      _sc_reply == 'ok: ��', _sc_reply)

# An SGD command is unfinished until a space or line ending follows it. A
# ZT410 holds an unfinished getvar, answers it under the next send and
# throws that send away - so a setvar typed after a getvar, both without
# Enter, showed the getvar's answer and never took. A CR alone did not
# finish one; an LF did, so text already ending in one is left alone.
check("terminated(): a command typed without Enter gets CR LF",
      printer_io.terminated('! U1 getvar "display.backlight_on_time"')
      == '! U1 getvar "display.backlight_on_time"\r\n')
check("terminated(): a lone CR still gets CR LF after it",
      printer_io.terminated('~HS\r') == '~HS\r\r\n')
check("terminated(): text already ending in a line feed is sent as typed",
      printer_io.terminated('~HS\n') == '~HS\n'
      and printer_io.terminated('^XA^XZ\r\n') == '^XA^XZ\r\n')


# --- ^FO/^FT's third parameter: which edge the origin names -----------------
# Left is ZPL's default and the only reading this had, so a right justified
# field was drawn - and then saved - a whole field width to the right of where
# it prints. The manual's Field Interactions chart (Table 45, Normal
# Orientation) is the picture: the origin crosshair sits at the top left of a
# left justified field and at the top right of a right justified one.

_rj = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO300,50,1^A0N,30,30^FDhello^FS^XZ")[0]
_rje = _rj.elements[0]
check("a right justified ^FO names the field's right edge",
      _rje.x + _rje.width == 300, (_rje.x, _rje.width))
check("and the element holds its left edge like any other",
      _rje.x == 300 - _rje.width, _rje.x)
check("^FO's z comes back out of a save",
      '^FO300,50,1' in _rj.to_zpl(),
      [l for l in _rj.to_zpl().split('\n') if l.startswith('^FO')])

_lj = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO300,50^A0N,30,30^FDhello^FS^XZ")[0]
check("a field with no z is left justified, and writes none",
      _lj.elements[0].x == 300 and '^FO300,50\n' in _lj.to_zpl(),
      (_lj.elements[0].x, [l for l in _lj.to_zpl().split('\n') if l.startswith('^FO')]))
check("an explicit left z is trimmed, being ZPL's own default",
      '^FO300,50\n' in zpl_parser.parse_zpl(
          "^XA^PW812^LL1218^FO300,50,0^A0N,30,30^FDhello^FS^XZ")[0].to_zpl())

# ^FT justifies the same way, at the baseline rather than the top
_ft = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FT300,150,1^A0N,30,30^FDhello^FS^XZ")[0]
check("^FT carries the same justification, and keeps its baseline",
      _ft.elements[0].x + _ft.elements[0].width == 300
      and '^FT300,150,1' in _ft.to_zpl(),
      [l for l in _ft.to_zpl().split('\n') if l.startswith('^FT')])

# ^FWr,z sets the default for every field after it. ^FW is folded into each
# field rather than written back, so an inherited justification is folded in
# the same way its orientation already is.
_fwj = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FW,1^FO300,50^A0N,30,30^FDhello^FS^XZ")[0]
check("^FW,1 right justifies a field that names no z of its own",
      _fwj.elements[0].x + _fwj.elements[0].width == 300
      and '^FO300,50,1' in _fwj.to_zpl(),
      (_fwj.elements[0].x, [l for l in _fwj.to_zpl().split('\n') if l.startswith('^FO')]))
check("and a field's own z still wins over ^FW's",
      zpl_parser.parse_zpl(
          "^XA^PW812^LL1218^FW,1^FO300,50,0^A0N,30,30^FDhello^FS^XZ"
      )[0].elements[0].x == 300)
check("a ^FW with only an orientation leaves the justification alone",
      zpl_parser.parse_zpl(
          "^XA^PW812^LL1218^FW,1^FWR^FO300,50^A0N,30,30^FDhello^FS^XZ"
      )[0].elements[0].justify == 1)

# Every element type is placed by ^FO, so every one of them justifies
_mixed = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO300,50,1^GB100,40,4^FS"
    "^FO300,150,1^BY2^BCN,60^FD123^FS^XZ")[0]
check("a frame and a barcode justify too",
      [e.x + e.width for e in _mixed.elements] == [300, 300],
      [(e.element_type, e.x, e.width) for e in _mixed.elements])

# The right edge is what justification pins, so a string that grows grows
# leftward rather than dragging the ^FO the file named.
_grow = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO700,50,1^A0N,30,30^FDhi^FS^XZ")[0]
_ge = _grow.elements[0]
_ge.text = 'much longer now'
_grow.sync_text_width(_ge)
check("a right justified field grows leftward, keeping its right edge",
      _ge.x + _ge.width == 700, (_ge.x, _ge.width))
check("and still writes the same ^FO it came in with",
      '^FO700,50,1' in _grow.to_zpl(),
      [l for l in _grow.to_zpl().split('\n') if l.startswith('^FO')])
_ge.text = 'hi'
_grow.sync_text_width(_ge)
check("and shrinks back to the same right edge",
      _ge.x + _ge.width == 700, (_ge.x, _ge.width))

# With no room to grow into, the left edge wins: clamped at the label like any
# other move, rather than taking the ^FO negative.
_tight = zpl_parser.parse_zpl(
    "^XA^PW812^LL1218^FO100,50,1^A0N,30,30^FDhi^FS^XZ")[0]
_te = _tight.elements[0]
_te.text = 'far too long to fit to the left of that origin'
_tight.sync_text_width(_te)
check("a field with no room left of its origin clamps at the label edge",
      _te.x == 0 and '^FO' in _tight.to_zpl()
      and '^FO-' not in _tight.to_zpl(),
      (_te.x, [l for l in _tight.to_zpl().split('\n') if l.startswith('^FO')]))

# ZPL has no room for a negative ^LH, and an element pushed off the left edge
# used to produce one through the transform fit.
_off = zpl_parser.parse_zpl(
    "^XA^PW406^LL203^FO380,50,1^A0N,24,24^FDAcme Printing Co^FS^XZ")[0]
check("a field overflowing the left edge still round-trips exactly",
      '^FO380,50,1' in _off.to_zpl()
      and '^LH' not in _off.to_zpl(),
      [l for l in _off.to_zpl().split('\n') if l.startswith(('^FO', '^LH'))])

# The preview has to agree with the canvas about which edge is named.
_plain_ink = _preview_ink("^XA^PW500^LL200^FO300,50^A0N,30,30^FDhello^FS", 500, 200)
_right_ink = _preview_ink("^XA^PW500^LL200^FO300,50,1^A0N,30,30^FDhello^FS", 500, 200)
check("the preview draws a right justified field leftward of its origin",
      _right_ink[0] + _right_ink[2] <= 300 and _right_ink[2] == _plain_ink[2],
      (_plain_ink, _right_ink))
check("and ^FW's default reaches the preview too",
      _preview_ink("^XA^PW500^LL200^FW,1^FO300,50^A0N,30,30^FDhello^FS", 500, 200)
      == _right_ink)
_frame_ink = _preview_ink("^XA^PW500^LL200^FO300,50,1^GB100,40,4^FS", 500, 200)
check("a right justified frame ends exactly on its origin",
      _frame_ink == (200, 50, 100, 40), _frame_ink)

# The fixture, as a whole file: three strings of different lengths lining up
_just_raw = (FIXTURES / 'justified.zpl').read_text()
_just = zpl_parser.parse_zpl(_just_raw)[0]
check("every right justified field in the fixture shares one right edge",
      [e.x + e.width for e in _just.elements if e.justify == 1]
      == [380, 380, 380, 380],
      [(e.text, e.x + e.width) for e in _just.elements])
check("and nothing in it is reported as unsupported",
      workflow.unsupported_commands(_just_raw) == [],
      workflow.unsupported_commands(_just_raw))

# --- ^FP: which way a text field's characters run, and how far apart -------
# ^FPd,g belongs to one font field: H runs its characters left to right, V
# top to bottom, R right to left, and g puts that many extra dots between
# them. The manual's Field Interactions charts (Tables 45-48) are the picture
# of where each lands. ^A0 with no font file is laid out here with the
# fixed-width estimate - every character font_width dots wide - which keeps
# the arithmetic plain: so for this section font 0 is measured as it is where
# there is no face to draw it in. A bitmap font's own cells are the next
# section's, and font 0's own widths are checked with the rest of font 0.
zpl_fonts._resident_cache['0'] = None

def _fp(fields):
    return zpl_parser.parse_zpl("^XA^PW812^LL1218" + fields + "^XZ")[0]

def _fp_lines(doc):
    return [l for l in doc.to_zpl().split('\n')
            if l.startswith(('^FO', '^FT', '^FP'))]

for _spelled in ('^FPV', '^FPR,10', '^FPH,5', '^FPV,3'):
    _d = _fp(f"^FO100,50{_spelled}^A0N,30,20^FDABCD^FS")
    check(f"{_spelled} comes back out of a save as it went in",
          _spelled in _d.to_zpl().split('\n'), _fp_lines(_d))
check("^FPH with no gap is ZPL's own default, and writes nothing",
      '^FP' not in _fp("^FO100,50^FPH^A0N,30,20^FDABCD^FS").to_zpl())
_plain_fp = zpl_parser.parse_zpl((FIXTURES / 'sample_203dpi.zpl').read_text())[0]
check("a label that never used ^FP gains none on a save",
      '^FP' not in _plain_fp.to_zpl()
      and all(e.direction == 'H' and e.char_gap == 0
              for e in _plain_fp.elements if e.element_type == 'text'))
check("^FP is no longer reported as something a save would drop",
      '^FP' not in workflow.unsupported_commands(
          "^XA^FO100,50^FPV,10^A0N,30,20^FDABCD^FS^XZ"))

check("^FP's letter is read in either case",
      zpl_parser.read_field_parameter('v,4') == ('V', 4))
check("a letter ZPL does not define is read as its default, H",
      zpl_parser.read_field_parameter('X') == ('H', 0))
check("the gap is held to ZPL's 0-9999",
      [zpl_parser.read_field_parameter(p)[1]
       for p in ('V,99999', 'R,-5', 'R,abc', 'R,')] == [9999, 0, 0, 0])
_two = _fp("^FO10,10^FPV,5^A0N,30,20^FDA^FS^FO10,300^A0N,30,20^FDB^FS")
check("^FP is a field's own: the next field is back to H with no gap",
      [(e.direction, e.char_gap) for e in _two.elements] == [('V', 5), ('H', 0)],
      [(e.direction, e.char_gap) for e in _two.elements])

# The box is whatever the characters fill
_spaced = _fp("^FO100,50^FPH,5^A0N,30,20^FDABCD^FS").elements[0]
check("a gap widens a row by the gaps between its characters, not after them",
      (_spaced.width, _spaced.height) == (4 * 20 + 3 * 5, 30),
      (_spaced.width, _spaced.height))
_column = _fp("^FO100,50^FPV,10^A0N,30,20^FDABCD^FS").elements[0]
check("top to bottom the box is one character wide and a row per character",
      (_column.width, _column.height) == (20, 4 * 30 + 3 * 10),
      (_column.width, _column.height))
_turned_column = _fp("^FO100,50^FPV,10^A0R,30,20^FDABCD^FS").elements[0]
check("and a quarter turn transposes it, as it does any text",
      (_turned_column.width, _turned_column.height) == (150, 20),
      (_turned_column.width, _turned_column.height))
_backward = _fp("^FO100,50^FPR,5^A0N,30,20^FDABCD^FS").elements[0]
check("right to left the box is the same row, run the other way",
      (_backward.width, _backward.height) == (95, 30),
      (_backward.width, _backward.height))
_accent = TextElement(0, 0, "éa", 30, 20, direction='V')
check("a combining mark shares its letter's cell rather than taking a row",
      textraster.clusters(_accent.text) == ["é", "a"])

# Where the ^FO or ^FT lands, from the charts. Each case is the field, the
# check that it is placed where the chart puts it, and it must also write
# back the origin it came in with.
_placements = (
    ("^FO100,50^FPV^A0N,30,20^FDABCD^FS",
     "top to bottom, ^FO names the column's top-left (Table 45)",
     lambda e: (e.x, e.y) == (100, 50)),
    ("^FO300,50,1^FPV^A0N,30,20^FDABCD^FS",
     "and right justified, its top-right",
     lambda e: (e.x + e.width, e.y) == (300, 50)),
    ("^FT100,80^FPV^A0N,30,20^FDABCD^FS",
     "and ^FT names the first character's baseline",
     lambda e: (e.x, e.y + e.typeset) == (100, 80)),
    ("^FO300,50^FPR^A0N,30,20^FDABCD^FS",
     "right to left, ^FO names the first character's top-left, at the right end",
     lambda e: (e.x + e.width - 20, e.y) == (300, 50)),
    ("^FO300,50,1^FPR^A0N,30,20^FDABCD^FS",
     "and right justified, the right edge of the last, at the left end",
     lambda e: (e.x + 20, e.y) == (300, 50)),
    ("^FT300,80^FPR^A0N,30,20^FDABCD^FS",
     "and ^FT names the first character's baseline",
     lambda e: (e.x + e.width - 20, e.y + e.typeset) == (300, 80)),
    ("^FO100,300^FPV^A0R,30,20^FDABCD^FS",
     "turned 90 degrees, a column still hangs from its ^FO (Table 46)",
     lambda e: (e.x + 1, e.y) == (100, 300)),
    ("^FO100,300^FPR^A0R,30,20^FDABCD^FS",
     "and a reversed row, read downward, has its first character at the bottom",
     lambda e: (e.x + 1, e.y + e.height - 20) == (100, 300)),
    ("^FO100,300^FPR^A0I,30,20^FDABCD^FS",
     "upside down, a reversed row starts at the left, where ^FO is (Table 48)",
     lambda e: (e.x + 1, e.y + 1) == (100, 300)),
    ("^FO100,300^FPR^A0B,30,20^FDABCD^FS",
     "and read upward, at the top, where ^FO is (Table 47)",
     lambda e: (e.x, e.y + 1) == (100, 300)),
)
for _fields, _name, _placed in _placements:
    _d = _fp(_fields)
    _e = _d.elements[0]
    _origin = re.match(r"\^F[OT][\d,]+", _fields).group(0)
    check(_name, _placed(_e), (_e.x, _e.y, _e.width, _e.height, _e.typeset))
    check(f"  and writes {_origin} back as it came in",
          _origin in _d.to_zpl().split('\n'), _fp_lines(_d))

# The point a ^FO names stays put when the text changes, which for a reversed
# field is its first character - so it grows leftward
_grow_fp = _fp("^FO300,50^FPR^A0N,30,20^FDAB^FS")
_ge_fp = _grow_fp.elements[0]
_ge_fp.text = 'ABCDEF'
_grow_fp.sync_text_width(_ge_fp)
check("a right to left field grows leftward from its first character",
      _ge_fp.x + _ge_fp.width - 20 == 300 and '^FO300,50' in _grow_fp.to_zpl(),
      (_ge_fp.x, _ge_fp.width, _fp_lines(_grow_fp)))

# A rescale moves the point a reversed field's ^FO names with the label, as it
# does every other origin - to the dot, give or take the rounding every
# rescale has
_rescaled_fp = _fp("^FO350,50^FPR,10^A0N,30,20^FDreverse^FS"
                   "^FO100,300^FPR^A0R,30,20^FDABCD^FS")
_rescaled_fp.rescale(300 / 203)
_scaled_origins = [tuple(int(n) for n in l[3:].split(','))
                   for l in _rescaled_fp.to_zpl().split('\n') if l.startswith('^FO')]
check("a rescale carries a right to left field's ^FO with the label",
      all(abs(got - want) <= 1 for pair in zip(_scaled_origins,
                                               [(517, 74), (148, 443)])
          for got, want in zip(*pair)),
      _scaled_origins)

# Switching direction is an edit of the field, not a move: the box stays where
# the user sees it, and the ^FO follows it
_switch = Document(812, 1218, dpi=203)
_sw = _switch.add_text_element('ABCD')
_sw.x, _sw.y, _sw.font_height, _sw.font_width = 100, 50, 30, 20
_sw.font_code = '0'
_switch.sync_text_width(_sw)
_sw.direction = 'R'
_switch.sync_text_width(_sw)
check("turning a field right to left leaves its box where it was",
      (_sw.x, _sw.y, _sw.width) == (100, 50, 80), (_sw.x, _sw.y, _sw.width))
check("and writes the ^FO its first character now needs",
      '^FO160,50' in _switch.to_zpl(), _fp_lines(_switch))
_sw.direction = 'V'
_switch.sync_text_width(_sw)
check("and a column hangs from the same top-left",
      (_sw.x, _sw.y, _sw.width, _sw.height) == (100, 50, 20, 120),
      (_sw.x, _sw.y, _sw.width, _sw.height))

# A drag asks a column for a row height, not a font as tall as the column
_sw.char_gap = 10
_switch.sync_text_width(_sw)
geometry.resize_by_handle(_switch, _sw, 'bm', 0, 40)
check("dragging a column taller makes each row taller, gaps unchanged",
      (_sw.font_height, _sw.char_gap, _sw.height) == (40, 10, 4 * 40 + 30),
      (_sw.font_height, _sw.char_gap, _sw.height))
_narrow = _switch.add_text_element('ABCD')
_narrow.font_height, _narrow.font_width = 13, 7
_narrow.font_code = '0'
_narrow.direction, _narrow.char_gap = 'V', 4
_switch.sync_text_width(_narrow)
geometry.resize_by_handle(_switch, _narrow, 'bm', 0, 40)
check("and leaves the font width alone, however narrow the column",
      (_narrow.font_width, _narrow.width, _narrow.font_height) == (7, 7, 23),
      (_narrow.font_width, _narrow.width, _narrow.font_height))
_switch.elements.remove(_narrow)
_switch.rescale(2)
check("and a rescale scales the gap with the font",
      (_sw.font_height, _sw.char_gap) == (80, 20), (_sw.font_height, _sw.char_gap))

# The gap goes into a block's wrap as well
# "AB CD EF" is 160 dots on one line; 20 more between each of its eight
# characters makes it 300, and "AB CD" alone 180
_unwrapped = _fp("^FO50,50^FB200,4,0,L^A0N,30,20^FDAB CD EF^FS").elements[0]
_wrapped = _fp("^FO50,50^FB200,4,0,L^FPH,20^A0N,30,20^FDAB CD EF^FS").elements[0]
check("a block wraps a gapped line sooner",
      (_unwrapped.height, _wrapped.height) == (30, 2 * 30),
      (_unwrapped.height, _wrapped.height))
_blocked_v = _fp("^FO50,50^FB200,4,0,L^FPV^A0N,30,20^FDAB CD^FS")
check("a direction a block leaves undefined is carried, and placed as H",
      '^FPV' in _blocked_v.to_zpl() and _blocked_v.elements[0].x == 50,
      _fp_lines(_blocked_v))

# The Qt editor
_qd = Document(812, 1218, dpi=203)
_qe = _qd.add_text_element('ABCD')

def _fill_direction(dialog):
    dialog.findChild(QComboBox, 'direction').setCurrentIndex(1)   # Top to bottom
    dialog.findChild(QSpinBox, 'char_gap').setValue(7)

check("the text dialog sets ^FP's direction and gap",
      _drive_text_dialog(_qe, _qd, _fill_direction)
      and (_qe.direction, _qe.char_gap) == ('V', 7),
      (_qe.direction, _qe.char_gap))
check("and the box follows them",
      _qe.height == 4 * _qe.font_height + 3 * 7 and '^FPV,7' in _qe.to_zpl(),
      (_qe.width, _qe.height))
_qdlg = qt_dialogs.edit_text_dialog(None, _qe, _qd)
_qdir = _qdlg.findChild(QComboBox, 'direction')
_was_enabled = _qdir.isEnabled()
_qdlg.findChild(QCheckBox, 'wrap').setChecked(True)
check("the direction is offered only while the text is not a block",
      _was_enabled and not _qdir.isEnabled())
_qdlg.reject()

# The preview draws what the canvas boxes. The preview has no font file of the
# field's own either, so it lays out by the same fixed-width estimate.
for _fields in ("^FO100,50^FPV,10^A0N,30,24^FDABCD^FS",
                "^FO300,50^FPR,10^A0N,30,24^FDABCD^FS",
                "^FO150,250^FPR^A0R,30,24^FDABCD^FS",
                "^FO100,50^FPH,8^A0N,30,24^FDABCD^FS"):
    _e = _fp(_fields).elements[0]
    _ink = _preview_ink(f"^XA^PW400^LL400{_fields}^XZ", 400, 400)
    _how = re.search(r"\^FP[^^]*\^A0(.)", _fields)
    check(f"the preview draws {_how.group(0)[:-4]} turned {_how.group(1)} "
          f"inside the box the canvas shows",
          _inside(_ink, _e), (_ink, (_e.x, _e.y, _e.width, _e.height)))
_col_ink = _preview_ink("^XA^PW400^LL400^FO100,50^FPV,10^A0N,30,24^FDABCD^FS^XZ",
                        400, 400)
check("and a column's ink runs down every row",
      _col_ink is not None and _col_ink[3] > 3 * (30 + 10), _col_ink)
_back_ink = _preview_ink("^XA^PW400^LL400^FO300,50^FPR,10^A0N,30,24^FDABCD^FS^XZ",
                         400, 400)
check("and a reversed row runs left from its first character",
      _back_ink is not None and _back_ink[0] < 300 - 2 * 24
      and 300 < _back_ink[0] + _back_ink[2] <= 300 + 24 + 2, _back_ink)
_rev_img = ZPLRenderer(400, 200).render(
    "^XA^PW400^LL200^FO50,50^GB200,60,60^FS"
    "^FO60,60^FR^FPH,6^A0N,30,24^FDAB^FS^XZ").convert('L')
check("a reversed ^FP field inverts under its glyphs only",
      any(_rev_img.getpixel((x, y)) > 128 for x in range(60, 130)
          for y in range(60, 90))
      and _rev_img.getpixel((245, 105)) < 128)

# The Qt canvas, with a font file and without
_fw = qt_main.ZPLDesignerWindow()
_fw.unsaved_changes = False
_fw.on_new()
_fw.document.set_label_size(812, 1218)
_fw.canvas.set_zoom(1.0)
for _path in (FONT, None):
    _fe = _fw.document.add_text_element('ABCD')
    _fe.x, _fe.y, _fe.font_height, _fe.font_width = 60, 60, 30, 24
    _fe.font_path = _path
    _fe.direction, _fe.char_gap = 'V', 10
    _fw.document.sync_text_width(_fe)
    _surface = QImage(812, 1218, QImage.Format_ARGB32); _surface.fill(Qt.white)
    _fw.canvas.render(_surface)
    _box = _ink_box(_surface, _fe)
    check(f"the Qt canvas draws a column down its box "
          f"({'with' if _path else 'without'} a font file)",
          _box is not None and _box[3] - _box[1] > 3 * (30 + 10), _box)
    _fw.document.elements.remove(_fe)

zpl_fonts._resident_cache['0'] = STANDIN

# --- ^TB: a text block of fixed width and height ----------------------------
# Measured by the fixed-width estimate, as the ^FP section is: font 0 with no
# face is 20 dots a character at ^A0N,30,20, and a ^TB's lines are 38
# dots apart at that height, so where each line breaks is plain arithmetic.
zpl_fonts._resident_cache['0'] = None
from zplcore.model import TextBlock

def _tb(fields):
    return zpl_parser.parse_zpl("^XA^PW812^LL1218" + fields + "^XZ")[0]

def _tb_wrap(text, block):
    return textraster.wrap(text, None, 30, 20, block)

_tbd = _tb("^FO50,60^A0N,30,20^TBN,150,75^FDaaa bbb ccc ddd eee^FS")
_tbe = _tbd.elements[0]
check("^TB is read as a text block of its width and height",
      _tbe.block == TextBlock(150, 75, 'L'), _tbe.block)
check("and its box is the block, however many lines the text takes",
      (_tbe.x, _tbe.y, _tbe.width, _tbe.height) == (50, 60, 150, 75),
      (_tbe.x, _tbe.y, _tbe.width, _tbe.height))
check("^TB is written where ^FB is, with the field's turn",
      "^A0N,30,20\n^TBN,150,75\n^FDaaa bbb ccc ddd eee^FS" in _tbd.to_zpl(),
      _tbd.to_zpl().replace("\n", " "))
_tbd2 = zpl_parser.parse_zpl(_tbd.to_zpl())[0]
check("and a save reads back as the same block and the same file",
      _tbd2.elements[0].block == _tbe.block
      and _tbd2.to_zpl() == _tbd.to_zpl(), _tbd2.elements[0].block)
check("^TB is no longer named in the load warning",
      workflow.unsupported_commands(
          "^XA^FO1,1^A0N,30,20^TBN,150,75^FDx^FS^XZ") == [])
check("^TB opens a field, as ^FB does",
      len(_tb("^FO50,60^FS^A0N,30,20^TBN,150,75^FDab^FS").elements) == 1)

# Cut off at the height, as printed: every line that starts inside it, the
# last as far as the height reaches, 38 dots apart at a 30 dot font
check("a ^TB's lines are 1.277 of the font's height apart, as printed",
      TextBlock(150, 75).pitch(30) == 38 and FieldBlock(150, 3, 4).pitch(30)
      == 34)
check("text past the height is cut off there, a line straddling it kept",
      _tb_wrap(_tbe.text, _tbe.block) == ['aaa bbb', 'ccc ddd'],
      _tb_wrap(_tbe.text, _tbe.block))
for _height, _want in ((90, ['aaa bbb', 'ccc ddd', 'eee']),
                       (76, ['aaa bbb', 'ccc ddd']),
                       (45, ['aaa bbb', 'ccc ddd']), (29, ['aaa bbb'])):
    check(f"a block {_height} dots tall starts {len(_want)} of the lines",
          _tb_wrap(_tbe.text, TextBlock(150, _height)) == _want,
          _tb_wrap(_tbe.text, TextBlock(150, _height)))
_tb_short = _tb("^FO50,60^A0N,30,20^TBN,150,20^FDaaa^FS").elements[0]
_tb_short_ink = _preview_ink("^XA^PW400^LL300^FO50,60^A0N,30,20^TBN,150,20"
                             "^FDaaa^FS^XZ", 400, 300)
check("a block less than a line tall prints the top of its line",
      (_tb_short.width, _tb_short.height) == (150, 20)
      and _tb_short_ink is not None
      and _tb_short_ink[1] + _tb_short_ink[3] <= 60 + 20,
      (_tb_short.width, _tb_short.height, _tb_short_ink))
_tb_bare = _tb("^FO50,60^A0N,30,20^TB^FDaaa^FS").elements[0]
check("^TB's width and height are 1 dot when left out",
      _tb_bare.block == TextBlock(1, 1) and (_tb_bare.width,
                                             _tb_bare.height) == (1, 1),
      (_tb_bare.block, _tb_bare.width, _tb_bare.height))

# What the manual says of the data
check("<<> prints <", _tb_wrap("a<<>b", TextBlock(400, 30)) == ['a<b'],
      _tb_wrap("a<<>b", TextBlock(400, 30)))
check("and any other <...> prints nothing, the spaces round it kept",
      _tb_wrap("a <x> b", TextBlock(400, 30)) == ['a  b'],
      _tb_wrap("a <x> b", TextBlock(400, 30)))
check("a soft hyphen neither prints nor breaks the line",
      _tb_wrap("xx abc\u00addef", TextBlock(130, 90)) == ['xx', 'abcdef'],
      _tb_wrap("xx abc\u00addef", TextBlock(130, 90)))
check("a line breaks at a space only, so a no-break space holds",
      _tb_wrap("aaa\u00a0bbb ccc", TextBlock(150, 90))
      == ['aaa\u00a0bbb', 'ccc'],
      _tb_wrap("aaa\u00a0bbb ccc", TextBlock(150, 90)))
check("a word too long for the block is broken where it runs out of room, "
      "and the rest goes on with the next",
      _tb_wrap("Supercali fr", TextBlock(150, 150)) == ['Superca', 'li fr'],
      _tb_wrap("Supercali fr", TextBlock(150, 150)))
check(r"and \& breaks no line: it is printed as written",
      _tb_wrap(r"aaa\&bbb", TextBlock(400, 90)) == [r'aaa\&bbb'])
check("a ^FB's data is not read as a ^TB's",
      _tb_wrap("a<<>b", FieldBlock(400, 1)) == ['a<<>b'])

# Justification is the field's own z
_tb_right = _tb("^FO400,60,1^A0N,30,20^TBN,150,75^FDaa bb^FS")
_tbr = _tb_right.elements[0]
check("a right justified field's ^TB is right justified",
      _tbr.block.justification == 'R' and _tbr.x == 250,
      (_tbr.block, _tbr.x))
check("and its lines end at the block's right edge",
      textraster.placements('aa bb', lambda t: len(t) * 20, _tbr.block, True)
      == [('aa bb', 50)])
check("and the ^FO still names that edge on the way out",
      "^FO400,60,1\n" in _tb_right.to_zpl(), _tb_right.to_zpl())
_tb_auto = _tb("^FO50,60,2^A0N,30,20^TBN,150,75^FDaa^FS")
check("auto justification is left, and is written back as auto",
      _tb_auto.elements[0].block.justification == 'L'
      and "^FO50,60,2\n" in _tb_auto.to_zpl(), _tb_auto.elements[0].block)
check("^FW's justification reaches a ^TB with none of its own",
      _tb("^FWN,1^FO400,60^A0N,30,20^TBN,150,75^FDaa^FS")
      .elements[0].block.justification == 'R')

# The rotation turns the whole field, whatever the ^A says
_tb_turned = _tb("^FO50,60^A0N,30,20^TBR,150,75^FDaa^FS")
_tbt = _tb_turned.elements[0]
check("^TB's rotation turns the field",
      _tbt.orientation == 'R' and (_tbt.width, _tbt.height) == (75, 150),
      (_tbt.orientation, _tbt.width, _tbt.height))
check("and is written into the ^A as well as the ^TB",
      "^A0R,30,20\n^TBR,150,75\n" in _tb_turned.to_zpl(), _tb_turned.to_zpl())
check("a ^TB before the ^A still turns the field",
      _tb("^FO50,60^TBB,150,75^A0N,30,20^FDaa^FS")
      .elements[0].orientation == 'B')
check("with none given, the ^A's turn is the block's - ^FW's with no ^A",
      _tb("^FO50,60^A0I,30,20^TB,150,75^FDaa^FS").elements[0].orientation
      == 'I'
      and _tb("^FWR^FO50,60^A0,30,20^TB,150,75^FDaa^FS")
      .elements[0].orientation == 'R')

# The last of ^FB and ^TB is the field's block
_tb_then_fb = _tb("^FO50,60^A0N,30,20^TBR,150,75^FB200,3^FDaa^FS").elements[0]
check("a ^FB after a ^TB is the block, and the ^TB's turn goes with it",
      _tb_then_fb.block == FieldBlock(200, 3)
      and _tb_then_fb.orientation == 'N',
      (_tb_then_fb.block, _tb_then_fb.orientation))
check("a ^TB after a ^FB is the block",
      _tb("^FO50,60^A0N,30,20^FB200,3^TB,150,75^FDaa^FS")
      .elements[0].block == TextBlock(150, 75))

# Handles: a side handle scales a ^TB's width and its letters' width, a top
# or bottom one its height and its letters' height
_tbh_doc = _tb("^FO50,60^A0N,30,20^TBN,150,75^FDaa^FS")
_tbh = _tbh_doc.elements[0]
geometry.resize_by_handle(_tbh_doc, _tbh, 'mr', -30, 0)
geometry.resize_by_handle(_tbh_doc, _tbh, 'bm', 0, 15)
check("a side handle scales a ^TB's width and a bottom one its height",
      _tbh.block == TextBlock(120, 90) and (_tbh.width, _tbh.height)
      == (120, 90) and (_tbh.font_width, _tbh.font_height) == (16, 36),
      (_tbh.block, _tbh.width, _tbh.height, _tbh.font_width, _tbh.font_height))
geometry.resize_by_handle(_tbh_doc, _tbh, 'tm', 0, 18)
check("a top handle scales it from the bottom edge, which stays put",
      _tbh.block.height == 72 and _tbh.y + _tbh.height == 150
      and _tbh.font_height == 29,
      (_tbh.block, _tbh.y, _tbh.height, _tbh.font_height))
_tbhr_doc = _tb("^FO50,60^A0N,30,20^TBR,150,75^FDaaa bbb ccc^FS")
_tbhr = _tbhr_doc.elements[0]
geometry.resize_by_handle(_tbhr_doc, _tbhr, 'bm', 0, 30)
geometry.resize_by_handle(_tbhr_doc, _tbhr, 'mr', 15, 0)
check("turned R, the bottom handle is along the lines and the side across",
      _tbhr.block == TextBlock(180, 90) and (_tbhr.width, _tbhr.height)
      == (90, 180) and (_tbhr.font_width, _tbhr.font_height) == (24, 36),
      (_tbhr.block, _tbhr.width, _tbhr.height, _tbhr.font_width,
       _tbhr.font_height))
# A turned ^FB the same: along its lines is the wrap width, across them its
# letters' height, and the line count is never the handle's
_fbhr_doc = _tb("^FO50,60^A0R,30,20^FB150,2^FDaaa bbb ccc ddd^FS")
_fbhr = _fbhr_doc.elements[0]
geometry.resize_by_handle(_fbhr_doc, _fbhr, 'bm', 0, 30)
check("a turned ^FB's handle along its lines scales the wrap width",
      _fbhr.block.width == 180 and _fbhr.block.max_lines == 2
      and (_fbhr.font_width, _fbhr.font_height) == (24, 30),
      (_fbhr.block, _fbhr.font_width, _fbhr.font_height))
_fbhr_across = _fbhr.width
geometry.resize_by_handle(_fbhr_doc, _fbhr, 'mr', _fbhr_across // 2, 0)
check("and the one across them its letters' height, not the line count",
      _fbhr.block.width == 180 and _fbhr.block.max_lines == 2
      and _fbhr.font_height == 45,
      (_fbhr.block, _fbhr.font_height, _fbhr_across))

# A corner scales a ^FB whole: twice the size is the same lines, twice as
# big, however many motion events the drag took - its ^FP gap and the ends
# a right to left field is measured from included, which a drag measured
# from the press used to compound
def _gapped_block():
    doc = _tb("^FO50,60^A0N,30,20^FB300,3^FPH,4^FDone two three four five six^FS")
    return doc, doc.elements[0]
_cs_doc, _cs = _gapped_block()
_cs_lines = _printed_lines(_cs_doc, _cs)
_cs_slow_doc, _cs_slow = _gapped_block()
drag_slowly(_cs_slow_doc, _cs_slow, 'br', _cs.width, _cs.height)
geometry.resize_by_handle(_cs_doc, _cs, 'br', _cs.width, _cs.height)
check("a corner doubles a ^FB's letters, gap and wrap, keeping its lines",
      (_cs.font_height, _cs.font_width, _cs.char_gap, _cs.block.width,
       _cs.block.max_lines) == (60, 40, 8, 600, 3)
      and _printed_lines(_cs_doc, _cs) == _cs_lines,
      (_cs.font_height, _cs.font_width, _cs.char_gap, _cs.block,
       _printed_lines(_cs_doc, _cs)))
check("and dragged slowly it lands where dragged at once",
      (box_of(_cs_slow), _cs_slow.font_height, _cs_slow.font_width,
       _cs_slow.char_gap, _cs_slow.ends, _cs_slow.block)
      == (box_of(_cs), _cs.font_height, _cs.font_width, _cs.char_gap,
          _cs.ends, _cs.block),
      ((box_of(_cs_slow), _cs_slow.char_gap, _cs_slow.ends, _cs_slow.block),
       (box_of(_cs), _cs.char_gap, _cs.ends, _cs.block)))

# Made smaller by any handle, a block keeps every line it printed
for _handle, _dx, _dy in (('mr', -100, 0), ('bm', 0, -40), ('tl', 60, 30),
                          ('br', -150, -50), ('ml', 120, 0)):
    _small_doc = _tb("^FO50,60^A0N,30,20^FB300,99^FDthe quick brown fox jumps "
                     "over the lazy dog and keeps on running^FS")
    _small = _small_doc.elements[0]
    # Every line it holds in use, whatever the face measures
    _small.block.max_lines = len(_printed_lines(_small_doc, _small))
    _small_doc.sync_text_width(_small)
    _small_lines = _printed_lines(_small_doc, _small)
    geometry.resize_by_handle(_small_doc, _small, _handle, _dx, _dy)
    check(f"shrinking a full ^FB by its {_handle} handle drops no line",
          len(_printed_lines(_small_doc, _small)) == len(_small_lines)
          and ''.join(_printed_lines(_small_doc, _small)).replace(' ', '')
          == ''.join(_small_lines).replace(' ', ''),
          (_small_lines, _printed_lines(_small_doc, _small)))

# Typing past the bottom of a block shrinks its font, rather than the printer
# dropping the lines that no longer fit
_long = "the quick brown fox jumps over the lazy dog " * 3
_grow_doc = _tb("^FO50,60^A0N,30,20^FB200,2^FDaaa bbb^FS")
_grow = _grow_doc.elements[0]
_grow_depth = 2 * 30
check("text that fits a block is left at its size",
      not _grow_doc.shrink_to_block(_grow)
      and (_grow.font_height, _grow.font_width) == (30, 20))
_grow.text = _long.strip()
_overflow = len(textraster.wrap(_grow.text, _grow.face(_grow_doc.font_path),
                                30, 20, FieldBlock(200, 99)))
check("text that overflows a ^FB shrinks its font, the same in both directions",
      _grow_doc.shrink_to_block(_grow)
      and _grow.font_height < 30
      and abs(_grow.font_width / _grow.font_height - 20 / 30) < 0.1,
      (_grow.font_height, _grow.font_width))
_grow_lines = _printed_lines(_grow_doc, _grow)
check("until every line prints, inside the depth it had",
      ' '.join(_grow_lines) == _grow.text
      and len(_grow_lines) * _grow.font_height <= _grow_depth
      and _grow.block.max_lines * _grow.font_height <= _grow_depth
      and _grow.height == len(_grow_lines) * _grow.font_height,
      (_grow_lines, _grow.block, _grow.font_height, _grow.height, _overflow))
check("and asked again, it is done",
      not _grow_doc.shrink_to_block(_grow))
_tbs_doc = _tb("^FO50,60^A0N,30,20^TBN,150,75^FD" + _long.strip() + "^FS")
_tbs = _tbs_doc.elements[0]
check("a ^TB shrinks to its height, which stays",
      _tbs_doc.shrink_to_block(_tbs) and _tbs.block == TextBlock(150, 75)
      and ' '.join(_printed_lines(_tbs_doc, _tbs)) == _tbs.text
      and ((len(_printed_lines(_tbs_doc, _tbs)) - 1)
           * _tbs.block.pitch(_tbs.font_height) + _tbs.font_height <= 75),
      (_tbs.font_height, _printed_lines(_tbs_doc, _tbs)))
_floor_doc = _tb("^FO50,60^A0N,30,20^FB100,1^FD" + _long.strip() + "^FS")
_floor = _floor_doc.elements[0]
_floor_doc.shrink_to_block(_floor, smallest=8)
check("but never below the floor it is given",
      (_floor.font_height, _floor.font_width) == (8, 8),
      (_floor.font_height, _floor.font_width))
_bm_doc = _tb("^FO50,60^AFN,78,39^FB300,2^FD" + _long.strip() + "^FS")
_bm = _bm_doc.elements[0]
check("a bitmap font shrinks to a whole magnification of its cell",
      _bm_doc.shrink_to_block(_bm)
      and (_bm.font_height, _bm.font_width)
      == tuple(_bm.cell(_bm_doc.font_path, _bm_doc.dpi)[:2])
      and _bm.font_height % 26 == 0,
      (_bm.font_height, _bm.font_width))
_bm_min_doc = _tb("^FO50,60^AFN,26,13^FB300,2^FD" + _long.strip() + "^FS")
_bm_min = _bm_min_doc.elements[0]
check("and one already at its smallest cell is left alone",
      not _bm_min_doc.shrink_to_block(_bm_min)
      and (_bm_min.font_height, _bm_min.font_width) == (26, 13))

# A font switch keeps the font size, as a single line's does, so a wrapped
# block's width follows the new face: a narrower one left the box empty on
# the right, and a wider one re-wrapped the text past a ^FB's last line
_COND = '/usr/share/fonts/truetype/dejavu/DejaVuSerifCondensed.ttf'
_MONO = '/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf'

def _widest(document, element):
    cell = element.cell(document.font_path, document.dpi)
    measure, _f = textraster.measurer(element.face(document.font_path),
                                      cell.height, cell.width, cell.row_gap)
    return max(measure(line) for line in _printed_lines(document, element))

_fsw_doc = _tb("^FO14,307^A0N,187,134^FB2000,2^FDNew Text\\&dsgdsfgsfd^FS")
_fsw = _fsw_doc.elements[0]
_fsw_doc.set_element_font(_fsw, FONT, 'DejaVu Sans', 'DEJAVUSA')
_fsw.block = FieldBlock(int(math.ceil(_widest(_fsw_doc, _fsw))), 2)
_fsw_doc.sync_text_width(_fsw)
_fsw_full, _fsw_lines = _fsw.block.width, _printed_lines(_fsw_doc, _fsw)
_fsw_block = _fsw.block
_fsw_doc.set_element_font(_fsw, _COND, 'DejaVu Serif Condensed', 'DEJAVUSC')
check("a narrower face narrows a block its text filled, which it still fills",
      _fsw.block.width < _fsw_full
      and 0 <= _fsw.block.width - _widest(_fsw_doc, _fsw) <= 1
      and _fsw.width == _fsw.block.width,
      (_fsw_full, _fsw.block.width, _widest(_fsw_doc, _fsw), _fsw.width))
check("keeping the font size, the lines and the block it replaced",
      (_fsw.font_height, _fsw.font_width) == (187, 134)
      and _printed_lines(_fsw_doc, _fsw) == _fsw_lines
      and _fsw.block.max_lines == 2 and _fsw_block.width == _fsw_full,
      (_fsw.font_height, _fsw.font_width, _printed_lines(_fsw_doc, _fsw),
       _fsw.block, _fsw_block))
_fsw_doc.set_element_font(_fsw, _MONO, 'DejaVu Sans Mono', 'DEJAVUSM')
check("a wider face widens it, and no line is dropped",
      _fsw.block.width > _fsw_full
      and _printed_lines(_fsw_doc, _fsw) == _fsw_lines,
      (_fsw.block.width, _printed_lines(_fsw_doc, _fsw)))
_fsw_doc.set_element_font(_fsw, FONT, 'DejaVu Sans', 'DEJAVUSA')
check("and back in the first face it is the width it was",
      abs(_fsw.block.width - _fsw_full) <= 1, (_fsw.block.width, _fsw_full))
_fsw_doc.set_element_font(_fsw, None, None, None)
# Filled to the dot it was rounded up to, which a face twice as wide makes two
check("clearing the font fits it to the default face the same way",
      _fsw.font_path is None
      and 0 <= _fsw.block.width - _widest(_fsw_doc, _fsw) <= 2
      and _printed_lines(_fsw_doc, _fsw) == _fsw_lines,
      (_fsw.font_path, _fsw.block.width, _widest(_fsw_doc, _fsw)))

_fsr_doc = _tb("^FO50,60^A0N,60,40^FB900,3^FDaaa bbb^FS")
_fsr = _fsr_doc.elements[0]
_fsr_doc.set_element_font(_fsr, FONT, 'DejaVu Sans', 'DEJAVUSA')
_fsr_share = _fsr.block.width / _widest(_fsr_doc, _fsr)
_fsr_doc.set_element_font(_fsr, _COND, 'DejaVu Serif Condensed', 'DEJAVUSC')
check("a block with room to spare keeps the same share of it",
      abs(_fsr.block.width / _widest(_fsr_doc, _fsr) - _fsr_share) < 0.01,
      (_fsr_share, _fsr.block.width / _widest(_fsr_doc, _fsr)))

_fst_doc = _tb("^FO50,60^A0N,30,20^TBN,400,75^FDaaa bbb ccc^FS")
_fst = _fst_doc.elements[0]
_fst_doc.set_element_font(_fst, FONT, 'DejaVu Sans', 'DEJAVUSA')
_fst_width = _fst.block.width
_fst_doc.set_element_font(_fst, _COND, 'DejaVu Serif Condensed', 'DEJAVUSC')
check("a ^TB's width follows the face too, and its height stays",
      _fst.block.width < _fst_width and _fst.block.height == 75
      and isinstance(_fst.block, TextBlock),
      (_fst_width, _fst.block))

_fse_doc = _tb("^FO50,60^A0N,30,20^FB300,2^FD^FS"
               "^FO50,400^A0N,30,20^FDone line^FS")
_fse, _fsl = _fse_doc.elements
_fse_doc.set_element_font(_fse, _COND, 'DejaVu Serif Condensed', 'DEJAVUSC')
_fse_doc.set_element_font(_fsl, _COND, 'DejaVu Serif Condensed', 'DEJAVUSC')
check("an empty block keeps its width, and a single line its block of none",
      _fse.block.width == 300 and _fsl.block is None
      and _fsl.width == _fsl.printed_width(_fse_doc.font_path, 'one line',
                                           _fse_doc.dpi),
      (_fse.block, _fsl.block, _fsl.width))

# A field block hugs its text: deleting text narrows it, and typing widens
# it again up to its Wrap Width, where the lines break. As the editors do
# it: the block rebuilt at the Wrap Width the row shows, then hugged.
def _hug_edit(document, element, text=None):
    before = document.block_place(element)
    if text is not None:
        element.text = text
    block = element.block.copy()
    block.width, block.limit = block.wrap_width, None
    element.block = block
    document.cap_block(element, before)
    document.sync_text_width(element)
    document.hug_block(element, before)

def _hug_label(text, justification='L', orientation='N', width=733):
    document = _tb("^FO300,300^A0N,60,40^FDx^FS")
    element = document.elements[0]
    document.set_element_font(element, FONT, 'DejaVu Sans', 'DEJAVUSA')
    element.orientation, element.text = orientation, text
    element.block = FieldBlock(width, 4, 0, justification, 0)
    document.sync_text_width(element)
    return document, element

def _at(block, width):
    """`block`, `width` wide: what wrapping it at its Wrap Width gives."""
    wide = block.copy()
    wide.width, wide.limit = width, None
    return wide

_hg_doc, _hg = _hug_label("New Text\\&dsgdsfgsfd")
_hg.x = 20                  # room on the label for all 733 dots
_hg_lines = _printed_lines(_hg_doc, _hg)
_hug_edit(_hg_doc, _hg)
_hg_full = _hg.block.width
check("a field block narrows to its widest line, keeping its Wrap Width",
      _hg_full == int(math.ceil(_widest(_hg_doc, _hg)))
      and _hg.block.wrap_width == 733 and _hg.width == _hg_full
      and _printed_lines(_hg_doc, _hg) == _hg_lines,
      (_hg.block, _hg.block.limit, _widest(_hg_doc, _hg)))
_hug_edit(_hg_doc, _hg, "New Text\\&dsgdsfg")
check("deleting text narrows it further",
      _hg.block.width < _hg_full and _hg.block.wrap_width == 733
      and _hg.block.width == int(math.ceil(_widest(_hg_doc, _hg))),
      (_hg.block, _hg.block.limit))
_hg_zpl = _hg_doc.to_zpl()
_hg_back = zpl_parser.parse_zpl(_hg_zpl)[0].elements[0]
check("the label saves the width it prints, and nothing else about it",
      f"^FB{_hg.block.width},4," in _hg_zpl and 'WRAP' not in _hg_zpl
      and _hg_back.block == FieldBlock(_hg.block.width, 4),
      (_hg_back.block, _hg_back.block.limit))
_hg_long = ("New Text\\&dsgdsfgsfd and some more words, enough to run past "
            "the Wrap Width")
_hug_edit(_hg_doc, _hg, _hg_long)
check("typing widens it again, up to the Wrap Width, and wraps there",
      _hg_full < _hg.block.width <= 733 and _hg.block.wrap_width == 733
      and _printed_lines(_hg_doc, _hg) == textraster.wrap(
          _hg.text, FONT, 60, 40, _at(_hg.block, 733)),
      (_hg.block, _printed_lines(_hg_doc, _hg)))
_hg_snapshot = _hg.block
_hug_edit(_hg_doc, _hg, "dsg")
check("a snapshot of the block keeps its Wrap Width, for undo",
      _hg_snapshot.wrap_width == 733 and _hg_snapshot.copy() == _hg_snapshot
      and _hg_snapshot != _at(_hg_snapshot, _hg_snapshot.width),
      (_hg_snapshot, _hg_snapshot.limit))
_hg_wide = zpl_parser.parse_zpl(
    "^XA^FO50,60^A0N,30,20^FB700,2^FDaaa bbb^FS^XZ")[0].elements[0]
check("a label opened with a wide ^FB is not narrowed until it is edited",
      _hg_wide.block == FieldBlock(700, 2), _hg_wide.block)

# Text filled in when printing may be longer than the canvas shows, and a
# ^TB is a box of fixed size: neither narrows
for _why, _setup in (
        ("an ID", lambda e: setattr(e, 'element_id', 'name')),
        ("a ^FN", lambda e: setattr(e, 'field_number', 3)),
        ("a ^SN", lambda e: setattr(e, 'serial_increment', 1)),
        ("a ^FC", lambda e: setattr(e, 'clock_format', '%H:%M'))):
    _hn_doc, _hn = _hug_label("aaa bbb")
    _setup(_hn)
    _hug_edit(_hn_doc, _hn)
    check(f"a field block with {_why} keeps its whole Wrap Width",
          not _hn_doc.hugs(_hn) and _hn.block == FieldBlock(733, 4),
          (_hn.block, _hn.block.limit))
_hn_doc, _hn = _hug_label("aaa bbb")
_hug_edit(_hn_doc, _hn)
_hn.element_id = 'name'
_hug_edit(_hn_doc, _hn)
check("and a narrowed one given an ID goes back to it",
      _hn.block == FieldBlock(733, 4), (_hn.block, _hn.block.limit))
_hn_doc = _tb("^FO50,60^A0N,30,20^TBN,400,75^FDaaa^FS")
_hn_doc.hug_block(_hn_doc.elements[0])
check("a ^TB keeps its width",
      _hn_doc.elements[0].block == TextBlock(400, 75),
      _hn_doc.elements[0].block)
check("and never narrower than the font, which a printer prints nothing below",
      (lambda d, e: (_hug_edit(d, e, "i"), e.block.width)[1])(
          *_hug_label("aaa"))
      == 40)

# Narrowed, a block prints the same label, whichever way it is turned and
# justified: the point its lines are justified to stays put
def _hug_ink(document):
    renderer = ZPLRenderer(1218, 1218)
    renderer.register_font('DEJAVUSA', FONT)
    image = renderer.render(document.to_zpl()).convert('L')
    return ImageOps.invert(image).point(lambda v: 255 if v > 128 else 0).getbbox()

_hk_moved = []
for _turn in 'NRIB':
    for _just in 'LCR':
        _hk_doc, _hk = _hug_label("AAAA BBB\\&CCCCCC DD EEE", _just, _turn, 500)
        _hk_full = _hug_ink(_hk_doc)
        _hug_edit(_hk_doc, _hk)
        if _hk.block.width >= 500 or _hug_ink(_hk_doc) != _hk_full:
            _hk_moved.append((_turn, _just, _hk.block.width, _hk_full,
                              _hug_ink(_hk_doc)))
check("a narrowed block prints where it did, turned and justified every way",
      not _hk_moved, _hk_moved)
_hk_doc, _hk = _hug_label("AAAA BBB\\&CCCCCC DD EEE", 'C', 'N', 500)
_hug_edit(_hk_doc, _hk)
_hk_start = (_hk.x, _hk.block.width)
for _text in ("AAAA BBB\\&CCCC", "AAAA BBB\\&CCCCC DD", "AA\\&C",
              "AAAA BBB\\&CCCCCC D", "AAAA BBB\\&CCCCCC DD EEE"):
    _hug_edit(_hk_doc, _hk, _text)
check("and edits to a centred one, undone, leave it where it started",
      (_hk.x, _hk.block.width) == _hk_start, ((_hk.x, _hk.block.width),
                                              _hk_start))

_hs_doc, _hs = _hug_label("New Text\\&dsgdsfg")
_hug_edit(_hs_doc, _hs)
_hs_doc.set_element_font(_hs, _COND, 'DejaVu Serif Condensed', 'DEJAVUSC')
check("a font switch scales the Wrap Width with the width",
      _hs.block.wrap_width < 733 and _hs.block.width < _hs.block.wrap_width,
      (_hs.block, _hs.block.limit))
_hs_doc = _tb("^FO20,300^A0N,60,40^FDx^FS")
_hs = _hs_doc.elements[0]
_hs_doc.set_element_font(_hs, _MONO, 'DejaVu Sans Mono', 'DEJAVUSM')
_hs.text, _hs.block = "aaaa bbbb cccc", FieldBlock(800, 2)
_hs_doc.sync_text_width(_hs)
_hug_edit(_hs_doc, _hs)
_hs_doc.set_element_font(_hs, _MONO, 'DejaVu Sans Mono', 'DEJAVUSM')
_hs_doc.set_element_font(_hs, FONT, 'DejaVu Sans', 'DEJAVUSA')
_hs_doc.set_element_font(_hs, _MONO, 'DejaVu Sans Mono', 'DEJAVUSM')
check("but never past the width of the label",
      _hs.block.wrap_width <= _hs_doc.label_width,
      (_hs.block, _hs.block.limit))

# A handle drag makes the Wrap Width the box it drags to: scaled with the
# box, a 218-dot block dragged across a 4" label took 733 to 2663, and typing
# grew the box towards that, off the label
_hd_doc, _hd = _hug_label("New Text\\&dsgdsfgsfd")
_hd.x = 20
_hug_edit(_hd_doc, _hd)
geometry.resize_by_handle(_hd_doc, _hd, 'mr', 812 - (_hd.x + _hd.width), 0)
geometry.resize_by_handle(_hd_doc, _hd, 'ml', -_hd.x, 0)
check("a block dragged edge to edge across a 4\" label has a Wrap Width of 812",
      (_hd.x, _hd.width) == (0, 812) and _hd.block.limit is None
      and _hd.block.wrap_width == 812, (box_of(_hd), _hd.block, _hd.block.limit))
_hug_edit(_hd_doc, _hd, "New Text\\&dsgdsfgsfd and then some more words")
check("and text typed into it wraps at the label's edge",
      _hd.x + _hd.width <= 812 and len(_printed_lines(_hd_doc, _hd)) > 2,
      (box_of(_hd), _printed_lines(_hd_doc, _hd)))
_hd_doc, _hd = _hug_label("aaa bbb")
_hd_other = _hd_doc.add_frame_element()
_hug_edit(_hd_doc, _hd)
_hd_group = geometry.GroupBox([_hd, _hd_other])
geometry.resize_by_handle(_hd_doc, _hd_group, 'mr', 50, 0)
check("so does dragging a group it is in",
      _hd.block.limit is None and _hd.block.wrap_width == _hd.block.width,
      (_hd.block, _hd.block.limit))
_hd_doc, _hd = _hug_label("aaa bbb")
_hug_edit(_hd_doc, _hd)
_hd_narrow = _hd.block.width
_hd_doc.rescale(300 / 203)
check("but a rescale to another resolution scales it with the block",
      _hd.block.wrap_width == round(733 * 300 / 203)
      and _hd.block.width == round(_hd_narrow * 300 / 203),
      (_hd.block, _hd.block.limit))

# Nor does typing run a block off the label, from wherever its lines are
# justified to, whichever way it is turned: it wraps at the edge
_he_off = []
for _turn in 'NRIB':
    for _just in 'LCR':
        _he_doc, _he = _hug_label("aaa", _just, _turn, 733)
        _he.x, _he.y = 40, 40
        _hug_edit(_he_doc, _he)
        # Narrowed, and then moved to the middle of the label, where a
        # left or right justified one has less than 733 dots to grow into
        _he.x = (_he_doc.label_width - _he.width) // 2
        _he.y = (_he_doc.label_height - _he.height) // 2
        _hug_edit(_he_doc, _he, "aaa bbb ccc ddd eee fff ggg hhh iii jjj kkk")
        if (_he.x < 0 or _he.y < 0 or _he.x + _he.width > _he_doc.label_width
                or _he.y + _he.height > _he_doc.label_height
                or _he.block.wrap_width != 733
                or len(_printed_lines(_he_doc, _he)) < 2):
            _he_off.append((_turn, _just, box_of(_he), _he.block,
                            _printed_lines(_he_doc, _he)))
check("typing never runs a block off the label, turned and justified any way",
      not _he_off, _he_off)
_he_doc = _tb("^FO600,60^A0N,30,20^FB700,2^FDaa^FS")
_he = _he_doc.elements[0]
_hug_edit(_he_doc, _he)
_he_before = _he_doc.block_place(_he)
_he.text = "the quick brown fox jumps over the lazy dog"
_he.block = FieldBlock(700, 2)
_he_doc.cap_block(_he, _he_before)
_hf_doc, _hf = _hug_label("aaa bbb", 'C')
_hf.x = 500                 # its middle past the label's right edge
_hug_edit(_hf_doc, _hf)
check("a block whose middle is off the label is not squeezed to nothing",
      _hf.block.width >= int(_widest(_hf_doc, _hf))
      and _printed_lines(_hf_doc, _hf) == ['aaa bbb'],
      (_hf.block, _printed_lines(_hf_doc, _hf)))
check("and an overflow is measured at the label's edge, so the font shrinks",
      _he.block.width == 812 - 600 and _he.block.wrap_width == 700
      and _he_doc.shrink_to_block(_he) and _he.font_height < 30,
      (_he.block, _he.block.limit, _he.font_height))

# Label Settings sets the label size, which clamps every element to it: a
# turned block's box width is its stack of lines, and was once made its wrap
# width - squashing every turned ^FB on OK
_tbl_doc = _tb("^FO50,60^A0R,30,20^FB200,3^FDaaa bbb^FS"
               "^FO300,60^A0N,30,20^TBB,150,75^FDaaa bbb^FS"
               "^FO500,60^A0N,30,20^TBN,150,75^FDaaa bbb^FS")
_tbl_doc.set_label_size(812, 1218)
check("setting the label size leaves a turned ^FB and ^TB as they were",
      _tbl_doc.elements[0].block == FieldBlock(200, 3)
      and _tbl_doc.elements[1].block == TextBlock(150, 75),
      (_tbl_doc.elements[0].block, _tbl_doc.elements[1].block))
_tbl_doc.set_label_size(620, 110)
check("and one it shrinks under a ^TB cuts the block to fit",
      _tbl_doc.elements[2].block == TextBlock(120, 50)
      and _tbl_doc.elements[1].block == TextBlock(50, 75),
      (_tbl_doc.elements[2].block, _tbl_doc.elements[1].block))

# Snapshots and rescale
_tbs_doc = _tb("^FO50,60^A0N,30,20^TBN,150,75^FDaaa^FS")
_tbs_snap = _tbs_doc.snapshot()
_tbs_doc.elements[0].block.height = 20
_tbs_doc.restore(_tbs_snap)
check("undo restores the height a drag changed",
      _tbs_doc.elements[0].block == TextBlock(150, 75),
      _tbs_doc.elements[0].block)
_tbs_doc.rescale(300 / 203)
check("rescale carries the width and the height to the new resolution",
      _tbs_doc.elements[0].block == TextBlock(round(150 * 300 / 203),
                                              round(75 * 300 / 203)),
      _tbs_doc.elements[0].block)

# Switching to a ^TB moves nothing
_tbx_doc = Document(812, 1218, dpi=203)
_tbx = _tbx_doc.add_text_element('aaa bbb ccc ddd eee')
_tbx.font_code, _tbx.font_height, _tbx.font_width = '0', 30, 20
_tbx.block = FieldBlock(150, 4)
_tbx_doc.sync_text_width(_tbx)
_tbx_before = (_tbx.width, _tbx.height)
check("a default ^TB holds the lines a ^FB wraps the text into, at its own "
      "pitch",
      _tbx.default_text_block(_tbx_doc.font_path) == TextBlock(150, 3 * 38)
      and _tbx_before == (150, 90), (_tbx.default_text_block(), _tbx_before))
_tbx.block = None
_tbx_doc.sync_text_width(_tbx)
check("and with no block, the text on the one line it is on",
      _tbx.default_text_block(_tbx_doc.font_path)
      == TextBlock(_tbx.width + 1, 38),
      (_tbx.default_text_block(_tbx_doc.font_path), _tbx.width))
_tbx.x = 100
_tbx.block = TextBlock(150, 90)
_tbx_doc.sync_text_width(_tbx)
_tbx.set_text_block(150, 90, 'R')
_tbx_doc.sync_text_width(_tbx)
check("set right, the field is right justified and its box stays put",
      _tbx.justify == geometry.JUSTIFY_RIGHT and _tbx.x == 100
      and _tbx.block == TextBlock(150, 90, 'R')
      and "^FO250," in _tbx.to_zpl(), (_tbx.justify, _tbx.x, _tbx.block))
_tbx.set_text_block(150, 90, 'L')
check("set left again, the ^FO names the left edge again",
      _tbx.justify == geometry.JUSTIFY_LEFT and _tbx.block.justification == 'L'
      and re.search(r"\^FO100,\d+\n", _tbx.to_zpl()) is not None,
      _tbx.to_zpl())
_tbx.justify = geometry.JUSTIFY_AUTO
_tbx.set_text_block(150, 90, 'L')
check("and left leaves an auto field auto", _tbx.justify == geometry.JUSTIFY_AUTO)

# The preview draws inside the box the canvas shows, at every turn
for _turn in 'NRIB':
    _src = f"^FO200,100^A0{_turn},30,20^TB{_turn},150,95^FDaaa bbb ccc ddd^FS"
    _e = _tb(_src).elements[0]
    _ink = _preview_ink(f"^XA^PW500^LL500{_src}^XZ", 500, 500)
    check(f"the preview draws a ^TB turned {_turn} inside the canvas's box",
          _inside(_ink, _e), (_ink, (_e.x, _e.y, _e.width, _e.height)))
_ink = _preview_ink("^XA^PW500^LL500^FO200,100^A0N,30,20^TBN,150,95"
                    "^FDaaa bbb ccc ddd eee fff^FS^XZ", 500, 500)
check("and cuts it off at the block's height, as the canvas does",
      _ink is not None and 76 < _ink[3] and _ink[1] + _ink[3] <= 100 + 95,
      _ink)
_src = "^FO350,100,1^A0N,30,20^TBN,150,95^FDaa bb^FS"
_ink = _preview_ink(f"^XA^PW500^LL500{_src}^XZ", 500, 500)
check("and a right justified one's lines end at its right edge",
      _ink is not None and 350 - 6 <= _ink[0] + _ink[2] <= 350 + 2
      and _ink[0] > 200 + 20, _ink)

# The Qt canvas draws the same lines in the same box
_tbw = qt_main.ZPLDesignerWindow()
_tbw.unsaved_changes = False
_tbw.on_new()
_tbw.document.set_label_size(812, 1218)
_tbw.canvas.set_zoom(1.0)
for _path in (FONT, None):
    _te = _tbw.document.add_text_element(
        'aaa bbb ccc ddd eee fff ggg hhh iii jjj kkk lll')
    _te.x, _te.y, _te.font_code, _te.font_height, _te.font_width = \
        60, 60, '0', 30, 20
    _te.font_path = _path
    _te.block = TextBlock(150, 95)
    _tbw.document.sync_text_width(_te)
    _surface = QImage(812, 1218, QImage.Format_ARGB32); _surface.fill(Qt.white)
    _tbw.canvas.render(_surface)
    check(f"the Qt canvas draws a ^TB's whole lines and no more "
          f"({'with' if _path else 'without'} a font file)",
          _ink_bands(_surface, _te) == 3, _ink_bands(_surface, _te))
    _tbw.document.elements.remove(_te)

# The dialog
_tbq_doc = Document(812, 1218, dpi=203)
_tbq = _tbq_doc.add_text_element('aaa bbb ccc ddd')
_tbq.font_code, _tbq.font_height, _tbq.font_width = '0', 30, 20
_tbq_doc.sync_text_width(_tbq)

def _fill_text_block(dialog):
    dialog.findChild(QCheckBox, 'wrap').setChecked(True)
    dialog.findChild(QComboBox, 'block_kind').setCurrentIndex(1)
    dialog.findChild(QSpinBox, 'block_width').setValue(150)
    dialog.findChild(QSpinBox, 'block_height').setValue(75)
    dialog.findChild(QComboBox, 'text_justification').setCurrentIndex(1)

_tbq_right = _tbq.x + _tbq.width
check("the text dialog makes a ^TB",
      _drive_text_dialog(_tbq, _tbq_doc, _fill_text_block)
      and _tbq.block == TextBlock(150, 75, 'R')
      and _tbq.justify == geometry.JUSTIFY_RIGHT,
      (_tbq.block, _tbq.justify))
check("and the box is the block, under the edge the ^FO now names",
      (_tbq.x + _tbq.width, _tbq.width, _tbq.height) == (_tbq_right, 150, 75),
      (_tbq.x, _tbq.width, _tbq.height, _tbq_right))
check("written as ^TB with the ^FO naming the right edge",
      "^TBN,150,75\n" in _tbq.to_zpl()
      and f"^FO{_tbq_right},{_tbq.y},1\n" in _tbq.to_zpl(), _tbq.to_zpl())
_tbq_dlg = qt_dialogs.edit_text_dialog(None, _tbq, _tbq_doc)
check("reopened, it shows the ^TB and its fields",
      _tbq_dlg.findChild(QComboBox, 'block_kind').currentIndex() == 1
      and _tbq_dlg.findChild(QSpinBox, 'block_height').value() == 75
      and _tbq_dlg.findChild(QComboBox, 'text_justification').currentIndex()
      == 1)
check("and hides the ^FB's own fields",
      _tbq_dlg.findChild(QSpinBox, 'max_lines').isHidden()
      and _tbq_dlg.findChild(QComboBox, 'justification').isHidden()
      and not _tbq_dlg.findChild(QSpinBox, 'block_height').isHidden())
_tbq_dlg.findChild(QComboBox, 'block_kind').setCurrentIndex(0)
check("which come back when the block is a ^FB again",
      not _tbq_dlg.findChild(QSpinBox, 'max_lines').isHidden()
      and _tbq_dlg.findChild(QSpinBox, 'block_height').isHidden())
_tbq_dlg.reject()
# A printer printed a ^TB's \& as the characters it is, so the dialog shows
# them so, and a line break typed into a ^TB - which has none - is a space
_tbq.text = r"aaa\&bbb"
_tbq_dlg = qt_dialogs.edit_text_dialog(None, _tbq, _tbq_doc)
check(r"a ^TB's \& is shown as written, since it breaks no line",
      _tbq_dlg.findChild(QPlainTextEdit, 'text').toPlainText()
      == r"aaa\&bbb")
_tbq_dlg.reject()
_drive_text_dialog(_tbq, _tbq_doc, lambda dialog: dialog.findChild(
    QPlainTextEdit, 'text').setPlainText("top\nbottom"))
check("and a line break typed into a ^TB is a space",
      _tbq.text == "top bottom" and isinstance(_tbq.block, TextBlock),
      _tbq.text)
_drive_text_dialog(_tbq, _tbq_doc, lambda dialog: dialog.findChild(
    QComboBox, 'block_kind').setCurrentIndex(0))
check("and choosing it makes the block a ^FB of the same Wrap Width",
      isinstance(_tbq.block, FieldBlock) and _tbq.block.wrap_width == 150,
      (_tbq.block, _tbq.block.limit))
check("both frontends are offered the same blocks",
      [c for _l, c in zpl_model.TEXT_BLOCKS] == ['FB', 'TB']
      and [c for _l, c in zpl_model.TEXT_BLOCK_JUSTIFICATIONS] == ['L', 'R'])

zpl_fonts._resident_cache['0'] = STANDIN

# --- a label not yet printed: ^BF, ^FM, ^BT and ^TB --------------------------
# tests/fixtures/new_commands.zpl holds each case the manual leaves open, with
# a rule along the top and one down the left to register a scan on. Each
# check says what this app does now, so a print either confirms it or
# replaces it with what printed.
_nc_src = (FIXTURES / 'new_commands.zpl').read_text(encoding='utf-8')
_nc = zpl_parser.parse_zpl(_nc_src)[0]
_nc_bars = [e for e in _nc.elements if e.element_type == 'barcode']
_nc_blocks = [e for e in _nc.elements
              if e.element_type == 'text' and e.block is not None]
_nc_x = next(e for e in _nc.elements
             if e.element_type == 'text' and e.block is None)
check("the label holds nothing a save would drop, and saves byte-stable",
      workflow.unsupported_commands(_nc_src) == []
      and zpl_parser.parse_zpl(_nc.to_zpl())[0].to_zpl() == _nc.to_zpl())
# Printed: ^BF's h is each row's height - each of these came out as tall as
# this says, to within a dot, and not h dots
check("printed: ^BF's h is each row's height - the manual's example 20 rows "
      "of 8, and modes 0, 18 and 33 11 of 10, 20 of 4 and 4 of 12",
      [box_of(e) for e in _nc_bars[:4]]
      == [(70, 70, 76, 160), (190, 70, 114, 110), (350, 70, 164, 80),
          (560, 70, 198, 48)],
      [box_of(e) for e in _nc_bars[:4]])
_nc_over = _nc_bars[4]
check("printed: data too long for its mode draws nothing at the ticks",
      _nc_over.symbol_error is not None
      and ZPLRenderer(812, 1218).render(_nc_src).convert('L').crop(
          (_nc_over.x, _nc_over.y, _nc_over.x + _nc_over.width,
           _nc_over.y + _nc_over.height)).point(
          lambda v: 255 if v < 128 else 0).getbbox() is None,
      _nc_over.symbol_error)
# Printed: the PDF417 needs four pieces, a printer's whole control block
# taking room in each, and has three origins - so none printed. The field
# after it still stood on its first origin.
_nc_series = _nc_bars[5]
check("printed: a PDF417 cut into more pieces than its origins prints none",
      len(zpl_pdf417.series(_nc_series.barcode_value, 3, 10, 1)) == 4
      and _nc_series.series() == [] and _nc_series.symbol_error,
      _nc_series.symbol_error)
check("printed: the X after the series stands on its first origin",
      geometry.typeset_point(_nc_x) == (70, 300),
      geometry.typeset_point(_nc_x))
# Printed: the MicroPDF417 series, read back from the scan codeword by
# codeword - each piece's data, padding and control block are these
_NC_SERIES_PRINTED = (
    [900, 26, 387, 242, 524, 825, 813, 815, 844, 37, 807, 364, 558, 6, 146,
     584, 446, 344, 900, 928, 111, 100, 0, 0, 36, 923, 1, 111, 102],
    [900, 823, 206, 164, 536, 433, 146, 564, 361, 431, 883, 788, 416, 592,
     449, 539, 900, 838, 928, 111, 101, 0, 0, 36, 923, 1, 111, 102, 922])
check("printed: the MicroPDF417 series is the printer's, module for module",
      [payload for _dx, _dy, _k, payload in _nc_bars[6].series()]
      == [zpl_micropdf417._rows(body, 10) for body in _NC_SERIES_PRINTED]
      and box_of(_nc_bars[6]) == (70, 420, 290, 80), box_of(_nc_bars[6]))
# Printed: data that fits one symbol still carries a control block, one of
# one - 8 rows of 4 dots, where it would be 4 rows with none
_nc_one = _nc_bars[7]
_NC_ONE_PRINTED = [20, 447, 394, 798, 732, 44, 359, 900, 900, 928, 111, 100,
                   0, 0, 36, 923, 1, 111, 101, 922]
check("printed: data that fits one symbol carries a control block of one - "
      "8 rows, not 4",
      box_of(_nc_one) == (440, 420, 240, 32)
      and _nc_one.symbol()[1] == zpl_pdf417.encode(
          'One symbol', 3, 0, 1, macro=zpl_pdf417.control_block(0, 1))
      and zpl_pdf417.compact('One symbol') == _NC_ONE_PRINTED[1:7],
      box_of(_nc_one))
# Printed: the manual's TLC39 - a 4 x 12 MicroPDF417 above the Code 39 and a
# T beside it, 250 x 99; the MicroPDF417 is the printer's module for module
check("printed: the manual's TLC39 is a 4 x 12 MicroPDF417 over its Code 39, "
      "and a T",
      box_of(_nc_bars[8]) == (70, 560, 250, 99)
      and _micro_of(zpl_tlc39.split(_nc_bars[8].barcode_value)[1])
      == (12, 12),
      box_of(_nc_bars[8]))
# Printed: ^TB's lines, at font 0's own widths. Each block broke where these do, 38 dots a line, the last cut off at
# the block's height.
if STANDIN:
    _nc_lines = [textraster.wrap(_nc.display_text(e), e.face(_nc.font_path),
                                 e.font_height, e.font_width, e.block)
                 for e in _nc_blocks]
    check("printed: a ^TB prints every line that starts inside it, cut off "
          "at its height",
          _nc_lines[0] == ['The quick brown fox', 'jumps over the lazy dog,',
                           'and then over the fence']
          and _nc_lines[2] == ['One line and a half is all',
                               'this block holds'], _nc_lines[:3])
    check("printed: a right justified field's ^TB lines end at its right "
          "edge, which its ^FO names",
          _nc_blocks[1].block.justification == 'R'
          and box_of(_nc_blocks[1]) == (460, 700, 300, 95)
          and _nc_lines[1] == ['Right justified lines of a', 'text block'],
          (_nc_blocks[1].block, box_of(_nc_blocks[1])))
    check("printed: <<> prints <, another <...> nothing, and \\& no break",
          _nc_lines[3] == ['a < b  c\\&after a forced', 'break'],
          _nc_lines[3])
    check("printed: a no-break space holds, and a soft hyphen is not a "
          "place to break",
          _nc_lines[4] == ['aaaa', 'bbbb\u00a0cccc']
          and _nc_lines[5] == ['xx', 'abcdef'], _nc_lines[4:6])
    check("printed: a word too long for its block is broken where it runs "
          "out of room",
          _nc_lines[6] == ['Supercalifra', 'gilistic word'], _nc_lines[6])
check("printed: ^TBR turns a field whose ^A says N",
      _nc_blocks[7].orientation == 'R'
      and box_of(_nc_blocks[7]) == (559, 950, 95, 200),
      (_nc_blocks[7].orientation, box_of(_nc_blocks[7])))

# --- the resident bitmap fonts print in whole-number magnifications -------
# A bitmap font can only be magnified by whole numbers, 1 to 10 on each axis,
# with its own fixed gap after each character. The designer drew ^AFN,36,20
# as 20 dots a character at 36 tall; a 203 dpi printer printed it as 26 x 26
# cells 32 dots apart - left to right, right to left and top to bottom alike -
# which is what these numbers are taken from.

check("^AFN,36,20 is font F once down and twice across, with twice its gap",
      tuple(zpl_fonts.bitmap_cell('F', 36, 20, 203)) == (26, 26, 6, 21),
      zpl_fonts.bitmap_cell('F', 36, 20, 203))
check("^AF,52 and ^AF,54 are the same 52, as the manual's own ^AD example is",
      zpl_fonts.bitmap_cell('F', 52, 13).height
      == zpl_fonts.bitmap_cell('F', 54, 13).height == 52)
check("magnification stops at 10 and never falls below 1",
      tuple(zpl_fonts.bitmap_cell('F', 999, 1)) == (260, 13, 3, 210),
      zpl_fonts.bitmap_cell('F', 999, 1))
check("the scalable font 0 and a downloaded font are not bitmap fonts",
      zpl_fonts.bitmap_cell('0', 36, 20) is None
      and zpl_fonts.bitmap_cell('@', 36, 20) is None)
check("E has a bigger cell at 300 dpi",
      zpl_fonts.bitmap_cell('E', 28, 15, 203)[:2] == (28, 15)
      and zpl_fonts.bitmap_cell('E', 42, 20, 300)[:2] == (42, 20))
# Read off a ZT410 at 300 dpi: HEH in font E is 26 dots a letter and stands 31
# down, in font H 28 and 30, and both exactly twice that at twice the size
check("and E and H the gap and baseline a 300 dpi printer gave them",
      [tuple(zpl_fonts.bitmap_cell(*size, 300)) for size in
       (('E', 42, 20), ('H', 34, 22), ('E', 84, 40), ('H', 68, 44))]
      == [(42, 20, 6, 31), (34, 22, 6, 30), (84, 40, 12, 62),
          (68, 44, 12, 60)],
      [tuple(zpl_fonts.bitmap_cell(*size, 300)) for size in
       (('E', 42, 20), ('H', 34, 22), ('E', 84, 40), ('H', 68, 44))])
check("where every other bitmap font prints as it does at 203",
      all(zpl_fonts.bitmap_cell(code, 60, 40, 300)
          == zpl_fonts.bitmap_cell(code, 60, 40, 203) for code in 'ABCDFG'))

# The calibration label, as printed and scanned
_scanned = zpl_parser.parse_zpl(
    "^XA^PW812\n"
    "^FO40,40^AFN,36,20^FDHHHHHHHHHH^FS\n"
    "^FO700,120^FPR^AFN,36,20^FDHHHHHHHHHH^FS\n"
    "^FO40,220^FPV^AFN,36,20^FDHHHHH^FS\n"
    "^FO200,220^FPV^A0N,36,20^FDHHHHH^FS\n^XZ")[0]
_row, _back, _col, _col0 = _scanned.elements
check("a row of ^AFN,36,20 is ten 26-dot cells with 6 dots between",
      (_row.x, _row.y, _row.width, _row.height) == (40, 40, 10 * 26 + 9 * 6, 26),
      (_row.x, _row.y, _row.width, _row.height))
check("right to left is the same row, its first cell starting at the ^FO",
      (_back.width, _back.x + _back.width - 26, _back.y) == (314, 700, 120),
      (_back.x, _back.y, _back.width))
check("top to bottom the rows are the cell's height apart, with no gap",
      (_col.x, _col.y, _col.width, _col.height) == (40, 220, 26, 5 * 26),
      (_col.x, _col.y, _col.width, _col.height))
check("and the scalable font 0 is a column as wide as its H, not a cell",
      (_col0.width, _col0.height)
      == (12, 5 * 36),
      (_col0.width, _col0.height))
check("the sizes the file gave are written back, not the ones that print",
      _scanned.to_zpl().count('^AFN,36,20') == 3, _font_written(_scanned))
_ft_bitmap = zpl_parser.parse_zpl("^XA^FT40,80^AFN,36,20^FDH^FS^XZ")[0].elements[0]
check("^FT names font F's own baseline, 21 dots down its cell",
      (_ft_bitmap.typeset, _ft_bitmap.y) == (21, 60),
      (_ft_bitmap.typeset, _ft_bitmap.y))
_with_file = TextElement(0, 0, 'HHHH', 36, 20)
_with_file.font_path = FONT
check("a field with a font file writes ^A@ and is not a bitmap font",
      _with_file.cell().baseline is None
      and _with_file.cell()[:2] == (36, 20))

# New text starts at a size font F prints exactly
_new_doc = Document(812, 1218, dpi=203)
_new_text = _new_doc.add_text_element('New Text')
check("a new text field is ^AFN,26,26, and its box is what that prints",
      '^AFN,26,26' in _new_text.to_zpl()
      and (_new_text.width, _new_text.height) == (8 * 26 + 7 * 6, 26),
      (_new_text.width, _new_text.height))

# A drag steps through whole magnifications
geometry.resize_by_handle(_new_doc, _new_text, 'bm', 0, 30)
check("dragging a bitmap field taller snaps it to twice the cell",
      _new_text.height == 52, (_new_text.font_height, _new_text.height))
geometry.resize_by_handle(_new_doc, _new_text, 'mr', -120, 0)
check("and narrower, to a whole number of the base width",
      _new_text.font_width % 13 == 0 and _new_text.width == 8 * 13 + 7 * 3,
      (_new_text.font_width, _new_text.width))

# A bitmap cell belongs to the resolution, so settling a design on another
# printer re-sizes it even when no dot is rescaled
_e_doc = Document(812, 1218, dpi=203)
_e_el = _e_doc.add_text_element('E')
_e_el.font_code, _e_el.font_height, _e_el.font_width = 'E', 42, 20
_e_doc.sync_text_width(_e_el)
_e_before = _e_el.height
workflow.reconcile_dpi(_e_doc, 300, lambda *a: 'keep')
# 42 is one and a half of E's 28 at 203 dpi, which rounds up to two; at 300
# dpi it is E's own 42
check("keeping the dots on a 300 dpi printer takes E's bigger cell",
      (_e_before, _e_el.height) == (56, 42), (_e_before, _e_el.height))

# The preview and the canvas draw the cells the box holds
for _el, _name in ((_row, "a row"), (_col, "a column")):
    _box_ink = _preview_ink(
        "^XA^PW812^LL400" + ("^FO40,40^AFN,36,20^FDHHHHHHHHHH^FS" if _el is _row
                             else "^FO40,220^FPV^AFN,36,20^FDHHHHH^FS") + "^XZ",
        812, 400)
    check(f"the preview draws {_name} of font F inside its box, filling it",
          _inside(_box_ink, _el)
          and _box_ink[2] >= _el.width - 12 and _box_ink[3] >= _el.height - 12,
          (_box_ink, (_el.x, _el.y, _el.width, _el.height)))
_bw = qt_main.ZPLDesignerWindow()
_bw.unsaved_changes = False
_bw.on_new()
_bw.document.set_label_size(812, 1218)
_bw.canvas.set_zoom(1.0)
_brow = _bw.document.add_text_element('HHHHHHHHHH')
_brow.x, _brow.y, _brow.font_height, _brow.font_width = 40, 40, 36, 20
_bw.document.sync_text_width(_brow)
_surface = QImage(812, 1218, QImage.Format_ARGB32); _surface.fill(Qt.white)
_bw.canvas.render(_surface)
_bbox = _ink_box(_surface, _brow)
check("the Qt canvas draws a row of font F across the whole of its box",
      _bbox is not None and _bbox[2] - _bbox[0] >= _brow.width - 12,
      (_bbox, _brow.width))

# --- font 0 is laid out at the widths it prints at ---------------------------
# Characters whose width comes to half a dot, as a ZT410 spaced them: some are
# rounded down and some up.
from zplcore import font0 as _font0_table
check("a backslash is the printer's own, not the cent sign ^CI28 has for it",
      [_font0_table.char_width('\\', _w) for _w in (54, 40)]
      + [_font0_table.char_width('\u00a2', _w) for _w in (54, 40)] == [16, 12, 26, 19],
      [_font0_table.char_width(_c, 54) for _c in '\\\u00a2'])

_half_dots = [
    (char, size, _font0_table.char_width(char, size), printed)
    for size, widths in (
        (27, {'I': 7, 'z': 10, 's': 11, 'a': 12, 'C': 14, 'H': 16, 'M': 20,
              '%': 24, 'E': 14, 'n': 14, 'O': 16, '\xe6': 20}),
        (31, {'E': 16, 'n': 16}),
        (45, {'I': 12, 't': 12, 'z': 17, '&': 27, 'H': 27, 'N': 27, 'U': 27,
              'E': 23, 'n': 23}),
        (63, {'I': 17, 'z': 24, 'H': 38, 'E': 32}),
        (81, {'I': 22, 'z': 31, 's': 34, 'a': 37, 'C': 43, 'H': 49, 'M': 61,
              '%': 73, 'E': 41, 'O': 47, '\xe6': 59}))
    for char, printed in widths.items()]
check("a font 0 character half a dot wide rounds the way it prints",
      all(app == printed for _c, _s, app, printed in _half_dots),
      [row for row in _half_dots if row[2] != row[3]])

# Font 0 is CG Triumvirate Bold Condensed, in the printer. Its widths were read
# off a 203 dpi ZT410 by having it draw text into its own memory and fetching
# that back, dot for dot: a character is a whole number of 54ths of the font
# width, rounded to a dot, and a row is the sum of them. Every number below is
# one the printer gave, not one worked out here.

def _font0(fields, width=900, height=300):
    page = f"^XA^PW{width}^LL{height}{fields}^XZ"
    return (zpl_parser.parse_zpl(page)[0].elements[0],
            _preview_ink(page, width, height))

def _font0_width(text, height, width):
    return TextElement(0, 0, text, height, width,
                       font_code='0').printed_width()

def _without_nimbus():
    """Font 0's face as a machine without fonts-urw-base35 finds it."""
    finders = zpl_fonts._fc_list_standin, zpl_fonts._scan_standin
    zpl_fonts._fc_list_standin = lambda *a: None
    zpl_fonts._scan_standin = lambda *a: None
    zpl_fonts._resident_cache.clear()
    try:
        return zpl_fonts.resident_face('0')
    finally:
        zpl_fonts._fc_list_standin, zpl_fonts._scan_standin = finders

# Rows at ^A0N,40,40: pairs a face with kerning would close up among them
_printed_words = {'AVAVAVAV': 172, 'ToToToTo': 156, 'Illinois 111': 176,
                  'LTLTLTLT': 156, 'P.P.P.P.': 136, 'SHIP TO: 12345': 252,
                  'WAWAWA': 165}
# The sum of each character's own width, at (height, width)
_printed_sizes = {
    'Illinois': {(20, 20): 55, (20, 50): 136, (40, 20): 55, (60, 37): 103,
                 (60, 60): 166, (133, 133): 361},
    'SHIP TO: 12345': {(20, 20): 129, (20, 50): 319, (40, 20): 129,
                       (60, 37): 237, (60, 60): 382, (133, 133): 843},
    'Ww%@-~': {(20, 20): 103, (20, 50): 259, (40, 20): 103, (60, 37): 194,
               (60, 60): 311, (133, 133): 693},
    'Gr\u00f6\u00dfe': {(25, 25): 60, (40, 40): 96, (89, 89): 215,
                        (131, 131): 316},
    'Dvo\u0159\u00e1k': {(25, 25): 69, (40, 40): 111, (89, 89): 247,
                         (131, 131): 362},
    '\u00c6r\u00f8sk\u00f8bing': {(25, 25): 121, (40, 40): 191,
                                  (89, 89): 429, (131, 131): 630},
    '\u20ac 5\u20137': {(25, 25): 66, (40, 40): 105, (89, 89): 236,
                        (131, 131): 347}}
# ^A0N,30,30 in a ^FB of each width: how many lines it broke into, and how far
# across the ink of each reached
_fox = ('The quick brown fox jumps over the lazy dog while 1234 WIDE MILLS '
        'will fill Illinois')
_printed_blocks = {
    150: (118, 118, 134, 144, 130, 148, 83, 81),
    173: (118, 118, 134, 144, 130, 148, 83, 81),
    200: (198, 178, 144, 130, 148, 175), 237: (198, 223, 173, 213, 175),
    260: (244, 236, 255, 259), 301: (244, 287, 287, 175),
    340: (326, 279, 306, 81), 400: (387, 357, 259)}

check("font 0 is drawn in Nimbus Sans Narrow Bold's OpenType file, or in "
      "DejaVu Sans where it is not installed",
      not NIMBUS or zpl_fonts._name_and_style(STANDIN)
      == ('Nimbus Sans Narrow', 'Bold'), STANDIN)
check("and a machine without it draws font 0 in DejaVu Sans",
      _without_nimbus() == zpl_fonts.file_for_family('DejaVu Sans'),
      _without_nimbus())
check("a face stands in for font 0 and fonts P to V, which are its letters: "
      "not for a bitmap font, nor a font ^A@ names",
      [zpl_fonts.resident_face(c) for c in 'FA@'] == [None] * 3
      and {zpl_fonts.resident_face(c) for c in 'PQRSTUV'}
      == {zpl_fonts.resident_face('0')} != {None})
if not NIMBUS:
    print("SKIPPED: Nimbus Sans Narrow Bold is not installed "
          "(apt install fonts-urw-base35) - font 0 is checked in DejaVu Sans "
          "alone")

for _face, _how in (([(STANDIN, "in Nimbus Sans Narrow Bold")] if NIMBUS
                     else []) + [(_without_nimbus(), "in DejaVu Sans")]):
    zpl_fonts._resident_cache['0'] = _face
    _got = {t: _font0_width(t, 40, 40) for t in _printed_words}
    check(f"font 0 {_how}: words are as wide as the printer drew them, to "
          "the dot", _got == _printed_words, _got)
    _off = [(t, size, _font0_width(t, *size), printed)
            for t, sizes in _printed_sizes.items()
            for size, printed in sizes.items()
            if _font0_width(t, *size) != printed]
    check(f"font 0 {_how}: and at every size, however narrow, accents "
          "included", not _off, _off)
    _off = []
    for _width, _edges in _printed_blocks.items():
        _el, _ink = _font0(f"^FO0,10^A0N,30,30^FB{_width},20,0,L,0"
                           f"^FD{_fox}^FS", 500, 300)
        _lines = textraster.wrap(_fox, _el.face(), 30, 30, _el.block)
        _measure = textraster.measurer(_el.face(), 30, 30)[0]
        # the ink ends short of the width, by the last letter's own margin,
        # or a dot past it for a k
        if (len(_lines) != len(_edges) or _el.height != 30 * len(_edges)
                or any(not -1 <= _measure(line) - edge <= 4
                       for line, edge in zip(_lines, _edges))
                or not -3 <= _ink[0] + _ink[2] - max(_edges) <= 3):
            _off.append((_width, _lines, _ink))
    check(f"font 0 {_how}: a ^FB breaks its lines where the printer broke "
          "them", not _off, _off)

    # The glyphs go where the widths put them: a bar after a word stands
    # where it stood on the printer, not where the face's own widths end
    _off = []
    _bar = _font0("^FO50,50^A0N,40,40^FD|^FS")[1]
    for _word, _width in _printed_words.items():
        _el, _ink = _font0(f"^FO50,50^A0N,40,40^FD{_word}|^FS")
        if abs((_ink[0] + _ink[2]) - (_bar[0] + _bar[2]) - _width) > 1:
            _off.append((_word, _width, _bar, _ink))
        if not _inside(_ink, _el, slack=1):
            _off.append((_word, _ink, (_el.x, _el.y, _el.width)))
    check(f"font 0 {_how}: the preview draws a bar after each word where the "
          "printer did", not _off, _off)
    _el, _ink = _font0("^FO50,20^A0N,200,200^FDH^FS")
    check(f"font 0 {_how}: an H is 0.745 of the height, as it printed",
          abs(_ink[3] - 0.745 * 200) <= 1, _ink)
    _el, _ink = _font0("^FT50,200^A0N,60,60^FDHH^FS", 600, 400)
    check(f"font 0 {_how}: ^FT puts the baseline 3/4 of its height down",
          (_el.typeset, _el.y) == (45, 155), (_el.typeset, _el.y))
    check(f"font 0 {_how}: and the preview stands its H on the y ^FT named",
          200 - _ink[1] - _ink[3] in ((0,) if _face.endswith('.otf')
                                      else (0, 1)), _ink)

    # Where the ink of one character starts and ends across its width, as the
    # printer drew it at 89 dots: a stand-in's | or + is not stretched into a
    # block to fill the room font 0 leaves around it
    _off = []
    for _char, _printed in {'|': (20, 26), '+': (15, 67), '=': (15, 66),
                            '<': (18, 71), '-': (15, 66), '%': (3, 77),
                            '.': (8, 20)}.items():
        _el, _ink = _font0(f"^FO50,50^A0N,89,89^FD{_char}^FS")
        _span = _ink[0] - 50, _ink[0] + _ink[2] - 50
        if any(abs(ours - theirs) > 10
               for ours, theirs in zip(_span, _printed)):
            _off.append((_char, _span, _printed))
    check(f"font 0 {_how}: symbols fill as much of their width as they "
          "printed, within 10 dots of 89", not _off, _off)

    # A character the printer drew nothing for, or was never asked for
    _own = _font0_width('\u03a9', 40, 40)
    check(f"font 0 {_how}: a character that was not measured is as wide as "
          "the face's own", _own == round(textraster.advance(
              ImageDraw.Draw(Image.new('L', (1, 1))), '\u03a9',
              textraster.open_face(_face, 40))), _own)
zpl_fonts._resident_cache['0'] = STANDIN

if STANDIN:
    # Printed on a 203 dpi printer at ^A0N,40,40 and scanned: the rows' ink
    for _row, _printed in {'IIIIIIIIII': 104.2, 'WWWWWWWWWW': 328.9,
                           '0123456789': 185.4, 'abcdefghij': 163.1,
                           'HHHH': 90.0}.items():
        _el, _ink = _font0(f"^FO50,50^A0N,40,40^FD{_row}^FS")
        _off = abs(_ink[2] - _printed) / _printed
        check(f"the preview draws {_row} within 5% of the scanned print",
              _off <= 0.05, (_ink[2], _printed, f"{_off:.1%}"))
        # a b or an f rises a dot out of it, as a printer's l did
        check(f"  inside the box the canvas draws for it",
              _inside(_ink, _el, slack=1), (_ink, (_el.x, _el.y, _el.width)))
    _el, _ink = _font0("^FO50,50^A0N,89,89^FDHHHH^FS")
    check("^A0N,89,89 HHHH is drawn the 203.7 x 65.0 it printed, within 3%",
          abs(_ink[2] - 203.7) <= 0.03 * 203.7 and abs(_ink[3] - 65) <= 2,
          _ink)

    # One set of widths for every path
    _gapped, _ = _font0("^FO50,50^FPH,5^A0N,30,20^FDABCD^FS")
    check("a gapped font 0 row is its characters' widths and the gaps",
          _gapped.width == 11 + 11 + 11 + 12 + 3 * 5, _gapped.width)
    _back, _ = _font0("^FO500,50^FPR^A0N,40,40^FDWAWAWA^FS")
    check("a right to left row is as wide as the same row left to right",
          _back.width == 165, _back.width)
    _column, _ = _font0("^FO50,50^FPV^A0N,30,20^FDAWI^FS")
    check("a font 0 column is as wide as its widest character",
          _column.width == 16, _column.width)
    _turned, _ = _font0("^FO50,50^A0R,40,40^FDWAWAWA^FS", 400, 400)
    check("and a turned row runs its width down the label",
          (_turned.width, _turned.height) == (40, 165),
          (_turned.width, _turned.height))
    _off = []
    for _text in ('Fit me', 'i', 'Illinois 111', 'W'):
        for _target in (1, 7, 40, 163, 300, 731):
            _fitted = TextElement(0, 0, _text, 40, 40, font_code='0')
            _fitted.font_width = _fitted.font_width_for(_target)
            _best = min(abs(_font0_width(_text, 40, w) - _target)
                        for w in range(1, 2 * _target * 4 + 60))
            if abs(_fitted.printed_width() - _target) != _best:
                _off.append((_text, _target, _fitted.font_width,
                             _fitted.printed_width(), _best))
    check("font_width_for gives font 0 the font width nearest the one asked",
          not _off, _off)
    for _way, _gap in (('H', 4), ('V', 0), ('R', 0)):
        _fitted = TextElement(0, 0, 'Fit me', 40, 40, font_code='0',
                              direction=_way, char_gap=_gap)
        _fitted.font_width = _fitted.font_width_for(120)
        _run = _fitted.character_layout()[1][0]
        check(f"and so for ^FP{_way},{_gap}", abs(_run - 120) <= 3,
              (_fitted.font_width, _run))
    _unwrapped = TextElement(0, 0, 'Fit me', 40, 40, font_code='0')
    check("switching wrapping on keeps a font 0 field on one line",
          abs(_unwrapped.default_block().width
              - _unwrapped.printed_width()) <= 1,
          (_unwrapped.default_block().width, _unwrapped.printed_width()))
    check("an empty font 0 field keeps a box to click on, a space wide",
          _font0("^FO50,50^A0N,40,40^FD^FS")[0].width == 12,
          _font0("^FO50,50^A0N,40,40^FD^FS")[0].width)
    check("the preview draws font 0 in the face the canvas does",
          ZPLRenderer(10, 10)._text_face(TextElement(font_code='0'))
          == STANDIN)

    # The canvas's H stands where the preview's does
    _fw = qt_main.ZPLDesignerWindow()
    _fw.unsaved_changes = False
    _fw.on_new()
    _fw.document.set_label_size(600, 300)
    _fw.canvas.set_zoom(1.0)
    _f0 = _fw.document.add_text_element('HHHH')
    _f0.x, _f0.y, _f0.font_height, _f0.font_width = 50, 50, 40, 40
    _f0.font_code = '0'
    _fw.document.sync_text_width(_f0)
    _fw.document.clear_selection()
    _surface = QImage(600, 300, QImage.Format_ARGB32); _surface.fill(Qt.white)
    _fw.canvas.render(_surface)
    _qbox = _ink_box(_surface, _f0)
    _pink = _preview_ink("^XA^PW600^LL300^FO50,50^A0N,40,40^FDHHHH^FS^XZ",
                         600, 300)
    check("the Qt canvas draws font 0 in the stand-in, standing where the "
          "preview's does",
          _qbox is not None
          and abs(_qbox[3] + 1 - (_pink[1] + _pink[3])) <= 2, (_qbox, _pink))
    _f0.text = 'Illinois 111|'
    _fw.document.sync_text_width(_f0)
    _surface.fill(Qt.white)
    _fw.canvas.render(_surface)
    _qbox = _ink_box(_surface, _f0)
    _pink = _preview_ink("^XA^PW600^LL300^FO50,50^A0N,40,40"
                         "^FDIllinois 111|^FS^XZ", 600, 300)
    check("and each letter across it where the preview's is",
          _f0.width == 176 + 20 and _qbox is not None
          and abs(_qbox[2] + 1 - (_pink[0] + _pink[2])) <= 2,
          (_f0.width, _qbox, _pink))

    # Font 0 is in the printer: its stand-in is never uploaded, never
    # reported missing, and never written as a font of the field's own
    _resident = zpl_parser.parse_zpl(
        "^XA^FO50,50^A0N,40,40^FDresident^FS^XZ")[0]
    check("a font 0 field has no font of its own, and the label none to send",
          _resident.elements[0].font_path is None
          and _resident.font_sources() == {}
          and '^A0N,40,40' in _resident.to_zpl(),
          (_resident.elements[0].font_path, _resident.font_sources()))
    _resident.set_font(FONT, 'DejaVu Sans', 'DEJAVUSA')
    check("with a label font, the field is written ^A@ and measured in that",
          _resident.elements[0].face(_resident.font_path) == FONT
          and '^A@N,40,40,E:DEJAVUSA.TTF' in _resident.to_zpl(),
          _resident.to_zpl())

# A line break in ^FD is not a character: the printer discards it, and a face
# will not measure it
_broken = zpl_parser.parse_zpl(
    (FIXTURES / 'default_font.zpl').read_text())[0].elements[0]
check("a field whose ^FD ends at a line break loads, measured without it",
      _broken.text.endswith('\n') and _broken.width
      == TextElement(0, 0, _broken.text.rstrip('\n'), 36, 36,
                     font_code='0').printed_width(),
      (repr(_broken.text), _broken.width))

# With no face at all, there is nothing to draw font 0's widths with
zpl_fonts._resident_cache['0'] = None
_without = zpl_parser.parse_zpl(
    "^XA^FT50,200^A0N,40,40^FDHHHH^FS^XZ")[0].elements[0]
check("with no face at all, font 0 is len x w with its baseline still 3/4 down",
      (_without.width, _without.typeset) == (4 * 40, 30),
      (_without.width, _without.typeset))
zpl_fonts._resident_cache['0'] = STANDIN

# --- text stands on its baseline ---------------------------------------------
# Whatever letters it has. Every path used to put the top of the text's own ink
# at the top of its box, so "ace" stood as high as "ACE" would. Every number
# here is where a ZT410 put the ink, read off the picture it draws in its own
# memory: rows from the y its ^FO named, at 89 dots or the size given. Its
# TrueType fonts stood on the same line as font 0, 3/4 of the way down.

def _inked(fields, width, height, font=None):
    """The preview of some fields, its ink white - in the font file given, as
    with a label font set, or the fields' own."""
    renderer = ZPLRenderer(width, height)
    if font:
        renderer.set_font(font)
    return renderer.render(
        f"^XA^PW{width}^LL{height}{fields}^XZ").convert('L').point(
        lambda v: 255 if v < 128 else 0)

def _ink_from(fields, x, y, font=None, width=600, height=400):
    """The preview's ink as (left, top, right, bottom) from the point x, y."""
    box = _inked(fields, width, height, font).getbbox()
    return box and (box[0] - x, box[1] - y, box[2] - x, box[3] - y)

def _ink_lines(fields, y, font=None, width=600, height=400):
    """The bands of rows the preview's ink takes, down from y."""
    image = _inked(fields, width, height, font)
    bands = []
    for row in range(height):
        if image.crop((0, row, width, row + 1)).getbbox():
            if bands and bands[-1][1] == row - y:
                bands[-1][1] += 1
            else:
                bands.append([row - y, row - y + 1])
    return bands

_liberation = zpl_fonts.file_for_family('Liberation Sans')
_faces = [("font 0", None,
           {'H': (-1, 66), 'ace': (15, 67), 'gy': (15, 82)}, 4)]
for _family, _rows_printed in (
        ('Liberation Sans', {'H': (5, 66), 'ace': (18, 67), 'gy': (18, 84)}),
        ('Carlito', {'H': (8, 66), 'ace': (23, 66), 'gy': (23, 81)}),
        ('FreeSerif', {'H': (7, 66), 'ace': (25, 67), 'gy': (25, 85)})):
    _file = zpl_fonts.file_for_family(_family)
    if _file:
        _faces.append((_family, _file, _rows_printed, 2))
    else:
        print(f"SKIPPED: {_family} is not installed - where it prints is not "
              "checked in it")
for _name, _file, _rows_printed, _slack in _faces:
    _got = {t: _ink_from(f"^FO20,60^A0N,89,89^FD{t}^FS", 20, 60, _file)[1::2]
            for t in _rows_printed}
    check(f"{_name}: capitals, lower case and descenders are drawn on the "
          "rows they printed on",
          all(abs(a - b) <= _slack for t in _got
              for a, b in zip(_got[t], _rows_printed[t])),
          (_got, _rows_printed))
    _feet = [_ink_from(f"^FT20,200^A0N,{h},{h}^FD{t}^FS", 20, 200, _file)[3]
             for h in (21, 40, 41, 42, 43, 89) for t in ('H', 'vxz')]
    check(f"  and ^FT stands both on its y at any height",
          all(abs(foot) <= 1 for foot in _feet), _feet)

# Turned, at 60 dots: ink left, top, right and bottom from the ^FO or ^FT
_turned_printed = {
    'FO': {'0': ((2, 10, 81, 46), (13, 2, 49, 81), (2, 13, 81, 49),
                 (10, 2, 46, 81)),
           '@': ((3, 12, 94, 46), (13, 3, 47, 94), (3, 13, 94, 47),
                 (12, 3, 46, 94))},
    'FT': {'0': ((2, -35, 81, 1), (-1, 2, 35, 81), (-81, -1, -2, 35),
                 (-35, -81, 1, -2)),
           '@': ((3, -33, 94, 1), (-1, 3, 33, 94), (-94, -1, -3, 33),
                 (-33, -94, 1, -3))}}
for _kind, _fonts in _turned_printed.items():
    for _code, _printed in _fonts.items():
        if _code == '@' and not _liberation:
            continue
        _got = [_ink_from(f"^{_kind}200,200^A0{t},60,60^FDace^FS", 200, 200,
                          _liberation if _code == '@' else None)
                for t in 'NRIB']
        check(f"^{_kind} lower case in font {_code} turned to N, R, I and B "
              "is where it printed",
              all(abs(a - b) <= 3 for got, printed in zip(_got, _printed)
                  for a, b in zip(got, printed)), (_got, _printed))

# Wrapped lines each stand on their own, 60 dots apart
for _code, _printed in (('0', ((10, 46), (70, 106), (120, 166))),
                        ('@', ((12, 46), (72, 106), (124, 166)))):
    if _code == '@' and not _liberation:
        continue
    _got = _ink_lines("^FO20,20^A0N,60,60^FB120,3,0,L^FDace ace\\&Hxe^FS",
                      20, _liberation if _code == '@' else None)
    check(f"each line of a ^FB in font {_code} is on the rows it printed on",
          len(_got) == 3 and all(abs(a - b) <= 3 for got, printed in
                                 zip(_got, _printed)
                                 for a, b in zip(got, printed)),
          (_got, _printed))
_got = _ink_lines("^FO20,20^A0N,60,60^FPV,4^FDHaH^FS", 20)
check("and each letter down a ^FPV column",
      len(_got) == 3 and all(abs(a - b) <= 3 for got, printed in
                             zip(_got, ((0, 45), (74, 110), (128, 173)))
                             for a, b in zip(got, printed)), _got)

# A resident bitmap font: F at three times its size stood 63 dots down, its
# own baseline. Its letters are drawn in a screen face, so only the feet agree
_got = [_ink_from(f"^FO20,60^AFN,78,39^FD{t}^FS", 20, 60)[3]
        for t in ('H', 'vxz')]
check("font F's capitals and lower case stand on its own baseline",
      all(abs(foot - 63) <= 1 for foot in _got), _got)

# What is tall rises out of its box, as it printed, rather than being cut off
# or pushing the rest down: \u00c9 in font 0 from 20 dots above its ^FO
_got = _ink_from("^FO20,60^A0N,89,89^FH^FD_C3_89^FS", 20, 60)
check("the accent on a capital rises above the y its ^FO names",
      abs(_got[1] + 20) <= 6 and abs(_got[3] - 66) <= 1, _got)
_got = _ink_lines("^FO20,60^A0N,60,60^FB200,2,0,L^FH^FD_C3_89^FS", 60)
check("in a wrapped block's first line too", _got and _got[0][0] <= -8, _got)

# Text is ink and nothing else: the room around it covers nothing
_under = ZPLRenderer(400, 200).render(
    "^XA^PW400^LL200^FO0,0^GB400,200,200^FS^FO50,60^A0N,60,60^FDace^FS"
    "^FO200,60^AFN,52,26^FB180,2,0,L^FDace^FS^XZ").convert('L')
check("text over a black box leaves it black", _under.getextrema() == (0, 0),
      _under.getextrema())

# The design's box and the preview's agree about a block with a direction,
# which is laid out left to right whatever its ^FP says
_page = "^XA^PW600^LL400^FT300,200^A0N,40,40^FPR^FB200,1,0,L^FDace^FS^XZ"
_el = zpl_parser.parse_zpl(_page)[0].elements[0]
check("a ^FPR field's ^FB is drawn where its box is",
      abs(_preview_ink(_page, 600, 400)[0] - _el.x) <= 4,
      (_preview_ink(_page, 600, 400), _el.x))

# The Qt canvas, for each way it has of drawing text: the shared raster for
# font 0 and a font file, whole and wrapped, and a screen face for font F and
# for a font it has nothing for
_bl = qt_main.ZPLDesignerWindow()
_bl.unsaved_changes = False
_bl.on_new()
_bl.document.set_label_size(600, 400)
_bl.canvas.set_zoom(1.0)

def _canvas_foot(element):
    """The last row of ink the canvas draws for an element, alone on it."""
    _bl.document.elements[:] = [element]
    if element.element_type == 'text':
        _bl.document.sync_text_width(element)
    _bl.document.clear_selection()
    surface = QImage(600, 400, QImage.Format_ARGB32); surface.fill(Qt.white)
    _bl.canvas.render(surface)
    box = _ink_box(surface, element)
    return box and box[3] + 1

for _code, _path, _block, _foot in (
        ('0', None, None, 66), ('F', FONT, None, 66),
        ('0', None, FieldBlock(400, 1, 0, 'L', 0), 66),
        ('F', FONT, FieldBlock(400, 1, 0, 'L', 0), 66),
        ('F', None, None, 63), ('F', None, FieldBlock(500, 1, 0, 'L', 0), 63),
        # Four times font P: 60 down in its own cell, 48 as a ^FB's font 0
        ('P', None, None, 60), ('P', None, FieldBlock(500, 1, 0, 'L', 0), 48)):
    _got = []
    for _text in ('H', 'vxz'):
        _el = TextElement(50, 50, _text, 89 if _code != 'F' or _path else 78,
                          89 if _code != 'F' or _path else 39,
                          font_code=_code)
        _el.font_path, _el.block = _path, _block
        _got.append((_canvas_foot(_el) or 0) - 50)
    check(f"the Qt canvas stands capitals and lower case on one line: font "
          f"{_code}{' with a file' if _path else ''}"
          f"{', wrapped' if _block else ''}",
          all(abs(foot - _foot) <= 1 for foot in _got), (_got, _foot))

# A bar code's own line of text is drawn the same way, under the bars
for _path in (FONT, None):
    _got = []
    for _text in ('HHH', 'vxz'):
        _el = BarcodeElement(50, 50, 60, _text, module_width=2,
                             font=('0', 40, 40))
        _el.font_path = _path
        _el.sync_box()
        _got.append((_canvas_foot(_el),
                     50 + geometry.barcode_layout(_el)['texts'][0].y + 30))
    check("the Qt canvas stands a bar code's line on its baseline "
          f"({'with' if _path else 'without'} a font file)",
          all(abs(foot - line) <= 1 for foot, line in _got), _got)
_got = [_ink_lines(f"^FO20,20^BY2^A0N,40,40^BCN,60,Y,N,N^FD{t}^FS", 20)
        for t in ('HHH', 'vxz')]
check("and so does the preview",
      all(abs(bands[-1][1] - 60 - 6 - 30) <= 1 for bands in _got), _got)

# --- a bar code's line of text, and the point its ^FO and ^FT name -----------
# Every number here is off a ZT410 at 203 dpi, whose drawing was read back
# dot for dot: ^BY1^A0N,30,30^BC<turn>,40,Y,<above>^FDHE, as the bars' box and
# the line's ink, in dots from the point the ^FO or ^FT named.
_BARS = {
    ('FO', ''): {'N': (0, 0, 57, 40), 'R': (0, 0, 40, 57),
                 'I': (0, 0, 57, 40), 'B': (0, 0, 40, 57)},
    ('FT', ''): {'N': (0, -39, 57, 1), 'R': (0, 0, 40, 57),
                 'I': (-57, 0, 0, 40), 'B': (-39, -57, 1, 0)},
    ('FO', ',1'): {'N': (-57, 0, 0, 40), 'R': (-39, 0, 1, 57),
                   'I': (-57, 0, 0, 40), 'B': (-40, 0, 0, 57)},
    ('FT', ',1'): {'N': (-57, -39, 0, 1), 'R': (0, -57, 40, 0),
                   'I': (0, 0, 57, 40), 'B': (-39, 0, 1, 57)}}
# The line's ink from the bars' own top-left, by (turn, above)
_LINE = {('N', 'N'): (2, 46, 31, 68), ('R', 'N'): (-29, 2, -7, 31),
         ('I', 'N'): (26, -29, 55, -7), ('B', 'N'): (46, 26, 68, 55),
         ('N', 'Y'): (2, -38, 31, -16), ('R', 'Y'): (55, 2, 77, 31),
         ('I', 'Y'): (26, 55, 55, 77), ('B', 'Y'): (-38, 26, -16, 55)}

def _bar_field(command, turn, above, place='', at=(200, 200), data='HE',
               font='^A0N,30,30', kind='BC', tail='', module=1):
    return (f"^{command}{at[0]},{at[1]}{place}^BY{module}{font}"
            f"^{kind}{turn},40,{'N' if above is None else 'Y'},"
            f"{above or 'N'}{tail}^FD{data}^FS")

def _bars_on_label(element):
    """The box round an element's bars, on the label."""
    layout = geometry.barcode_layout(element)
    run, stack = geometry.frame_size(element)
    boxes = geometry._turned_rects(layout['rects'], run, stack,
                                   element.orientation or 'N')
    return (element.x + min(b[0] for b in boxes),
            element.y + min(b[1] for b in boxes),
            element.x + max(b[0] + b[2] for b in boxes),
            element.y + max(b[1] + b[3] for b in boxes))

def _barcode_of(field):
    return zpl_parser.parse_zpl(f"^XA^PW600^LL400{field}^XZ")[0].elements[0]

def _added(plain, more):
    """The box of what `more` draws that `plain` does not."""
    return ImageChops.difference(plain, more).getbbox()

_off, _resaved, _drawn = [], [], []
for (_command, _place), _turns_at in _BARS.items():
    for _turn, _want in _turns_at.items():
        for _above in 'NY':
            _field = _bar_field(_command, _turn, _above, _place)
            _el = _barcode_of(_field)
            _got = tuple(v - 200 for v in _bars_on_label(_el))
            if _got != _want:
                _off.append((_command + _place, _turn, _above, _got, _want))
            _out = _el.to_zpl()
            if f"^{_command}200,200{_place}\n" not in _out:
                _resaved.append((_command + _place, _turn, _above, _out))
            # The preview, with the line and without it: the bars stay where
            # they are, so what is added is the line
            _bare = _inked(_bar_field(_command, _turn, None, _place), 600, 400)
            _full = _inked(_field, 600, 400)
            _bars = tuple(v - 200 for v in _bare.getbbox())
            _line = _added(_bare, _full)
            _drawn.append((_command + _place, _turn, _above, _bars, _want,
                           _line and tuple(v - 200 - _want[i % 2]
                                           for i, v in enumerate(_line)),
                           _LINE[_turn, _above]))
check("a bar code's ^FO and ^FT name its bars, at every turn and with its "
      "line above or below them, as printed", not _off, _off)
check("and a save writes the same point back", not _resaved, _resaved)
check("the preview puts the bars there too",
      all(bars == want for _c, _t, _a, bars, want, _l, _w in _drawn),
      [d for d in _drawn if d[3] != d[4]])

def _line_off(turn, got, want, slack=2):
    """Whether a line drawn at `got` starts, and stands, elsewhere than the
    printer's. Its far end is not asked: another face is another length."""
    ends = {'N': (0, 1, 3), 'R': (1, 0, 2), 'I': (2, 1, 3), 'B': (3, 0, 2)}
    return got is None or any(abs(got[i] - want[i]) > slack
                              for i in ends[turn])
check("and starts a Code 128's line at the bars' edge, 6 dots below them or 8 "
      "above, as printed",
      not [d for d in _drawn if _line_off(d[1], d[5], d[6])],
      [d for d in _drawn if _line_off(d[1], d[5], d[6])])

# The gap is the same whatever the font's height, the module width and the
# symbology: the rows an H took in font 0, from the bars' bottom and top
for _height, _below, _over in ((30, (6, 28), (-38, -16)),
                               (60, (6, 50), (-68, -23))):
    for _module in (1, 3):
        _got = []
        for _above in 'NY':
            _args = dict(font=f"^A0N,{_height},{_height}", data='H',
                         module=_module)
            _box = _added(_inked(_bar_field('FO', 'N', None, **_args), 600, 400),
                          _inked(_bar_field('FO', 'N', _above, **_args), 600, 400))
            _got.append((_box[1] - 200, _box[3] - 200))
        check(f"the gap is the same at {_height} dots and module width {_module}",
              all(abs(a - b) <= 2 for a, b in
                  zip(_got[0] + _got[1],
                      (_below[0] + 40, _below[1] + 40) + _over)), _got)
_boxes = {(kind, above): (lambda el: (el.height, geometry.barcode_layout(el)))(
              _barcode_of(_bar_field('FO', 'N', above, kind=kind, data='12')))
          for kind in ('BC', 'BA') for above in 'NY'}
_got = {key: (height, layout['bars'][1], layout['texts'][0].y)
        for key, (height, layout) in _boxes.items()}
check("the box takes the line's height and its gap, whichever side it is on",
      _got == {('BC', 'N'): (76, 0, 46), ('BC', 'Y'): (78, 38, 0),
               ('BA', 'N'): (55, 0, 46), ('BA', 'Y'): (57, 17, 0)}, _got)

# Which side it starts from. A Code 128's line is at the left whatever its
# subset mode, except in UCC/EAN mode, which fills the bars; one whose ^A was
# left out, and every other symbology's, is centred.
for _what, _args, _left in (
        ('a Code 128 whose ^A names its font', {}, True),
        ('one in mode U', dict(tail=',N,U', data='1234567890123456789', module=2),
         True),
        ('one in mode A', dict(tail=',N,A'), True),
        ('one in UCC/EAN mode', dict(tail=',N,D', data='0123456789012345678',
                                     module=2), False),
        ('one with no ^A', dict(font=''), False),
        ('a Code 93', dict(kind='BA'), False)):
    _args = dict(dict(module=3, data='HE'), **_args)
    _bare = _inked(_bar_field('FO', 'N', None, at=(50, 200), **_args), 600, 400)
    _line = _added(_bare, _inked(_bar_field('FO', 'N', 'N', at=(50, 200),
                                            **_args), 600, 400))
    _bars = _bare.getbbox()
    _gaps = (_line[0] - _bars[0], _bars[2] - _line[2])
    check(f"the line of {_what} is {'at the left' if _left else 'centred'}",
          _gaps[0] <= 4 < _gaps[1] - 4 if _left
          else abs(_gaps[0] - _gaps[1]) <= 6
          and (_gaps[0] > 6 or ',D' in _args.get('tail', '')), _gaps)

# A line longer than its bars runs on past them, at every turn, rather than
# being cut off where they end - and covers only what its letters cover
_long = dict(data='WWWW', font='^A0N,60,60')
_got = {}
for _turn in 'NRIB':
    _bare = _inked(_bar_field('FO', _turn, None, at=(200, 150), **_long), 600, 400)
    _line = _added(_bare, _inked(_bar_field('FO', _turn, 'N', at=(200, 150),
                                            **_long), 600, 400))
    _bars = _bare.getbbox()
    _got[_turn] = {'N': _line[2] - _bars[2], 'R': _line[3] - _bars[3],
                   'I': _bars[0] - _line[0], 'B': _bars[1] - _line[1]}[_turn]
check("a line longer than the bars runs on past them in the preview",
      all(past > 40 for past in _got.values()), _got)
_beside = ("^XA^PW600^LL400^FO290,150^GB4,140,4^FS"
           + _bar_field('FO', 'N', 'N', at=(200, 150), **_long) + "^XZ")
check("and leaves what it does not touch",
      ZPLRenderer(600, 400).render(_beside).convert('L').getpixel((292, 160)) == 0)

# An edit changes where in the box the bars stand, and the saved point follows
# them, so what prints is what the canvas shows
_edited = _barcode_of(_bar_field('FT', 'N', 'N'))
for _change in (dict(text_above=True), dict(bar_height=70),
                dict(font=('0', 50, 50)), dict(orientation='R'),
                dict(show_text=False), dict(orientation='B', text_above=True,
                                            show_text=True)):
    for _name, _value in _change.items():
        setattr(_edited, _name, _value)
    _edited.sync_box()
    _back = _barcode_of(_edited.to_zpl())
    check(f"a ^FT bar code saved after {', '.join(_change)} changed prints "
          "where it was shown",
          (_back.x, _back.y, _back.width, _back.height)
          == (_edited.x, _edited.y, _edited.width, _edited.height)
          and _bars_on_label(_back) == _bars_on_label(_edited),
          [(e.x, e.y, e.width, e.height) for e in (_edited, _back)])

# The Qt canvas draws what the preview does
def _canvas_ink(element):
    """What the canvas draws for an element alone on it, ink white on black."""
    _bl.document.elements[:] = [element]
    _bl.document.clear_selection()
    surface = QImage(600, 400, QImage.Format_RGB888); surface.fill(Qt.white)
    _bl.canvas.render(surface)
    image = Image.frombytes('RGB', (600, 400), bytes(surface.constBits()), 'raw',
                            'RGB', surface.bytesPerLine())
    # Darker than the grey outline round the element's box
    return image.convert('L').point(lambda v: 255 if v < 90 else 0)

for _path in (FONT, None):
    _off = []
    for _turn in 'NRIB':
        for _above in 'NY':
            _ink = []
            for _side in (None, _above):
                _el = _barcode_of(_bar_field('FO', _turn, _side))
                _el.font_path = _path
                _ink.append(_canvas_ink(_el))
            # The outline round the box is drawn over the bars' outer dots,
            # so those come and go with the line beside them
            _shown = _inked(_bar_field('FO', _turn, None), 600, 400).getbbox()
            _line = ImageChops.difference(*_ink)
            _line.paste(0, _shown)
            _line = _line.getbbox()
            _line = _line and tuple(v - 200 for v in _line)
            if (any(abs(a - b) > 1 for a, b in zip(_ink[0].getbbox(), _shown))
                    or _line_off(_turn, _line, _LINE[_turn, _above], 3)):
                _off.append((_turn, _above, _ink[0].getbbox(), _line,
                             _LINE[_turn, _above]))
    check("the Qt canvas draws the bars and the line where they print "
          f"({'with' if _path else 'without'} a font file)", not _off, _off)

# A field's text starts where it prints too: its H at the font's own side
# bearing, which for Liberation Sans was 3 dots at 30 high, 5 at 60, 7 at 90
if _liberation:
    _got = {}
    for _height in (30, 60, 90):
        _el = TextElement(50, 50, 'H', _height, _height, font_code='F')
        _el.font_path = _liberation
        _bl.document.sync_text_width(_el)
        _shown = _canvas_ink(_el)
        _shown.paste(0, (0, 0, 51, 400))        # the outline round the box
        _got[_height] = _shown.getbbox()[0] - 50
    check("the Qt canvas starts TrueType text where it prints",
          all(abs(_got[h] - printed) <= 1
              for h, printed in ((30, 3), (60, 5), (90, 7))), _got)
else:
    print("SKIPPED: Liberation Sans is not installed")

# What the line is set in. The ZT410 let an ^A choose for Code 128 alone. Every
# other symbology's line came out in its font A, magnified by the module width
# and centred on the bars, and so did a Code 128's with no ^A. Each as (command,
# data, the line's text, how far in from the bars its first character's cell
# starts at module widths 1 to 4).
_OWN_FONT = {
    'a Code 128 with no ^A': ('^BCN,40,Y', 'HE12', 'HE12', (27, 55, 82, 110)),
    'a LOGMARS': ('^BLN,40,N', 'AB1', 'AB1M', (35, 71, 106, 142)),
    'an Interleaved 2 of 5': ('^B2N,40,Y,N,N', '1234', '1234',
                              (10, 21, 31, 42)),
    'an Industrial 2 of 5': ('^BIN,40,Y,N', '1234', '1234', (25, 51, 76, 102)),
    'a Standard 2 of 5': ('^BJN,40,Y,N', '1234', '1234', (20, 41, 61, 82))}

_OWN_FONT.update({
    'a Code 39': ('^B3N,N,40,Y,N', 'AB1', '*AB1*', (24, 49, 73, 98)),
    'a Code 39 with its check digit': ('^B3N,Y,40,Y,N', 'AB1', '*AB1M*',
                                       (29, 59, 88, 118)),
    # A box either side, and for a Code 11 a triangle
    'a Code 93': ('^BAN,40,Y,N,N', 'AB1', '\u25a1AB1\u25a1', (17, 34, 51, 68)),
    'a Code 93 with its check characters': (
        '^BAN,40,Y,N,Y', 'AB1', '\u25a1AB16Y\u25a1', (11, 22, 33, 44)),
    'a Codabar': ('^BKN,N,40,Y,N,A,B', '1234', 'A1234B', (19, 39, 58, 78)),
    'a Code 11': ('^B1N,N,40,Y,N', '1234', '\u25b3123496\u25b3',
                  (15, 31, 46, 62)),
    'an MSI': ('^BMN,B,40,Y,N,N', '1234', '1234', (32, 65, 97, 130)),
    'a Plessey': ('^BPN,N,40,Y,N', '12AB', '12AB', (54, 108, 162, 216)),
    'a POSTNET': ('^BZN,40,Y,N,0', '12345', '12345', (17, 50, 67, 100)),
    'a PLANET': ('^B5N,40,Y,N', '12345678901', '12345678901', (29, 89, 118))})

def _line_of(element):
    """A bar code's line, each run of it as (text, font, height, width, x and
    y of its first cell from the bars' top-left)."""
    layout = geometry.barcode_layout(element)
    top = layout['bars'][1]
    return [(piece.text, piece.font_code, piece.font_height, piece.font_width,
             piece.x, piece.y - top) for piece in layout['texts']]

def _line_drawn(element, field, at, path=None):
    """The ink under a bar code's 40-dot bars, from their left and their top,
    as (the preview's, the Qt canvas's)."""
    below = at[1] + 42
    boxes = [image.crop((0, below, 600, 400)).getbbox()
             for image in (_inked(field, 600, 400), _canvas_ink(element))]
    return [box and (box[0] - at[0], box[1] + 42, box[2] - at[0], box[3] + 42)
            for box in boxes]

for _what, (_command, _data, _text, _starts) in _OWN_FONT.items():
    _off, _drawn_off = [], []
    for _module, _x in zip((1, 2, 3, 4), _starts):
        for _font in ([''] if 'no ^A' in _what
                      else ['', '^A0N,60,60', '^AFN,26,13', '^A@N,50,50,E:X.TTF']):
            _field = f"^FO100,100^BY{_module}{_font}{_command}^FD{_data}^FS"
            _el = _barcode_of(_field)
            _got = (_line_of(_el), _el.height)
            if _got != ([(_text, 'A', 9 * _module, 5 * _module, _x, 46)],
                        40 + 6 + 9 * _module):
                _off.append((_module, _font, _got))
        if _text[0] in '\u25a1\u25b3':
            continue    # a screen face's box hangs below its letters' feet
        # Drawn in those cells, on the font's own baseline 7 rows down them
        for _box in _line_drawn(_el, _field, (100, 100)):
            _end = _x + (len(_text) * 6 - 1) * _module
            if not (_box and _x - 1 <= _box[0] <= _x + 3 * _module
                    and _end - 3 * _module <= _box[2] <= _end + 1
                    and _box[1] >= 45
                    and abs(_box[3] - 46 - 7 * _module) <= 1):
                _drawn_off.append((_module, _box, (_x, _end)))
    check(f"the line of {_what} is the size and in the place it printed, "
          "whatever ^A comes before it", not _off, _off)
    if _text[0] not in '\u25a1\u25b3':
        check(f"and the preview and the Qt canvas draw {_what}'s there",
              not _drawn_off, _drawn_off)

# A Code 39 took capitals for lower case, and left out what it has no pattern
# for, a * of the data's own too: these all printed the same 79 dots of bars
_got = {_data: (_el.symbol_size()[0], [run[0] for run in _line_of(_el)])
        for _data, _el in ((d, _barcode_of(f"^FO20,20^BY1^B3N,N,40,Y,N^FD{d}^FS"))
                           for d in ('AB1', 'ab1', '*AB1*', '**AB1**', '*AB1',
                                     'A*B1', 'A!B1'))}
check("a Code 39's own asterisks are the only ones, in its bars and its line",
      all(got == (79, ['*AB1*']) for got in _got.values()), _got)
_got = {_data: (_el.symbol_size()[0], [run[0] for run in _line_of(_el)])
        for _data, _el in ((d, _barcode_of(f"^FO20,20^BY1^BLN,40,N^FD{d}^FS"))
                           for d in ('ab1', '*AB1*', 'A*B'))}
check("and a LOGMARS's line has none",
      _got == {'ab1': (95, ['AB1M']), '*AB1*': (95, ['AB1M']),
               'A*B': (79, ['ABL'])}, _got)

# What the rest said, for as much of the data as they carry
_got = {field: _line_of(_barcode_of(f"^FO20,20^BY2{field}^FS"))[0][0]
        for field in (
            '^B1N,N,40,Y,N^FD1234', '^B1N,Y,40,Y,N^FD1234',
            '^B1N,N,40,Y,N^FD12-34', '^BKN,N,40,Y,N,C,D^FD12-34',
            '^BKN,N,40,Y,N^FDA1234B', '^BKN,N,40,Y,N,X,Z^FD1234',
            '^BAN,40,Y,N,N^FDab1', '^BPN,Y,40,Y,N^FD12AB',
            '^BPN,Y,40,Y,N^FD1234', '^BPN,N,40,Y,N^FDxy12z',
            '^BZN,40,Y,N,0^FD12345', '^BZN,40,Y,N,0^FD12345-6789',
            '^B5N,40,Y,N^FD12345678901',
            '^BZN,40,Y,N,3^FD01234567094987654321',
            '^BZN,40,Y,N,3^FD01234987654321123456',
            '^BZN,40,Y,N,3^FD0123498765432112345612345',
            '^BZN,40,Y,N,3^FD01234567094987654321123456789',
            '^BZN,40,Y,N,3^FD0123456709498765432112345678901')}
check("a bar code's line has the characters it printed with, no more and no "
      "fewer",
      list(_got.values()) == [
          '\u25b3123496\u25b3', '\u25b312349\u25b3', '\u25b312-3495\u25b3',
          'C12-34D', 'A1234A', 'A1234A', '\u25a1AB1\u25a1', '12AB8C', '12340D',
          '12', '12345', '123456789', '12345678901',
          '01 234 567094 987654321', '01 234 987654321 123456',
          '01 234 987654321 123456 12345',
          '01 234 567094 987654321 12345 6789',
          '01 234 567094 987654321 12345 6789 01'], _got)

# Above the bars: the same line, its cell's foot 8 dots over them
_el = _barcode_of("^FO100,100^BY2^B2N,40,Y,Y,N^FD1234^FS")
check("above the bars too, 8 dots over them",
      _line_of(_el) == [('1234', 'A', 18, 10, 21, -26)]
      and _el.height == 40 + 18 + 8, (_line_of(_el), _el.height))

# A postal code's line is in font A as well, but for an Intelligent Mail
# barcode's: font 0 at 40 dots, from the bars' left, at every module width
_got = [_line_of(_barcode_of(
            f"^FO20,20^BY{_module}^A0N,20,20^BZN,40,Y,N,3"
            "^FD0123456709498765432101234567891^FS"))[0][1:]
        for _module in (1, 2, 3)]
check("an Intelligent Mail barcode's line is in font 0 at 40, from the left",
      _got == [('0', 40, 10, 0, 46), ('0', 40, 16, 0, 46), ('0', 40, 24, 0, 46)],
      _got)

# A Code 128's Text Height is its ^A. An edit of anything else gives one that
# has none no ^A, and with it another font, size and place
_shown = []
for _name in zpl_symbology.SYMBOLOGIES:
    _form = qt_dialogs.barcode_form(BarcodeElement(20, 20, symbology=_name))
    if _form.body.findChild(_QSpinBox, 'text_height').isVisibleTo(_form.body):
        _shown.append(_name)
check("Qt: so Code 128 is the one symbology with a Text Height to set",
      _shown == ['code128'], _shown)
_el = _barcode_of("^FO20,20^BY2^BCN,60^FD12345^FS")
_form = qt_dialogs.barcode_form(_el)
_spin = _form.body.findChild(_QSpinBox, 'text_height')
_shown = [_spin.value()]
next(s for s in _form.body.findChildren(_QSpinBox) if s.value() == 60).setValue(70)
_form.apply()
_shown.append((_el.bar_height, _el.font, '^A' in _el.to_zpl()))
_module_spin = next(s for s in _form.body.findChildren(_QSpinBox)
                    if s.value() == 2 and s is not _spin)
_module_spin.setValue(3)
_form.apply()
_shown.append((_spin.value(), _el.font))
_spin.setValue(30)
_form.apply()
_shown.append((_el.font, '^A0N,30,30' in _el.to_zpl()))
check("Qt: a Code 128 with no ^A gains one when its Text Height changes, and "
      "not before",
      _shown == [18, (70, None, False), (27, None), (('0', 30, 30), True)],
      _shown)

# A UPC or EAN's digits stand among guard bars that reach 13 dots past the rest,
# the first and last outside them, in font A magnified by the module width and
# from 3 dots a module in font E. Each run of them as (text, the x of its first
# cell at module widths 1 to 4), with the bars that are the longer.
_UPC_EAN = {
    'an EAN-13': ('^BEN,40,Y,N', '123456789012', (0, 1, 14, 15, 28, 29), (
        ('1', (-9, -18, -27, -36)), ('234567', (9, 19, 16, 62)),
        ('890128', (50, 101, 151, 202)))),
    'an EAN-8': ('^B8N,40,Y,N', '1234567', (0, 1, 10, 11, 20, 21), (
        ('1234', (7, 15, 14, 46)), ('5670', (36, 73, 109, 146)))),
    'a UPC-A': ('^BUN,40,Y,N,Y', '12345678901',
                (0, 1, 2, 3, 14, 15, 26, 27, 28, 29), (
        ('1', (-9, -18, -27, -36)), ('23456', (15, 31, 36, 82)),
        ('78901', (50, 101, 151, 202)), ('2', (97, 194, 291, 388)))),
    'a UPC-A not showing its check digit': (
        '^BUN,40,Y,N,N', '12345678901', (0, 1, 2, 3, 14, 15, 26, 27, 28, 29), (
        ('1', (-9, -18, -27, -36)), ('23456', (15, 31, 36, 82)),
        ('78901', (50, 101, 151, 202)))),
    'a UPC-E': ('^B9N,40,Y,N,Y', '1230000045', (0, 1, 14, 15, 16), (
        ('0', (-9, -18, -27, -36)), ('123453', (7, 15, 16, 42)),
        ('1', (53, 106, 159, 212))))}
for _what, (_command, _data, _guards, _runs) in _UPC_EAN.items():
    _off, _bars_off, _drawn_off = [], [], []
    for _i, _module in enumerate((1, 2, 3, 4)):
        _cell = ('E', 28, 15) if _module > 2 else ('A', 9 * _module, 5 * _module)
        _field = (f"^FO100,100^BY{_module}^A0N,30,30{_command}^FD{_data}^FS")
        _el = _barcode_of(_field)
        _got = (_line_of(_el), _el.height, _el.x)
        if _got != ([(text, *_cell, starts[_i], 44) for text, starts in _runs],
                    40 + max(13, 4 + _cell[1]), 100):
            _off.append((_module, _got))
        _longer = tuple(i for i, rect in
                        enumerate(geometry.barcode_layout(_el)['rects'])
                        if rect[3] == 53)
        if _longer != _guards or {r[3] for r in geometry.barcode_layout(_el)[
                'rects']} != {40, 53}:
            _bars_off.append((_module, _longer))
        # Drawn there: the feet of the digits below the guard bars', at font A
        # twice over and font E's, and the ends of the outermost
        if _module in (2, 3):
            _last, _starts = _runs[-1]
            _step = 12 if _module == 2 else 20
            _ends = (min(0, _runs[0][1][_i]),
                     max(_el.width, _starts[_i] + _step * len(_last)))
            _feet = 44 + (14 if _module == 2 else 23)
            for _image in (_inked(_field, 600, 400), _canvas_ink(_el)):
                _box = _image.getbbox()
                if not (_ends[0] - 1 <= _box[0] - 100 <= _ends[0] + 6
                        and _ends[1] - 12 <= _box[2] - 100 <= _ends[1] + 1
                        and abs(_box[3] - 100 - _feet) <= 1):
                    _drawn_off.append((_module, _box, _ends, _feet))
    check(f"the digits of {_what} are in the font and the places they printed",
          not _off, _off)
    check(f"and {_what}'s guard bars are the ones that printed longer",
          not _bars_off, _bars_off)
    check(f"and the preview and the Qt canvas draw {_what} so",
          not _drawn_off, _drawn_off)

# With its digits over the bars, or none, the guard bars are as long, and the
# digits are one line in font A at every module width
_got = {}
for _flags in ('Y,Y', 'N,N'):
    for _module in (2, 3):
        _el = _barcode_of(f"^FO100,100^BY{_module}^BEN,40,{_flags}"
                          "^FD123456789012^FS")
        _got[_flags, _module] = (_line_of(_el), _el.height, _bars_on_label(_el)[1:4:2])
check("over the bars, an EAN-13's digits are one line",
      _got == {('Y,Y', 2): ([('1234567890128', 'A', 18, 10, 17, -26)], 79,
                            (100, 153)),
               ('Y,Y', 3): ([('1234567890128', 'A', 27, 15, 25, -35)], 88,
                            (100, 153)),
               ('N,N', 2): ([], 53, (100, 153)),
               ('N,N', 3): ([], 53, (100, 153))}, _got)

# The ^FO and the ^FT name the ordinary bars, and a turn takes the guard bars
# and the digits round with them
_got = {}
for _command in ('FO', 'FT'):
    for _turn in 'NRIB':
        _el = _barcode_of(f"^{_command}200,200^BY1^BE{_turn},40,Y,N"
                          "^FD123456789012^FS")
        _got[_command, _turn] = tuple(v - 200 for v in _bars_on_label(_el))
check("an EAN-13's ^FO and ^FT name its bars less the guard bars' reach",
      _got == {('FO', 'N'): (0, 0, 95, 53), ('FO', 'R'): (-13, 0, 40, 95),
               ('FO', 'I'): (0, -13, 95, 40), ('FO', 'B'): (0, 0, 53, 95),
               ('FT', 'N'): (0, -39, 95, 14), ('FT', 'R'): (-13, 0, 40, 95),
               ('FT', 'I'): (-95, -13, 0, 40), ('FT', 'B'): (-39, -95, 14, 0)},
      _got)

# An extension's digits stand 4 dots over its bars, in font E from 3 dots a
# module, twice over at the most; under them it is as every other symbology
_got = {}
for _data in ('12', '12345'):
    _els = [_barcode_of(f"^FO100,100^BY{_module}^BSN,40,Y,Y^FD{_data}^FS")
            for _module in (1, 2, 3, 4)]
    _got[_data] = [(_el.symbol_size()[0], *_line_of(_el)[0][1:]) for _el in _els]
check("an extension's digits are over its bars as they printed",
      _got == {'12': [(20, 'A', 9, 5, 4, -11), (40, 'A', 18, 10, 8, -18),
                      (60, 'E', 28, 15, 10, -27), (80, 'E', 28, 15, 20, -27)],
               '12345': [(47, 'A', 9, 5, 8, -11), (94, 'A', 18, 10, 17, -18),
                         (141, 'E', 28, 15, 20, -27),
                         (188, 'E', 28, 15, 44, -27)]}, _got)
_got = [_line_of(_barcode_of(f"^FO20,20^BY{_module}^BSN,40,Y,{_above}^FD12^FS"))
        [0][1:4] for _module, _above in ((6, 'Y'), (9, 'Y'), (3, 'N'))]
check("in font E twice over at the most, and in font A under them",
      _got == [('E', 56, 30), ('E', 56, 30), ('A', 27, 15)], _got)

# The manual gives the module width font E starts at by resolution
_got = {}
for _dpi in (203, 300, 600):
    _el = _barcode_of("^FO20,20^BY1^BUN,40,Y,N,Y^FD12345678901^FS")
    _el.dpi, _fonts = _dpi, ''
    for _el.module_width in range(1, 11):
        _fonts += _el.text_font()[0]
    _got[_dpi] = _fonts.index('E') + 1
check("a UPC-A's digits change font at the module width the manual gives",
      _got == {203: 3, 300: 5, 600: 9}, _got)

# A value that cannot be a UPC-E draws its placeholder, and what was typed
_el = _barcode_of("^FO20,20^BY2^B9N,40,Y,N,Y^FD12345^FS")
_el.barcode_value = '9999999999'
_got = ([run[0] for run in _line_of(_el)], bool(_el.symbol_error))
check("a UPC-E that cannot be built has one line of text",
      len(_got[0]) == 1 and _got[1], _got)

# --- how wide a bar code's bars are ------------------------------------------
# Every number here is off the same ZT410. A wide element is the module width by
# ^BY's ratio, rounded down to a whole dot, in all nine symbologies that have
# one: the dots each symbol took across at (module width, ratio).
_RATIOS = ((1, 2.0), (1, 2.5), (1, 3.0), (2, 2.0), (2, 2.3), (2, 2.5), (2, 2.7),
           (2, 3.0), (3, 2.0), (3, 2.2), (3, 2.5), (3, 2.8), (3, 3.0), (5, 2.0),
           (5, 2.1), (5, 2.5), (5, 2.9), (5, 3.0))
_ACROSS = {
    'Code 39': ('^B3N,N,30,N,N', 'A1', (
        51, 51, 63, 102, 102, 114, 114, 126, 153, 153, 165, 177, 189, 255, 255,
        279, 303, 315)),
    'LOGMARS': ('^BLN,30,N', 'A', (
        51, 51, 63, 102, 102, 114, 114, 126, 153, 153, 165, 177, 189, 255, 255,
        279, 303, 315)),
    'Interleaved 2 of 5': ('^B2N,30,N,N,N', '1234', (
        36, 36, 45, 72, 72, 81, 81, 90, 108, 108, 117, 126, 135, 180, 180, 198,
        216, 225)),
    'Industrial 2 of 5': ('^BIN,30,N,N', '12', (
        39, 39, 47, 78, 78, 86, 86, 94, 117, 117, 125, 133, 141, 195, 195, 211,
        227, 235)),
    'Standard 2 of 5': ('^BJN,30,N,N', '12', (
        32, 32, 37, 64, 64, 69, 69, 74, 96, 96, 101, 106, 111, 160, 160, 170,
        180, 185)),
    'Codabar': ('^BKN,N,30,N,N,A,B', '12', (
        41, 41, 51, 82, 82, 92, 92, 102, 123, 123, 133, 143, 153, 205, 205, 225,
        245, 255)),
    'Code 11': ('^B1N,Y,30,N,N', '12', (
        39, 39, 49, 78, 78, 88, 88, 98, 117, 117, 127, 137, 147, 195, 195, 215,
        235, 245)),
    'MSI': ('^BMN,A,30,N,N,N', '19', (
        31, 31, 41, 62, 62, 72, 72, 82, 93, 93, 103, 113, 123, 155, 155, 175,
        195, 205)),
    'Plessey': ('^BPN,N,30,N,N', '1A', (
        75, 75, 100, 150, 150, 175, 175, 200, 225, 225, 250, 275, 300, 375, 375,
        425, 475, 500))}

def _elements(element):
    """Every bar and space of a symbol in dots, starting with a bar."""
    out, end = [], 0
    for x, _y, width, _h in sorted(geometry.barcode_layout(element)['rects']):
        if x > end:
            out.append(x - end)
        out.append(width)
        end = x + width
    return out

def _bars_of(module, ratio, command, data):
    return _barcode_of(f"^FO20,20^BY{module},{ratio}{command}^FD{data}^FS")

for _what, (_command, _data, _printed) in _ACROSS.items():
    _got = []
    for _module, _ratio in _RATIOS:
        _el = _bars_of(_module, _ratio, _command, _data)
        _got.append(_el.width)
        # and no element but a narrow, a wide, and Plessey's one of both
        _wide = int(_module * _ratio + 1e-9)
        _widths = set(_elements(_el))
        if not _widths <= {_module, _wide, _wide + _module}:
            _got[-1] = _widths
    check(f"{_what} is as wide as it printed, at every ratio",
          tuple(_got) == _printed, (_got, _printed))
_got = [max(_elements(_bars_of(_module, _tenths / 10, '^B2N,30,N,N,N', '12')))
        for _module in (4, 6, 7, 8, 9, 10) for _tenths in range(20, 31)]
check("a wide bar is rounded down where the manual's own example rounds up",
      _got == [_module * _tenths // 10 for _module in (4, 6, 7, 8, 9, 10)
               for _tenths in range(20, 31)]
      and max(_elements(_bars_of(9, 2.4, '^B2N,30,N,N,N', '12'))) == 21, _got)

check("MSI's elements are the ones it printed",
      _elements(_bars_of(1, 3.0, '^BMN,A,30,N,N,N', '19'))
      == [3, 1, 1, 3, 1, 3, 1, 3, 3, 1, 3, 1, 1, 3, 1, 3, 3, 1, 1, 3, 1],
      _elements(_bars_of(1, 3.0, '^BMN,A,30,N,N,N', '19')))
_got = _elements(_bars_of(1, 3.0, '^BPN,N,30,N,N', '1A'))
check("and Plessey's, its terminator's first bar a wide and a narrow together",
      _got == [3, 1, 3, 1, 1, 3, 3, 1, 3, 1, 1, 3, 1, 3, 1, 3, 1, 3, 3, 1, 1, 3,
               3, 1, 3, 1, 3, 1, 3, 1, 3, 1, 3, 1, 3, 1, 3, 1, 1, 3, 4, 3, 1, 3,
               1, 1, 3, 1, 3], _got)

# A Code 11's 0, 9 and - have one wide element where the rest have two, and it
# prints wider than theirs
check("a Code 11's 0, 9 and - have the wider element they printed with",
      _elements(_bars_of(1, 3.0, '^B1N,Y,30,N,N', '09-'))
      == [1, 1, 3, 3, 1, 1, 1, 1, 1, 1, 5, 1, 5, 1, 1, 1, 1, 1, 1, 1, 5, 1, 1, 1,
          1, 3, 3, 1, 1, 1, 1, 1, 3, 3, 1],
      _elements(_bars_of(1, 3.0, '^B1N,Y,30,N,N', '09-')))
_printed = {
    (1, 2.0): 3, (1, 2.3): 3, (1, 2.5): 4, (1, 2.8): 4, (1, 3.0): 5,
    (2, 2.0): 6, (2, 2.3): 7, (2, 2.5): 8, (2, 2.8): 9, (2, 3.0): 10,
    (3, 2.0): 10, (3, 2.3): 11, (3, 2.5): 12, (3, 2.8): 14, (3, 3.0): 15,
    (4, 2.0): 13, (4, 2.3): 15, (4, 2.5): 16, (4, 2.8): 18, (4, 3.0): 20,
    (5, 2.0): 16, (5, 2.3): 19, (5, 2.5): 20}
_got = {key: max(_elements(_bars_of(*key, '^B1N,Y,30,N,N', '0')))
        for key in _printed}
check("at every module width and ratio", _got == _printed, _got)

# The postal codes take nothing from the ratio: their bars are two and a half
# modules apart, in whole dots
_got = {}
for _module in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10):
    _starts = [{r[0] for r in geometry.barcode_layout(
        _bars_of(_module, _ratio, '^BZN,30,N,N,0', '12'))['rects'][1:2]}
        for _ratio in (2.0, 2.5, 3.0)]
    _got[_module] = _starts[0].pop() if len(set(map(tuple, _starts))) == 1 else _starts
check("a postal code's bars are as far apart as they printed",
      _got == {1: 2, 2: 5, 3: 7, 4: 10, 5: 12, 6: 15, 7: 17, 8: 20, 9: 22, 10: 25},
      _got)
# The gap after the last bar is part of the symbol, whichever way it is turned
# and whichever corner of it is named: the bars' box from the point
_printed = {
    ('FO', 'N'): (0, 0, 82, 40), ('FO', 'R'): (0, 0, 40, 82),
    ('FO', 'I'): (3, 0, 85, 40), ('FO', 'B'): (0, 3, 40, 85),
    ('FT', 'N'): (0, -39, 82, 1), ('FT', 'R'): (0, 0, 40, 82),
    ('FT', 'I'): (-82, 0, 0, 40), ('FT', 'B'): (-39, -82, 1, 0),
    ('FO,1', 'N'): (-85, 0, -3, 40), ('FO,1', 'R'): (-39, 0, 1, 82),
    ('FO,1', 'I'): (-82, 0, 0, 40), ('FO,1', 'B'): (-40, 3, 0, 85),
    ('FT,1', 'N'): (-85, -39, -3, 1), ('FT,1', 'R'): (0, -85, 40, -3),
    ('FT,1', 'I'): (3, 0, 85, 40), ('FT,1', 'B'): (-39, 3, 1, 85)}
_got = {}
for _command, _turn in _printed:
    _name, _comma, _right = _command.partition(',')
    _el = _barcode_of(f"^{_name}200,200{_comma}{_right}^BY2^BZ{_turn},40,N,N,0"
                      "^FD12^FS")
    _got[_command, _turn] = tuple(v - 200 for v in _bars_on_label(_el))
check("a postal code's ^FO and ^FT put its bars where they printed",
      _got == _printed,
      {key: (_got[key], _printed[key]) for key in _got
       if _got[key] != _printed[key]})

def _placed_off(fields, printed, width=600, height=400):
    """What of `printed`, a printer's boxes from the point named, the canvas,
    the preview or a save has somewhere else. Each of `fields` is the text of
    a field with its ^FO or ^FT to go in front, at 200,200."""
    off = {}
    for key, want in printed.items():
        command, _comma, place = key[0].partition(',')
        field = (f"^{command}200,200{',' + place if place else ''}"
                 f"{fields(*key[1:])}^FS")
        element = _barcode_of(field)
        box = (_bars_on_label(element) if element.element_type == 'barcode'
               else (element.x, element.y, element.x + element.width,
                     element.y + element.height))
        canvas = tuple(v - 200 for v in box)
        preview = tuple(v - 200 for v in _inked(field, width, height).getbbox())
        again = _barcode_of(element.to_zpl())
        if canvas != want or preview != want or (again.x, again.y) != (
                element.x, element.y):
            off[key] = (want, canvas, preview, element.to_zpl())
    return off

# A MicroPDF417 is placed by a box 35 modules wide whatever the symbol's own
# width, or 69 for mode 0, so a turned or right justified one is off its point
_printed = {
    ('FO', 0, 'N'): (0, 0, 38, 44), ('FO', 0, 'R'): (0, 0, 44, 38),
    ('FO', 0, 'I'): (31, 0, 69, 44), ('FO', 0, 'B'): (0, 31, 44, 69),
    ('FO,1', 0, 'N'): (-69, 0, -31, 44), ('FO,1', 0, 'R'): (-43, 0, 1, 38),
    ('FO,1', 0, 'I'): (-38, 0, 0, 44), ('FO,1', 0, 'B'): (-44, 31, 0, 69),
    ('FT', 0, 'N'): (0, -43, 38, 1), ('FT', 0, 'R'): (0, 0, 44, 38),
    ('FT', 0, 'I'): (-38, 0, 0, 44), ('FT', 0, 'B'): (-43, -38, 1, 0),
    ('FT,1', 0, 'N'): (-69, -43, -31, 1), ('FT,1', 0, 'R'): (0, -69, 44, -31),
    ('FT,1', 0, 'I'): (31, 0, 69, 44), ('FT,1', 0, 'B'): (-43, 31, 1, 69),
    ('FO', 7, 'N'): (0, 0, 55, 44), ('FO', 7, 'R'): (0, 0, 44, 55),
    ('FO', 7, 'I'): (-20, 0, 35, 44), ('FO', 7, 'B'): (0, -20, 44, 35),
    ('FO,1', 7, 'N'): (-35, 0, 20, 44), ('FO,1', 7, 'R'): (-43, 0, 1, 55),
    ('FO,1', 7, 'I'): (-55, 0, 0, 44), ('FO,1', 7, 'B'): (-44, -20, 0, 35),
    ('FT', 7, 'I'): (-55, 0, 0, 44), ('FT', 7, 'B'): (-43, -55, 1, 0),
    ('FT,1', 7, 'N'): (-35, -43, 20, 1), ('FT,1', 7, 'R'): (0, -35, 44, 20),
    ('FT,1', 7, 'I'): (-20, 0, 35, 44), ('FT,1', 7, 'B'): (-43, -20, 1, 35),
    ('FO', 13, 'I'): (-47, 0, 35, 24), ('FO', 13, 'B'): (0, -47, 24, 35),
    ('FO,1', 13, 'N'): (-35, 0, 47, 24), ('FT,1', 13, 'R'): (0, -35, 24, 47)}
_off = _placed_off(lambda mode, turn: f"^BY1^BF{turn},4,{mode}^FDAB", _printed)
check("a MicroPDF417 goes where it printed, at every turn, justified left and "
      "right", not _off, _off)
_near = _barcode_of("^FO300,300^BY1^BFI,4,0^FDAB^FS")
_near.x, _near.y = 5, 0
_again = _barcode_of(_near.to_zpl())
check("and one dragged nearer the edge than an ^FO can put it is written with "
      "an ^FT", box_of(_again) == box_of(_near) and '^FT43,0\n' in _near.to_zpl(),
      (box_of(_near), box_of(_again), _near.to_zpl()))

_printed = {
    ('FO', 'I'): (0, 0, 60, 60), ('FO', 'B'): (0, 0, 60, 60),
    ('FO,1', 'N'): (-60, 0, 0, 60), ('FO,1', 'R'): (-60, 0, 0, 60),
    ('FO,1', 'I'): (-60, 0, 0, 60), ('FO,1', 'B'): (-60, 0, 0, 60),
    ('FT', 'N'): (0, -59, 60, 1), ('FT', 'R'): (0, 0, 60, 60),
    ('FT', 'I'): (-59, 0, 1, 60), ('FT', 'B'): (-59, -59, 1, 1),
    ('FT,1', 'N'): (-60, -59, 0, 1), ('FT,1', 'R'): (0, -59, 60, 1),
    ('FT,1', 'I'): (1, 0, 61, 60), ('FT,1', 'B'): (-59, 1, 1, 61)}
_off = _placed_off(lambda turn: f"^B0{turn},4,N,0,N,1,0^FDABCD", _printed)
check("an Aztec goes where it printed at every turn", not _off, _off)

# An ^FT names the last row of a shape, and of a ^GF the second row below it
_printed = {
    ('FO', '^GB50,30,3'): (0, 0, 50, 30), ('FT', '^GB50,30,3'): (0, -29, 50, 1),
    ('FT', '^GB50,31,5'): (0, -30, 50, 1), ('FT', '^GB50,1,1'): (0, 0, 50, 1),
    ('FT', '^GB3,40,3'): (0, -39, 3, 1),
    ('FT,1', '^GB50,30,3'): (-50, -29, 0, 1),
    ('FO', '^GFA,8,8,2,F00FF00FF00FFFFF'): (0, 0, 16, 4),
    ('FT', '^GFA,8,8,2,F00FF00FF00FFFFF'): (0, -5, 16, -1),
    ('FT', '^GFA,2,2,1,FFFF'): (0, -3, 8, -1),
    ('FT', '^GFA,16,16,1,' + 'FF' * 16): (0, -17, 8, -1)}
_off = _placed_off(lambda body: body, _printed)
check("a box and an image placed by ^FT go where they printed", not _off, _off)
_off = [body for body in ('^GC30,3', '^GE50,30,3', '^GD50,30,3,B,L')
        if [_barcode_of(f'^FT200,200{body}^FS').y + _barcode_of(
            f'^FT200,200{body}^FS').height,
            _inked(f'^FT200,200{body}^FS', 600, 400).getbbox()[3]] != [201, 201]]
check("and so do a circle, an ellipse and a line", not _off, _off)

graphic_store.store('R:PLACED.GRF', Image.new('RGB', (16, 4), 'black'))
_off = _placed_off(lambda body: body, {
    ('FO', '^XGR:PLACED.GRF,2,3'): (0, 0, 32, 12),
    ('FT', '^XGR:PLACED.GRF,1,1'): (0, -3, 16, 1),
    ('FT', '^XGR:PLACED.GRF,2,3'): (0, -11, 32, 1),
    ('FT,1', '^XGR:PLACED.GRF,2,3'): (-32, -11, 0, 1),
    ('FT', '^IMR:PLACED.GRF'): (0, -3, 16, 1)})
check("a stored image placed by ^FT stands on its point, as printed",
      not _off, _off)
graphic_store.clear()

_got = {}
for _height in (5, 9, 10, 14, 19, 33, 38, 43, 83):
    _el = _barcode_of(f"^FO20,20^BZN,{_height},N,N,0^FD12^FS")
    _got[_height] = min(r[3] for r in geometry.barcode_layout(_el)['rects'])
check("and its short bars as tall",
      _got == {5: 2, 9: 2, 10: 4, 14: 4, 19: 6, 33: 12, 38: 14, 43: 16, 83: 32},
      _got)
_got = {}
for _height in (20, 33, 40, 50):
    _el = _barcode_of(f"^FO20,20^BZN,{_height},N,N,3^FD01234567094987654321^FS")
    _got[_height] = sorted({(r[1], r[1] + r[3])
                            for r in geometry.barcode_layout(_el)['rects']})
check("an Intelligent Mail barcode's bars start and stop where they printed",
      _got == {20: [(0, 14), (0, 20), (6, 14), (6, 20)],
               33: [(0, 22), (0, 33), (11, 22), (11, 33)],
               40: [(0, 27), (0, 40), (13, 27), (13, 40)],
               50: [(0, 34), (0, 50), (16, 34), (16, 50)]}, _got)

# A drag asks for the module width whose symbol is the nearest long, which is
# not quite in proportion to it. Letting go where it was changes nothing.
_off = []
for _command, _data in (('^B2N,30,N,N,N', '1234'), ('^B1N,Y,30,N,N', '09-'),
                        ('^BPN,N,30,N,N', '1A'), ('^BZN,30,N,N,0', '12'),
                        ('^BCN,30,N', 'A1')):
    for _ratio in (2.0, 2.3, 2.5, 2.9, 3.0):
        _runs = [_bars_of(_m, _ratio, _command, _data).symbol_size()[0]
                 for _m in range(1, 13)]
        for _module in range(1, 11):
            for _nudge in (-1, 0, 1):
                _el = _bars_of(5, _ratio, _command, _data)
                _want = _runs[_module - 1] + _nudge
                geometry._resize_barcode(_el, _want, 30)
                _miss = abs(_el.symbol_size()[0] - _want)
                if (_miss != min(abs(run - _want) for run in _runs)
                        or (_nudge == 0 and _el.module_width != _module)):
                    _off.append((_command, _ratio, _module, _nudge,
                                 _el.module_width))
check("a bar code dragged to a length takes the module width nearest it",
      not _off, _off[:5])

# MSI and Plessey draw at the ratio, so their editor offers it, and it is saved
_got = {}
for _name in ('msi', 'plessey', 'code11', 'postal', 'code128'):
    _el = BarcodeElement(20, 20, 60, '12', symbology=_name, ratio=2.5)
    _got[_name] = (BARCODE_FEATURES[_name]['ratio'], '^BY2,2.5' in _el.to_zpl())
check("the Ratio row is there for every symbology it changes",
      _got == {'msi': (True, True), 'plessey': (True, True),
               'code11': (True, True), 'postal': (False, True),
               'code128': (False, True)}
      and {name for name, on in BARCODE_FEATURES.items() if on['ratio']} - {'tlc39'}
      == zpl_symbology.USES_RATIO, _got)

# --- printer_status: what the printer reports about itself -------------------
# Every fixture below is either the ZPL manual's own worked example or a reply
# captured from real hardware, never one composed to match the parser.
from zplcore import printer_status as zpl_status

# ~HQES, from the manual: group 1's nibble 1 holds Media Out (1) | Head Open
# (4) = 5, and the warnings' nibble 1 holds Clean Printhead (2).
_ES_TEXT = ("PRINTER STATUS\r\n"
            "    ERRORS:              1 00000000 00000005\r\n"
            "    WARNINGS:            1 00000000 00000002\r\n")
_es = zpl_status.parse_error_status(_ES_TEXT)
check("parse_error_status(): ~HQES nibbles become the errors they stand for",
      _es.errors == {'Media out', 'Head open'}, _es.errors)
check("parse_error_status(): and the warning nibbles likewise",
      _es.warnings == {'Clean printhead'}, _es.warnings)
# The manual's zpl.system_status example: leading flag 1 = paused, error
# group 1 = 4 = head open.
_es_csv = zpl_status.parse_error_status('1,1,00000000,00000004,0,00000000,00000000')
check("parse_error_status(): the zpl.system_status CSV parses to the same flags",
      _es_csv == (True, {'Head open'}, set()), _es_csv)
check("parse_error_status(): a clean printer is empty sets, not None",
      zpl_status.parse_error_status('0,0,00000000,00000000,0,00000000,00000000')
      == (False, set(), set()),
      zpl_status.parse_error_status('0,0,00000000,00000000,0,00000000,00000000'))
# '?' is how a printer refuses an attribute it does not have - the signal to
# fall back to ~HQES, so it must not read as "no faults".
check("parse_error_status(): '?' is None, not a clean bill of health",
      zpl_status.parse_error_status('?') is None,
      zpl_status.parse_error_status('?'))
check("parse_error_status(): STX/ETX framing is stripped, not parsed",
      zpl_status.parse_error_status('\x02' + _ES_TEXT + '\x03') == _es)
# A nibble the manual leaves unassigned names nothing rather than a number.
check("parse_error_status(): an unassigned bit is ignored, not invented",
      zpl_status.parse_error_status('0,1,00000000,00000000,0,00000000,00000000')
      == (False, set(), set()))

# ~HS, in the three-string shape the manual documents. String 1 here says
# paper out, not paused, a 1218-dot label, two formats queued, partial format
# in progress; string 2 says ribbon out, thermal transfer, tear-off mode,
# eighteen labels left in the batch, three images stored.
_HS_REPLY = ('\x02030,1,0,1218,002,0,0,1,000,0,0,0\x03\r\n'
             '\x02001,0,0,1,1,2,6,0,00000018,1,003\x03\r\n'
             '\x020000,0\x03\r\n')
_hs = zpl_status.parse_host_status(_HS_REPLY)
check("parse_host_status(): string 1's flags and counts land in their fields",
      (_hs.paper_out, _hs.paused, _hs.label_length, _hs.formats_in_buffer,
       _hs.partial_format) == (True, False, 1218, 2, True), _hs)
check("parse_host_status(): string 2's too",
      (_hs.ribbon_out, _hs.thermal_transfer, _hs.print_mode,
       _hs.labels_remaining, _hs.images_stored)
      == (True, True, 'Tear-off', 18, 3), _hs)
check("parse_host_status(): die-cut vs continuous comes out of packed mmm",
      _hs.continuous_media is False, _hs.continuous_media)
check("parse_host_status(): m7 set reads as continuous media",
      zpl_status.parse_host_status(
          _HS_REPLY.replace('\x02001,', '\x02129,')).continuous_media is True)
# A reply cut short by a read timeout must not become a record of zeros
# indistinguishable from a healthy printer.
check("parse_host_status(): a truncated reply is None, not zeros",
      zpl_status.parse_host_status(
          '\x02030,1,0,1218,002,0,0,1,000,0,0,0\x03\r\n\x020000,0\x03') is None)
check("parse_host_status(): nothing at all is None",
      zpl_status.parse_host_status('') is None)

# ~HI, the same reply fonts.query_printer_dpi reads for its own purpose.
_hi = zpl_status.parse_host_identification('ZT230,V53.17.1Z,8,4096KB,X')
check("parse_host_identification(): dots/mm maps through the fonts table",
      _hi.dpi == zpl_fonts.DOTS_PER_MM_TO_DPI[8] == 203, _hi)
check("parse_host_identification(): memory is reported in the KB ~HI sends",
      _hi.memory_kb == 4096, _hi)
check("parse_host_identification(): an unknown dots/mm leaves dpi None",
      zpl_status.parse_host_identification('ZT230,V1,7,4096KB,X').dpi is None)

# ~HM, the manual's own example.
check("parse_ram_status(): total, maximum and free, in kilobytes",
      zpl_status.parse_ram_status('1024,0780,0780') == (1024, 780, 780))
check("parse_ram_status(): a reply that is not three numbers is None",
      zpl_status.parse_ram_status('1024') is None)

# The ^HW footer all three existing parsers throw away. _REAL_HW above is a
# reply captured from hardware, so this is checked against the real shape as
# well as the manual's formal one.
check("parse_free_space(): the footer of a real captured ^HW reply",
      zpl_status.parse_free_space(_REAL_HW.decode())
      == (66119680, 'E: ONBOARD FLASH'),
      zpl_status.parse_free_space(_REAL_HW.decode()))
check("parse_free_space(): and the manual's bare formal shape",
      zpl_status.parse_free_space('-794292 bytes free R:RAM')
      == (794292, 'R:RAM'))
check("parse_free_space(): a listing with no footer is None",
      zpl_status.parse_free_space('- DIR R:*.*\r\n') is None)
check("_object_count(): counts the listing's own entry lines",
      zpl_status._object_count(_REAL_HW.decode()) == 4,
      zpl_status._object_count(_REAL_HW.decode()))

# ~HQOD, in both unit systems the manual shows. The unit is the printer's,
# never converted.
check("parse_meters(): the odometer's labelled lines, units as sent",
      zpl_status.parse_meters(
          'PRINT METERS\r\n    TOTAL NONRESETTABLE:    8560 "\r\n'
          '    USER RESETTABLE CNTR1:     9 "\r\n')
      == [('Total Nonresettable', '8560 "'), ('User Resettable Cntr1', '9 "')])
check("parse_meters(): centimetres are left as centimetres",
      zpl_status.parse_meters('PRINT METERS\r\n  TOTAL NONRESETTABLE: 21744 cm\r\n')
      == [('Total Nonresettable', '21744 cm')])
# parse_getvar: the manual shows every getvar reply quoted, and documents '?'
# as the answer for a setting that does not exist or is not configured.
check("parse_getvar(): the quotes the manual's own examples show are stripped",
      zpl_status.parse_getvar('"00 days 02 hours 45 mins 30 secs"')
      == '00 days 02 hours 45 mins 30 secs')
check("parse_getvar(): a two-unit odometer value survives intact",
      zpl_status.parse_getvar('"8560 INCHES, 21744 CENTIMETERS"')
      == '8560 INCHES, 21744 CENTIMETERS')
# This is what makes an attribute cheap to try: a printer without it refuses
# at once, where an unsupported ~HQ sub-command is ignored and costs the whole
# read timeout. A '?' read as a value would put nonsense on the panel.
check("parse_getvar(): '?' is a refusal, not a value",
      zpl_status.parse_getvar('?') is None)
# A real printer answers memory.flash_free with its own wording rather than
# the bare number the manual's format line implies - captured from hardware as
# "66369536 Bytes Free". Left verbatim it collides with the sentence it goes
# in, reading "66369536 Bytes Free free of ...", so only the count is used.
# _group_digits(): the odometer readings arrive as the printer worded them and
# are long enough to be hard to read at a glance, which is the whole reason the
# panel shows them. Only the digits are touched - never the unit, its spelling
# or the order of the two halves.
check("_distance(): both counts of a two-unit odometer reply are grouped",
      zpl_status._distance('8560 INCHES, 21744 CENTIMETERS')
      == '8,560 INCHES; 21,744 CENTIMETERS',
      zpl_status._distance('8560 INCHES, 21744 CENTIMETERS'))
# Once the numbers carry commas, the printer's own comma between the two halves
# reads as though it might be one list of four numbers - so the halves are
# separated by a semicolon, which no grouped number contains.
check("_distance(): the two halves are separated by a semicolon, not a comma",
      zpl_status._distance('8560 INCHES, 21744 CENTIMETERS').count(';') == 1
      and zpl_status._distance('8560 INCHES, 21744 CENTIMETERS')
      .split(';')[0].count(',') == 1)
check("_distance(): a grouping separator is never mistaken for the unit one",
      zpl_status._distance('1234567 INCHES, 3134234 CENTIMETERS')
      == '1,234,567 INCHES; 3,134,234 CENTIMETERS',
      zpl_status._distance('1234567 INCHES, 3134234 CENTIMETERS'))
check("_distance(): a ~HQOD figure in the printer's own single unit too",
      (zpl_status._distance('8560 \"'), zpl_status._distance('21744 cm'))
      == ('8,560 \"', '21,744 cm'))
# Three digits gain nothing from a separator, and the threshold is what keeps a
# version string from being punctuated into nonsense.
check("_group_digits(): short counts and version strings are left alone",
      (zpl_status._group_digits('257 \"'), zpl_status._group_digits('999'),
       zpl_status._group_digits('V53.17.7Z'))
      == ('257 \"', '999', 'V53.17.7Z'))
check("_group_digits(): a decimal's fractional half is not grouped",
      zpl_status._group_digits('1234.5678') == '1,234.5678',
      zpl_status._group_digits('1234.5678'))

check("_bytes(): the printer's own 'Bytes Free' wording is not repeated",
      zpl_status._bytes('66369536 Bytes Free') == '66,369,536 bytes',
      zpl_status._bytes('66369536 Bytes Free'))
check("_bytes(): a bare count and a 'Bytes' suffix both group the same way",
      (zpl_status._bytes('66119680'), zpl_status._bytes('67108864 Bytes'))
      == ('66,119,680 bytes', '67,108,864 bytes'))
# A figure already stated in some other unit must not be relabelled as bytes.
check("_bytes(): a value in another unit is left exactly as it came",
      (zpl_status._bytes('8 MB'), zpl_status._bytes('512 KB'),
       zpl_status._bytes('unknown')) == ('8 MB', '512 KB', 'unknown'))

# silence_note(): ~HS is silent in five states, but of those five a full
# rewinder has no flag in either table - so the "which one" claim is only made
# when a flag was actually raised.
check("silence_note(): claims the flags say which only when one was raised",
      'the faults above say which' in zpl_status.silence_note(True)
      and 'the faults above say which' not in zpl_status.silence_note(False))
check("silence_note(): with no flag raised it names the rewinder, the one "
      "state with no flag of its own",
      'rewinder' in zpl_status.silence_note(False).rsplit('.', 2)[-2])
check("silence_note(): both wordings name all five silencing states",
      all(state in zpl_status.silence_note(flag)
          for flag in (True, False)
          for state in zpl_status.HOST_STATUS_SILENT_STATES))

# --- printer_status queries: what is asked, in what order, and when it gives up
# Every fake below has printer_io.send's exact signature, positional timeout
# included, and is restored in a finally - a fake left installed would corrupt
# every check after it in this script.

_HS_OK = (b'\x02030,0,0,1218,000,0,0,0,000,0,0,0\x03\r\n'
          b'\x02001,0,0,0,1,2,6,0,00000000,1,000\x03\r\n'
          b'\x020000,0\x03\r\n')
_SGD_CLEAN = b'"0,0,00000000,00000000,0,00000000,00000000"'


def _status_fake(replies, log):
    """A printer that answers whatever `replies` maps its payload to."""
    def send(address, port, payload, timeout, read_reply=False, cancel=None):
        text = payload.decode('latin-1')
        log.append(text)
        for needle, reply in replies.items():
            if needle in text:
                return reply
        return b''
    return send


# The order is the point: the fault flags are asked BEFORE ~HS, because ~HS is
# documented as answering nothing at all in five states and those are the very
# ones worth reporting. Asked the other way round, a printer with its head open
# gives a blank panel and no explanation.
_order_log = []
_status_real_send = zpl_printer_io.send
zpl_printer_io.send = _status_fake(
    {'zpl.system_status': _SGD_CLEAN, '~HS': _HS_OK, '~HM': b'1024,0780,0780'},
    _order_log)
try:
    _act = zpl_status.query_printer_activity(Connection.network('h', 9100))
finally:
    zpl_printer_io.send = _status_real_send
check("query_printer_activity(): asks the fault flags before ~HS",
      _order_log.index('~HS') > 0 and 'zpl.system_status' in _order_log[0],
      _order_log)
check("query_printer_activity(): a healthy printer reports no faults and "
      "nothing unanswered",
      _act.unanswered == [] and _act.sections[0].readings[0].value
      == 'none reported', _act)
check("query_printer_activity(): every section came back",
      [s.title for s in _act.sections] == ['Faults', 'Work', 'Memory'],
      [s.title for s in _act.sections])

# The headline case: the flags answer, ~HS does not. The report must still name
# the fault, mark ~HS unanswered, and carry the explaining note - not read as a
# dead printer.
_silent_log = []
zpl_printer_io.send = _status_fake(
    {'zpl.system_status': b'"0,1,00000000,00000004,0,00000000,00000000"',
     '~HM': b'1024,0780,0780'}, _silent_log)   # ~HS falls through to b''
try:
    _silent_act = zpl_status.query_printer_activity(Connection.network('h', 9100))
finally:
    zpl_printer_io.send = _status_real_send
check("query_printer_activity(): ~HS going silent is reported, not fatal",
      _silent_act is not None and _silent_act.unanswered == ['~HS'],
      _silent_act and _silent_act.unanswered)
check("query_printer_activity(): and the fault it was silent about is named",
      _silent_act.sections[0].readings[0].label == 'Head open'
      and _silent_act.sections[0].readings[0].level == zpl_status.ERROR,
      _silent_act.sections[0].readings)
check("query_printer_activity(): with the note explaining why it said nothing",
      'does not answer one when' in _silent_act.sections[0].note,
      _silent_act.sections[0].note)

# An old printer refuses the SGD attribute with '?' and answers ~HQES instead.
# The fallback is not reported as a fault: what was asked for did arrive.
_fallback_log = []
zpl_printer_io.send = _status_fake(
    {'zpl.system_status': b'?',
     '~HQES': (b'\x02PRINTER STATUS\r\n    ERRORS:   1 00000000 00000002\r\n'
               b'    WARNINGS: 0 00000000 00000000\r\n\x03'),
     '~HS': _HS_OK, '~HM': b'1024,0780,0780'}, _fallback_log)
try:
    _fb = zpl_status.query_printer_activity(Connection.network('h', 9100))
finally:
    zpl_printer_io.send = _status_real_send
check("query_printer_activity(): a refused SGD attribute falls back to ~HQES",
      '~HQES' in _fallback_log and _fb.sections[0].readings[0].label
      == 'Ribbon out', (_fallback_log, _fb.sections[0].readings))
check("query_printer_activity(): and the refused half is not called unanswered",
      _fb.unanswered == [], _fb.unanswered)

# Reachability, judged the way all three device queries judge it.
_attempts = []
def _dead_status_host(address, port, payload, timeout, read_reply=False, cancel=None):
    _attempts.append(payload)
    raise OSError('refused')
zpl_printer_io.send = _dead_status_host
try:
    _dead_act = zpl_status.query_printer_activity(Connection.network('h', 9100))
    _dead_spec = zpl_status.query_printer_specs(Connection.network('h', 9100))
finally:
    zpl_printer_io.send = _status_real_send
check("query_printer_activity(): a dead host is None, not a blank report",
      _dead_act is None and _dead_spec is None, (_dead_act, _dead_spec))
check("query_printer_status(): a dead host costs one attempt per query, not "
      "one timeout per command",
      len(_attempts) == 2, len(_attempts))

# Connected but mute throughout: asked, answered nothing, so None - the same
# distinction the font and object listings draw.
_mute_log = []
zpl_printer_io.send = _status_fake({}, _mute_log)
try:
    _mute = zpl_status.query_printer_activity(Connection.network('h', 9100))
finally:
    zpl_printer_io.send = _status_real_send
check("query_printer_activity(): a printer that answers nothing at all is None",
      _mute is None, _mute)

# The specs half, and the commands that must never be sent from this panel:
# ~JD puts the printer into diagnostics mode, printing every byte it receives;
# ~WC, ~WQ and ^WD print a label instead of replying. A rule that is only a
# comment is a rule that gets broken, so it is checked.
_spec_log = []
zpl_printer_io.send = _status_fake(
    {'~HI': b'ZTC ZT230-203dpi ZPL,V53.17.7Z,8,8192KB,XML',
     'memory.flash_size': b'"68157440"', 'memory.flash_free': b'"66119680"',
     'device.uptime': b'"00 days 02 hours 45 mins 30 secs"',
     'odometer.total_print_length': b'"8560 INCHES, 21744 CENTIMETERS"'},
    _spec_log)
try:
    _spec = zpl_status.query_printer_specs(Connection.network('h', 9100))
finally:
    zpl_printer_io.send = _status_real_send
check("query_printer_specs(): model, firmware and resolution come off ~HI",
      [r.value for r in _spec.sections[0].readings[:3]]
      == ['ZTC ZT230-203dpi ZPL', 'V53.17.7Z', '203 dpi'],
      _spec.sections[0].readings)
# The wear readings, grouped on whichever family the printer speaks.
_wear_log = []
zpl_printer_io.send = _status_fake(
    {'~HI': b'ZTC ZT230-203dpi ZPL,V53.17.7Z,8,8192KB,XML',
     'odometer.total_print_length': b'"8560 INCHES, 21744 CENTIMETERS"'},
    _wear_log)
try:
    _wear_modern = zpl_status.query_printer_specs(Connection.network('h', 9100))
finally:
    zpl_printer_io.send = _status_real_send
check("query_printer_specs(): the odometer reads grouped, units untouched",
      [s.title for s in _wear_modern.sections if s.title == 'Wear']
      and _wear_modern.sections[-1].readings[0].value
      == '8,560 INCHES; 21,744 CENTIMETERS',
      _wear_modern.sections[-1].readings)

_wear_old_log = []
zpl_printer_io.send = _status_fake(
    {'~HI': b'ZM400,V53.17.1Z,8,2048KB,',
     '~HQOD': (b'\x02PRINT METERS\r\n    TOTAL NONRESETTABLE: 8560 "\r\n\x03')},
    _wear_old_log)
try:
    _wear_old = zpl_status.query_printer_specs(Connection.network('h', 9100))
finally:
    zpl_printer_io.send = _status_real_send
check("query_printer_specs(): and so does the ~HQOD fallback",
      _wear_old.sections[-1].readings[0].value == '8,560 "',
      _wear_old.sections[-1].readings)

check("query_printer_specs(): holds only what does not move",
      [s.title for s in _spec.sections] == ['Printer', 'Wear'],
      [s.title for s in _spec.sections])

# --- the two memory bars -----------------------------------------------------
# RAM and Flash are one section and both re-asked every refresh: they answer the
# same question, and both move for the same reason - a font or graphic uploaded
# from this very app comes out of one or the other.
_mem_log = []
zpl_printer_io.send = _status_fake(
    {'zpl.system_status': _SGD_CLEAN, '~HS': _HS_OK, '~HM': b'1024,0780,0032',
     'memory.flash_size': b'"67108864 Bytes"',
     'memory.flash_free': b'"66369536 Bytes Free"'}, _mem_log)
try:
    _mem_act = zpl_status.query_printer_activity(Connection.network('h', 9100))
finally:
    zpl_printer_io.send = _status_real_send
_mem = [s for s in _mem_act.sections if s.title == 'Memory'][0]
_mem_rows = {r.label: r for r in _mem.readings}
check("memory section: RAM and Flash are reported together",
      [r.label for r in _mem.readings] == ['RAM', 'Flash', 'RAM installed'],
      [r.label for r in _mem.readings])
check("memory section: a real printer's 'Bytes Free' reads once, not twice",
      _mem_rows['Flash'].value == '66,369,536 bytes free of 67,108,864 bytes',
      _mem_rows['Flash'].value)
# The bar is what is USED, while the text says what is free - a disk gauge.
check("memory section: RAM's bar is the fraction in use, not the fraction free",
      round(_mem_rows['RAM'].fraction, 3) == round((780 - 32) / 780, 3),
      _mem_rows['RAM'].fraction)
check("memory section: and RAM is measured against what the user may have, "
      "not against what is installed",
      _mem_rows['RAM'].value == '32 KB free of 780 KB', _mem_rows['RAM'].value)
check("memory section: Flash's bar comes off its own two attributes",
      round(_mem_rows['Flash'].fraction, 4)
      == round((67108864 - 66369536) / 67108864, 4),
      _mem_rows['Flash'].fraction)
check("memory section: a memory under a tenth free is marked, one with room is not",
      (_mem_rows['RAM'].level, _mem_rows['Flash'].level)
      == (zpl_status.WARN, zpl_status.PLAIN),
      (_mem_rows['RAM'].level, _mem_rows['Flash'].level))
check("memory section: the installed figure is context, so it carries no bar",
      _mem_rows['RAM installed'].fraction is None)

# _usage(): the fraction both bars are drawn from.
check("_usage(): is unit-free, so the printer's own wording does not matter",
      zpl_status._usage('66369536 Bytes Free', '67108864 Bytes')
      == zpl_status._usage('66369536', '67108864'))
# A free figure larger than its total would draw a bar past its own end.
check("_usage(): a free figure larger than the total is clamped, not trusted",
      zpl_status._usage('900', '780') == 0.0)
check("_usage(): no total, or a zero one, means no bar rather than a divide",
      (zpl_status._usage('700', None), zpl_status._usage('700', '0'),
       zpl_status._usage(None, '780')) == (None, None, None))

# ^HW's footer gives what is free but never the total it is free out of, so the
# fallback reading must not carry a bar drawn against a guessed denominator.
_hw_only_log = []
zpl_printer_io.send = _status_fake(
    {'zpl.system_status': _SGD_CLEAN, '~HS': _HS_OK, '~HM': b'1024,0780,0700',
     '^HWE:': (b'\r\n- DIR E:*.*\r\n* E:ANI.TTF 120404\r\n'
               b'\r\n-  66119680 bytes free E: ONBOARD FLASH\r\n')},
    _hw_only_log)
try:
    _hw_only = zpl_status.query_printer_activity(Connection.network('h', 9100))
finally:
    zpl_printer_io.send = _status_real_send
_hw_rows = [s for s in _hw_only.sections
            if s.title == 'Memory'][0].readings
check("memory section: the ^HW fallback reports free space with no bar, "
      "since that footer never gives the total",
      any(r.fraction is None and 'bytes free' in r.value
          and 'object(s)' in r.value for r in _hw_rows),
      [(r.label, r.value, r.fraction) for r in _hw_rows])
check("query_printer_specs(): storage is asked as attributes, so an unfitted "
      "drive costs no ^HW timeout",
      not any('^HW' in payload for payload in _spec_log), _spec_log)
_banned = [c for c in ('~JD', '~WC', '~WQ', '^WD')
           if any(c in payload for payload in _spec_log + _order_log)]
check("printer_status: never sends ~JD, ~WC, ~WQ or ^WD", _banned == [], _banned)

# cancel= and Cancelled, in a block of their own rather than folded into the
# exact-count assertion above.
_status_tokens = []
def _status_capture(address, port, payload, timeout, read_reply=False, cancel=None):
    _status_tokens.append(cancel)
    return _HS_OK
_status_sentinel = object()
zpl_printer_io.send = _status_capture
try:
    zpl_status.query_printer_activity(Connection.network('h', 9100), cancel=_status_sentinel)
    zpl_status.query_printer_specs(Connection.network('h', 9100), cancel=_status_sentinel)
finally:
    zpl_printer_io.send = _status_real_send
check("printer_status: cancel= reaches send from both queries",
      _status_tokens and set(_status_tokens) == {_status_sentinel},
      len(_status_tokens))

def _status_cancelling(address, port, payload, timeout, read_reply=False, cancel=None):
    raise zpl_printer_io.Cancelled('stopped')
zpl_printer_io.send = _status_cancelling
try:
    _propagated = []
    for query in (zpl_status.query_printer_activity, zpl_status.query_printer_specs):
        try:
            query(Connection.network('h', 9100))
        except zpl_printer_io.Cancelled:
            _propagated.append(True)
finally:
    zpl_printer_io.send = _status_real_send
check("printer_status: Cancelled propagates rather than reading as unreachable",
      _propagated == [True, True], _propagated)

# report_text(): the clipboard text both frontends copy, built here so the two
# cannot word it differently.
_text = zpl_status.report_text(_spec, _silent_act)
check("report_text(): carries every section title of every report given",
      all(t in _text for t in ('Printer', 'Wear', 'Faults', 'Work', 'Memory')),
      _text[:120])
check("report_text(): marks a fault and names what went unanswered",
      '<-- error' in _text and 'Not answered: ~HS' in _text, _text[-200:])
check("report_text(): is deterministic for one input",
      zpl_status.report_text(_spec, _silent_act) == _text)
check("report_text(): says so rather than returning nothing for an "
      "unreachable printer",
      zpl_status.report_text(None).strip() == '(the printer could not be asked)',
      zpl_status.report_text(None))

# --- copy, paste and duplicate -----------------------------------------------
# The clipboard holds ZPL - the copied elements written out as a label of their
# own - and a paste reads it back with the parser Open uses. Duplicate copies
# in place without the round trip. What both have to get right is where the
# copies land and which groups they belong to.

check("paste_step(): a tenth of an inch at every head resolution",
      [Document(dpi=d).paste_step() for d in (203, 300, 600)] == [20, 30, 60],
      [Document(dpi=d).paste_step() for d in (203, 300, 600)])

_cp_png = os.path.join(tempfile.mkdtemp(), 'logo.png')
_cp_img = Image.new('L', (60, 40), 255)
for _x in range(0, 60, 3):
    for _y in range(40):
        _cp_img.putpixel((_x, _y), 0)
_cp_img.save(_cp_png)

_cp_src = Document(812, 1218)
_cp_hidden = _cp_src.add_text_element("Copy me")
_cp_hidden.print_enabled = False
_cp_src.add_text_element("Grüße")
_cp_src.add_frame_element()
_cp_src.add_circle_element()
_cp_src.add_ellipse_element()
_cp_src.add_diagonal_element()
_cp_src.add_graphic_symbol_element('B')
_cp_turned = _cp_src.add_barcode_element()
_cp_turned.orientation = 'R'
_cp_turned.sync_box()
_cp_src.add_image_element(_cp_png)
_cp_src.add_stored_graphic_element()
_cp_src.select_all()
_cp_clip = _cp_src.copy_zpl()
_cp_into = Document(812, 1218)
_cp_count, _cp_drawn = _cp_into.paste_zpl(_cp_clip)[:2]
check("copy/paste: every element type pasted into an empty label writes the "
      "label it was copied from", _cp_into.to_zpl() == _cp_src.to_zpl(),
      [line for line in _cp_into.to_zpl().splitlines()
       if line not in _cp_src.to_zpl().splitlines()][:6])
check("copy/paste: counts what it added, and nothing was rescaled",
      (_cp_count, _cp_drawn) == (len(_cp_src.elements), None),
      (_cp_count, _cp_drawn))
check("copy/paste: what was pasted is the selection",
      _cp_into.selection == _cp_into.elements)
check("copy: a label with anything outside ASCII says it is UTF-8",
      '^CI28' in _cp_clip)
check("copy: a copy made here brings nothing a paste has to leave out",
      workflow.left_out_of_paste(_cp_clip) == [],
      workflow.left_out_of_paste(_cp_clip))
check("copy: nothing selected is nothing to copy",
      Document().copy_zpl() == '')

# Where a paste lands: where it was copied from, unless that spot is taken by
# what it copied - then a step down and right, and a step more each time.
_cp_doc = Document(812, 1218)
_cp_f = _cp_doc.add_frame_element()
_cp_doc.select(_cp_f)
_cp_one = _cp_doc.copy_zpl()
_cp_doc.paste_zpl(_cp_one)
_cp_p1 = _cp_doc.selected_element
_cp_doc.paste_zpl(_cp_one)
_cp_p2 = _cp_doc.selected_element
check("paste: beside what it copied, one step down and right",
      (_cp_p1.x - _cp_f.x, _cp_p1.y - _cp_f.y) == (20, 20),
      (_cp_p1.x, _cp_p1.y, _cp_f.x, _cp_f.y))
check("paste: and the next paste a step beyond that",
      (_cp_p2.x - _cp_f.x, _cp_p2.y - _cp_f.y) == (40, 40),
      (_cp_p2.x, _cp_p2.y))
check("paste: on top of the z-order", _cp_doc.elements[-1] is _cp_p2)

_cp_cut = Document(812, 1218)
_cp_cut.add_frame_element()
_cp_cut.add_barcode_element()
_cp_before = _cp_cut.to_zpl()
_cp_cut.select(_cp_cut.elements[-1])
_cp_moved = _cp_cut.copy_zpl()
_cp_cut.remove_selected()
_cp_cut.paste_zpl(_cp_moved)
check("cut then paste: back where it was", _cp_cut.to_zpl() == _cp_before)

# Groups: a copy of a group is a group of its own, never another member of
# the group it was copied from; a group only partly copied is not copied.
_cp_g = Document(812, 1218)
_cp_ga, _cp_gb = _cp_g.add_frame_element(), _cp_g.add_circle_element()
_cp_g.select_many([_cp_ga, _cp_gb])
_cp_g.group_selected()
_cp_g.paste_zpl(_cp_g.copy_zpl())
_cp_gp = list(_cp_g.selection)
check("paste: a copied group comes back a group of its own",
      len(_cp_gp) == 2 and _cp_gp[0].group and _cp_gp[0].group == _cp_gp[1].group
      and _cp_gp[0].group[0] != _cp_ga.group[0],
      [(el.group) for el in _cp_g.elements])
_cp_g.select(_cp_gp[0])
check("paste: and a click on one member of it selects the pasted pair",
      set(map(id, _cp_g.selection)) == set(map(id, _cp_gp)))

_cp_n = Document(812, 1218)
_cp_na, _cp_nb, _cp_nc = (_cp_n.add_frame_element(), _cp_n.add_circle_element(),
                          _cp_n.add_ellipse_element())
_cp_n.select_many([_cp_na, _cp_nb])
_cp_n.group_selected()
_cp_n.select_many([_cp_na, _cp_nc])
_cp_n.group_selected()
_cp_n.select(_cp_na)
_cp_nold = {gid for el in _cp_n.elements for gid in el.group}
check("duplicate: a nest makes three copies", _cp_n.duplicate_selected() == 3)
_cp_nd = {el.element_type: el for el in _cp_n.selection}
_cp_nnew = {gid for el in _cp_n.selection for gid in el.group}
check("duplicate: a nest comes back a nest - the pair inside, the third beside it",
      len(_cp_nd['frame'].group) == 2 and _cp_nd['frame'].group == _cp_nd['circle'].group
      and _cp_nd['ellipse'].group == _cp_nd['frame'].group[:1],
      [el.group for el in _cp_n.selection])
check("duplicate: with ids of its own at every depth",
      len(_cp_nnew) == 2 and not (_cp_nnew & _cp_nold), (_cp_nold, _cp_nnew))

_cp_d = Document(812, 1218)
_cp_da, _cp_db = _cp_d.add_frame_element(), _cp_d.add_circle_element()
_cp_d.select_many([_cp_da, _cp_db])
_cp_d.group_selected()
_cp_d.select(_cp_da, direct=True)
_cp_d.duplicate_selected()
check("duplicate: a directly picked member comes out loose",
      len(_cp_d.selection) == 1 and _cp_d.selected_element.group is None
      and _cp_da.group == _cp_db.group and _cp_da.group is not None,
      [el.group for el in _cp_d.elements])

_cp_t = Document(812, 1218)
_cp_ta, _cp_tb, _cp_tc = (_cp_t.add_frame_element(), _cp_t.add_circle_element(),
                          _cp_t.add_ellipse_element())
_cp_t.select_many([_cp_ta, _cp_tb, _cp_tc])
_cp_t.group_selected()
_cp_t.select(_cp_ta, direct=True)
_cp_t.select(_cp_tb, additive=True, direct=True)
_cp_tp = Document(812, 1218)
_cp_tp.paste_zpl(_cp_t.copy_zpl())
check("copy: two of a group's three members picked directly paste loose, "
      "not as a group of two",
      len(_cp_tp.elements) == 2 and all(el.group is None for el in _cp_tp.elements),
      [el.group for el in _cp_tp.elements])

# Resolution: a copy from a 300 dpi label keeps its size on paper in a 203
# dpi one. Text that records none is taken dot for dot.
_cp_hi = Document(1200, 1800, 300)
_cp_hf = _cp_hi.add_frame_element()
_cp_hf.x, _cp_hf.y, _cp_hf.width, _cp_hf.height = 300, 600, 300, 300
_cp_hi.select(_cp_hf)
_cp_lo = Document(812, 1218, 203)
_cp_message = workflow.paste_zpl(_cp_lo, _cp_hi.copy_zpl())
_cp_lp = _cp_lo.selected_element
check("paste: a copy drawn at 300 dpi keeps its size and place on paper at 203",
      (_cp_lp.x, _cp_lp.y, _cp_lp.width, _cp_lp.height) == (203, 406, 203, 203),
      (_cp_lp.x, _cp_lp.y, _cp_lp.width, _cp_lp.height))
check("paste: and says it rescaled",
      _cp_message == "Pasted 1 element - rescaled from 300 to 203 dpi", _cp_message)
_cp_raw = Document(1200, 1800, 300)
_cp_raw.paste_zpl("^XA^FO10,20^GB100,50,3^FS^XZ")
_cp_rp = _cp_raw.selected_element
check("paste: ZPL that records no resolution is taken dot for dot",
      (_cp_rp.x, _cp_rp.y, _cp_rp.width, _cp_rp.height) == (10, 20, 100, 50),
      (_cp_rp.x, _cp_rp.y, _cp_rp.width, _cp_rp.height))

# The edge: a duplicate of something against the bottom-right corner cannot
# step further, and stops looking rather than looking forever.
_cp_e = Document(400, 400)
_cp_ef = _cp_e.add_frame_element()
_cp_ef.x, _cp_ef.y = 400 - _cp_ef.width, 400 - _cp_ef.height
_cp_e.select(_cp_ef)
_cp_e.duplicate_selected()
_cp_e.duplicate_selected()
check("duplicate: held inside the label at its edge, without looping",
      len(_cp_e.elements) == 3 and all(
          el.x + el.width <= 400 and el.y + el.height <= 400 for el in _cp_e.elements),
      [(el.x, el.y) for el in _cp_e.elements])

# ^LH: an element holds its absolute position, so a copy is written against
# no home at all and lands at the same absolute place.
_cp_lh = Document(812, 1218)
_cp_lf = _cp_lh.add_frame_element()
_cp_lf.x, _cp_lf.y = 150, 160
_cp_lh.transform.home = (100, 100)
_cp_lh.select(_cp_lf)
_cp_lclip = _cp_lh.copy_zpl()
check("copy: written at absolute positions, with the label's ^LH left behind",
      '^FO150,160' in _cp_lclip and '^LH' not in _cp_lclip, _cp_lclip)

# The font table: a pasted field may call a ^CW letter only the pasted text
# defines.
_cp_cw = Document(812, 1218)
_cp_cw.paste_zpl("^XA^CWQ,E:FOO.TTF^FO10,10^AQN,30,30^FDHi^FS^XZ")
check("paste: brings the ^CW letter its field calls",
      _cp_cw.font_identifiers.get('Q') == 'Q,E:FOO.TTF' and '^CWQ,E:FOO.TTF' in _cp_cw.to_zpl(),
      _cp_cw.font_identifiers)
_cp_cw2 = Document(812, 1218)
_cp_cw2.font_identifiers['Q'] = 'Q,E:BAR.TTF'
_cp_cw2.paste_zpl("^XA^CWQ,E:FOO.TTF^FO10,10^AQN,30,30^FDHi^FS^XZ")
check("paste: but a letter the label already assigns keeps its own assignment",
      _cp_cw2.font_identifiers['Q'] == 'Q,E:BAR.TTF', _cp_cw2.font_identifiers)

# A pasted field meeting a font letter or a field number that means something
# else here takes on this label's, and the status bar says so - before, it
# said only "Pasted 1 element".
def _clash(into, text):
    _doc = zpl_parser.parse_zpl(into)[0]
    return workflow.paste_zpl(_doc, text), _doc
for _into, _text, _said, _why in (
        ("^XA^CWZ,E:ARIAL.TTF^FO50,50^AZN,30,30^FDmine^FS^XZ",
         "^XA^CWZ,E:TIMES.TTF^FO50,150^AZN,30,30^FDpasted^FS^XZ",
         "Pasted 1 element - kept this label's font Z",
         "a letter assigned another font here"),
        ("^XA^FO50,50^AAN,18,10^FDmine^FS^XZ",
         "^XA^CWA,E:ARIAL.TTF^FO50,150^AAN,18,10^FDpasted^FS^XZ",
         "Pasted 1 element - kept this label's font A",
         "a letter this label's fields call as the built-in font"),
        ("^XA^CWA,E:ARIAL.TTF^FO50,50^AAN,18,10^FDmine^FS^XZ",
         "^XA^FO50,150^AAN,18,10^FDbitmap^FS^XZ",
         "Pasted 1 element - kept this label's font A",
         "a built-in letter this label assigns a font"),
        ("^XA^CWZ,E:ARIAL.TTF^FO50,50^AZN,30,30^FDmine^FS^XZ",
         "^XA^CWZ,E:ARIAL.TTF^FO50,150^AZN,30,30^FDpasted^FS^XZ",
         "Pasted 1 element", "but not a letter meaning the same font"),
        ("^XA^FO50,50^FN1\"Name\"^FS^XZ", "^XA^FO50,150^FN1\"Price\"^FS^XZ",
         "Pasted 1 element - shared field 1 with this label",
         "a field number named otherwise here"),
        ("^XA^FO50,50^FN1\"Name\"^FDBob^FS^XZ",
         "^XA^FO50,150^FN1\"Name\"^FDAl^FS^XZ",
         "Pasted 1 element - shared field 1 with this label",
         "a field number given other data here"),
        ("^XA^FO50,50^FN1\"Name\"^FS^XZ", "^XA^FO50,150^FN1\"Name\"^FS^XZ",
         "Pasted 1 element", "but not the same field again, as a copy within "
         "a label is"),
        ("^XA^CWZ,E:A.TTF^CWY,E:B.TTF^FO5,5^AZN,30,30^FN1\"a\"^FS"
         "^FO5,50^AYN,30,30^FN3\"c\"^FS^XZ",
         "^XA^CWZ,E:C.TTF^CWY,E:D.TTF^FO5,90^AZN,30,30^FN1\"b\"^FS"
         "^FO5,150^AYN,30,30^FN3\"d\"^FS^XZ",
         "Pasted 2 elements - kept this label's fonts Y, Z - shared fields 1, 3 "
         "with this label", "several, in order")):
    _got, _ = _clash(_into, _text)
    check(f"paste: names {_why}", _got == _said, _got)
_got, _doc = _clash("^XA^FO50,50^AAN,18,10^FDmine^FS^XZ",
                    "^XA^CWA,E:ARIAL.TTF^FO50,150^AAN,18,10^FDpasted^FS^XZ")
check("paste: and a letter this label's fields call as the built-in font is "
      "not reassigned under them", '^CW' not in _doc.to_zpl(), _doc.to_zpl())
_got, _doc = _clash("^XA^FO50,50^AAN,18,10^FDmine^FS^XZ",
                    "^XA^CWA,E:ARIAL.TTF^FO50,150^GB50,50,2^FS^XZ")
check("paste: a ^CW letter no pasted field calls is not brought, since it could "
      "reach only this label's own fields - a box once turned every ^AA here "
      "into Arial", (_got, '^CW' in _doc.to_zpl()) == ("Pasted 1 element", False),
      (_got, _doc.to_zpl()))

# What the status bar is told.
_cp_empty = Document(812, 1218)
check("paste: text that describes no element is nothing to paste, and changes nothing",
      workflow.paste_zpl(_cp_empty, "hello") is None and _cp_empty.elements == [])
check("paste: names what belongs to the label it came from and was left out",
      workflow.paste_zpl(Document(812, 1218), "^XA^PQ5^FO10,10^GB50,50,2^FS^XZ")
      == "Pasted 1 element - left out ^PQ",
      workflow.paste_zpl(Document(812, 1218), "^XA^PQ5^FO10,10^GB50,50,2^FS^XZ"))
check("elements_phrase(): one element, two elements",
      (workflow.elements_phrase(1), workflow.elements_phrase(2))
      == ('1 element', '2 elements'))

# Through the Qt window: Copy records no undo entry, and Paste, Duplicate and
# Cut record one each.
_cw_win = qt_main.ZPLDesignerWindow()
_cw_win._save_settings = lambda *a: None
_cw_win.document.add_frame_element()
_cw_win.canvas.commit()
_cw_win.document.select(_cw_win.document.elements[0])
_cw_undo = len(_cw_win._undo_stack)
_cw_win.on_copy()
check("Qt Copy: puts ZPL on the clipboard and records no undo entry",
      app.clipboard().text().startswith('^XA') and len(_cw_win._undo_stack) == _cw_undo)
_cw_win.on_paste()
check("Qt Paste: adds the copy, one undo entry",
      len(_cw_win.document.elements) == 2 and len(_cw_win._undo_stack) == _cw_undo + 1)
_cw_win.on_duplicate()
check("Qt Duplicate: one more, one undo entry",
      len(_cw_win.document.elements) == 3 and len(_cw_win._undo_stack) == _cw_undo + 2)
_cw_win.on_cut()
check("Qt Cut: takes the selection out, one undo entry",
      len(_cw_win.document.elements) == 2 and len(_cw_win._undo_stack) == _cw_undo + 3)
_cw_win.on_undo()
check("Qt Cut: and Undo puts it back", len(_cw_win.document.elements) == 3)
_cw_win.document.clear_selection()
_cw_win._update_edit_menu()
_cw_greyed = not _cw_win.copy_action.isEnabled()
_cw_win._release_edit_menu()
check("Qt Edit menu: greys Copy out with nothing selected, and lets go of it "
      "once closed, so Ctrl+C works on whatever is picked next",
      _cw_greyed and _cw_win.copy_action.isEnabled())

# Firmware: ~HI's version, and a file streamed to the raw port with progress.
import socket as _fw_socket, threading as _fw_threading
from zplcore import firmware as zpl_firmware, printer_io as _fw_pio
_fw_real_send = _fw_pio.send
try:
    _fw_pio.send = lambda a, p, payload, t, read_reply=False, cancel=None: (
        b'\x02ZD420-203dpi,V84.20.18Z,8,8176KB\x03' if payload == b'~HI\r\n' else b'')
    check("current_firmware reads the version from ~HI",
          zpl_firmware.current_firmware(Connection.network('x', 9100)) == 'V84.20.18Z')
    _fw_pio.send = lambda *a, **k: b'garbage'
    check("current_firmware: an unreadable reply is None",
          zpl_firmware.current_firmware(Connection.network('x', 9100)) is None)
    def _fw_refuse(*a, **k):
        raise ConnectionRefusedError()
    _fw_pio.send = _fw_refuse
    check("current_firmware: an unreachable printer is None",
          zpl_firmware.current_firmware(Connection.network('x', 9100)) is None)
finally:
    _fw_pio.send = _fw_real_send

check("format_elapsed: m:ss, and h:mm:ss from an hour",
      [zpl_firmware.format_elapsed(x) for x in (0, 9.9, 65, 3725)]
      == ["0:00", "0:09", "1:05", "1:02:05"])
check("progress_text: elapsed, and an estimate once there is one to make",
      zpl_firmware.progress_text(0.5, 10) == "50%  0:10 elapsed, ~0:10 left"
      and zpl_firmware.progress_text(0.01, 30) == "1%  0:30 elapsed"
      and zpl_firmware.progress_text(0.5, 0.4) == "50%  0:00 elapsed"
      and zpl_firmware.progress_text(1.0, 21) == "100%  0:21 elapsed")

def _fw_listener(received):
    srv = _fw_socket.socket(); srv.bind(('127.0.0.1', 0)); srv.listen(1)
    def serve():
        conn, _ = srv.accept()
        while True:
            data = conn.recv(65536)
            if not data:
                break
            received.append(data)
        conn.close(); srv.close()
    th = _fw_threading.Thread(target=serve, daemon=True); th.start()
    return srv.getsockname()[1], th

_fw_blob = bytes(range(256)) * 300  # 76,800 bytes: five chunks
with tempfile.TemporaryDirectory() as _fw_dir:
    _fw_file = Path(_fw_dir) / 'fw.zpl'; _fw_file.write_bytes(_fw_blob)
    _fw_got = []; _fw_port, _fw_th = _fw_listener(_fw_got)
    _fw_prog = []
    _fw_sent = zpl_firmware.upload_firmware(
        Connection.network('127.0.0.1', _fw_port), _fw_file,
        progress=lambda a, b: _fw_prog.append((a, b)))
    _fw_th.join(3)
    check("upload_firmware sends the file byte for byte, unwrapped",
          b''.join(_fw_got) == _fw_blob and _fw_sent == len(_fw_blob))
    check("upload_firmware progress rises to the total",
          len(_fw_prog) > 1 and _fw_prog[-1] == (len(_fw_blob), len(_fw_blob))
          and [a for a, _ in _fw_prog] == sorted(a for a, _ in _fw_prog), _fw_prog[-1:])
    _fw_empty = Path(_fw_dir) / 'empty.zpl'; _fw_empty.write_bytes(b'')
    for _fw_bad, _fw_why in ((_fw_empty, "empty"), (Path(_fw_dir) / 'none', "missing")):
        try:
            zpl_firmware.upload_firmware(Connection.network('127.0.0.1', 1), _fw_bad); _fw_o = 'returned'
        except ValueError:
            _fw_o = 'ValueError'
        check(f"upload_firmware refuses a {_fw_why} file", _fw_o == 'ValueError', _fw_o)
    _fw_tok = _fw_pio.CancelToken(); _fw_got = []
    _fw_port, _fw_th = _fw_listener(_fw_got)
    def _fw_stop(a, b):
        _fw_tok.cancel()
    try:
        zpl_firmware.upload_firmware(Connection.network('127.0.0.1', _fw_port), _fw_file,
                                     progress=_fw_stop, cancel=_fw_tok)
        _fw_o = 'returned'
    except _fw_pio.Cancelled:
        _fw_o = 'Cancelled'
    _fw_th.join(3)
    check("upload_firmware: cancel mid-send raises Cancelled and stops short",
          _fw_o == 'Cancelled' and sum(map(len, _fw_got)) < len(_fw_blob),
          (_fw_o, sum(map(len, _fw_got))))

# The same file down a USB port. A FIFO stands in for /dev/usb/lpN: a node
# that is not a tty, opened, written and drained the same way.
import pty as _lp_pty, tty as _lp_tty
from zplcore import local_port as zpl_local

check("describe_1284: a Zebra's long keys and the usual short ones",
      zpl_local.describe_1284('MANUFACTURER:Zebra Technologies ;COMMAND SET:ZPL;'
                              'MODEL:ZTC UPS ZT400;CLASS:PRINTER;OPTIONS:XML;')
      == 'Zebra Technologies ZTC UPS ZT400'
      and zpl_local.describe_1284('MFG:Brother;CMD:PJL,HBP;MDL:HL-2140 series;'
                                  'CLS:PRINTER;') == 'Brother HL-2140 series'
      and zpl_local.describe_1284('CLS:PRINTER;') == '')

with tempfile.TemporaryDirectory() as _lp_dir:
    _lp_root = Path(_lp_dir)
    (_lp_root / 'dev' / 'usb').mkdir(parents=True)
    for _lp_name in ('lp10', 'lp3', 'hiddev0'):
        (_lp_root / 'dev' / 'usb' / _lp_name).touch()
    _lp_sys = _lp_root / 'sys' / 'class' / 'usbmisc' / 'lp3' / 'device'
    _lp_sys.mkdir(parents=True)
    (_lp_sys / 'ieee1284_id').write_text(
        'MANUFACTURER:Zebra Technologies ;MODEL:ZTC UPS ZT400;')
    _lp_found = zpl_local.list_ports(str(_lp_root / 'dev'), str(_lp_root / 'sys'))
    check("list_ports: USB printer nodes in number order, described when the "
          "printer says what it is, hiddev left out",
          _lp_found == [(str(_lp_root / 'dev/usb/lp3'), 'Zebra Technologies ZTC UPS ZT400'),
                        (str(_lp_root / 'dev/usb/lp10'), '')], _lp_found)

    _lp_file = _lp_root / 'fw.zpl'; _lp_file.write_bytes(_fw_blob)

    def _lp_reader(fifo, received):
        def drain():
            with open(fifo, 'rb') as f:
                while True:
                    data = f.read(4096)
                    if not data:
                        break
                    received.append(data)
        th = _fw_threading.Thread(target=drain, daemon=True); th.start()
        return th

    _lp_fifo = _lp_root / 'lp0'; os.mkfifo(_lp_fifo)
    _lp_port = zpl_local.LocalPort(str(_lp_fifo))
    _lp_got, _lp_prog = [], []
    _lp_th = _lp_reader(_lp_fifo, _lp_got)
    _lp_sent = zpl_firmware.upload_firmware(
        _lp_port, _lp_file, progress=lambda a, b: _lp_prog.append((a, b)))
    _lp_th.join(3)
    check("upload_firmware down a local port sends the file byte for byte",
          b''.join(_lp_got) == _fw_blob and _lp_sent == len(_fw_blob),
          sum(map(len, _lp_got)))
    check("upload_firmware down a local port: progress rises to the total",
          len(_lp_prog) > 1 and _lp_prog[-1] == (len(_fw_blob), len(_fw_blob))
          and [a for a, _ in _lp_prog] == sorted(a for a, _ in _lp_prog), _lp_prog[-1:])

    # Nobody reads, so the FIFO fills at 64 KB and the printer has "stopped".
    try:
        zpl_local.send_stream(_lp_port, [_fw_blob], len(_fw_blob), 0.5)
        _lp_o = 'returned'
    except TimeoutError as e:
        _lp_o = str(e)
    check("a local port that stops taking data is a TimeoutError naming it",
          _lp_o == f"{_lp_fifo} stopped taking data for 0.5 s", _lp_o)

    _lp_tok = _fw_pio.CancelToken(); _lp_got = []
    _lp_th = _lp_reader(_lp_fifo, _lp_got)
    try:
        zpl_firmware.upload_firmware(_lp_port, _lp_file,
                                     progress=lambda a, b: _lp_tok.cancel(),
                                     cancel=_lp_tok)
        _lp_o = 'returned'
    except _fw_pio.Cancelled:
        _lp_o = 'Cancelled'
    _lp_th.join(3)
    check("upload_firmware down a local port: cancel raises Cancelled and stops short",
          _lp_o == 'Cancelled' and sum(map(len, _lp_got)) < len(_fw_blob),
          (_lp_o, sum(map(len, _lp_got))))
    try:
        zpl_local.send(_lp_port, b'~HI', 1, cancel=_lp_tok); _lp_o = 'returned'
    except _fw_pio.Cancelled:
        _lp_o = 'Cancelled'
    check("a local send with a token already cancelled never opens the port",
          _lp_o == 'Cancelled', _lp_o)

    _lp_locked = _lp_root / 'locked'; _lp_locked.touch(); _lp_locked.chmod(0)
    try:
        zpl_local.send(zpl_local.LocalPort(str(_lp_locked)), b'~HI', 1)
        _lp_o = 'returned'
    except PermissionError as e:
        _lp_o = str(e)
    _lp_group = __import__('grp').getgrgid(_lp_locked.stat().st_gid).gr_name
    check("a port this user may not open says which group to join",
          os.geteuid() == 0 or _lp_o == (
              f"No permission to open {_lp_locked}: add yourself to the "
              f"'{_lp_group}' group (sudo usermod -aG {_lp_group} $USER) "
              "and log in again."), _lp_o)
    try:
        zpl_firmware.current_firmware(zpl_local.LocalPort(str(_lp_locked)))
        _lp_o = 'returned'
    except PermissionError:
        _lp_o = 'PermissionError'
    check("current_firmware lets a permission problem through rather than "
          "calling the printer unavailable",
          os.geteuid() == 0 or _lp_o == 'PermissionError', _lp_o)

# A pty is a printer that answers: what is written to its slave end comes out
# of the master, and the master's reply is read back from the slave.
_lp_master, _lp_slave = _lp_pty.openpty()
_lp_tty.setraw(_lp_slave)
_lp_heard = []
def _lp_answer():
    _lp_heard.append(os.read(_lp_master, 64))
    os.write(_lp_master, b'\x02ZT410-200dpi,V75.20.21Z,8,4096KB\x03\r\n')
_lp_th = _fw_threading.Thread(target=_lp_answer, daemon=True); _lp_th.start()
_lp_version = zpl_firmware.current_firmware(
    zpl_local.LocalPort(os.ttyname(_lp_slave)))
_lp_th.join(3)
os.close(_lp_master); os.close(_lp_slave)
check("current_firmware asks ~HI down a local port and reads the version back",
      _lp_heard == [b'~HI\r\n'] and _lp_version == 'V75.20.21Z', (_lp_heard, _lp_version))

# --- zplcore.connection: a network printer or a USB one, chosen by the user
import errno as _cn_errno, configparser as _cn_cp
from zplcore import connection as zpl_connection

_cn_net = Connection.network('192.168.50.94', 9100)
_cn_usb = Connection.usb('18J165111007', 'Zebra Technologies ZTC UPS ZT400')
check("Connection.where(): an address and port, or the USB printer's name",
      (_cn_net.where(), _cn_net.where(with_port=False), _cn_usb.where(),
       Connection.usb('SN9').where())
      == ('192.168.50.94:9100', '192.168.50.94',
          'Zebra Technologies ZTC UPS ZT400 (USB)', 'USB printer SN9'))
_cn_both = _cn_net.as_usb('18J165111007', 'Zebra Technologies ZTC UPS ZT400')
check("choosing USB keeps the network address, and choosing it back keeps "
      "the USB printer",
      _cn_both.is_usb and _cn_both.address == '192.168.50.94'
      and _cn_both.as_network('10.0.0.2', 9200).usb_serial == '18J165111007'
      and not _cn_both.as_network('10.0.0.2', 9200).is_usb, _cn_both)
check("Connection.key(): only the chosen half says which printer it is",
      _cn_both.key() == _cn_usb.key() != _cn_net.key()
      and _cn_both.as_network('192.168.50.94', 9100).key() == _cn_net.key()
      and Connection.usb('', 'Brother HL').key() == ('usb', 'Brother HL'))

def _cn_read(text, fallback=Connection.network('192.168.50.21', 9100)):
    parser = _cn_cp.ConfigParser(); parser.read_string(text)
    return Connection.read(parser, fallback)

def _cn_round(printer):
    parser = _cn_cp.ConfigParser()
    parser.read_string("[printer]\ndpi = 203\nusb_serial = OLD\n")
    printer.write(parser)
    return Connection.read(parser, Connection()), dict(parser['printer'])

_cn_back_net, _cn_keys_net = _cn_round(_cn_net)
_cn_back_usb, _cn_keys_usb = _cn_round(_cn_both)
check("Connection.write/read: each kind comes back as it went, beside the "
      "section's other keys",
      _cn_back_net == _cn_net and _cn_back_usb == _cn_both
      and _cn_keys_net['dpi'] == '203' and 'usb_serial' not in _cn_keys_net
      and _cn_keys_usb['connection'] == 'usb', (_cn_keys_net, _cn_keys_usb))
check("a settings file from before USB printing reads as the network printer "
      "it names",
      _cn_read("[printer]\naddress = 10.0.0.7\nport = 9300\n")
      == Connection.network('10.0.0.7', 9300))
check("a USB entry that names no printer falls back to the network one",
      _cn_read("[printer]\naddress = 10.0.0.7\nconnection = usb\n")
      == Connection.network('10.0.0.7', 9100)
      and _cn_read("[printer]\nconnection = USB\nusb_name = Zebra\n").is_usb)
try:
    _cn_read("[printer]\nport = wide\n"); _cn_o = 'returned'
except ValueError:
    _cn_o = 'ValueError'
check("a malformed port raises, as configparser does, for the caller's "
      "fallback", _cn_o == 'ValueError', _cn_o)

with tempfile.TemporaryDirectory() as _cn_dir:
    _cn_root = Path(_cn_dir)
    (_cn_root / 'dev' / 'usb').mkdir(parents=True)
    for _cn_name, _cn_id, _cn_serial in (
            ('lp1', 'MFG:Brother;MDL:HL-2140 series;', None),
            ('lp2', 'MANUFACTURER:Zebra Technologies ;MODEL:ZTC UPS ZT400;',
             '18J165111007\n')):
        (_cn_root / 'dev' / 'usb' / _cn_name).touch()
        _cn_dev = _cn_root / 'sys' / 'class' / 'usbmisc' / _cn_name / 'device'
        _cn_dev.mkdir(parents=True)
        (_cn_dev / 'ieee1284_id').write_text(_cn_id)
        if _cn_serial:
            # device/.. is the USB device, which holds the serial number
            (_cn_dev.parent / 'serial').write_text(_cn_serial)
    _cn_found = zpl_local.list_printers(str(_cn_root / 'dev'),
                                        str(_cn_root / 'sys'))
    check("list_printers: each node's description and USB serial number, "
          "empty where it has none",
          [(Path(f.path).name, f.description, f.serial) for f in _cn_found]
          == [('lp1', 'Brother HL-2140 series', ''),
              ('lp2', 'Zebra Technologies ZTC UPS ZT400', '18J165111007')],
          _cn_found)

# A printer on the bus with no node - usblp detached from it, as a CUPS
# backend probing it can leave it - is found from the USB device's own files.
with tempfile.TemporaryDirectory() as _cn_dir:
    _cn_bus = Path(_cn_dir) / 'bus' / 'usb' / 'devices'
    for _cn_iface, _cn_class, _cn_proto, _cn_driven in (
            ('3-1.1.2.1:1.0', '07', '02', False),   # a printer, undriven
            ('3-1.4:1.0', '07', '02', True),        # a printer usblp drives
            ('3-1.5:1.0', '07', '04', False),       # IPP over USB: ipp-usb's
            ('3-1.6:1.0', '03', '01', False)):      # a keyboard
        (_cn_bus / _cn_iface).mkdir(parents=True)
        (_cn_bus / _cn_iface / 'bInterfaceClass').write_text(_cn_class + '\n')
        (_cn_bus / _cn_iface / 'bInterfaceProtocol').write_text(_cn_proto + '\n')
        if _cn_driven:
            (_cn_bus / _cn_iface / 'driver').mkdir()
        _cn_device = _cn_bus / _cn_iface.split(':')[0]
        _cn_device.mkdir()
        (_cn_device / 'manufacturer').write_text('Zebra Technologies\n')
        (_cn_device / 'product').write_text('ZTC ZT410-203dpi ZPL\n')
        (_cn_device / 'serial').write_text('18J181107685\n')
    _cn_loose = zpl_local.list_detached(str(Path(_cn_dir)))
    check("list_detached: a printer interface no driver has, named from its "
          "USB strings, and nothing usblp or ipp-usb drives",
          _cn_loose == [zpl_local.UsbPrinter(
              '', 'Zebra Technologies ZTC ZT410-203dpi ZPL', '18J181107685',
              '3-1.1.2.1:1.0')], _cn_loose)

_cn_real_list = zpl_local.list_printers
_cn_real_detached = zpl_local.list_detached
_cn_present, _cn_detached = [], []
zpl_local.list_printers = lambda *a: list(_cn_present)
zpl_local.list_detached = lambda *a: list(_cn_detached)
try:
    _cn_present[:] = [
        zpl_local.UsbPrinter('/dev/usb/lp1', 'Zebra Technologies ZTC UPS ZT400', 'OTHER'),
        zpl_local.UsbPrinter('/dev/usb/lp3', 'Zebra Technologies ZTC UPS ZT400',
                             '18J165111007'),
        zpl_local.UsbPrinter('/dev/usb/lp4', 'Brother HL', ''),
        zpl_local.UsbPrinter('/dev/usb/lp5', 'Brother HL', '')]
    check("list_usb: every USB printer present, as a Connection and its node",
          [(c.usb_serial, path) for c, path in zpl_connection.list_usb()]
          == [('OTHER', '/dev/usb/lp1'), ('18J165111007', '/dev/usb/lp3'),
              ('', '/dev/usb/lp4'), ('', '/dev/usb/lp5')])
    check("resolve: a USB printer is found by its serial number, wherever it "
          "is now, not by a same-model neighbour",
          zpl_connection.resolve(_cn_usb) == zpl_local.LocalPort('/dev/usb/lp3'))
    check("resolve: one without a serial number by its name, the lowest node "
          "winning",
          zpl_connection.resolve(Connection.usb('', 'Brother HL'))
          == zpl_local.LocalPort('/dev/usb/lp4'))
    check("usb_choices: each printer named with its node, the one in use "
          "selected",
          zpl_connection.usb_choices(_cn_both)
          == ([('Zebra Technologies ZTC UPS ZT400 (lp1)',
                Connection.usb('OTHER', 'Zebra Technologies ZTC UPS ZT400')),
               ('Zebra Technologies ZTC UPS ZT400 (lp3)', _cn_usb),
               ('Brother HL (lp4)', Connection.usb('', 'Brother HL')),
               ('Brother HL (lp5)', Connection.usb('', 'Brother HL'))], 1))
    _cn_present[:] = _cn_present[2:]
    try:
        zpl_connection.resolve(_cn_usb); _cn_o = 'returned'
    except zpl_connection.PortProblem as e:
        _cn_o = (e.errno, str(e))
    check("resolve: one that is not plugged in is a PortProblem saying so, "
          "without an [Errno] in front",
          _cn_o == (_cn_errno.ENODEV, "Zebra Technologies ZTC UPS ZT400 "
                    "(serial number 18J165111007) is not connected by USB."),
          _cn_o)
    check("usb_choices: the printer in use stays listed when it is not "
          "plugged in, and is selected",
          zpl_connection.usb_choices(_cn_usb)[0][-1:]
          == [('Zebra Technologies ZTC UPS ZT400 (not connected)', _cn_usb)]
          and zpl_connection.usb_choices(_cn_usb)[1] == 2)
    check("but a USB printer only carried, not in use, is not added",
          len(zpl_connection.usb_choices(
              _cn_usb.as_network('10.0.0.1', 9100))[0]) == 2)
    _cn_detached[:] = [zpl_local.UsbPrinter(
        '', 'Zebra Technologies ZTC UPS ZT400', '18J165111007', '3-1.1.2.1:1.0')]
    try:
        zpl_connection.resolve(_cn_usb); _cn_o = 'returned'
    except zpl_connection.PortProblem as e:
        _cn_o = str(e)
    check("resolve: one plugged in with no node says why, and how to give it "
          "its driver back",
          _cn_o == "Zebra Technologies ZTC UPS ZT400 (serial number "
                   "18J165111007) is plugged in, but has no USB printer "
                   "device: something - usually a print system's driver "
                   "probing it - detached the kernel's usblp driver from it. "
                   "To attach it again, run: echo 3-1.1.2.1:1.0 | sudo tee "
                   "/sys/bus/usb/drivers/usblp/bind", _cn_o)
    check("list_usb and usb_choices: one with no node is listed, saying so",
          zpl_connection.list_usb()[-1] == (_cn_usb, '')
          and zpl_connection.usb_choices(_cn_usb)
          == ([('Brother HL (lp4)', Connection.usb('', 'Brother HL')),
               ('Brother HL (lp5)', Connection.usb('', 'Brother HL')),
               ('Zebra Technologies ZTC UPS ZT400 (no usblp driver)', _cn_usb)],
              2))
    _cn_present[:], _cn_detached[:] = [], []
    check("usb_choices: with none at all, one entry says so and carries None",
          zpl_connection.usb_choices(_cn_net)
          == ([(zpl_connection.NO_USB_PRINTERS, None)], 0))
    check("node_of: the node a USB printer in use has, else None, never "
          "raising", zpl_connection.node_of(_cn_usb) is None
          and zpl_connection.node_of(_cn_net) is None)

    # Every query lets a PortProblem through: its advice is for the user,
    # where any other failure reads as "could not be asked".
    from zplcore import printer_status as _cn_status
    _cn_through = []
    for _cn_name, _cn_query in (
            ('query_printer_fonts', zpl_fonts.query_printer_fonts),
            ('query_resident_fonts', zpl_fonts.query_resident_fonts),
            ('query_printer_dpi', zpl_fonts.query_printer_dpi),
            ('query_printer_graphics', zpl_graphic_store.query_printer_graphics),
            ('query_printer_objects', printer_objects.query_printer_objects),
            ('query_printer_activity', _cn_status.query_printer_activity),
            ('query_printer_specs', _cn_status.query_printer_specs),
            ('current_firmware', zpl_firmware.current_firmware),
            ('missing_printer_fonts', lambda p: workflow.missing_printer_fonts(
                _FontDoc({'E:A.TTF': '/a.ttf'}), p))):
        try:
            _cn_query(_cn_usb)
            _cn_through.append((_cn_name, 'returned'))
        except zpl_connection.PortProblem:
            pass
    check("every printer query lets a USB port problem through rather than "
          "reading it as unreachable", _cn_through == [], _cn_through)
finally:
    zpl_local.list_printers = _cn_real_list

# Dispatch: a network Connection to a socket, a USB one to whichever node its
# serial number has.
_cn_got = []; _cn_port, _cn_th = _fw_listener(_cn_got)
zpl_connection.send(Connection.network('127.0.0.1', _cn_port), b'^XA^XZ', 5)
_cn_th.join(3)
check("connection.send: a network printer gets the payload over TCP",
      b''.join(_cn_got) == b'^XA^XZ', _cn_got)

with tempfile.TemporaryDirectory() as _cn_dir:
    _cn_fifo = Path(_cn_dir) / 'lp7'; os.mkfifo(_cn_fifo)
    zpl_local.list_printers = lambda *a: [
        zpl_local.UsbPrinter(str(_cn_fifo), 'Zebra', '18J165111007')]
    try:
        _cn_got = []; _cn_th = _lp_reader(_cn_fifo, _cn_got)
        zpl_connection.send(_cn_usb, b'^XA^FDusb^FS^XZ', 5)
        _cn_th.join(3)
        check("connection.send: a USB printer gets it down the node its "
              "serial number has", b''.join(_cn_got) == b'^XA^FDusb^FS^XZ',
              _cn_got)

        # usblp refuses a second open with EBUSY; the send waits for it.
        class _CnBusy:
            def __init__(self, refusals):
                self.refusals = refusals
            def __getattr__(self, name):
                return getattr(os, name)
            def open(self, *args, **kwargs):
                if self.refusals:
                    self.refusals -= 1
                    raise OSError(_cn_errno.EBUSY, 'Device or resource busy')
                return os.open(*args, **kwargs)

        zpl_local.os = _CnBusy(2)
        _cn_got = []; _cn_th = _lp_reader(_cn_fifo, _cn_got)
        _cn_t0 = time.monotonic()
        try:
            zpl_connection.send(_cn_usb, b'after', 5)
        finally:
            zpl_local.os = os
        _cn_th.join(3)
        check("a node another process holds is waited for, then sent to",
              b''.join(_cn_got) == b'after'
              and time.monotonic() - _cn_t0 >= 2 * zpl_local.TICK,
              (_cn_got, time.monotonic() - _cn_t0))

        zpl_local.os = _CnBusy(10 ** 6)
        try:
            zpl_connection.send(_cn_usb, b'never', 0.5); _cn_o = 'returned'
        except OSError as e:
            _cn_o = (e.errno, e.strerror)
        finally:
            zpl_local.os = os
        check("one still held after the timeout says it is in use, and by "
              "what, likely",
              _cn_o[0] == _cn_errno.EBUSY
              and _cn_o[1].startswith(f"{_cn_fifo} is in use by another program")
              and 'CUPS' in _cn_o[1], _cn_o)

        zpl_local.os = _CnBusy(10 ** 6)
        _cn_tok = _fw_pio.CancelToken()
        _fw_threading.Timer(0.3, _cn_tok.cancel).start()
        _cn_t0 = time.monotonic()
        try:
            zpl_connection.send(_cn_usb, b'never', 30, cancel=_cn_tok)
            _cn_o = 'returned'
        except _fw_pio.Cancelled:
            _cn_o = 'Cancelled'
        finally:
            zpl_local.os = os
        check("and Cancel ends the wait",
              _cn_o == 'Cancelled' and time.monotonic() - _cn_t0 < 2,
              (_cn_o, time.monotonic() - _cn_t0))
    finally:
        zpl_local.list_printers = _cn_real_list

# A late reply waits on the device for whoever opens it next. Over USB it
# would be read as the start of the next answer, so it is thrown away first.
_cn_master, _cn_slave = _lp_pty.openpty()
_lp_tty.setraw(_cn_slave)
os.write(_cn_master, b'\x02late end of an earlier ^HW listing\x03\r\n')
_cn_heard = []
def _cn_answer():
    _cn_heard.append(os.read(_cn_master, 64))
    os.write(_cn_master, b'\x02ZT410-200dpi,V75.20.21Z,8,4096KB\x03\r\n')
_cn_th = _fw_threading.Thread(target=_cn_answer, daemon=True); _cn_th.start()
zpl_local.list_printers = lambda *a: [
    zpl_local.UsbPrinter(os.ttyname(_cn_slave), 'Zebra', '18J165111007')]
try:
    _cn_reply = zpl_connection.send_command(_cn_usb, '~HI', timeout=2)
finally:
    zpl_local.list_printers = _cn_real_list
_cn_th.join(3)
os.close(_cn_master); os.close(_cn_slave)
check("a reply left over from an earlier request is not read as this one's",
      _cn_heard == [b'~HI\r\n']
      and _cn_reply == '\x02ZT410-200dpi,V75.20.21Z,8,4096KB\x03\r\n',
      (_cn_heard, _cn_reply))
zpl_local.list_detached = _cn_real_detached

_fw_texts = None
for _fw_act in _cw_win.menuBar().actions():
    if _fw_act.text() == "&Printer":
        _fw_texts = [a.text() for a in _fw_act.menu().actions() if not a.isSeparator()]
check("Qt Printer menu: Firmware Update sits between Console and Status",
      _fw_texts is not None and
      _fw_texts[_fw_texts.index("Console…") + 1:_fw_texts.index("Console…") + 3]
      == ["Firmware Update…", "Status…"], _fw_texts)

_lp_real_list, _lp_real_help = zpl_local.list_ports, qt_dialogs.show_help
try:
    zpl_local.list_ports = lambda: [('/dev/usb/lp3', 'Zebra Technologies ZTC UPS ZT400'),
                                    ('/dev/usb/lp4', '')]
    _lp_dlg = qt_dialogs.PrinterFirmwareDialog(
        None, Connection.network('192.168.50.94', 9100))
    _lp_items = [_lp_dlg._connection.itemText(i) for i in range(_lp_dlg._connection.count())]
    check("Qt Firmware Update: the network printer first, then each USB printer",
          _lp_items == ["Network: 192.168.50.94:9100",
                        "USB: /dev/usb/lp3 (Zebra Technologies ZTC UPS ZT400)",
                        "USB: /dev/usb/lp4"]
          and _lp_dlg._local() is None and _lp_dlg._where() == '192.168.50.94:9100',
          _lp_items)
    _lp_dlg._connection.blockSignals(True)
    _lp_dlg._connection.setCurrentIndex(1)
    _lp_dlg._connection.blockSignals(False)
    # Another printer is plugged in ahead of it: Refresh keeps the choice by
    # path, not by its place in the list.
    zpl_local.list_ports = lambda: [('/dev/usb/lp1', ''), ('/dev/usb/lp3', '')]
    _lp_dlg._list_connections()
    check("Qt Firmware Update: listing again keeps the port chosen",
          _lp_dlg._local() == zpl_local.LocalPort('/dev/usb/lp3')
          and _lp_dlg._where() == '/dev/usb/lp3', _lp_dlg._where())

    _lp_helped = []
    qt_dialogs.show_help = lambda parent, topic: _lp_helped.append(topic)
    _lp_hold = _fw_threading.Event()
    _lp_dlg._busy.run(lambda cancel: _lp_hold.wait(3), lambda r, e: None)
    _lp_busy_state = (_lp_dlg._help_btn.isEnabled(), _lp_dlg._refresh_btn.isEnabled(),
                      _lp_dlg._connection.isEnabled())
    _lp_dlg._help_btn.click()
    _lp_hold.set()
    check("Qt Firmware Update: Help opens the firmware-update help page, and "
          "stays usable while a call is out when Refresh and Connection do not",
          _lp_helped == ["firmware-update"]
          and _lp_busy_state == (True, False, False), (_lp_busy_state, len(_lp_helped)))
    _lp_dlg._busy.abandon(); _lp_dlg.deleteLater()
finally:
    zpl_local.list_ports = _lp_real_list
    qt_dialogs.show_help = _lp_real_help

# Help > Contents, and what shows when no viewer could be started. The
# message box is swapped for a subclass in the dialogs module's namespace,
# since a real one would wait forever offscreen.
from zplcore import helpdocs as _hd
_hd_real_launch, _hd_real_box = _hd.launch, qt_dialogs.QMessageBox
_hd_asked, _hd_shown = [], []


class _HdBox(qt_dialogs.QMessageBox):
    def exec_(self):
        _hd_shown.append((self.windowTitle(), self.text(), self.informativeText()))
        return 0


class _HdViewer:
    """A viewer started: poll() gives its exit status, 0 once it handed on."""
    def __init__(self, code):
        self.code = code

    def poll(self):
        return self.code


try:
    qt_dialogs.QMessageBox = _HdBox
    _hd.launch = lambda topic=_hd.CONTENTS, **_kw: (_hd_asked.append(topic),
                                             _hd.Launch(_HdViewer(0), None))[1]
    _hd_win = qt_main.ZPLDesignerWindow()
    _hd_win.help_contents_action.trigger()
    check("Qt Help > Contents opens the contents page, on F1, and shows "
          "nothing of its own when a viewer started",
          _hd_asked == [_hd.CONTENTS] and _hd_shown == []
          and _hd_win.help_contents_action.shortcut().toString() == "F1",
          (_hd_asked, _hd_shown))
    _hd.launch = lambda topic=_hd.CONTENTS, **_kw: _hd.Launch(None, "install yelp")
    qt_dialogs.show_help(_hd_win, "firmware-update")
    check("Qt: with no viewer, Help says so in a message box",
          _hd_shown == [("Help", "No help viewer", "install yelp")], _hd_shown)

    # xdg-open failing at once, with nothing after it in the list
    _hd.launch = lambda topic=_hd.CONTENTS, pages=_hd.PAGES, cache=None, start_after="", **_kw: (
        _hd.Launch(None, f"nothing after {start_after}") if start_after
        else _hd.Launch(_HdViewer(3), None, topic, "xdg-open"))
    del _hd_shown[:]
    import time as _hd_time
    qt_dialogs.show_help(_hd_win, "firmware-update")
    _hd_until = _hd_time.monotonic() + 3
    while not _hd_shown and _hd_time.monotonic() < _hd_until:
        QApplication.processEvents()
        _hd_time.sleep(0.02)
    check("Qt: a viewer that fails at once is caught, and what comes after it "
          "is shown",
          len(_hd_shown) == 1 and _hd_shown[0][2].startswith(
              "xdg-open could not show the help (exit status 3).")
          and _hd_shown[0][2].endswith("nothing after xdg-open"), _hd_shown)

    # Nothing can be started apart from the designer: the help inside it.
    from qtui import helpviewer as _hd_viewer
    _hd_real_here, _hd_here = _hd_viewer.open_here, []
    try:
        _hd_viewer.open_here = _hd_here.append
        _hd.launch = lambda topic=_hd.CONTENTS, **_kw: _hd.Launch(None, None, topic, _hd.HERE)
        del _hd_shown[:]
        qt_dialogs.show_help(_hd_win, "fonts#manager")
        check("Qt: with nothing able to start, the help opens inside the designer, "
              "at the topic, with no message",
              _hd_here == ["fonts#manager"] and _hd_shown == [], (_hd_here, _hd_shown))

        def _hd_refuse(topic):
            raise RuntimeError("no display")
        _hd_viewer.open_here = _hd_refuse
        qt_dialogs.show_help(_hd_win, "fonts#manager")
        check("Qt: if it cannot open there either, Help says why in a message box",
              len(_hd_shown) == 1 and _hd_shown[0][:2] == ("Help", "No help viewer")
              and "inside LinuxZPL either: no display" in _hd_shown[0][2], _hd_shown)

        # the built-in viewer failing at once, and then the help inside
        _hd_viewer.open_here = _hd_here.append
        del _hd_here[:], _hd_shown[:]
        _hd.launch = lambda topic=_hd.CONTENTS, pages=_hd.PAGES, cache=None, start_after="", **_kw: (
            _hd.Launch(None, None, topic, _hd.HERE) if start_after
            else _hd.Launch(_HdViewer(1), None, topic, _hd.BUILTIN))
        qt_dialogs.show_help(_hd_win, "templates#upload")
        _hd_until = _hd_time.monotonic() + 3
        while not _hd_here and _hd_time.monotonic() < _hd_until:
            QApplication.processEvents()
            _hd_time.sleep(0.02)
        check("Qt: the built-in viewer failing at once hands over to the help "
              "inside the designer, at the same section",
              _hd_here == ["templates#upload"] and _hd_shown == [], (_hd_here, _hd_shown))
    finally:
        _hd_viewer.open_here = _hd_real_here
    _hd_win.unsaved_changes = False
    _hd_win.close(); _hd_win.deleteLater()
finally:
    _hd.launch, qt_dialogs.QMessageBox = _hd_real_launch, _hd_real_box

# --- each window's Help: its own page, on a Help button and on F1 -----------
# PySide2 here has no QtTest to press a key, so F1 is checked as the window's
# shortcut and fired as one.
from PySide2.QtWidgets import (QAbstractButton as _WhButton,
                               QShortcut as _WhShortcut)
from zplcore import grid as _wh_grid
_wh_real_help = qt_dialogs.show_help
_wh_asked, _wh_seen = [], {}
_wh_doc = zpl_parser.parse_zpl("^XA^FO10,10^A0N,30,30^FDhi^FS^XZ")[0]


def _wh_press(key, window):
    """Press `window`'s Help button, then its F1, and note what each opened
    and whether the window stayed open."""
    button = window.findChild(_WhButton, "help")
    f1 = [s for s in window.findChildren(_WhShortcut) if s.key().toString() == "F1"]
    del _wh_asked[:]
    if button is not None:
        button.click()
    clicked, still_open = list(_wh_asked), window.isVisible()
    del _wh_asked[:]
    for shortcut in f1:
        shortcut.activated.emit()
    _wh_seen[key] = (clicked, still_open, list(_wh_asked), len(f1))


def _wh_modal(key, open_window, close=lambda window: window.reject()):
    """Run open_window(), which shows a window modally, press its Help while
    it is up, then close it."""
    def act(tries=[0]):
        window = QApplication.activeModalWidget()
        if window is None:
            tries[0] += 1
            if tries[0] < 100:
                QTimer.singleShot(30, act)
            return
        _wh_press(key, window)
        close(window)
    QTimer.singleShot(30, act)
    open_window()


try:
    qt_dialogs.show_help = lambda parent, topic=_hd.CONTENTS: _wh_asked.append(topic)
    _wh_modal("label_settings",
              lambda: qt_dialogs.label_size_dialog(None, _wh_doc, 203))
    _wh_modal("grid_settings",
              lambda: qt_dialogs.grid_settings_dialog(None, _wh_grid.Grid(), 203))
    _wh_modal("crop_image", lambda: qt_dialogs.crop_image_dialog(
        None, Image.new('RGB', (40, 40)), (40.0, 40.0), ImageElement.FULL_CROP))
    _wh_modal("choose_printer", lambda: qt_dialogs.choose_printer_dialog(
        None, Connection.network("10.0.0.1", 9100), 203, "E",
        default=_PW_DEFAULT))
    _wh_modal("print", lambda: qt_dialogs.print_dialog(
        None, _wh_doc, _PW_PRINTER, lambda dialog: None))
    _wh_modal("local_fonts", lambda: qt_dialogs.LocalFontsDialog(None).exec_())

    # The printer windows, opened from a window whose printer is a port on
    # this machine that nothing listens on, so what each asks on opening is
    # refused at once and no real printer is reached.
    import socket as _wh_socket
    _wh_sock = _wh_socket.socket()
    _wh_sock.bind(("127.0.0.1", 0))
    _wh_dead = _wh_sock.getsockname()[1]
    _wh_sock.close()
    _wh_win = qt_main.ZPLDesignerWindow()
    _wh_win.printer_connection = Connection.network("127.0.0.1", _wh_dead)
    _wh_modal("printer_fonts", _wh_win.on_printer_fonts)
    _wh_modal("printer_graphics", _wh_win.on_printer_graphics)
    _wh_modal("printer_objects", _wh_win.on_printer_objects)
    _wh_modal("firmware_update", _wh_win.on_printer_firmware)
    _wh_modal("upload_font_to", lambda: qt_dialogs.font_device_dialog(None, "E"))
    _wh_modal("store_graphic_as", lambda: qt_dialogs.store_graphic_dialog(None))
    _wh_modal("store_object_as",
              lambda: qt_dialogs.store_object_dialog(None, "NOTES", "TXT"))
    _wh_modal("upload_template",
              lambda: qt_dialogs.ask_template_name(None, "E:", "LABEL1"))
    for _wh_key, _wh_open, _wh_attr in (
            ("printer_console", _wh_win.on_printer_console, "printer_console_dialog"),
            ("printer_status", _wh_win.on_printer_status, "printer_status_dialog")):
        _wh_open()
        _wh_dialog = getattr(_wh_win, _wh_attr)
        _wh_press(_wh_key, _wh_dialog)
        _wh_dialog.close()
    _wh_win.unsaved_changes = False
    _wh_win.close(); _wh_win.deleteLater()

    # The two questions: Help leaves each up, and the answer then given is
    # the one returned.
    _wh_answers = []

    def _wh_answer(text):
        def close(box):
            next(b for b in box.buttons() if b.text() == text).click()
        return close

    _wh_modal("dpi_rescale", lambda: _wh_answers.append(_real_ask_dpi_rescale(
        None, 203, 300, False, 4.0, 6.0)), close=_wh_answer("Keep Dots"))
    _wh_modal("font_problem", lambda: _wh_answers.append(qt_dialogs.ask_font_problem(
        None, "The printer lacks a font.", "FOO.TTF", {"FOO.TTF": "/tmp/foo.ttf"})),
        close=_wh_answer("Upload & Print"))
    check("Qt: after Help, each question still gives the answer clicked",
          _wh_answers == ["keep", "upload"], _wh_answers)

    # The Properties panel's Help: the selected element's page, on its
    # button and on F1 with the focus in the panel; F1 elsewhere is still
    # the contents.
    _wp_win = qt_main.ZPLDesignerWindow()
    _wp_win.resize(1200, 900)
    _wp_win.show()
    _wp_win.activateWindow()
    QApplication.processEvents()
    _wp_panel = _wp_win.properties
    _wp_help = _wp_panel.findChild(_WhButton, "help")
    _wp_win.document.add_barcode_element()
    _wp_panel.request()
    QApplication.processEvents()
    del _wh_asked[:]
    _wp_help.click()
    _wp_clicked = list(_wh_asked)
    del _wh_asked[:]
    # The focus in one of its rows, as a click there puts it
    next(w for w in _wp_panel.findChildren(qt_dialogs.QLineEdit)
         if w.isVisible()).setFocus()
    QApplication.processEvents()
    _wp_in_panel = _wp_panel.has_focus_within()

    def _wp_press_f1():
        """F1 as the keyboard gives it to the focused widget: Qt offers a
        key that is not the platform's own to the shortcuts first."""
        from PySide2.QtGui import QKeyEvent
        QApplication.sendEvent(QApplication.focusWidget(),
                               QKeyEvent(QEvent.KeyPress, Qt.Key_F1, Qt.NoModifier))
        QApplication.processEvents()

    _wp_press_f1()
    _wp_f1_panel = list(_wh_asked)
    del _wh_asked[:]
    # Help > Contents from the menu, the focus still in the panel
    _wp_win.help_contents_action.trigger()
    _wp_menu_panel = list(_wh_asked)
    del _wh_asked[:]
    _wp_win.canvas.setFocus()
    QApplication.processEvents()
    _wp_press_f1()
    _wp_f1_canvas = list(_wh_asked)
    del _wh_asked[:]
    _wp_win.document.clear_selection()
    _wp_help.click()
    _wp_none = list(_wh_asked)
    check("Qt: the panel's Help opens the selected element's page, and so "
          "does F1 in the panel; F1 on the canvas opens the contents; with "
          "nothing selected Help opens the panel's own page",
          _wp_help is not None and not _wp_help.toolTip()
          and _wp_clicked == ["barcode"] and _wp_in_panel
          and _wp_f1_panel == ["barcode"] and _wp_f1_canvas == [_hd.CONTENTS]
          and _wp_none == [_hd.PANEL],
          (_wp_clicked, _wp_in_panel, _wp_f1_panel, _wp_f1_canvas, _wp_none))
    check("Qt: Help > Contents opens the contents even with the focus in the "
          "panel, where F1 opens the panel's page",
          _wp_menu_panel == [_hd.CONTENTS], _wp_menu_panel)
    _wp_win.unsaved_changes = False
    _wp_win.close(); _wp_win.deleteLater()
finally:
    qt_dialogs.show_help = _wh_real_help

# No Yelp, and no program may be started, as AppArmor can have it: Label
# Settings' Help and F1 open the help inside the designer at that window's
# section, as the transient of the modal window, which leaves it usable.
from qtui import helpviewer as _ih_viewer
_ih_real = (_hd.shutil.which, _hd._start, _hd._viewer, _hd._here, _ih_viewer._here)
_ih_seen = {}
# _wh_modal notes what it saw under the window's key, which the table's own
# check below reads: what it noted there with Help stood in for is kept.
_ih_noted = _wh_seen.get("label_settings")


def _ih_look(window):
    here = _ih_viewer._here
    _ih_seen["help"] = (here is not None and here.isVisible()
                        and here.history.current.topic)
    _ih_seen["transient"] = (here is not None and here.windowHandle().transientParent()
                             == window.windowHandle())
    _ih_seen["one"] = here is not None and QApplication.topLevelWidgets().count(here) == 1
    window.reject()


try:
    _hd.shutil.which = lambda name: None
    _hd._start = lambda argv, stdin=None: None  # Popen refused, as _start sees it
    _hd._viewer, _hd._here, _ih_viewer._here = None, False, None
    _wh_modal("label_settings", lambda: qt_dialogs.label_size_dialog(None, _wh_doc, 203),
              close=_ih_look)
    _ih_win = qt_main.ZPLDesignerWindow()
    _ih_win.help_contents_action.trigger()
    check("Qt: with no Yelp and nothing able to start, Label Settings' Help and F1 "
          "open the help inside the designer, at its section, usable while the "
          "window is up",
          _ih_seen.get("help") == "resolution#label-size" and _ih_seen.get("transient")
          and _ih_seen.get("one") and _hd._here, _ih_seen)
    check("Qt: and Help > Contents then goes to the same window",
          _ih_viewer._here is not None and _ih_viewer._here.isVisible()
          and _ih_viewer._here.history.current.topic == _hd.CONTENTS)
    _ih_win.unsaved_changes = False
    _ih_win.close(); _ih_win.deleteLater()
finally:
    if _ih_viewer._here is not None and _ih_viewer._here is not _ih_real[4]:
        _ih_viewer._here.close()
        _ih_viewer._here.deleteLater()
    (_hd.shutil.which, _hd._start, _hd._viewer, _hd._here, _ih_viewer._here) = _ih_real
    _wh_seen["label_settings"] = _ih_noted

# Upload Template asks again, saying why, for a name the printer won't take,
# and gives the name upper-cased.
_wh_answers = iter(["bad name", "label2"])
_wh_problems = []


def _wh_fill(window):
    labels = [w.text() for w in window.findChildren(qt_dialogs.QLabel)]
    _wh_problems.append([t for t in labels if not t.startswith("Name in")])
    window.findChild(qt_dialogs.QLineEdit, "template_name").setText(next(_wh_answers))
    window.accept()


def _wh_drive(times):
    """Answer the next `times` windows that open modally with _wh_fill."""
    def act():
        window = QApplication.activeModalWidget()
        if window is None:
            QTimer.singleShot(30, act)
            return
        _wh_fill(window)
        if times[0] > 1:
            times[0] -= 1
            QTimer.singleShot(30, act)
    QTimer.singleShot(30, act)


_wh_drive([2])
_wh_named = qt_dialogs.ask_template_name(None, "E:", "LABEL1")
check("Qt Upload Template asks again for a name the printer won't take, "
      "saying why, and gives the next one upper-cased",
      _wh_named == "LABEL2" and _wh_problems[0] == []
      and _wh_problems[1] == [workflow.template_name_problem("BAD NAME")],
      (_wh_named, _wh_problems))

for _wh_key, _wh_topic in sorted(_hd.WINDOW_HELP.items()):
    check(f"Qt {_wh_key}: Help opens {_wh_topic} and leaves the window open, "
          f"and so does F1",
          _wh_seen.get(_wh_key) == ([_wh_topic], True, [_wh_topic], 1),
          _wh_seen.get(_wh_key))
check("Qt: every window in the Help table was opened and tried",
      set(_wh_seen) == set(_hd.WINDOW_HELP), sorted(set(_hd.WINDOW_HELP) ^ set(_wh_seen)))

# Uploading a template to the printer's flash or RAM.
_td = zpl_parser.parse_zpl("^XA^DFR:OLD.GRF^FS^FO10,10^A0N,30,30^FDhi^FS^XZ")[0]
_flash = workflow.build_template_upload(_td, 'E', 'LABEL1')
_ram = workflow.build_template_upload(_td, 'R', 'LABEL1')
check("template upload stores to flash with ^DFE:", '^DFE:LABEL1.ZPL^FS' in _flash, _flash)
check("template upload stores to RAM with ^DFR:", '^DFR:LABEL1.ZPL^FS' in _ram, _ram)
check("template upload replaces the document's own ^DF", 'OLD' not in _flash, _flash)
check("template upload leaves the document alone", _td.stored_format == 'R:OLD.GRF')
check("^DF comes straight after ^XA", _flash.startswith('^XA\n^DFE:'), _flash[:20])
check("a template name is 1-16 alphanumerics",
      workflow.template_name_problem('') and workflow.template_name_problem('A B')
      and workflow.template_name_problem('A' * 17)
      and workflow.template_name_problem('AB12') is None)
try:
    workflow.build_template_upload(_td, 'E', 'a/b')
    _refused = False
except ValueError:
    _refused = True
check("a bad name is refused", _refused)
check("default name comes from the ^DF", workflow.default_template_name(_td) == 'OLD')
_td.stored_format = None
check("default name falls back to the file stem",
      workflow.default_template_name(_td, '/x/my-label 2.zpl') == 'mylabel2')
check("default name falls back to TEMPLATE", workflow.default_template_name(_td) == 'TEMPLATE')

# CONTRIBUTING rule 4: no module in zplcore may import a GUI toolkit. Checked
# by reading the source, since this suite imports PySide2 itself for other
# reasons and so sys.modules proves nothing.
_status_src = (Path(__file__).resolve().parent.parent
               / 'zplcore' / 'printer_status.py').read_text()
check("printer_status.py names no GUI toolkit",
      not any(t in _status_src for t in
              ('PySide2', 'import gi', 'from gi.', 'PyQt5', 'tkinter')))

# --- the Properties panel's rows: the header, and what a selection shares ---

from zplcore import properties as zpl_props
from zplcore.model import StoredGraphicElement as _PStored

def _pkeys(elements):
    return [prop.key for prop in zpl_props.shared_properties(elements)]

_pd = Document(812, 1218)
_pf1 = _pd.add_frame_element()
_pf2 = _pd.add_frame_element()
_pcircle = _pd.add_circle_element()
_ptext = _pd.add_text_element("one")
_pserial = _pd.add_serial_element("0001")
check("shared rows: two frames share every frame row",
      _pkeys([_pf1, _pf2]) == ['width', 'height', 'thickness', 'colour',
                               'rounding', 'reverse_print'], _pkeys([_pf1, _pf2]))
check("shared rows: a frame and a circle share only what both have",
      _pkeys([_pf1, _pcircle]) == ['thickness', 'colour', 'reverse_print'],
      _pkeys([_pf1, _pcircle]))
check("shared rows: a frame and a text share Reverse alone",
      _pkeys([_pf1, _ptext]) == ['reverse_print'], _pkeys([_pf1, _ptext]))
check("shared rows: plain and serial text share the font, its lock and its turn",
      _pkeys([_ptext, _pserial]) == ['font_height', 'font_width', 'ratio_locked',
                                     'orientation', 'reverse_print'],
      _pkeys([_ptext, _pserial]))
check("shared rows: a stored graphic has no Reverse, so it shares nothing",
      _pkeys([_pf1, _PStored()]) == [], _pkeys([_pf1, _PStored()]))
_pqr = BarcodeElement(symbology='qr')
_paztec = BarcodeElement(symbology='aztec')
_p128 = BarcodeElement(symbology='code128')
_pmaxi = BarcodeElement(symbology='maxicode')
check("shared rows: a QR code has no bar height to share with a Code 128",
      _pkeys([_pqr, _p128]) == ['module_width', 'reverse_print'],
      _pkeys([_pqr, _p128]))
check("shared rows: a MaxiCode has neither module width nor orientation",
      _pkeys([_pmaxi, _p128]) == ['reverse_print'], _pkeys([_pmaxi, _p128]))
_pmodule = zpl_props.find('module_width')
check("module width takes the barcodes' own name when they agree on one",
      (_pmodule.title([_pqr, _paztec]), _pmodule.title([_pqr, _p128]))
      == ("Magnification:", "Module Width:"))
check("the header is X, Y and Print This Element, and nothing for no selection",
      [p.key for p in zpl_props.header_properties([_ptext])]
      == ['x', 'y', 'print_enabled'] and zpl_props.header_properties([]) == ())

_pthick = zpl_props.find('thickness')
_pf1.thickness, _pf2.thickness = 2, 4
check("a value the elements disagree on is MIXED, one they share is itself",
      _pthick.value(_pd, [_pf1, _pf2]) is zpl_props.MIXED
      and zpl_props.find('colour').value(_pd, [_pf1, _pf2]) == 'B')
_pf2.print_enabled = False
check("Print This Element is MIXED when only some print",
      zpl_props.PRINT.value(_pd, [_pf1, _pf2]) is zpl_props.MIXED)
zpl_props.PRINT.write(_pd, [_pf1, _pf2], True)
check("...and writing it prints them all", _pf1.print_enabled and _pf2.print_enabled)

_poval = EllipseElement(0, 0, 30, 20, 2)
check("a shared range is the narrowest: a 30x20 ellipse holds the frame's "
      "thickness to 10", _pthick.limits(_pd, [_pf1, _poval]) == (1, 10),
      _pthick.limits(_pd, [_pf1, _poval]))
check("...and the shared width is the narrower of ^GB's 1-32000 and ^GE's 3-4095",
      zpl_props.find('width').limits(_pd, [_pf1, _poval]) == (3, 4095),
      zpl_props.find('width').limits(_pd, [_pf1, _poval]))
_pthick.write(_pd, [_pf1, _pf2], 3)
check("writing a shared value writes it to every element",
      (_pf1.thickness, _pf2.thickness) == (3, 3))
_pf1.thickness = 40
zpl_props.find('width').write(_pd, [_pf1], 20)
check("narrowing a frame holds its border under the new half-side, as its "
      "editor does", (_pf1.width, _pf1.thickness) == (20, 10),
      (_pf1.width, _pf1.thickness))
_pcircle.thickness = 70
zpl_props.find('diameter').write(_pd, [_pcircle], 40)
check("a new diameter is the circle's box too, and holds its border",
      (_pcircle.width, _pcircle.height, _pcircle.thickness) == (40, 40, 20),
      (_pcircle.width, _pcircle.height, _pcircle.thickness))

zpl_props.find('font_height').write(_pd, [_ptext, _pserial], 60)
_pfresh = _pd.add_text_element("one")
_pfresh.font_height = 60
_pd.sync_text_width(_pfresh)
check("a shared font height re-measures each text box, as Edit Text does",
      (_ptext.font_height, _pserial.font_height) == (60, 60)
      and (_ptext.width, _ptext.height) == (_pfresh.width, _pfresh.height),
      ((_ptext.width, _ptext.height), (_pfresh.width, _pfresh.height)))
_pwide = (_ptext.width, _ptext.height)
zpl_props.find('orientation').write(_pd, [_ptext], 'R')
check("a shared turn swaps a text box's sides",
      (_ptext.width, _ptext.height) == (_pwide[1], _pwide[0]),
      ((_ptext.width, _ptext.height), _pwide))

# Lock Ratio for several text fields at once
_plk = Document(812, 1218)
_plk_a, _plk_b = _plk.add_text_element("a"), _plk.add_text_element("b")
for _plk_el in (_plk_a, _plk_b):
    _plk_el.font_code, _plk_el.font_height, _plk_el.font_width = '0', 40, 20
_plk_a.ratio_locked = True
_plk_lock = zpl_props.find('ratio_locked')
check("Lock Ratio is MIXED where only some are locked",
      _plk_lock.value(_plk, [_plk_a, _plk_b]) is zpl_props.MIXED)
_plk_lock.write(_plk, [_plk_a, _plk_b], True)
check("and writing it locks them all, each at its height's own width",
      (_plk_a.ratio_locked, _plk_b.ratio_locked) == (True, True)
      and (_plk_b.font_height, _plk_b.font_width) == (40, 40))
zpl_props.find('font_width').write(_plk, [_plk_a, _plk_b], 30)
check("a shared Font Width moves a locked field's height with it",
      [(e.font_height, e.font_width) for e in (_plk_a, _plk_b)]
      == [(30, 30), (30, 30)],
      [(e.font_height, e.font_width) for e in (_plk_a, _plk_b)])
_plk_lock.write(_plk, [_plk_b], False)
zpl_props.find('font_width').write(_plk, [_plk_a, _plk_b], 50)
check("and leaves an unlocked one's height alone",
      [(e.font_height, e.font_width) for e in (_plk_a, _plk_b)]
      == [(50, 50), (30, 50)],
      [(e.font_height, e.font_width) for e in (_plk_a, _plk_b)])
zpl_props.find('font_height').write(_plk, [_plk_a, _plk_b], 60)
check("a shared Font Height takes a locked field's width along",
      [(e.font_height, e.font_width) for e in (_plk_a, _plk_b)]
      == [(60, 60), (60, 50)],
      [(e.font_height, e.font_width) for e in (_plk_a, _plk_b)])

# X and Y move the selection as one box, by the move a drag makes.
_pg = Document(812, 1218)
_pa, _pb = _pg.add_frame_element(), _pg.add_frame_element()
_pa.x, _pa.y, _pb.x, _pb.y = 100, 100, 300, 250
_pg.select_many([_pa, _pb])
_pg.group_selected()
_pgroup = list(_pg.selection)
check("X and Y read the selection's box",
      (zpl_props.X.value(_pg, _pgroup), zpl_props.Y.value(_pg, _pgroup)) == (100, 100))
_pbox = geometry.selection_bounds(_pgroup)
check("X's range keeps the whole box on the label",
      zpl_props.X.limits(_pg, _pgroup) == (0, 812 - _pbox[2]),
      zpl_props.X.limits(_pg, _pgroup))
zpl_props.X.write(_pg, _pgroup, 130)
zpl_props.Y.write(_pg, _pgroup, 90)
check("writing X and Y moves the group as one, keeping its shape",
      [(e.x, e.y) for e in (_pa, _pb)] == [(130, 90), (330, 240)],
      [(e.x, e.y) for e in (_pa, _pb)])
_pdrag = Document(812, 1218)
_pc, _pe = _pdrag.add_frame_element(), _pdrag.add_frame_element()
(_pc.x, _pc.y), (_pe.x, _pe.y) = (_pa.x, _pa.y), (_pb.x, _pb.y)
geometry.move_selection(_pdrag, [_pc, _pe], 5000, 0)
zpl_props.X.write(_pg, _pgroup, 5000)
check("an X past the edge stops where a drag would",
      [(e.x, e.y) for e in (_pa, _pb)] == [(e.x, e.y) for e in (_pc, _pe)],
      ([(e.x, e.y) for e in (_pa, _pb)], [(e.x, e.y) for e in (_pc, _pe)]))

_props_src = (Path(__file__).resolve().parent.parent
              / 'zplcore' / 'properties.py').read_text()
check("properties.py names no GUI toolkit",
      not any(t in _props_src for t in
              ('PySide2', 'import gi', 'from gi.', 'PyQt5', 'tkinter')))

# --- the Print window's settings: print_settings ---------------------------
# Everything the Print window edits that is saved with the label: ^PQ, ^PO,
# ^PM, ^LR, ^CV and the five printer set-up commands, which the document
# carries verbatim. Opening the window and accepting it unchanged must never
# rewrite a label, so a value left alone keeps its spelling.

from zplcore import print_settings as zpl_ps
from zplcore.print_settings import AsWritten, PrintSettings

def _ps_doc(header):
    return zpl_parser.parse_zpl(
        "^XA" + header + "^FO1,1^A0N,9,9^FDx^FS^XZ")[0]

def _ps_media(doc):
    return list(doc.media_settings.items())

_ps_full = _ps_doc("^PRC,D,A^MD8.30^MMP,Y^MNM,30^MTD^PQ50,10,1,Y,N"
                   "^POI^PMY^LRY^CVY")
_ps_read = PrintSettings.read(_ps_full)
check("print settings: read gives every value a row shows",
      _ps_read == PrintSettings(
          quantity=50, pause_count=10, replicates=1, override_pause=True,
          cut_on_error=False, invert=True, mirror=True, reverse=True,
          code_validation=True, darkness=8.3, print_speed=4, slew_speed=6,
          backfeed_speed=2, print_mode='P', prepeel=True,
          media_tracking='M', mark_offset=30, media_type='D'), _ps_read)
_ps_before = _ps_full.to_zpl()
check("applied unchanged, nothing changes and nothing is reported",
      not _ps_read.copy().apply(_ps_full)
      and _ps_full.to_zpl() == _ps_before)
check("and the letters and the trailing zero are still as the file spelled "
      "them", _ps_media(_ps_full)
      == [('^PR', 'C,D,A'), ('^MD', '8.30'), ('^MM', 'P,Y'),
          ('^MN', 'M,30'), ('^MT', 'D')], _ps_media(_ps_full))

_ps_none = _ps_doc("")
check("a label with none of them reads as the printer's setting throughout",
      PrintSettings.read(_ps_none) == PrintSettings(),
      PrintSettings.read(_ps_none))
check("and applied unchanged writes none",
      not PrintSettings.read(_ps_none).apply(_ps_none)
      and _ps_none.media_settings == {})

# One row changed rewrites that command alone, canonically.
_ps_dark = _ps_doc("^PRC,D,A^MD8.30^MTD")
_ps_set = PrintSettings.read(_ps_dark)
_ps_set.darkness = -12.5
check("a changed darkness is reported as a change",
      _ps_set.apply(_ps_dark))
check("and rewrites ^MD alone, in its place",
      _ps_media(_ps_dark) == [('^PR', 'C,D,A'), ('^MD', '-12.5'),
                              ('^MT', 'D')], _ps_media(_ps_dark))
_ps_set.darkness = 10.0
_ps_set.apply(_ps_dark)
check("a whole darkness is written without a decimal",
      _ps_dark.media_settings['^MD'] == '10', _ps_dark.media_settings)
_ps_set.print_speed = 6
_ps_set.apply(_ps_dark)
check("a changed speed is written as its number, slew and backfeed with it",
      _ps_dark.media_settings['^PR'] == '6,6,2', _ps_dark.media_settings)
_ps_set.darkness = None
_ps_set.apply(_ps_dark)
check("the printer's setting takes the command out",
      _ps_media(_ps_dark) == [('^PR', '6,6,2'), ('^MT', 'D')],
      _ps_media(_ps_dark))

# New ones join in the parser's order, after those already carried.
_ps_new = _ps_doc("^MTT")
_ps_add = PrintSettings.read(_ps_new)
(_ps_add.media_type, _ps_add.print_mode, _ps_add.darkness,
 _ps_add.print_speed, _ps_add.media_tracking) = ('D', 'C', 3.0, 2, 'N')
_ps_add.apply(_ps_new)
check("added commands follow those carried, in ^PR ^MD ^MM ^MN order",
      _ps_media(_ps_new) == [('^MT', 'D'), ('^PR', '2'), ('^MD', '3'),
                             ('^MM', 'C'), ('^MN', 'N')], _ps_media(_ps_new))
check("and print as they save, on the explicit path too",
      [l for l in _ps_new.to_zpl(explicit_flips=True).split('\n')
       if l[:3] in zpl_parser.MEDIA_SETTINGS]
      == ['^MTD', '^PR2', '^MD3', '^MMC', '^MNN'])

# ^PR is a chain: slew only after print speed, backfeed only after slew.
_ps_chain = PrintSettings(print_speed=4, slew_speed=None, backfeed_speed=2)
_ps_cdoc = _ps_doc("")
_ps_chain.apply(_ps_cdoc)
check("a backfeed with no slew before it is not written - no ^PR4,,2",
      _ps_cdoc.media_settings == {'^PR': '4'}, _ps_cdoc.media_settings)
_ps_chain2 = PrintSettings(print_speed=None, slew_speed=6)
_ps_cdoc2 = _ps_doc("")
_ps_chain2.apply(_ps_cdoc2)
check("and a slew with no print speed writes no ^PR at all",
      _ps_cdoc2.media_settings == {}, _ps_cdoc2.media_settings)
_ps_gap = _ps_doc("^PR4,,2")
check("a file's own ^PR4,,2 reads as written and survives unchanged",
      PrintSettings.read(_ps_gap).backfeed_speed == 2
      and not PrintSettings.read(_ps_gap).apply(_ps_gap)
      and _ps_gap.media_settings == {'^PR': '4,,2'})
check("slew and backfeed are not offered 1 in/s, print speed is",
      zpl_ps.PRINT_SPEEDS[0] == 1 and zpl_ps.FEED_SPEEDS[0] == 2
      and PrintSettings.read(_ps_doc("^PR1,1")).slew_speed == AsWritten('1'))
check("a speed is labelled with its letter where it has one",
      zpl_ps.speed_label(4) == '4 in/s (C)' and zpl_ps.speed_label(5) == '5 in/s')

# What no row offers is kept as written until its row is changed.
_ps_odd = _ps_doc("^PR15,Z^MD8.25^MMU^MNX,9999^MTQ")
_ps_oread = PrintSettings.read(_ps_odd)
check("values no row offers come back as written",
      (_ps_oread.print_speed, _ps_oread.slew_speed, _ps_oread.darkness,
       _ps_oread.print_mode, _ps_oread.media_tracking,
       _ps_oread.mark_offset, _ps_oread.media_type)
      == (AsWritten('15'), AsWritten('Z'), AsWritten('8.25'),
          AsWritten('U'), AsWritten('X'), AsWritten('9999'),
          AsWritten('Q')), _ps_oread)
check("and applied unchanged, stay exactly as the file had them",
      not _ps_oread.copy().apply(_ps_odd)
      and _ps_media(_ps_odd) == [('^PR', '15,Z'), ('^MD', '8.25'),
                                 ('^MM', 'U'), ('^MN', 'X,9999'),
                                 ('^MT', 'Q')], _ps_media(_ps_odd))
_ps_oread.slew_speed = 6
_ps_oread.apply(_ps_odd)
check("a row changed beside one as written writes the other back as it was",
      _ps_odd.media_settings['^PR'] == '15,6', _ps_odd.media_settings)
check("darkness out of range, or with two decimals, is as written",
      PrintSettings.read(_ps_doc("^MD31")).darkness == AsWritten('31')
      and PrintSettings.read(_ps_doc("^MD-30")).darkness == -30.0)
check("a row offers the printer's setting first, then the carried value",
      zpl_ps.choices(zpl_ps.MEDIA_TYPES, AsWritten('Q'))[:3]
      == [(zpl_ps.PRINTER_SETTING, None), ("As written: Q", AsWritten('Q')),
          ('Thermal transfer (T)', 'T')])
check("and offers no as-written choice for a value it already lists",
      zpl_ps.choices(zpl_ps.MEDIA_TYPES, 'T')[1] == ('Thermal transfer (T)', 'T'))
check("reserved print modes L and U are not offered",
      not {'L', 'U'} & {code for _, code in zpl_ps.PRINT_MODES})

# Prepeel rides on the print mode, the mark offset on mark sensing.
_ps_mm = PrintSettings(print_mode=None, prepeel=True)
_ps_mmdoc = _ps_doc("")
check("prepeel with no print mode writes nothing and changes nothing",
      not _ps_mm.apply(_ps_mmdoc) and _ps_mmdoc.media_settings == {})
_ps_mn = _ps_doc("^MNM,30")
_ps_mnset = PrintSettings.read(_ps_mn)
_ps_mnset.media_tracking = 'W'
_ps_mnset.apply(_ps_mn)
check("leaving mark sensing drops the offset, which only it reads",
      _ps_mn.media_settings == {'^MN': 'W'}, _ps_mn.media_settings)
_ps_mnset.media_tracking = 'M'
_ps_mnset.mark_offset = 0
_ps_mnset.apply(_ps_mn)
check("and an offset of 0, the default, is not spelled",
      _ps_mn.media_settings == {'^MN': 'M'}, _ps_mn.media_settings)

# ^PQ, ^CV and the three flips.
_ps_pq = _ps_doc("^LH30,40")
_ps_pqset = PrintSettings.read(_ps_pq)
(_ps_pqset.quantity, _ps_pqset.pause_count, _ps_pqset.replicates,
 _ps_pqset.override_pause, _ps_pqset.cut_on_error) = (5, 2, 1, True, False)
_ps_pqset.code_validation = True
_ps_pqset.invert = True
_ps_old_transform = _ps_pq.transform
check("^PQ, ^CV and a flip changed are a change", _ps_pqset.apply(_ps_pq))
check("^PQ is written with all five", '^PQ5,2,1,Y,N' in _ps_pq.to_zpl())
check("^CV with it", '^CVY' in _ps_pq.to_zpl())
check("a flip replaces the transform rather than editing the one an undo "
      "snapshot may hold", _ps_pq.transform is not _ps_old_transform
      and not _ps_old_transform.invert and _ps_pq.transform.invert)
check("and keeps Label Settings' home", _ps_pq.transform.home == (30, 40),
      _ps_pq.transform.home)
_ps_plain = _ps_doc("")
_ps_plain_transform = _ps_plain.transform
PrintSettings.read(_ps_plain).apply(_ps_plain)
check("no flip changed leaves the transform object alone",
      _ps_plain.transform is _ps_plain_transform)
_ps_explicit = _ps_plain.to_zpl(explicit_flips=True).split('\n')
check("the print path still states ^PON ^PMN ^LRN ^CVN, and no set-up",
      all(c in _ps_explicit for c in ('^PON', '^PMN', '^LRN', '^CVN'))
      and not any(l[:3] in zpl_parser.MEDIA_SETTINGS for l in _ps_explicit),
      _ps_explicit)

# Undo: the snapshot now holds what the window edits.
_ps_undo = _ps_doc("^MD5^PQ3")
_ps_snap = _ps_undo.snapshot()
_ps_uset = PrintSettings.read(_ps_undo)
(_ps_uset.darkness, _ps_uset.pause_count, _ps_uset.code_validation,
 _ps_uset.cut_on_error, _ps_uset.print_mode) = (-4.0, 7, True, False, 'T')
_ps_uset.apply(_ps_undo)
_ps_after = _ps_undo.snapshot()
_ps_undo.restore(_ps_snap)
check("undo brings back the media settings, ^PQ's options and ^CV",
      (_ps_media(_ps_undo), _ps_undo.print_quantity,
       _ps_undo.print_pause_count, _ps_undo.code_validation,
       _ps_undo.print_cut_on_error)
      == ([('^MD', '5')], 3, 0, False, True),
      (_ps_media(_ps_undo), _ps_undo.print_pause_count))
_ps_undo.restore(_ps_after)
check("and redo puts them back",
      PrintSettings.read(_ps_undo) == _ps_uset, PrintSettings.read(_ps_undo))
_ps_undo.media_settings['^MD'] = '9'
check("the snapshot's media settings are a copy no later edit reaches",
      _ps_after[-1]['^MD'] == '-4', _ps_after[-1])

_ps_src = (Path(__file__).resolve().parent.parent
           / 'zplcore' / 'print_settings.py').read_text()
check("print_settings.py names no GUI toolkit",
      not any(t in _ps_src for t in
              ('PySide2', 'import gi', 'from gi.', 'PyQt5', 'tkinter')))

# --- the grid: zplcore/grid.py ------------------------------------------------
from zplcore import grid as zpl_grid

_g = zpl_grid.Grid()
check("a new grid is a tenth of an inch, a major line every ten, everything off",
      (_g.unit, _g.spacing, _g.major_every) == ('in', 0.1, 10)
      and not any(getattr(_g, f) for f in zpl_grid.FLAGS), _g)
check("a physical spacing follows the resolution",
      [round(_g.spacing_dots(d), 2) for d in (203, 300, 600)] == [20.3, 30.0, 60.0])
check("millimetres too",
      round(zpl_grid.Grid('mm', 1).spacing_dots(203), 3) == 7.992
      and round(zpl_grid.Grid('mm', 1).spacing_dots(300), 3) == 11.811)
check("a dot spacing is the same at every resolution",
      {zpl_grid.Grid('dots', 25).spacing_dots(d) for d in (203, 300, 600)} == {25.0})
check("and no spacing comes out under one dot",
      zpl_grid.Grid('mm', 0.1).spacing_dots(152) == 1.0)

# Line k is k spacings rounded, not k rounded spacings, so a 1 mm grid at
# 203 dpi (7.99 dots) is still on the millimetre at the end of a 25 in label.
_mm = zpl_grid.Grid('mm', 1)
check("a 1 mm grid at 203 dpi does not drift over 25 inches",
      all(abs(_mm.line_at(k, 203) - k * 203 / 25.4) <= 0.5 for k in range(636)),
      _mm.line_at(635, 203))
check("snapping goes to the nearest line",
      [_g.snap_value(v, 203) for v in (0, 9, 11, 30, 31, 52, 4999)]
      == [0, 0, 20, 20, 41, 61, 4994])
check("a tie goes to the higher line",
      zpl_grid.Grid('dots', 10).snap_value(15, 203) == 20)
check("snapping lands on a line the grid draws",
      all(_mm.snap_value(v, 203) in {_mm.line_at(k, 203) for k in range(30)}
          for v in range(0, 200)))

# Thinning: minor lines go when under 5 px apart, then the major ones.
_lines = _g.lines(0, 812, 1.0, 203)
check("at 1:1 every line across a 4 in label is drawn, ends included",
      len(_lines) == 41 and _lines[0] == (0, True) and _lines[-1] == (812, True)
      and [p for p, major in _lines if major] == [0, 203, 406, 609, 812], _lines[:3])
check("zoomed out, the minor lines go and the major ones stay",
      _g.lines(0, 812, 0.2, 203) == [(0, True), (203, True), (406, True),
                                     (609, True), (812, True)])
check("and further out the major lines go too",
      _g.lines(0, 812, 0.02, 203) == [])
check("only the lines inside the range asked for",
      _g.lines(100, 200, 1.0, 203) == [(102, False), (122, False), (142, False),
                                       (162, False), (183, False)],
      _g.lines(100, 200, 1.0, 203))

check("switching unit keeps the grid's size",
      zpl_grid.convert_spacing(0.1, 'in', 'mm', 203) == 2.54
      and zpl_grid.convert_spacing(0.1, 'in', 'dots', 203) == 20
      and zpl_grid.convert_spacing(20, 'dots', 'in', 300) == 0.067)
check("as far as the new unit's range allows",
      zpl_grid.convert_spacing(400, 'dots', 'in', 100) == 2.0
      and zpl_grid.convert_spacing(0.1, 'mm', 'dots', 203) == 1)
check("the dialog's hint gives a physical spacing in dots, and dots in inches",
      zpl_grid.spacing_hint('in', 0.1, 203) == '20.3 dots at 203 dpi'
      and zpl_grid.spacing_hint('mm', 1, 203) == '7.99 dots at 203 dpi'
      and zpl_grid.spacing_hint('dots', 30, 300) == '0.1 in at 300 dpi')

# [grid] in settings.ini
_gdir = Path(tempfile.mkdtemp())
_gini = _gdir / 'settings.ini'
_gini.write_text("[recent]\nfile1 = /t/100%% off.zpl\n\n[label]\nwidth_in = 4.00\n")
check("no [grid] section is the defaults", zpl_grid.load_grid([_gini]) == zpl_grid.Grid())
_gsaved = zpl_grid.Grid('mm', 2.5, 4, shown=True, rulers=True)
check("a grid is written", zpl_grid.save_grid([_gini], _gsaved))
check("and read back as it was", zpl_grid.load_grid([_gini]) == _gsaved,
      zpl_grid.load_grid([_gini]))
check("leaving the other sections as they were",
      _wf.load_recent([_gini]) == ['/t/100% off.zpl']
      and 'width_in = 4.00' in _gini.read_text())
check("a write falls through to the next file when the first cannot be written",
      zpl_grid.save_grid([Path('/proc/nope/settings.ini'), _gini], zpl_grid.Grid())
      and zpl_grid.load_grid([_gini]) == zpl_grid.Grid())

def _grid_from(text):
    _gini.write_text("[grid]\n" + text)
    return zpl_grid.load_grid([_gini])

_gbad = _grid_from("unit = mm\nspacing = 900\nmajor_every = many\n"
                   "shown = perhaps\nsnap = yes\n")
check("a damaged value falls back alone, without taking the rest with it",
      (_gbad.unit, _gbad.spacing, _gbad.major_every, _gbad.shown, _gbad.snap)
      == ('mm', 1.0, 10, False, True), _gbad)
check("an unknown unit is the default unit and its default spacing",
      _grid_from("unit = furlongs\nspacing = 3\n") == zpl_grid.Grid())
_gini.write_text("[grid\nunit = mm\n")
check("a file that cannot be parsed is the defaults",
      zpl_grid.load_grid([_gini]) == zpl_grid.Grid())

_g_src = (Path(__file__).resolve().parent.parent / 'zplcore' / 'grid.py').read_text()
check("grid.py names no GUI toolkit",
      not any(t in _g_src for t in
              ('PySide2', 'import gi', 'from gi.', 'PyQt5', 'tkinter')))

# The Qt window: Show Grid draws the grid and is remembered, and Grid
# Settings changes the spacing.
_gw_ini = Path(tempfile.mkdtemp()) / 'settings.ini'
_gw_real = qt_main._config_path, qt_main._fallback_config_path
qt_main._config_path = qt_main._fallback_config_path = lambda: _gw_ini
try:
    gw = qt_main.ZPLDesignerWindow()
    check("the grid starts hidden, and Show Grid unticked",
          not gw.grid.shown and not gw.show_grid_action.isChecked()
          and gw.canvas.grid is gw.grid)
    gw.canvas.set_zoom(1.0)
    def _grid_pixel(x, y):
        return gw.canvas.grab().toImage().pixelColor(x, y)
    check("hidden, nothing is drawn where a line would be",
          _grid_pixel(20, 700).name() == '#ffffff', _grid_pixel(20, 700).name())
    gw.show_grid_action.trigger()
    check("Show Grid draws a line every tenth of an inch",
          gw.grid.shown and _grid_pixel(20, 700).name() != '#ffffff'
          and _grid_pixel(30, 700).name() == '#ffffff',
          (_grid_pixel(20, 700).name(), _grid_pixel(30, 700).name()))
    _minor, _major = _grid_pixel(20, 700), _grid_pixel(203, 700)
    check("in pale blue, an inch line darker than a tenth",
          _minor.blue() > _minor.red() and _major.red() < _minor.red(),
          (_minor.name(), _major.name()))
    check("and is remembered at once",
          zpl_grid.load_grid([_gw_ini]).shown)
    gw2 = qt_main.ZPLDesignerWindow()
    check("a new window opens with the grid shown and the item ticked",
          gw2.grid.shown and gw2.show_grid_action.isChecked())
    gw2.close()

    def _drive_grid(fill):
        def act():
            dialog = next((widget for widget in app.topLevelWidgets()
                           if isinstance(widget, QDialog) and widget.isVisible()), None)
            if dialog is None:
                QTimer.singleShot(50, act)
                return
            fill(dialog)
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
        QTimer.singleShot(100, act)
        gw.on_grid_settings()

    _gseen = {}
    def _fill_grid(dialog):
        unit = dialog.findChild(QComboBox, 'grid_unit')
        spacing = dialog.findChild(QDoubleSpinBox, 'grid_spacing')
        _gseen['opened'] = (unit.currentData(), spacing.value())
        unit.setCurrentIndex(zpl_grid.UNITS.index('mm'))
        _gseen['converted'] = spacing.value()
        spacing.setValue(5)
        dialog.findChild(QSpinBox, 'grid_major').setValue(2)
    _drive_grid(_fill_grid)
    check("Grid Settings opens on the grid in force",
          _gseen['opened'] == ('in', 0.1), _gseen)
    check("switching to millimetres converts the spacing",
          _gseen['converted'] == 2.54, _gseen)
    check("and OK takes the spacing and the major lines",
          (gw.grid.unit, gw.grid.spacing, gw.grid.major_every) == ('mm', 5.0, 2)
          and gw.grid.shown, gw.grid)
    check("which is remembered too",
          zpl_grid.load_grid([_gw_ini]) == gw.grid, zpl_grid.load_grid([_gw_ini]))
    check("and drawn: at 203 dpi 5 mm is 40 dots",
          _grid_pixel(40, 700).name() != '#ffffff'
          and _grid_pixel(20, 700).name() == '#ffffff')
    gw.document.add_frame_element()
    check("showing the grid changes nothing that is written",
          'GRID' not in gw.document.to_zpl().upper())
    gw.close()
finally:
    qt_main._config_path, qt_main._fallback_config_path = _gw_real

# --- snapping: zplcore/snap.py, and where the palette puts new elements --------
from zplcore import snap as zpl_snap

_sdoc = Document(812, 1218, dpi=203)
_sg = zpl_grid.Grid(snap=True)          # 0.1 in: lines at 0, 20, 41, 61, 81, 102
_soff = zpl_grid.Grid()                 # the same grid with Snap to Grid off
_sbox = (100, 100, 200, 150)
check("without a grid to snap to, a move is the pointer's",
      zpl_snap.move_delta(_sdoc, _sbox, 7, -3) == (7, -3)
      and zpl_snap.move_delta(_sdoc, _sbox, 7, -3, _soff) == (7, -3))
check("with one, the box's top-left corner goes to the nearest line",
      zpl_snap.move_delta(_sdoc, _sbox, 0, 0, _sg) == (2, 2)
      and zpl_snap.move_delta(_sdoc, _sbox, 33, 5, _sg) == (42, 2))
check("Shift keeps the move along the axis the pointer has gone further",
      zpl_snap.move_delta(_sdoc, _sbox, 33, 5, lock_axis=True) == (33, 0)
      and zpl_snap.move_delta(_sdoc, _sbox, 4, -9, lock_axis=True) == (0, -9))
check("and the locked axis stays where it was pressed rather than jumping to a line",
      zpl_snap.move_delta(_sdoc, _sbox, 33, 5, _sg, lock_axis=True) == (42, 0))
check("a physical grid follows the resolution",
      zpl_snap.move_delta(Document(1200, 1800, dpi=300), (100, 100, 10, 10),
                          33, 0, _sg) == (20, -10))
check("a millimetre grid too",
      zpl_snap.move_delta(_sdoc, (100, 100, 10, 10), 0, 0,
                          zpl_grid.Grid('mm', 1, snap=True)) == (4, 4))

def _drag_in_steps(document, elements, origin, total, steps, grid=None):
    """A drag delivered a dot or a few at a time, as a pointer delivers it."""
    for k in range(1, steps + 1):
        zpl_snap.drag_selection(document, elements, origin,
                                total[0] * k // steps, total[1] * k // steps, grid)

_slow = _sdoc.add_frame_element()
_fast = Document(812, 1218, dpi=203).add_frame_element()
_slow.x = _slow.y = _fast.x = _fast.y = 102
_drag_in_steps(_sdoc, [_slow], (102, 102, 200, 150), (47, 9), 47, _sg)
zpl_snap.drag_selection(Document(812, 1218, dpi=203), [_fast], (102, 102, 200, 150),
                        47, 9, _sg)
check("a slow drag on the grid ends where a fast one does",
      (_slow.x, _slow.y) == (_fast.x, _fast.y) == (142, 102),
      ((_slow.x, _slow.y), (_fast.x, _fast.y)))
_slow.x = _slow.y = 102
_drag_in_steps(_sdoc, [_slow], (102, 102, 200, 150), (7, 7), 7, _sg)
check("and a drag shorter than half a space leaves it on its line",
      (_slow.x, _slow.y) == (102, 102))
_sdoc.elements.remove(_slow)

_pair = Document(812, 1218, dpi=203)
_pa, _pb = _pair.add_frame_element(), _pair.add_frame_element()
_pa.x, _pa.y, _pb.x, _pb.y = 100, 100, 150, 130
zpl_snap.drag_selection(_pair, [_pa, _pb], geometry.selection_bounds([_pa, _pb]),
                        33, 5, _sg)
check("a group snaps its joint box and keeps its shape",
      (_pa.x, _pa.y, _pb.x - _pa.x, _pb.y - _pa.y) == (142, 102, 50, 30),
      (_pa.x, _pa.y, _pb.x, _pb.y))

_edge = Document(812, 1218, dpi=203).add_frame_element()
_edge.x, _edge.y = 500, 100
_edoc = Document(812, 1218, dpi=203); _edoc.elements.append(_edge)
_eorigin = geometry.selection_bounds([_edge])
for _d in range(0, 401, 10):
    zpl_snap.drag_selection(_edoc, [_edge], _eorigin, _d, 0)
_held = _edge.x
for _d in range(400, 49, -10):
    zpl_snap.drag_selection(_edoc, [_edge], _eorigin, _d, 0)
check("a drag pushed past the edge stops there",
      _held == 812 - _edge.width, _held)
check("and brought back keeps the point it grabbed under the pointer",
      _edge.x == 550, _edge.x)

_ro = {'x': 102, 'y': 102, 'width': 200, 'height': 150}
check("a resize snaps the edges its handle moves: the right and bottom",
      zpl_snap.resize_delta(_sdoc, _ro, 'br', 30, 17, _sg) == (23, 12))
check("the left and top",
      zpl_snap.resize_delta(_sdoc, _ro, 'tl', -26, -14, _sg) == (-21, -21))
check("and a side handle only its own",
      zpl_snap.resize_delta(_sdoc, _ro, 'mr', 30, 17, _sg) == (23, 17)
      and zpl_snap.resize_delta(_sdoc, _ro, 'tm', 33, -14, _sg) == (33, -21))
check("a tie between two lines goes to the higher one, and a corner snaps both "
      "its edges however far each has moved",
      zpl_snap.resize_delta(_sdoc, _ro, 'br', 33, 0, _sg) == (43, -8))
check("without a grid to snap to, a resize is the pointer's",
      zpl_snap.resize_delta(_sdoc, _ro, 'br', 33, 17, _soff) == (33, 17)
      and zpl_snap.resize_delta(_sdoc, _ro, 'br', 33, 17) == (33, 17))

_rframe = _sdoc.add_frame_element()
_rframe.x, _rframe.y, _rframe.width, _rframe.height = 102, 102, 200, 150
_rorigin = geometry.resize_origin(_rframe)
geometry.resize_by_handle(_sdoc, _rframe, 'br',
                          *zpl_snap.resize_delta(_sdoc, _rorigin, 'br', 30, 17, _sg),
                          origin=_rorigin)
check("a frame's dragged corner lands on the grid",
      (_rframe.x + _rframe.width, _rframe.y + _rframe.height) == (325, 264),
      (_rframe.x + _rframe.width, _rframe.y + _rframe.height))
_sdoc.elements.remove(_rframe)
_rtext = _sdoc.add_text_element('Snap')
_rtext.x, _rtext.y = 102, 102
_sdoc.sync_text_width(_rtext)
_rright, _rbottom = _rtext.x + _rtext.width, _rtext.y + _rtext.height
_rorigin = geometry.resize_origin(_rtext)
geometry.resize_by_handle(_sdoc, _rtext, 'tl',
                          *zpl_snap.resize_delta(_sdoc, _rorigin, 'tl', -30, -30, _sg),
                          origin=_rorigin)
check("a text box takes the size it prints at, and its opposite corner stays put",
      (_rtext.x + _rtext.width, _rtext.y + _rtext.height) == (_rright, _rbottom),
      ((_rtext.x, _rtext.y), (_rright, _rbottom)))
_sdoc.elements.remove(_rtext)

# Where the palette puts a new element
_pdoc = Document(812, 1218, dpi=203)
check("a document no canvas shows has no grid", _pdoc.snap_grid is None)
_pdoc.snap_grid = _sg
_dropped = _pdoc.add_frame_element(at=(333, 333))
check("a drop with Snap to Grid on puts the top-left corner on the grid",
      (_dropped.x, _dropped.y) == (223, 264), (_dropped.x, _dropped.y))
_clicks = [_pdoc.add_text_element() for _ in range(3)]
check("a click lands on the grid, each one a grid space on from the last",
      [(e.x, e.y) for e in _clicks] == [(61, 61), (81, 81), (102, 102)],
      [(e.x, e.y) for e in _clicks])
check("not a drag's picture, which is held by its centre",
      (_pdoc.drop_preview('frame', (0, 0)).x,
       _pdoc.drop_preview('frame', (0, 0)).y) == (0, 0))
_sg.snap = False
_free = _pdoc.add_frame_element(at=(333, 333))
check("with Snap to Grid off a drop is centred on the point, as before",
      (_free.x, _free.y) == (233, 258), (_free.x, _free.y))
_sg.snap = True
_pasted = _pdoc.paste_zpl('^XA^FO7,9^GB30,30,2^FS^XZ')
check("a paste keeps the place it was copied from",
      [(e.x, e.y) for e in _pdoc.selection] == [(7, 9)],
      [(e.x, e.y) for e in _pdoc.selection])
check("and the grid is in no snapshot", 'Grid(' not in repr(_pdoc.snapshot()))

_s_src = (Path(__file__).resolve().parent.parent / 'zplcore' / 'snap.py').read_text()
check("snap.py names no GUI toolkit",
      not any(t in _s_src for t in
              ('PySide2', 'import gi', 'from gi.', 'PyQt5', 'tkinter')))

# The Qt window: Snap to Grid, and a drag through the canvas's own events.
_sw_ini = Path(tempfile.mkdtemp()) / 'settings.ini'
_sw_real = qt_main._config_path, qt_main._fallback_config_path
qt_main._config_path = qt_main._fallback_config_path = lambda: _sw_ini
try:
    sw = qt_main.ZPLDesignerWindow()
    check("Snap to Grid starts off, and the document shares the window's grid",
          not sw.grid.snap and not sw.snap_grid_action.isChecked()
          and sw.document.snap_grid is sw.grid)
    sw.snap_grid_action.trigger()
    check("Snap to Grid turns snapping on and is remembered at once",
          sw.grid.snap and zpl_grid.load_grid([_sw_ini]).snap)
    check("it is on Ctrl+Shift+', with Ctrl+\" for layouts that shift the quote",
          sw.snap_grid_action.shortcut().toString() == "Ctrl+Shift+'"
          and sw._alt_snap_grid.shortcut().toString() == 'Ctrl+"'
          and not sw._alt_snap_grid.isVisible())
    sw._alt_snap_grid.trigger()
    check("and the alias works the visible item",
          not sw.grid.snap and not sw.snap_grid_action.isChecked())
    sw.snap_grid_action.trigger()
    sw.unsaved_changes = False
    sw.on_new()
    check("a new document shares the grid too", sw.document.snap_grid is sw.grid)

    sc = sw.canvas
    sc.set_zoom(1.0)
    sf = sw.document.add_frame_element()
    sf.x, sf.y = 102, 102
    sc.commit()

    def _sev(kind, x, y, mods=Qt.NoModifier):
        return QMouseEvent(kind, QPoint(x, y), Qt.LeftButton, Qt.LeftButton, mods)

    def _skey(kind, key, mods):
        from PySide2.QtGui import QKeyEvent
        event = QKeyEvent(kind, key, mods)
        if kind == QEvent.KeyPress:
            sc.keyPressEvent(event)
        else:
            sc.keyReleaseEvent(event)

    sc.mousePressEvent(_sev(QEvent.MouseButtonPress, 112, 112))
    for _k in range(1, 34):
        sc.mouseMoveEvent(_sev(QEvent.MouseMove, 112 + _k, 112 + _k * 5 // 33))
    check("a drag through the canvas snaps, a dot at a time",
          (sf.x, sf.y) == (142, 102), (sf.x, sf.y))
    sc.mouseMoveEvent(_sev(QEvent.MouseMove, 145, 117, Qt.AltModifier))
    check("Alt held drops the snap", (sf.x, sf.y) == (135, 107), (sf.x, sf.y))
    _skey(QEvent.KeyRelease, Qt.Key_Alt, Qt.NoModifier)
    check("letting go of Alt snaps it again without the pointer moving",
          (sf.x, sf.y) == (142, 102), (sf.x, sf.y))
    _skey(QEvent.KeyPress, Qt.Key_Shift, Qt.NoModifier)
    check("Shift going down holds it to the axis it has gone further along",
          (sf.x, sf.y) == (142, 102), (sf.x, sf.y))
    sc.mouseMoveEvent(_sev(QEvent.MouseMove, 120, 140, Qt.ShiftModifier))
    check("and Shift held through a move keeps it there",
          (sf.x, sf.y) == (102, 122), (sf.x, sf.y))
    from PySide2.QtGui import QKeyEvent as _QKeyEvent
    _override = _QKeyEvent(QEvent.ShortcutOverride, Qt.Key_Alt, Qt.AltModifier)
    sc.event(_override)
    check("mid-drag the canvas keeps Alt from the menu bar's keyboard navigation",
          _override.isAccepted())
    _undo_before = len(sw._undo_stack)
    sc.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, QPoint(120, 140),
                                     Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
    check("the whole drag is one undo entry",
          len(sw._undo_stack) == _undo_before + 1)
    _override = _QKeyEvent(QEvent.ShortcutOverride, Qt.Key_Alt, Qt.AltModifier)
    _override.ignore()
    sc.event(_override)
    check("but not once the drag is over", not _override.isAccepted())
    sw.unsaved_changes = False      # closing would otherwise ask, modally
    sw.close()
finally:
    qt_main._config_path, qt_main._fallback_config_path = _sw_real

# --- snapping to elements and the label, and the guides that show it -----------
_edoc = Document(812, 1218, dpi=203)
_anchor = _edoc.add_frame_element()
_anchor.x, _anchor.y = 100, 100                      # 200 x 150
_mover = _edoc.add_frame_element()
_mover.x, _mover.y = 400, 300
_mbox = (400, 300, 200, 150)
_ge = zpl_grid.Grid(snap_elements=True)
_xs, _ys = zpl_snap.targets(_edoc, [_mover])
check("an element's targets are every other element's edges and centre, and the label's",
      [t for t, _ in _xs] == [200, 400, 600, 0, 812, 1624]
      and [t for t, _ in _ys] == [200, 350, 500, 0, 1218, 2436], (_xs, _ys))
check("a dragged left edge within reach goes onto another element's left edge",
      zpl_snap.move_delta(_edoc, _mbox, -296, 0, _ge, moving=[_mover]) == (-300, 0))
check("without Snap to Elements it does not",
      zpl_snap.move_delta(_edoc, _mbox, -296, 0, zpl_grid.Grid(),
                          moving=[_mover]) == (-296, 0))
check("a centre goes onto a centre",
      zpl_snap.move_delta(_edoc, _mbox, -297, 0, _ge, moving=[_mover]) == (-300, 0))
check("each axis on its own: here the left edge is in reach of the label's centre",
      zpl_snap.move_delta(_edoc, _mbox, 0, -297, _ge, moving=[_mover]) == (6, -300))
check("and onto the label's centre",
      zpl_snap.move_delta(_edoc, _mbox, 8, 0, _ge, moving=[_mover]) == (6, 0))
check("an edge out of reach stays where the pointer put it",
      zpl_snap.move_delta(_edoc, _mbox, -290, 0, _ge, moving=[_mover]) == (-290, 0))
check("the reach is six screen pixels, the same to the eye at every zoom",
      zpl_snap.move_delta(_edoc, _mbox, -290, 0, _ge, moving=[_mover], scale=0.5)
      == (-300, 0)
      and zpl_snap.move_delta(_edoc, _mbox, -296, 0, _ge, moving=[_mover], scale=2.0)
      == (-296, 0))
_both = zpl_grid.Grid(snap=True, snap_elements=True)
check("within reach an element wins over the grid",
      zpl_snap.move_delta(_edoc, _mbox, -296, 0, _both, moving=[_mover]) == (-300, 5))
check("out of reach of any, the grid takes it",
      zpl_snap.move_delta(_edoc, _mbox, -250, 0, _both, moving=[_mover]) == (-258, 5))
check("a locked axis snaps to nothing",
      zpl_snap.move_delta(_edoc, _mbox, -296, 3, _ge, lock_axis=True,
                          moving=[_mover]) == (-300, 0)
      and zpl_snap.move_delta(_edoc, _mbox, 7, -197, _ge, lock_axis=True,
                              moving=[_mover]) == (0, -200))
check("a dragged box is never its own target",
      zpl_snap.move_delta(_edoc, (100, 100, 200, 150), 4, 0, _ge,
                          moving=[_anchor, _mover]) == (4, 0))
_odd = _edoc.add_frame_element()
_odd.x, _odd.y, _odd.width, _odd.height = 600, 600, 101, 51
check("an odd box's centre goes onto an edge as nearly as whole dots allow",
      zpl_snap.move_delta(_edoc, (600, 600, 101, 51), -347, 0, _ge, moving=[_odd])
      == (-350, 0))
_odd.x = 250
check("and is shown as lined up, half a dot being as close as it can come",
      any(g[0] == g[2] == 300.0 for g in zpl_snap.guides(_edoc, [_odd])),
      zpl_snap.guides(_edoc, [_odd]))
_edoc.elements.remove(_odd)

_ro2 = geometry.resize_origin(_mover)
check("a resize's dragged edge goes onto another element's edge",
      zpl_snap.resize_delta(_edoc, _ro2, 'mr', -296, 0, _ge, moving=[_mover])
      == (-300, 0))
check("and an edge the handle leaves alone is not looked at",
      zpl_snap.resize_delta(_edoc, _ro2, 'tm', 0, -197, _ge, moving=[_mover])
      == (0, -200)
      and zpl_snap.resize_delta(_edoc, _ro2, 'bm', 0, -350, _ge, moving=[_mover])
      == (0, -350))

zpl_snap.drag_selection(_edoc, [_mover], _mbox, -296, -195, _ge)
check("a move lands where the snap says", (_mover.x, _mover.y) == (100, 100))
_g = zpl_snap.guides(_edoc, [_mover])
check("a guide for each edge and centre lined up, spanning both boxes",
      sorted(_g) == sorted([(100.0, 100, 100.0, 250), (200.0, 100, 200.0, 250),
                            (300.0, 100, 300.0, 250), (100, 100.0, 300, 100.0),
                            (100, 175.0, 300, 175.0), (100, 250.0, 300, 250.0)]), _g)
_mover.x, _mover.y = 306, 700
check("a guide to the label's centre runs the whole label",
      zpl_snap.guides(_edoc, [_mover]) == [(406.0, 0, 406.0, 1218)],
      zpl_snap.guides(_edoc, [_mover]))
_mover.x += 1
check("and one dot off is not lined up", zpl_snap.guides(_edoc, [_mover]) == [])
check("a resize's guides look only at the edges its handle moved",
      zpl_snap.guides(_edoc, [_anchor], 'mr') == []
      and zpl_snap.guides(_edoc, [_anchor], 'ml') == [])

# A text box takes the size it prints at after its edge is snapped, so its
# guides are read from where it came to rest, never from the request.
_tdoc = Document(812, 1218, dpi=203)
_tbar = _tdoc.add_frame_element()
_tbar.x, _tbar.y = 100, 300
_ttext = _tdoc.add_text_element('Snap')
_ttext.x, _ttext.y = 100, 100
_tdoc.sync_text_width(_ttext)
_tro = geometry.resize_origin(_ttext)
_tdx = (_tbar.x + _tbar.width) - (_ttext.x + _ttext.width) - 3
geometry.resize_by_handle(_tdoc, _ttext, 'mr',
                          *zpl_snap.resize_delta(_tdoc, _tro, 'mr', _tdx, 0, _ge,
                                                 moving=[_ttext]),
                          origin=_tro)
_tright = _ttext.x + _ttext.width
_tg = zpl_snap.guides(_tdoc, [_ttext], 'mr')
check("a text's guides claim only the edge it printed at",
      all(abs(g[0] - _tright) <= 0.5 for g in _tg)
      and (_tg != []) == (abs(_tright - (_tbar.x + _tbar.width)) <= 0.5
                          or abs(2 * _tright - (2 * _tbar.x + _tbar.width)) <= 1
                          or abs(_tright - _tbar.x) <= 0.5
                          or abs(2 * _tright - 812) <= 1),
      (_tright, _tg))

# The Qt window: Snap to Elements, and guides while a drag lasts.
_ew_ini = Path(tempfile.mkdtemp()) / 'settings.ini'
_ew_real = qt_main._config_path, qt_main._fallback_config_path
qt_main._config_path = qt_main._fallback_config_path = lambda: _ew_ini
try:
    ew = qt_main.ZPLDesignerWindow()
    check("Snap to Elements starts off, with no shortcut",
          not ew.grid.snap_elements and not ew.snap_elements_action.isChecked()
          and ew.snap_elements_action.shortcut().isEmpty())
    ew.snap_elements_action.trigger()
    check("and is remembered once turned on",
          ew.grid.snap_elements and zpl_grid.load_grid([_ew_ini]).snap_elements)
    ec = ew.canvas
    ec.set_zoom(1.0)
    ea = ew.document.add_frame_element()
    ea.x, ea.y = 100, 100
    eb = ew.document.add_frame_element()
    eb.x, eb.y = 400, 300
    ec.commit()

    def _eev(kind, x, y, mods=Qt.NoModifier):
        return QMouseEvent(kind, QPoint(x, y), Qt.LeftButton, Qt.LeftButton, mods)

    ec.mousePressEvent(_eev(QEvent.MouseButtonPress, 500, 375))
    for _k in range(1, 9):
        ec.mouseMoveEvent(_eev(QEvent.MouseMove, 500 - 296 * _k // 8, 375 - 20 * _k // 8))
    check("a drag through the canvas snaps onto another element's edge",
          (eb.x, eb.y) == (100, 280), (eb.x, eb.y))
    check("with a guide for each edge and centre that line up, while it lasts",
          ec.guides == [(100.0, 100, 100.0, 430), (200.0, 100, 200.0, 430),
                        (300.0, 100, 300.0, 430)], ec.guides)
    _img = ec.grab().toImage()
    check("drawn in magenta", _img.pixelColor(100, 270).name() == '#e6008c',
          _img.pixelColor(100, 270).name())
    ec.mouseMoveEvent(_eev(QEvent.MouseMove, 204, 355, Qt.AltModifier))
    check("Alt held drops the snap and the guides",
          (eb.x, eb.y) == (104, 280) and ec.guides == [], ((eb.x, eb.y), ec.guides))
    ec.mouseMoveEvent(_eev(QEvent.MouseMove, 204, 355))
    ec.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, QPoint(204, 355),
                                     Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
    check("and the guides go when the drag ends", ec.guides == [] and eb.x == 100)
    ew.unsaved_changes = False
    ew.close()
finally:
    qt_main._config_path, qt_main._fallback_config_path = _ew_real

# --- the rulers' marks and the pointer readout ---------------------------------
_rt = zpl_grid.ruler_ticks('in', 203, 1.0, 0, 812)
check("an inch ruler at 1:1 numbers every half inch from the edge",
      [(d, n) for d, lv, n in _rt if lv == 0]
      == [(0.0, '0'), (101.5, '0.5'), (203.0, '1'), (304.5, '1.5'), (406.0, '2'),
          (507.5, '2.5'), (609.0, '3'), (710.5, '3.5'), (812.0, '4')],
      [(d, n) for d, lv, n in _rt if lv == 0])
check("with a longer mark half-way between and short ones every twentieth",
      _rt[5] == (50.75, 1, None) and _rt[1] == (10.15, 2, None))
check("zoomed out it numbers whole inches",
      [n for _, lv, n in zpl_grid.ruler_ticks('in', 203, 0.3, 0, 812) if lv == 0]
      == ['0', '1', '2', '3', '4'])
check("a millimetre ruler numbers centimetres at 1:1",
      [n for _, lv, n in zpl_grid.ruler_ticks('mm', 203, 1.0, 0, 812)
       if lv == 0][:4] == ['0', '10', '20', '30'])
check("a dot ruler numbers dots, the same at every resolution",
      [(d, n) for d, lv, n in zpl_grid.ruler_ticks('dots', 600, 1.0, 0, 200)
       if lv == 0] == [(0.0, '0'), (50.0, '50'), (100.0, '100'), (150.0, '150'),
                       (200.0, '200')])
_rgaps = []
for _unit in zpl_grid.UNITS:
    for _scale in (0.05, 0.1, 0.25, 0.5, 0.67, 1.0, 2.0, 4.0, 8.0):
        _marks = zpl_grid.ruler_ticks(_unit, 203, _scale, 0, 2436)
        _numbered = [d for d, lv, _ in _marks if lv == 0]
        _all = [d for d, _, _ in _marks]
        if any((b - a) * _scale < zpl_grid.MIN_LABEL_GAP - 1e-6
               for a, b in zip(_numbered, _numbered[1:])):
            _rgaps.append(('numbers', _unit, _scale))
        if len(_all) > len(_numbered) and any(
                (b - a) * _scale < zpl_grid.MIN_TICK_GAP - 1e-6
                for a, b in zip(_all, _all[1:])):
            _rgaps.append(('marks', _unit, _scale))
check("at every zoom and in every unit, numbers and marks keep their distance",
      _rgaps == [], _rgaps)
check("only the marks inside the range asked for",
      all(300 <= d <= 400 for d, _, _ in zpl_grid.ruler_ticks('in', 203, 1.0, 300, 400)))
check("the readout gives inches to the thousandth, millimetres to the tenth",
      zpl_grid.format_point(254, 162, 'in', 203) == '1.251, 0.798 in'
      and zpl_grid.format_point(254, 162, 'mm', 203) == '31.8, 20.3 mm'
      and zpl_grid.format_point(254, 162, 'dots', 203) == '254, 162 dots')

# The Qt window: View > Rulers, and the readout in the status bar
_rw_ini = Path(tempfile.mkdtemp()) / 'settings.ini'
_rw_real = qt_main._config_path, qt_main._fallback_config_path
qt_main._config_path = qt_main._fallback_config_path = lambda: _rw_ini
try:
    rw = qt_main.ZPLDesignerWindow()
    rw.resize(1000, 800)
    rw.show()
    app.processEvents()
    check("the rulers start hidden, on Ctrl+R",
          not rw.grid.rulers and not rw.rulers_action.isChecked()
          and rw.rulers_action.shortcut().toString() == 'Ctrl+R'
          and not rw.top_ruler.isVisible())
    _vp_before = rw.scroller.viewport().geometry()
    rw.rulers_action.trigger()
    app.processEvents()
    _vp = rw.scroller.viewport().geometry()
    check("Rulers shows them, in margins the scroll area keeps for them",
          rw.top_ruler.isVisible() and rw.left_ruler.isVisible()
          and rw.ruler_corner.isVisible()
          and (_vp.left() - _vp_before.left(), _vp.top() - _vp_before.top()) == (20, 20),
          (_vp_before, _vp))
    check("along the viewport's top and left edges",
          rw.top_ruler.geometry().bottom() + 1 == _vp.top()
          and rw.left_ruler.geometry().right() + 1 == _vp.left()
          and rw.top_ruler.width() == _vp.width())
    check("and a fit measures the smaller view",
          rw.canvas._view_size == (_vp.width(), _vp.height()), rw.canvas._view_size)
    check("they are remembered", zpl_grid.load_grid([_rw_ini]).rulers)
    _canvas_at = rw.canvas.mapToGlobal(QPoint(0, 0))
    check("each ruler's 0 is on the label's edge",
          rw.top_ruler.marks()[0][:3] == (rw.top_ruler.mapFromGlobal(_canvas_at).x(), 0, '0')
          and rw.left_ruler.marks()[0][:3]
          == (rw.left_ruler.mapFromGlobal(_canvas_at).y(), 0, '0'),
          (rw.top_ruler.marks()[:1], rw.left_ruler.marks()[:1]))
    rw.canvas.set_zoom(2.0)
    rw.scroller.horizontalScrollBar().setValue(300)
    app.processEvents()
    check("and stays there scrolled, the marks moving with the label",
          rw.top_ruler.origin()
          == rw.top_ruler.mapFromGlobal(rw.canvas.mapToGlobal(QPoint(0, 0))).x() < 0
          and all(0 <= px <= rw.top_ruler.width() for px, _, _ in rw.top_ruler.marks()),
          rw.top_ruler.origin())
    rw.canvas.set_zoom(1.0)
    app.processEvents()

    check("the readout is blank with the pointer off the canvas",
          rw.pointer_label.text() == '')
    rw.canvas.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPoint(254, 162),
                                         Qt.NoButton, Qt.NoButton, Qt.NoModifier))
    check("and gives the pointer's place on the label, in the grid's unit",
          rw.pointer_label.text() == '1.251, 0.798 in', rw.pointer_label.text())
    check("which the rulers mark too",
          (rw.top_ruler.pointer, rw.left_ruler.pointer) == (254, 162))
    rw.grid.unit, rw.grid.spacing = 'mm', 1.0
    rw.canvas.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPoint(254, 162),
                                         Qt.NoButton, Qt.NoButton, Qt.NoModifier))
    check("in millimetres when the grid is",
          rw.pointer_label.text() == '31.8, 20.3 mm', rw.pointer_label.text())
    rw.canvas.leaveEvent(QEvent(QEvent.Leave))
    check("and blank again once the pointer leaves",
          rw.pointer_label.text() == '' and rw.top_ruler.pointer is None)
    rw.rulers_action.trigger()
    app.processEvents()
    # Only the margins: at 1:1 a horizontal scrollbar has come and taken
    # some of the height, which the fitted view had no need of.
    check("Rulers again hides them and gives the room back",
          not rw.top_ruler.isVisible()
          and rw.scroller.viewport().geometry().topLeft() == _vp_before.topLeft(),
          (rw.scroller.viewport().geometry(), _vp_before))
    rw.close()
finally:
    qt_main._config_path, qt_main._fallback_config_path = _rw_real

# --- tooltips: every one from zplcore.tips, on the field and on its label ----

from zplcore import tips as zpl_tips
from PySide2.QtWidgets import (QWidget as _TWidget, QLabel as _TLabel,
                               QFormLayout as _TForm)


def _qt_tips(root, shown_only=False, expected=None):
    """{key: widget} for every widget under `root` that has a tooltip, and
    what doesn't fit the table: a tooltip on a widget it isn't the tip for,
    or a label that doesn't say what its field says - a form row's, its
    field a widget or a layout of them, or a label's buddy.
    `shown_only` passes over the rows a barcode's symbology hides, and
    `expected` gives the tip for a name the table keys some other way."""
    widgets = [root] + [w for w in root.findChildren(_TWidget)
                        if not shown_only or w.isVisibleTo(root)]
    expected = expected or {}
    labels = {}
    for rows in root.findChildren(_TForm):
        for row in range(rows.rowCount()):
            label_item = rows.itemAt(row, _TForm.LabelRole)
            field_item = rows.itemAt(row, _TForm.FieldRole)
            if (label_item is None or field_item is None
                    or label_item.widget() is None):
                continue
            if field_item.widget() is not None:
                fields = [field_item.widget()]
            else:
                layout = field_item.layout()
                fields = [layout.itemAt(i).widget() for i in range(layout.count())
                          if layout.itemAt(i).widget() is not None]
            labels[id(label_item.widget())] = (label_item.widget(), fields)
    for widget in widgets:
        if isinstance(widget, _TLabel) and widget.buddy() is not None:
            labels[id(widget)] = (widget, [widget.buddy()])
    shown = {id(w) for w in widgets}
    found, wrong = {}, []
    for widget in widgets:
        if not widget.toolTip() or id(widget) in labels:
            continue
        name = widget.objectName()
        key = name[len('prop_'):] if name.startswith('prop_') else name
        text = expected.get(key, zpl_tips.TIPS.get(key))
        if text is None or widget.toolTip() != qt_dialogs.tip_markup(text):
            wrong.append(('widget', name, widget.toolTip()[:40]))
            continue
        found[key] = widget
    # A label says what its field says, when the field says anything
    for label, fields in labels.values():
        if id(label) not in shown:
            continue
        tips = {f.toolTip() for f in fields if f.toolTip()}
        if (label.toolTip() or tips) and label.toolTip() not in tips:
            wrong.append(('label', label.text(), label.toolTip()[:40]))
    return found, wrong


_tip_doc = Document()
_tip_elements = {
    'text': _tip_doc.add_text_element(),
    'time': _tip_doc.add_time_element(),
    'serial': _tip_doc.add_serial_element(),
    'numbered': _tip_doc.add_numbered_element(),
    'frame': _tip_doc.add_frame_element(),
    'circle': _tip_doc.add_circle_element(),
    'ellipse': _tip_doc.add_ellipse_element(),
    'diagonal': _tip_doc.add_diagonal_element(),
    'symbol': _tip_doc.add_graphic_symbol_element(),
    'stored_graphic': _tip_doc.add_stored_graphic_element(),
}
# What each editor explains, grown section by section of the tooltip work
_tip_text_rows = {'reverse_print', 'direction', 'char_gap', 'font', 'wrap',
                  'block_kind', 'block_width', 'block_height', 'max_lines',
                  'line_spacing', 'justification', 'text_justification',
                  'indent', 'font_width', 'ratio_locked', 'orientation',
                  'element_id'}
_tip_fn_rows = {'variable', 'field_number', 'field_prompt'}
_tip_shape_rows = {'reverse_print', 'thickness', 'colour'}
_tip_expected = {
    'text': _tip_text_rows,
    'time': _tip_text_rows | {'clock_text', 'clock_format'},
    'serial': _tip_text_rows | {'serial_start', 'serial_increment',
                                'serial_leading_zero', 'serial_format'},
    'numbered': _tip_text_rows | _tip_fn_rows | {'numbered_text'},
    'frame': _tip_shape_rows | {'rounding'},
    'circle': _tip_shape_rows,
    'ellipse': _tip_shape_rows,
    'diagonal': _tip_shape_rows,
    'symbol': {'reverse_print', 'orientation', 'element_id'},
    'stored_graphic': {'command', 'device', 'name', 'extension',
                       'mag_x', 'mag_y'},
}

_tip_seen = set()
_tip_found, _tip_wrong, _tip_notes = {}, {}, {}
for _kind, _element in _tip_elements.items():
    _form = qt_dialogs.editor_form(_element, _tip_doc)
    _found, _wrong = _qt_tips(_form.body)
    _tip_found[_kind] = set(_found)
    _tip_seen |= set(_found)
    if _wrong:
        _tip_wrong[_kind] = _wrong
    _notes = [l.text() for l in _form.body.findChildren(_TLabel)
              if l.text().startswith(("Inverts", "e.g. %m"))]
    if _notes:
        _tip_notes[_kind] = _notes
check("every tooltip in an element editor is its row's tip from zplcore.tips, "
      "on the field and on its label",
      not _tip_wrong, _tip_wrong)
check("each editor explains the rows it should",
      _tip_found == _tip_expected,
      dict((k, sorted(_tip_found[k] ^ _tip_expected[k])) for k in _tip_found
           if _tip_found[k] != _tip_expected[k]))
check("and no editor has a note under Reverse or the time format any more: "
      "they're tooltips",
      not _tip_notes, _tip_notes)
# A barcode's rows come and go with its symbology, and so do some of their
# tips: each symbology's own rows and its Check Digit say what they are for
# it. Only the rows it shows count.
from zplcore import symbology as _tip_sym


def _tip_barcode(symbology):
    """What the barcode editor should explain for `symbology`: the keys,
    and the tips the table keys by symbology or label."""
    # A GS1 DataBar as it is made, of a type the printer gives a height
    features = _tip_sym.features(symbology, '1')
    keys = {'reverse_print', 'element_id'} | _tip_fn_rows
    keys |= {key for key, on in (
        ('orientation', features['orientation']),
        ('bar_height', features['height'] is not None),
        ('module_width', features['module_width'] is not None),
        ('ratio', features['ratio']), ('value_text', features['text']),
        ('check_digit', features['check_digit']), ('mode', features['mode']),
        ('positions', symbology in _tip_sym.SERIES)) if on}
    if features['control_chars']:
        keys |= {'insert'} | {f"insert_{label}"
                              for label, _code in _tip_sym.CONTROL_CHARACTERS}
    expected = dict((attribute, zpl_tips.PARAMETERS[(symbology, attribute)])
                    for attribute, _l, _c
                    in _tip_sym.BARCODE_PARAMETERS.get(symbology, ()))
    if features['check_digit']:
        expected['check_digit'] = zpl_tips.CHECK_DIGIT[features['check_digit']]
    return keys | set(expected), expected


_tip_bc_wrong, _tip_bc_rows = {}, {}
for _symbology in _tip_sym.SYMBOLOGIES:
    _bc = _tip_doc.add_barcode_element()
    _bc.symbology = _symbology
    _form = qt_dialogs.editor_form(_bc, _tip_doc)
    _keys, _expected = _tip_barcode(_symbology)
    _found, _wrong = _qt_tips(_form.body, shown_only=True, expected=_expected)
    _tip_seen |= set(_found)
    if _wrong:
        _tip_bc_wrong[_symbology] = _wrong
    if set(_found) != _keys:
        _tip_bc_rows[_symbology] = sorted(set(_found) ^ _keys)
check("every barcode symbology's shown rows carry their tips, its own rows "
      "and its Check Digit the ones for it",
      not _tip_bc_wrong and not _tip_bc_rows, (_tip_bc_wrong, _tip_bc_rows))

# One editor switched from symbology to symbology: a row two of them share
# (a Data Matrix's columns, a PDF417's) takes the new one's tip
_bc = _tip_doc.add_barcode_element()
_form = qt_dialogs.editor_form(_bc, _tip_doc)
_bc_combo = _form.body.findChild(QComboBox, 'symbology')
_bc_switched = {}
for _symbology in ('datamatrix', 'pdf417', 'code39', 'upca'):
    _bc_combo.setCurrentIndex(_bc_combo.findData(_symbology))
    _keys, _expected = _tip_barcode(_symbology)
    _found, _wrong = _qt_tips(_form.body, shown_only=True, expected=_expected)
    if _wrong or set(_found) != _keys:
        _bc_switched[_symbology] = (_wrong, sorted(set(_found) ^ _keys))
check("and switching one editor's symbology takes the tips along with it",
      not _bc_switched, _bc_switched)

_rev_form = qt_dialogs.editor_form(_tip_elements['frame'], _tip_doc)
_rev_check = _rev_form.body.findChild(QCheckBox, 'reverse_print')
check("Reverse print's tip is a paragraph, so Qt wraps it, on the checkbox "
      "and on its Reverse: label",
      _rev_check.toolTip().startswith("<p>Prints white where it overlaps ink")
      and _rev_form.rows.labelForField(_rev_check).toolTip()
      == _rev_check.toolTip(),
      _rev_check.toolTip())

tw = qt_main.ZPLDesignerWindow()
tw._save_settings = lambda *a: None
tdoc = tw.document
_t_frame = tdoc.add_frame_element()
tw.canvas.commit()
tw.properties.sync()
_t_found, _t_wrong = _qt_tips(tw.properties._content)
check("the Properties panel's Print This Element row has its tip",
      'print_enabled' in _t_found and not _t_wrong,
      (sorted(_t_found), _t_wrong))
_tip_seen |= set(_t_found)
_t_text = tdoc.add_text_element()
tw.canvas.commit()
tdoc.select(_t_frame)
tdoc.select(_t_text, additive=True)
tw.properties.sync()
_t_found, _t_wrong = _qt_tips(tw.properties._content)
_t_untipped = [w.objectName() for w in tw.properties._content.findChildren(_TWidget)
               if w.objectName().startswith('prop_')
               and zpl_tips.tip(w.objectName()[len('prop_'):]) is None
               and w.toolTip()]
check("a selection of several: each shared row with a tip in the table has "
      "it, and the rest have none",
      tw.properties._title.text() == "2 elements"
      and {'print_enabled', 'reverse_print'} <= set(_t_found)
      and not _t_wrong and not _t_untipped,
      (tw.properties._title.text(), sorted(_t_found), _t_wrong, _t_untipped))
_tip_seen |= set(_t_found)
# The shared rows say what the same row says in each element's own editor
_t_frame2, _t_text2 = tdoc.add_frame_element(), tdoc.add_text_element()
tw.canvas.commit()
_t_shared = {}
_t_codes = (tdoc.add_barcode_element(), tdoc.add_barcode_element())
tw.canvas.commit()
for _pair, _wanted in (((_t_frame, _t_frame2), {'thickness', 'colour', 'rounding'}),
                       ((_t_text, _t_text2), {'font_width', 'orientation'}),
                       (_t_codes, {'bar_height', 'module_width', 'orientation'})):
    tdoc.select(_pair[0])
    tdoc.select(_pair[1], additive=True)
    tw.properties.sync()
    _found, _wrong = _qt_tips(tw.properties._content)
    _t_shared[type(_pair[0]).__name__] = (sorted(_wanted - set(_found)), _wrong)
    _tip_seen |= set(_found)
_t_image = ImageElement(30, 30, 40, 40, _pil_image=Image.new('RGB', (40, 40)))
tdoc.elements.append(_t_image)
tdoc.select(_t_image)
tw.properties.sync()
_t_image_found, _t_image_wrong = _qt_tips(tw.properties._content)
check("an image's Replace Image…, padlock, Crop… and Actual Size say what they do",
      {'replace_image', 'image_ratio_locked', 'crop_image', 'actual_size'}
      <= set(_t_image_found) and not _t_image_wrong,
      (sorted(_t_image_found), _t_image_wrong))
_tip_seen |= set(_t_image_found)
check("two frames', two texts' and two barcodes' shared rows carry their "
      "editors' tips",
      all(not missing and not wrong for missing, wrong in _t_shared.values()),
      _t_shared)
_t_window = {'add_symbol': tw.add_symbol_button, 'align': tw.align_button}
check("the toolbar's + Symbol and Align buttons take theirs from the table",
      all(button.objectName() == key
          and button.toolTip() == qt_dialogs.tip_markup(zpl_tips.TIPS[key])
          for key, button in _t_window.items()),
      [(b.objectName(), b.toolTip()) for b in _t_window.values()])
_tip_seen |= set(_t_window)
from PySide2.QtWidgets import QToolButton as _TToolButton
_t_buttons = dict((key, tw.findChild(_TToolButton, key)) for key in
                  list(zpl_tips.PALETTE.values())
                  + ['undo', 'redo', 'zoom_out', 'fit_label', 'zoom_in'])
_t_untold = [key for key, button in _t_buttons.items()
             if button is None
             or button.toolTip() != qt_dialogs.tip_markup(zpl_tips.TIPS[key])]
check("the palette's + Time, + Serial, + Numbered, + Image and + Graphic, and "
      "undo, redo and the zoom buttons, say what they do",
      not _t_untold, _t_untold)
_tip_seen |= set(_t_buttons)
# An action's tooltip follows it through a change of state: undo greys out
# and back without losing its words
tw.undo_button_action.setEnabled(False)
tw.undo_button_action.setEnabled(True)
check("and undo keeps its tip through being greyed out",
      _t_buttons['undo'].toolTip() == qt_dialogs.tip_markup(zpl_tips.TIPS['undo']),
      _t_buttons['undo'].toolTip())
tw.unsaved_changes = False
tw.close()

_t_print = {}

def _t_print_look(d):
    _found, _wrong = _qt_tips(d)
    _t_print.update(found=set(_found), wrong=_wrong)

_drive_print(_pw_doc, _t_print_look, button='cancel')
_t_print_rows = {'pause_count', 'replicates', 'override_pause', 'cut_on_error',
                 'mirror', 'reverse', 'code_validation', 'darkness_set',
                 'darkness', 'print_speed', 'slew_speed', 'backfeed_speed',
                 'print_mode', 'prepeel', 'media_tracking', 'mark_offset',
                 'media_type', 'change_printer'}
check("the Print window explains its rows from the table, each label too",
      _t_print['found'] == _t_print_rows and not _t_print['wrong'],
      (sorted(_t_print['found'] ^ _t_print_rows), _t_print['wrong']))
_tip_seen |= _t_print['found']


def _t_modal(call):
    """The tips in the modal window `call` opens, which is then cancelled."""
    seen = {}

    def act():
        dialog = next((widget for widget in app.topLevelWidgets()
                       if isinstance(widget, QDialog) and widget.isVisible()), None)
        if dialog is None:
            QTimer.singleShot(50, act)
            return
        found, wrong = _qt_tips(dialog)
        seen.update(found=set(found), wrong=wrong)
        dialog.reject()

    QTimer.singleShot(100, act)
    call()
    return seen


_t_windows = {
    'Label Settings': (lambda: qt_dialogs.label_size_dialog(None, _pw_doc, 203),
                       {'dpi', 'home_x', 'home_y'}),
    'Grid Settings': (lambda: qt_dialogs.grid_settings_dialog(
        None, zpl_grid.Grid(), 203), {'grid_major'}),
    'Choose Printer': (lambda: qt_dialogs.choose_printer_dialog(
        None, Connection.network('10.0.0.1', 9100), 203, 'E',
        default=_PW_DEFAULT),
        {'port', 'dpi', 'font_device', 'test_connection', 'use_default',
         'usb_printer', 'usb_refresh', 'save_default'}),
    'Crop Image': (lambda: qt_dialogs.crop_image_dialog(
        None, Image.new('RGB', (40, 40)), (40.0, 40.0), ImageElement.FULL_CROP),
        {'crop_left', 'crop_top', 'crop_right', 'crop_bottom', 'crop_reset'}),
    'Crop Image, a PDF of several pages': (
        lambda: qt_dialogs.choose_pdf_part(None, pdf_samples.FakePages(3)),
        {'crop_page', 'crop_left', 'crop_top', 'crop_right', 'crop_bottom', 'crop_reset'}),
    'Store Graphic As': (lambda: qt_dialogs.store_graphic_dialog(None), {'device'}),
    'Upload Font To': (lambda: qt_dialogs.font_device_dialog(None, 'E'),
                       {'font_device'}),
    'Store Object As': (lambda: qt_dialogs.store_object_dialog(None, 'X', 'DAT'),
                        {'object_name'}),
}
_t_window_tips = {}
for _title, (_open, _wanted) in _t_windows.items():
    _seen = _t_modal(_open)
    _tip_seen |= _seen['found']
    if _seen['found'] != _wanted or _seen['wrong']:
        _t_window_tips[_title] = (sorted(_seen['found'] ^ _wanted), _seen['wrong'])
check("Label Settings, Grid Settings, Choose Printer and the store windows "
      "explain their rows from the table",
      not _t_window_tips, _t_window_tips)

# The printer's managers, kept from asking the printer anything
_t_stubs = (qt_dialogs.PrinterGraphicsDialog.refresh,
            qt_dialogs.PrinterObjectsDialog.refresh,
            qt_dialogs.PrinterFirmwareDialog._ask_version, zpl_local.list_ports)
qt_dialogs.PrinterGraphicsDialog.refresh = lambda self: None
qt_dialogs.PrinterObjectsDialog.refresh = lambda self: None


# Kept in a name, as _ur_no_version is: the dialog's QTimer.singleShot keeps
# this function without a reference to it and fires at the next
# processEvents, after the real method is put back. A stub nothing else kept
# would be freed by then, and the timer would call whatever function had
# taken its memory - the text Lock Ratio block's padlock, which crashed.
def _t_no_version(self, *a):
    pass


qt_dialogs.PrinterFirmwareDialog._ask_version = _t_no_version
zpl_local.list_ports = lambda: []
try:
    _t_managers = {
        'Graphics': (qt_dialogs.PrinterGraphicsDialog(None, Connection.network('127.0.0.1', 9)),
                     {'store_graphic', 'retrieve_graphic'}),
        'Objects': (qt_dialogs.PrinterObjectsDialog(None, Connection.network('127.0.0.1', 9)),
                    {'store_object', 'retrieve_object', 'delete_object'}),
        'Firmware': (qt_dialogs.PrinterFirmwareDialog(None, Connection.network('127.0.0.1', 9)),
                     {'firmware_connection', 'firmware_refresh'}),
        'Local Fonts': (qt_dialogs.LocalFontsDialog(None), {'extra_font_folder'}),
    }
    _t_manager_tips = {}
    for _title, (_dialog, _wanted) in _t_managers.items():
        _found, _wrong = _qt_tips(_dialog)
        _tip_seen |= set(_found)
        if set(_found) != _wanted or _wrong:
            _t_manager_tips[_title] = (sorted(set(_found) ^ _wanted), _wrong)
        _dialog.reject()
finally:
    (qt_dialogs.PrinterGraphicsDialog.refresh,
     qt_dialogs.PrinterObjectsDialog.refresh,
     qt_dialogs.PrinterFirmwareDialog._ask_version,
     zpl_local.list_ports) = _t_stubs
check("the printer's managers explain the buttons that need it, Firmware's "
      "Connection label too",
      not _t_manager_tips, _t_manager_tips)

# Printer names... is only there when a font_names.ini is; its tip was read
# off the button the Printer names... checks built.
check("Printer names... explains itself from the table",
      _font_names_tip == qt_dialogs.tip_markup(zpl_tips.TIPS['font_names']),
      _font_names_tip)
_tip_seen.add('font_names')

# The GTK panel draws its own header, with a close and a float button; Qt's
# dock has a title bar for that.
_tip_gtk_only = {'close_panel', 'float_panel', 'dock_panel'}
check("every tip in the table is shown somewhere in the Qt frontend",
      set(zpl_tips.TIPS) - _tip_gtk_only <= _tip_seen,
      sorted(set(zpl_tips.TIPS) - _tip_gtk_only - _tip_seen))
check("and none of them is empty",
      all(text.strip() for text in zpl_tips.TIPS.values()))

# --- a program embedding the window: the handler's defaults -----------------
# A bare DocumentHandler must leave the window doing what it does with none,
# so every answer is None and every notice is ignored. The windows' own use
# of it is checked against both frontends in test_embedding.py.
from zplcore.embedding import DocumentHandler
_bare = DocumentHandler()
check("a bare document handler leaves the title and the question to the window",
      _bare.title() is None and _bare.check_unsaved() is None)
check("and takes every notice without complaint",
      _bare.opened(None) is None and _bare.opened('/tmp/a.zpl') is None
      and _bare.saved('/tmp/a.zpl') is None and _bare.dirty_changed(True) is None
      and _bare.recording(None) is None and _bare.restored(None) is None
      and _bare.history_started(None) is None
      and _bare.resolution_differs(300, 203, False) is None)

# --- the resolution question, put to a program embedding the window first ---
def _hf(answer, own='keep'):
    """A 300 dpi file on a 203 dpi printer: the document, the note, what the
    handler was told, and how often the window's own question was asked."""
    doc, file_dpi = zpl_parser.parse_zpl(
        "^XA^PW600^LL400\n^FXDESIGNER_DPI:300\n^FO50,50^A0N,40,40^FDx^FS\n^XZ")
    told, own_asked = [], []
    def decide(*a):
        told.append(a + (doc.dpi,))
        return answer
    note = workflow.reconcile_dpi(
        doc, 203, workflow.handler_first(
            doc, decide, lambda *a: own_asked.append(a) or own),
        file_dpi=file_dpi)
    return doc, note, told, len(own_asked)

_hf_doc, _hf_note, _hf_told, _hf_own = _hf('handled')
check("a loaded label the handler dealt with keeps the file's resolution",
      _hf_doc.dpi == 300 and _hf_doc.elements[0].x == 50 and _hf_note is None
      and not _hf_own, (_hf_doc.dpi, _hf_note, _hf_own))
check("the handler is told both resolutions, with the document at its own",
      _hf_told == [(300, 203, False, 300)], _hf_told)
_hf_doc, _hf_note, _, _hf_own = _hf('rescale')
check("its 'rescale' rescales without the window's question",
      _hf_doc.dpi == 203 and _hf_doc.elements[0].x == 34 and _hf_note
      and not _hf_own, (_hf_doc.dpi, _hf_doc.elements[0].x))
_hf_doc, _hf_note, _, _hf_own = _hf('keep')
check("its 'keep' keeps the dots, for this printer",
      _hf_doc.dpi == 203 and _hf_doc.elements[0].x == 50 and not _hf_note
      and not _hf_own)
check("its None leaves it to the window", _hf(None, 'rescale')[3] == 1)
try:
    _hf('yes')
    _hf_refused = False
except ValueError:
    _hf_refused = True
check("any other answer is an error", _hf_refused)

# --- a label with nothing on it keeps its size on paper (issue #10) ---------
def _blank(answer):
    doc, asked = zpl_model.Document(812, 1218, dpi=203), []
    note = workflow.reconcile_dpi(doc, 300, workflow.handler_first(
        doc, lambda *a: answer, lambda *a: asked.append(a) or 'keep'))
    return doc.dpi, doc.label_width, doc.label_height, note, asked
check("an empty label is rescaled, with nothing asked and nothing to report",
      _blank(None) == (300, 1200, 1800, None, []), _blank(None))
check("unless the handler keeps its dots, or deals with it",
      _blank('keep')[:3] == (300, 812, 1218)
      and _blank('handled')[:3] == (203, 812, 1218))

# --- the undo history both windows keep -------------------------------------
from zplcore.history import History, UndoEntry
_hist = History('a', limit=2)
_hist_a = _hist.current
check("a history starts at the state given, with nowhere to go",
      _hist_a.snapshot == 'a' and _hist.step_back() is None
      and _hist.step_forward() is None and _hist.current is _hist_a)
_hist_b, _hist_c, _hist_d = UndoEntry('b'), UndoEntry('c'), UndoEntry('d')
_hist.record(_hist_b)
check("undo and redo give back the entries themselves",
      _hist.step_back() is _hist_a and _hist.step_forward() is _hist_b)
_hist.step_back()
_hist.record(_hist_c)
check("a new entry discards what could be redone",
      not _hist.redo and _hist.undo == [_hist_a] and _hist.current is _hist_c)
_hist.record(_hist_d)
_hist.record(_hist_b)
check("the oldest entries go past the limit", _hist.undo == [_hist_c, _hist_d])
check("an entry equals only itself", UndoEntry('b') != _hist_b)
check("a history can be made standing at an entry already held",
      History(_hist_b, undo=[_hist_a], redo=[_hist_c]).step_back() is _hist_a)

# --- Lock Ratio: a text field kept at its font's own proportions -----------
# The width is the one "the standard matrix for that font" gives the height,
# which ZPL says by leaving the width out of the ^A (fonts.other_size).
_lr_f = TextElement(0, 0, 'AB')                     # font F, 26 x 13 cells
_lr_d = TextElement(0, 0, 'AB', font_code='D')      # 18 x 10
_lr_e = TextElement(0, 0, 'AB', font_code='E')      # 28 x 15, 42 x 20 at 300
_lr_0 = TextElement(0, 0, 'AB', font_code='0')
_lr_tt = TextElement(0, 0, 'AB'); _lr_tt.font_path = FONT
check("a bitmap font's natural width is its cell at the height's magnification",
      (_lr_f.natural_width(26), _lr_f.natural_width(36), _lr_f.natural_width(52),
       _lr_d.natural_width(36), _lr_e.natural_width(56))
      == (13, 13, 26, 20, 30))
check("and its 300 dpi cell where it has one",
      _lr_e.natural_width(84, dpi=300) == 40, _lr_e.natural_width(84, dpi=300))
check("a scalable font's natural width is its height, font 0's and a face's",
      (_lr_0.natural_width(40), _lr_tt.natural_width(40),
       _lr_f.natural_width(40, FONT)) == (40, 40, 40))
check("natural_height goes back the other way, to the nearest magnification",
      (_lr_f.natural_height(13), _lr_f.natural_height(30),
       _lr_d.natural_height(20), _lr_0.natural_height(33),
       _lr_tt.natural_height(33)) == (26, 52, 36, 33, 33))
check("natural_width defaults to the field's own height",
      _lr_d.natural_width() == 10 and (_lr_d.font_height, _lr_d.font_width) == (26, 26))

_lr_s = TextElement(0, 0, 'AB', font_code='0')
_lr_s.set_font_size(40, 20, by='width')
check("unlocked, set_font_size takes both sizes as given",
      (_lr_s.font_height, _lr_s.font_width) == (40, 20))
_lr_s.ratio_locked = True
_lr_s.set_font_size(50, 20, by='height')
check("locked, a height edit makes the width follow it",
      (_lr_s.font_height, _lr_s.font_width) == (50, 50))
_lr_s.set_font_size(50, 32, by='width')
check("and a width edit makes the height follow it",
      (_lr_s.font_height, _lr_s.font_width) == (32, 32))
_lr_fb = TextElement(0, 0, 'AB'); _lr_fb.ratio_locked = True
_lr_fb.set_font_size(26, 30, by='width')
check("a bitmap width between magnifications goes to the nearest",
      (_lr_fb.font_height, _lr_fb.font_width) == (52, 26),
      (_lr_fb.font_height, _lr_fb.font_width))

_lr_w = TextElement(10, 20, 'AB', font_height=40, font_width=40, font_code='0')
check("an unlocked field writes both sizes", '^A0N,40,40\n' in _lr_w.to_zpl())
_lr_w.ratio_locked = True
check("a locked one writes only the height",
      '^A0N,40\n' in _lr_w.to_zpl(), _lr_w.to_zpl())
check("and through ^A@ leaves the width empty before the path",
      '^A@N,40,,E:DEJAVUSA.TTF\n' in _lr_w.to_zpl('DEJAVUSA'),
      _lr_w.to_zpl('DEJAVUSA'))

# Every change of size ends in sync_text_width, which holds the lock
_lr_doc = Document()
_lr_k = _lr_doc.add_text_element("Keep")
_lr_k.font_code, _lr_k.font_height, _lr_k.font_width = '0', 40, 20
_lr_k.ratio_locked = True
_lr_doc.sync_text_width(_lr_k)
check("a locked field's skewed width goes back to its height's",
      (_lr_k.font_height, _lr_k.font_width) == (40, 40))
_lr_box = (_lr_k.width, _lr_k.height)
geometry.scale_element(_lr_doc, _lr_k, 0, 0, 2.0, 1.0)
check("a scale wider than it is tall keeps the shape, and the height",
      (_lr_k.font_height, _lr_k.font_width) == (40, 40)
      and (_lr_k.width, _lr_k.height) == _lr_box,
      (_lr_k.font_height, _lr_k.font_width))
geometry.scale_element(_lr_doc, _lr_k, 0, 0, 1.0, 1.5)
check("and a taller one follows the height",
      (_lr_k.font_height, _lr_k.font_width) == (60, 60))
_lr_k.font_code, _lr_k.font_height = 'F', 52
_lr_doc.sync_text_width(_lr_k)
check("a resident bitmap font takes its own cell's shape",
      (_lr_k.font_height, _lr_k.font_width) == (52, 26))
_lr_doc.set_element_font(_lr_k, FONT, 'DejaVu Sans', 'DEJAVUSA')
check("a face chosen for it makes it as wide as it is tall",
      (_lr_k.font_height, _lr_k.font_width) == (52, 52))
_lr_doc.set_element_font(_lr_k, None, None, None)
check("and cleared, back to the bitmap font's",
      (_lr_k.font_height, _lr_k.font_width) == (52, 26))
_lr_k.font_code, _lr_k.font_height = 'E', 56
_lr_doc.sync_text_width(_lr_k)
_lr_e_203 = _lr_k.font_width
_lr_doc.dpi = 300
_lr_doc.sync_to_dpi()
check("at another resolution, that resolution's cell",
      (_lr_e_203, _lr_k.font_width) == (30, 20), (_lr_e_203, _lr_k.font_width))
_lr_free = _lr_doc.add_text_element("Free")
_lr_free.font_code, _lr_free.font_height, _lr_free.font_width = '0', 40, 20
_lr_doc.sync_text_width(_lr_free)
check("an unlocked field keeps the width it was given",
      (_lr_free.font_height, _lr_free.font_width) == (40, 20))

_lr_grow_doc = _tb("^FO50,60^A0N,30^FB200,2^FDaaa bbb^FS")
_lr_grow = _lr_grow_doc.elements[0]
_lr_grow.ratio_locked = True
_lr_grow.text = ("the quick brown fox jumps over the lazy dog " * 3).strip()
check("text that overflows a locked block shrinks it with the shape kept",
      _lr_grow_doc.shrink_to_block(_lr_grow) and _lr_grow.font_height < 30
      and _lr_grow.font_width == _lr_grow.font_height,
      (_lr_grow.font_height, _lr_grow.font_width))

# Dragging a locked field's handles keeps its shape: a side handle sizes from
# the width, and a top, bottom or corner handle from the height
def _lr_drag(orientation='N', code='0', handle='mr', dx=0, dy=0, zpl=None):
    doc = _tb(zpl or f"^FO100,100^A{code}{orientation},40^FDLocked^FS")
    el = doc.elements[0]
    el.ratio_locked = True
    if code == '0':
        el.font_path = FONT
    doc.sync_text_width(el)
    before = (el.font_height, el.width, el.height)
    geometry.resize_by_handle(doc, el, handle, dx, dy)
    return doc, el, before

_lr_doc, _lr_el, (_lr_h, _lr_w0, _lr_h0) = _lr_drag(handle='mr', dx=0)
_lr_doc, _lr_el, (_lr_h, _lr_w0, _lr_h0) = _lr_drag(handle='mr', dx=_lr_w0)
check("a locked field dragged twice as long by a side handle doubles both sizes",
      abs(_lr_el.font_height - 80) <= 2 and _lr_el.font_width == _lr_el.font_height
      and abs(_lr_el.width - 2 * _lr_w0) <= 4,
      (_lr_el.font_height, _lr_el.font_width, _lr_el.width, _lr_w0))
_lr_doc, _lr_el, _lr_before = _lr_drag(handle='bm', dy=20)
check("by the bottom handle, from the height",
      (_lr_el.font_height, _lr_el.font_width) == (60, 60))
_lr_doc, _lr_el, _lr_before = _lr_drag(handle='br', dx=400, dy=10)
check("by a corner, from the height however far it goes across",
      (_lr_el.font_height, _lr_el.font_width) == (50, 50))
_lr_doc, _lr_el, _lr_before = _lr_drag(handle='tl', dx=-5, dy=-20)
check("from the top-left corner too",
      (_lr_el.font_height, _lr_el.font_width) == (60, 60))
_lr_doc, _lr_el, (_lr_h, _lr_w0, _lr_h0) = _lr_drag('R', handle='mr', dx=20)
check("turned 90 degrees, a side handle moves the stack, so the height",
      (_lr_el.font_height, _lr_el.font_width) == (60, 60))
_lr_doc, _lr_el, (_lr_h, _lr_w0, _lr_h0) = _lr_drag('R', handle='bm', dy=_lr_h0)
check("and the bottom handle the run, so the width",
      abs(_lr_el.font_height - 80) <= 2 and _lr_el.font_width == _lr_el.font_height,
      (_lr_el.font_height, _lr_el.font_width))
_lr_doc, _lr_el, (_lr_h, _lr_w0, _lr_h0) = _lr_drag(
    zpl="^FO100,100^AFN,26^FDLocked^FS", code='F', handle='mr', dx=0)
_lr_doc, _lr_el, _lr_before = _lr_drag(
    zpl="^FO100,100^AFN,26^FDLocked^FS", code='F', handle='mr', dx=_lr_w0)
check("a bitmap font dragged twice as long goes to the next magnification both ways",
      (_lr_el.font_height, _lr_el.font_width) == (52, 26),
      (_lr_el.font_height, _lr_el.font_width))
_lr_doc, _lr_el, _lr_before = _lr_drag(
    zpl="^FO100,100^A0N,40^FPV^FDTall^FS", handle='bm', dy=40)
check("top to bottom, the bottom handle sizes each row and the width follows",
      _lr_el.font_height == 50 and _lr_el.font_width == 50,
      (_lr_el.font_height, _lr_el.font_width))

_lr_doc, _lr_el, (_lr_h, _lr_w0, _lr_h0) = _lr_drag(
    zpl="^FO100,100^A0N,30^FB300,3^FDone two three four five six seven^FS",
    handle='mr', dx=0)
_lr_lines = _printed_lines(_lr_doc, _lr_el)
_lr_doc, _lr_el, (_lr_h, _lr_w0, _lr_h0) = _lr_drag(
    zpl="^FO100,100^A0N,30^FB300,3^FDone two three four five six seven^FS",
    handle='mr', dx=_lr_w0 // 2)
check("a locked block dragged wider by a side handle scales by that one factor",
      abs(_lr_el.font_height - 45) <= 2 and _lr_el.font_width == _lr_el.font_height
      and _printed_lines(_lr_doc, _lr_el) == _lr_lines,
      (_lr_el.font_height, _lr_el.font_width, _printed_lines(_lr_doc, _lr_el),
       _lr_lines))
_lr_doc, _lr_el, (_lr_h, _lr_w0, _lr_h0) = _lr_drag(
    zpl="^FO100,100^A0N,30^FB300,3^FDone two three four five six seven^FS",
    handle='bm', dy=_lr_h0 // 2)
check("and by the bottom handle, by the stack's",
      abs(_lr_el.font_height - 45) <= 2 and _lr_el.font_width == _lr_el.font_height
      and _printed_lines(_lr_doc, _lr_el) == _lr_lines,
      (_lr_el.font_height, _lr_el.font_width, _lr_h0))

# A size left for the standard matrix reads back locked, and is written back
# the same way
def _lr_read(fields):
    doc = _tb(fields)
    return doc, doc.elements[0]

for _lr_zpl, _lr_locked, _lr_written in (
        ("^FO10,10^A0N,40^FDx^FS", True, '^A0N,40'),
        ("^FO10,10^A0N,40,40^FDx^FS", False, '^A0N,40,40'),
        ("^FO10,10^A0N,40,0^FDx^FS", True, '^A0N,40'),
        ("^FO10,10^A0N,,40^FDx^FS", True, '^A0N,40'),
        ("^FO10,10^ADN,,20^FDx^FS", True, '^ADN,36'),
        ("^FO10,10^ADN,36^FDx^FS", True, '^ADN,36'),
        ("^CF0,30^FO10,10^FDx^FS", True, '^A0N,30'),
        ("^CF0,30,30^FO10,10^FDx^FS", False, '^A0N,30,30'),
        ("^CF0,30^FO10,10^A0N^FDx^FS", True, '^A0N,30'),
        ("^CF0,40^FO10,10^ADN^FDx^FS", False, '^ADN,40,40'),
        ("^FO10,10^A@N,40,,E:DEJAVUSA.TTF^FDx^FS", True,
         '^A@N,40,,E:DEJAVUSA.TTF'),
        ("^FO10,10^A@N,40,40,E:DEJAVUSA.TTF^FDx^FS", False,
         '^A@N,40,40,E:DEJAVUSA.TTF')):
    _lr_doc, _lr_el = _lr_read(_lr_zpl)
    check(f"{_lr_zpl} reads back {'locked' if _lr_locked else 'unlocked'}"
          f" and writes {_lr_written}",
          _lr_el.ratio_locked == _lr_locked
          and _font_written(_lr_doc) == _lr_written,
          (_lr_el.ratio_locked, _font_written(_lr_doc),
           _lr_el.font_height, _lr_el.font_width))
_lr_doc, _lr_el = _lr_read("^FO10,10^A0N,40^FDx^FS")
_lr_again = zpl_parser.parse_zpl(_lr_doc.to_zpl())[0]
check("a locked field round-trips locked, at its size",
      _lr_again.elements[0].ratio_locked
      and (_lr_again.elements[0].font_height,
           _lr_again.elements[0].font_width) == (40, 40))

# The Lock Ratio button in the Qt editors: pressing it makes the width the
# height's, and while it is pressed either size moves the other
from PySide2.QtWidgets import QAbstractButton as _LqButton, QSpinBox as _LqSpin
_lq_doc = Document(812, 1218)
_lq_text = _lq_doc.add_text_element("Lock")          # font F, 26 x 26
_lq_form = qt_dialogs.text_form(_lq_text, _lq_doc)
_lq_form.on_change(_lq_form.apply)                   # live, as the panel is
_lq_lock = _lq_form.body.findChild(_LqButton, 'ratio_locked')
_lq_height = _lq_form.body.findChild(_LqSpin, "font_height")
_lq_width = _lq_form.body.findChild(_LqSpin, 'font_width')
check("Qt: Edit Text has a Lock Ratio button, up for a field that isn't locked",
      _lq_lock is not None and _lq_lock.isCheckable()
      and not _lq_lock.isChecked() and _lq_lock.accessibleName() == "Lock Ratio"
      and (not _lq_lock.icon().isNull() or _lq_lock.text() == "Lock Ratio"))
# At the end of the two boxes, as tall as both, rather than a row of its own
_lq_form.body.resize(420, 600)
_lq_form.body.show()
app.processEvents()

def _lq_rect(widget):
    top_left = widget.mapTo(_lq_form.body, widget.rect().topLeft())
    return (top_left.x(), top_left.y(), widget.width(), widget.height())

_lq_h, _lq_w, _lq_b = (_lq_rect(_lq_height), _lq_rect(_lq_width),
                       _lq_rect(_lq_lock))
_lq_orient = _lq_rect(_lq_form.body.findChild(_QComboBox, "orientation"))
check("Qt: the button stands at the end of both boxes, as tall as the two",
      _lq_b[0] >= _lq_h[0] + _lq_h[2] and _lq_b[0] >= _lq_w[0] + _lq_w[2]
      and abs(_lq_b[1] - _lq_h[1]) <= 2
      and abs((_lq_b[1] + _lq_b[3]) - (_lq_w[1] + _lq_w[3])) <= 2
      and _lq_h[0] + _lq_h[2] == _lq_w[0] + _lq_w[2],
      (_lq_h, _lq_w, _lq_b))
check("Qt: so the next row starts right below Font Width",
      _lq_orient[1] - (_lq_w[1] + _lq_w[3]) <= 12, (_lq_w, _lq_orient))
_lq_labels = {l.text(): l for l in _lq_form.body.findChildren(_QLabel)}
check("Qt: each size's label sits beside its own box, in the form's label column",
      all(abs(_lq_rect(_lq_labels[name])[1] + _lq_rect(_lq_labels[name])[3] / 2
              - (box[1] + box[3] / 2)) <= 2
          for name, box in (("Font Height:", _lq_h), ("Font Width:", _lq_w)))
      and _lq_rect(_lq_labels["Font Width:"])[0]
      == _lq_rect(_lq_labels["Orientation:"])[0],
      {n: _lq_rect(_lq_labels[n]) for n in ("Font Height:", "Font Width:",
                                             "Orientation:")})
_lq_form.body.hide()
_lq_lock.click()
check("Qt: pressing it locks the field and makes the width the height's - "
      "font F at 26 is 13 wide",
      _lq_text.ratio_locked
      and (_lq_text.font_height, _lq_text.font_width) == (26, 13)
      and _lq_width.value() == 13,
      (_lq_text.font_height, _lq_text.font_width, _lq_width.value()))
_lq_height.setValue(52)
check("Qt: a height typed while it is pressed takes the width along",
      (_lq_text.font_height, _lq_text.font_width) == (52, 26)
      and _lq_width.value() == 26,
      (_lq_text.font_height, _lq_text.font_width, _lq_width.value()))
_lq_width.setValue(39)
check("Qt: and a width typed takes the height along",
      (_lq_text.font_height, _lq_text.font_width) == (78, 39)
      and _lq_height.value() == 78,
      (_lq_text.font_height, _lq_text.font_width, _lq_height.value()))
_lq_width.setValue(30)
check("Qt: a bitmap width between magnifications goes to the nearest, and the "
      "box typed into keeps what was typed",
      (_lq_text.font_height, _lq_text.font_width) == (52, 26)
      and (_lq_height.value(), _lq_width.value()) == (52, 30),
      (_lq_text.font_height, _lq_text.font_width,
       _lq_height.value(), _lq_width.value()))
_lq_form.body.findChild(_FText, 'text').setPlainText("Locked")
check("Qt: another edit leaves the size where it is",
      (_lq_text.font_height, _lq_text.font_width) == (52, 26),
      (_lq_text.font_height, _lq_text.font_width))
_lq_lock.click()
_lq_width.setValue(52)
check("Qt: released, it changes no size, and a width typed is only the width",
      not _lq_text.ratio_locked
      and (_lq_text.font_height, _lq_text.font_width) == (52, 52),
      (_lq_text.font_height, _lq_text.font_width))
_lq_lock.click()
check("Qt: pressed again, the height stays and the width is its own",
      (_lq_text.font_height, _lq_text.font_width) == (52, 26),
      (_lq_text.font_height, _lq_text.font_width))
_lq_d0 = _lq_doc.add_text_element("zero")
_lq_d0.font_code, _lq_d0.ratio_locked = '0', True
_lq_doc.sync_text_width(_lq_d0)
for _lq_builder, _lq_kind in ((qt_dialogs.text_form, 'text'),
                              (qt_dialogs.time_form, 'time'),
                              (qt_dialogs.serial_form, 'serial'),
                              (qt_dialogs.numbered_form, 'numbered')):
    _lq_f = _lq_builder(_lq_d0, _lq_doc)
    _lq_b = _lq_f.body.findChild(_LqButton, 'ratio_locked')
    check(f"Qt: the {_lq_kind} editor's Lock Ratio shows a locked field pressed",
          _lq_b is not None and _lq_b.isChecked())

# In the panel, pressing it is an edit like any other: live, and one entry
_lq_win = qt_main.ZPLDesignerWindow()
_lq_panel, _lq_wdoc = _lq_win.properties, _lq_win.document
_lq_pt = _lq_wdoc.add_text_element("Panel")
_lq_win.canvas.commit()
_lq_wdoc.select(_lq_pt)
_lq_panel.sync()
_lq_depth = len(_lq_win._undo_stack)
_lq_panel._content.findChild(_LqButton, 'ratio_locked').click()
check("Qt panel: pressing Lock Ratio locks the field at once",
      _lq_pt.ratio_locked and (_lq_pt.font_height, _lq_pt.font_width) == (26, 13)
      and _lq_panel.pending)
_lq_panel.finish_edit()
check("Qt panel: as one undo entry", len(_lq_win._undo_stack) == _lq_depth + 1,
      len(_lq_win._undo_stack) - _lq_depth)
_lq_win.on_undo()
_lq_panel.sync()
check("Qt panel: undo puts the width back, and the button up",
      not _lq_wdoc.elements[0].ratio_locked
      and _lq_wdoc.elements[0].font_width == 26
      and not _lq_panel._content.findChild(_LqButton, 'ratio_locked').isChecked())
_lq_win.unsaved_changes = False
_lq_win.close()

# --- cropping an image ------------------------------------------------------
from zplcore import imagecrop as _ic

# The rectangle's arithmetic, shared by both Crop windows
_full = (300.0, 200.0)
check("crop: trims become a crop and come back the same dots",
      _ic.trims_in_dots(_ic.crop_from_trims((30, 20, 45, 0), _full), _full) == (30, 20, 45, 0)
      and _ic.crop_from_trims((0, 0, 0, 0), _full) == _ic.FULL)
_odd = (812 * 2 / 3, 1218 * 2 / 3)   # a 300-dot-wide thing shown at 203 dpi's scale
_odd_back = all(_ic.trims_in_dots(_ic.crop_from_trims((t, t, t, t), _odd), _odd) == (t, t, t, t)
                for t in range(0, 200, 7))
check("crop: whole dots survive a full size that is not a whole number of dots", _odd_back)
check("crop: the trims of an axis always leave a dot",
      _ic.kept_size((290, 0, 290, 0), _full) == (1, 200)
      and _ic.clamp((290, 0, 290, 0), _full) == (290, 0, 9, 0))
check("crop: an edge dragged past the opposite one stops a dot short of it, which stays",
      _ic.drag((100, 0, 100, 0), 'mr', -500, 0, _full) == (100, 0, 199, 0)
      and _ic.drag((100, 0, 100, 0), 'ml', 500, 0, _full) == (199, 0, 100, 0))
check("crop: a corner moves its two edges",
      _ic.drag((0, 0, 0, 0), 'br', -40, -30, _full) == (0, 0, 40, 30)
      and _ic.drag((0, 0, 0, 0), 'tl', 40, 30, _full) == (40, 30, 0, 0))
check("crop: the inside moves the kept part whole and stops at the source's edges",
      _ic.drag((50, 20, 50, 20), 'move', 30, -5, _full) == (80, 15, 20, 25)
      and _ic.drag((50, 20, 50, 20), 'move', 999, 999, _full) == (100, 40, 0, 0))
check("crop: an edge never goes past the source",
      _ic.drag((10, 10, 10, 10), 'tl', -99, -99, _full) == (0, 0, 10, 10))
_scale = _ic.fit_picture(_full, (150, 400))
check("crop: the picture is fitted to the window, a small one enlarged",
      _scale == 0.5 and _ic.fit_picture(_full, (3000, 3000)) == 10.0, _scale)
check("crop: a press grabs the nearest handle, else the inside, else nothing",
      _ic.handle_at(85, 60, (0, 0, 150, 0), _full, 0.5, (10, 10)) == 'mr'
      and _ic.handle_at(84, 108, (0, 0, 150, 0), _full, 0.5, (10, 10)) == 'br'
      and _ic.handle_at(40, 60, (0, 0, 150, 0), _full, 0.5, (10, 10)) == 'move'
      and _ic.handle_at(140, 60, (0, 0, 150, 0), _full, 0.5, (10, 10)) is None
      and _ic.handle_at(10, 10, (0, 0, 0, 0), _full, 0.5, (10, 10)) == 'tl')
check("crop: a crop out of range or turned inside out is none at all",
      _ic.normalise((0.5, 0, 0.4, 1)) == _ic.FULL and _ic.normalise((-1, 0, 2, 1)) == _ic.FULL
      and _ic.normalise('x') == _ic.FULL)

# Black on the left half, white on the right, 400 x 100, stretched into a
# 200 x 100 box: two source pixels to a dot across, one down.
_csrc = Image.new('RGB', (400, 100), (255, 255, 255))
_csrc.paste((0, 0, 0), (0, 0, 200, 100))
cd = Document(812, 1218, dpi=203)
cim = ImageElement(50, 60, 200, 100, _pil_image=_csrc)
cd.elements.append(cim)
_before = cd.snapshot()
_crop = _ic.crop_from_trims((100, 10, 0, 30), cim.uncropped_size())
check("cropping an image keeps its scale and leaves the kept part where it was",
      cd.crop_image(cim, _crop)
      and (cim.x, cim.y, cim.width, cim.height) == (150, 70, 100, 60)
      and cim.uncropped_size() == (200.0, 100.0),
      (cim.x, cim.y, cim.width, cim.height, cim.uncropped_size()))
check("the kept part is what prints: the right half's white, not a squeezed whole",
      cim.get_print_bitmap().size == (100, 60)
      and cim.get_print_bitmap().getextrema() == (255, 255))
check("cropping to the crop it has changes nothing", not cd.crop_image(cim, _crop))
cd.crop_image(cim, _ic.FULL)
check("uncropping grows the box back out to where it began",
      (cim.x, cim.y, cim.width, cim.height, cim.crop) == (50, 60, 200, 100, _ic.FULL),
      (cim.x, cim.y, cim.width, cim.height))
cd.crop_image(cim, _crop)
_after = cd.snapshot()
cd.restore(_before)
_was = cd.elements[0]
check("undo gives back the box, the crop and the picture",
      (_was.x, _was.width, _was.crop) == (50, 200, _ic.FULL)
      and _was.get_print_bitmap().getextrema() == (0, 255))
cd.restore(_after)
_now = cd.elements[0]
check("and redo the cropped one",
      (_now.x, _now.width, _now.crop) == (150, 100, _crop)
      and _now.get_print_bitmap().getextrema() == (255, 255))

# Off the label: an image against the right edge, cropped on its left and
# then uncropped, is pushed back onto the label rather than over the edge;
# one whose whole source is bigger than the label is shrunk to fit, its
# shape kept.
ed = Document(400, 300, dpi=203)
eim = ImageElement(0, 0, 200, 100, _pil_image=_csrc)
ed.elements.append(eim)
ed.crop_image(eim, _ic.crop_from_trims((100, 0, 0, 0), eim.uncropped_size()))
eim.x = 300
ed.crop_image(eim, _ic.FULL)
check("an uncrop that would run off the label is moved back onto it",
      (eim.x, eim.width) == (200, 200), (eim.x, eim.width))
# 100 x 100 dots showing a tenth across and half down: a 1000 x 200 whole
big = ImageElement(0, 0, 100, 100, _pil_image=_csrc, crop=(0.0, 0.0, 0.1, 0.5))
ed.elements.append(big)
ed.crop_image(big, _ic.FULL)
check("one bigger than the label is shrunk to fit it, keeping its shape",
      (big.x, big.y, big.width, big.height) == (0, 0, 400, 80),
      (big.x, big.y, big.width, big.height))

# Saved: the cropped dots, the kept part as the preview, and no path - the
# file at the path is the whole picture, and nothing in ZPL says what was
# cut off it.
_cdir = tempfile.mkdtemp()
_cpng = os.path.join(_cdir, 'halves.png')
_csrc.save(_cpng)
sd = Document(812, 1218, dpi=203)
sim = sd.add_image_element(_cpng)
sim.x, sim.y, sim.width, sim.height = 40, 40, 200, 100
check("an uncropped image still saves where its file is", '^FXDESIGNER_PATH:' in sim.to_zpl())
sd.crop_image(sim, _ic.crop_from_trims((100, 0, 0, 0), sim.uncropped_size()))
_szpl = sim.to_zpl()
check("a cropped image saves no path, and its ^GF is the kept part's width",
      '^FXDESIGNER_PATH:' not in _szpl and '^FXDESIGNER_PREVIEW:' in _szpl
      and ',13,' in _szpl.split('^GFA')[1].split('\n')[0], _szpl.split('^GFA')[1][:30])
_sdoc, _ = zpl_parser.parse_zpl(sd.to_zpl())
_sback = [el for el in _sdoc.elements if isinstance(el, ImageElement)][0]
check("reopened, it is the cropped picture at its printed size, with the same dots",
      not _sback.image_path and _sback.crop == _ic.FULL
      and (_sback.x, _sback.width, _sback.height) == (140, 100, 100)
      and _sback.get_print_bitmap().tobytes() == sim.get_print_bitmap().tobytes(),
      (_sback.image_path, _sback.x, _sback.width))
_other = os.path.join(_cdir, 'other.png')
Image.new('RGB', (10, 10), (0, 0, 0)).save(_other)
sim.replace(_other)
check("replacing the picture shows all of the new one, in the same box",
      sim.image_path == _other and sim.crop == _ic.FULL
      and (sim.x, sim.width) == (140, 100) and '^FXDESIGNER_PATH:' in sim.to_zpl())
check("the Crop window's picture is the whole source, shrunk to fit if asked",
      cim.crop_picture().size == (400, 100) and cim.crop_picture(200).size == (200, 50))

# --- PDF pages as images ----------------------------------------------------
from zplcore import pdfpage as _pp
import pdf_samples


def _black_bbox(image):
    """The box round an image's black dots."""
    return image.convert('L').point(lambda v: 255 - v).getbbox()


# Without poppler-utils the core refuses a PDF rather than adding an image
# with no picture; a program using it as a library is told what to install.
# Run whether or not poppler-utils is here, by hiding it.
_nodir = tempfile.mkdtemp(prefix="linuxzpl-nopoppler-")
_nopdf = os.path.join(_nodir, 'page.pdf')
with open(_nopdf, 'wb') as _f:
    _f.write(b'%PDF-1.4\n%%EOF\n')
_nopng = os.path.join(_nodir, 'picture.png')
Image.new('RGB', (40, 20), (0, 0, 0)).save(_nopng)
_nodoc = Document(400, 300)
_real_available = _pp.available
_pp.available = lambda: False
try:
    _noerr = None
    try:
        _nodoc.add_image_element(_nopdf)
    except _pp.PopplerMissing as _e:
        _noerr = _e
    check("without poppler-utils, adding a PDF as an image raises PopplerMissing, "
          "a RuntimeError saying what to install, and adds nothing",
          isinstance(_noerr, RuntimeError) and str(_noerr) == _pp.MISSING
          and _nodoc.elements == [], (_noerr, _nodoc.elements))
    _nokept = _nodoc.add_image_element(_nopng)
    _nobefore = (_nokept.image_path, _nokept.page, _nokept.crop, _nokept.x,
                 _nokept.y, _nokept.width, _nokept.height)
    _noerr = None
    try:
        _nodoc.replace_image(_nokept, _nopdf)
    except _pp.PopplerMissing as _e:
        _noerr = _e
    check("without poppler-utils, putting a PDF into an image raises "
          "PopplerMissing and leaves the image as it was",
          str(_noerr) == _pp.MISSING
          and (_nokept.image_path, _nokept.page, _nokept.crop, _nokept.x, _nokept.y,
               _nokept.width, _nokept.height) == _nobefore, (_noerr, _nobefore))
    check("without poppler-utils, JPEG and PNG images are added as before",
          _nodoc.elements == [_nokept] and _nokept.has_picture()
          and (_nokept.width, _nokept.height) == (200, 100))
finally:
    _pp.available = _real_available
check("with poppler-utils, require lets a PDF through, and any other file always",
      _pp.require(_nopng) is None
      and (not _pp.available() or _pp.require(_nopdf) is None))

# A file an image can't draw is refused, saying why, and nothing changes:
# added, it would be a broken image that the saved label leaves out, so the
# label would print without it and nobody would be told.
_ur_dir = tempfile.mkdtemp(prefix="linuxzpl-unreadable-")
_ur_text = os.path.join(_ur_dir, 'broken.png')
with open(_ur_text, 'w') as _f:
    _f.write("not a picture\n")
_ur_good = os.path.join(_ur_dir, 'good.png')
Image.new('RGB', (40, 20), (0, 0, 0)).save(_ur_good)
# A JPEG cut off halfway, as a download that stopped would leave it
_ur_cut = os.path.join(_ur_dir, 'cut.jpg')
Image.effect_noise((200, 200), 64).convert('RGB').save(_ur_cut, quality=95)
with open(_ur_cut, 'rb') as _f:
    _ur_bytes = _f.read()
with open(_ur_cut, 'wb') as _f:
    _f.write(_ur_bytes[:len(_ur_bytes) // 2])
_ur_doc = Document(812, 1218, dpi=203)
_ur_zpl = _ur_doc.to_zpl()
_ur_errs = []
for _path in (_ur_text, _ur_cut):
    try:
        _ur_doc.add_image_element(_path)
    except zpl_model.UnreadableImage as _e:
        _ur_errs.append(_e)
check("adding a file that isn't a picture, or a damaged one, raises UnreadableImage, "
      "a RuntimeError naming the file, and the label is as it was",
      [str(e) for e in _ur_errs]
      == [f"{n} isn't a picture LinuxZPL can read, or it is damaged."
          for n in ('broken.png', 'cut.jpg')]
      and all(isinstance(e, RuntimeError) for e in _ur_errs)
      and _ur_doc.elements == [] and _ur_doc.to_zpl() == _ur_zpl,
      (_ur_errs, _ur_doc.elements))
_ur_missing = os.path.join(_ur_dir, 'gone.png')
check("image_problem says why first, and nothing for a picture it can draw",
      _ur_doc.image_problem(_ur_text) == str(_ur_errs[0])
      and _ur_doc.image_problem(_ur_cut) == str(_ur_errs[1])
      and _ur_doc.image_problem(_ur_missing) == f"There is no file {_ur_missing}."
      and _ur_doc.image_problem(_ur_good) is None)
_ur_kept = _ur_doc.add_image_element(_ur_good)
_ur_doc.crop_image(_ur_kept, (0.25, 0.0, 1.0, 1.0))
_ur_before = (_ur_kept.image_path, _ur_kept.page, _ur_kept.crop, _ur_kept.x,
              _ur_kept.y, _ur_kept.width, _ur_kept.height)
_ur_err = None
try:
    _ur_doc.replace_image(_ur_kept, _ur_cut)
except zpl_model.UnreadableImage as _e:
    _ur_err = _e
check("putting a damaged picture into an image raises UnreadableImage and leaves "
      "the image as it was, crop and all",
      str(_ur_err) == str(_ur_errs[1]) and _ur_kept.has_picture()
      and (_ur_kept.image_path, _ur_kept.page, _ur_kept.crop, _ur_kept.x, _ur_kept.y,
           _ur_kept.width, _ur_kept.height) == _ur_before, (_ur_err, _ur_before))


# --- a PDF engine of a program's own: pdfpage.set_engine ------------------
# Run whether or not poppler-utils is here: it is hidden, and ShapesEngine
# draws without reading the PDFs, going by their names.
import warnings as _warnings
_eng_dir = tempfile.mkdtemp(prefix="linuxzpl-engine-")
_eng = {}
for _name in ('label.pdf', 'pages.pdf', 'other.pdf'):
    _eng[_name] = os.path.join(_eng_dir, _name)
    with open(_eng[_name], 'wb') as _f:
        _f.write(b'%PDF-1.4\n%%EOF\n')
_eng_png = os.path.join(_eng_dir, 'picture.png')
Image.new('RGB', (40, 20), (0, 0, 0)).save(_eng_png)
_eng_real_path = os.environ.get('PATH', '')
_shapes = pdf_samples.ShapesEngine()
os.environ['PATH'] = tempfile.mkdtemp(prefix="linuxzpl-nopoppler-")
_pp.set_engine(_shapes)
try:
    _e_doc = Document(812, 1218, dpi=203)
    _e_label = _e_doc.add_image_element(_eng['label.pdf'])
    _e_second = _e_doc.add_image_element(_eng['pages.pdf'], page=2)
    _e_corner = _e_doc.add_image_element(_eng['label.pdf'], crop=(0, 0, 0.5, 0.5))
    _e_sizes = [(el.width, el.height) for el in (_e_label, _e_second, _e_corner)]
    _e_boxes = [_black_bbox(el.get_print_bitmap()) for el in (_e_label, _e_second, _e_corner)]
    check("an engine given to set_engine draws PDFs without poppler-utils: each page "
          "placed at the size it measures, in the dots it draws",
          _pp.engine() is _shapes and not _pp.Poppler().available()
          and _e_sizes == [(812, 1218), (609, 406), (406, 609)]
          and _e_boxes == [(0, 0, 203, 203)] * 3, (_e_sizes, _e_boxes))
    check("its pages are offered in the Crop window, each picture from the engine",
          _e_doc.pdf_crop_first(_eng['pages.pdf'])
          and _e_doc.pdf_pages(_eng['pages.pdf']).count == 3
          and max(_e_doc.pdf_pages(_eng['pages.pdf']).picture(2).size) == _ic.PICTURE_PX
          and ('preview', _eng['pages.pdf'], 2) in _shapes.calls)

    # An engine is asked only about a PDF, and only from its first page
    _asked = pdf_samples.ShapesEngine()
    _pp.set_engine(_asked)
    _e_doc.add_image_element(_eng_png)
    _pp.page(_eng_png)
    _pp.page(_eng['label.pdf'], 0)
    _pp.render(_eng_png, 1, 10, 10)
    _pp.preview(_eng_png)
    check("an engine is asked about no file but a PDF, and no page before the first",
          _asked.calls == [], _asked.calls)

    # Measured again when the engine changes, though the file hasn't
    class _Small(pdf_samples.ShapesEngine):
        PAGES = {'label.pdf': [(144.0, 144.0, False)]}
    _m_before = _pp.page(_eng['label.pdf'])
    _pp.set_engine(_Small())
    check("a new engine measures every page again",
          _m_before == (1, 288.0, 432.0, False)
          and _pp.page(_eng['label.pdf']) == (1, 144.0, 144.0, False),
          (_m_before, _pp.page(_eng['label.pdf'])))

    # What an engine draws in the wrong mode or size is made right
    class _Sloppy(pdf_samples.ShapesEngine):
        def render(self, path, number, width, height, crop):
            drawn = super().render(path, number, width, height, crop)
            return drawn.convert('L').resize((width // 2, height // 2))

        def preview(self, path, number, max_px):
            return Image.new('RGB', (10, 15), (255, 255, 255))
    _pp.set_engine(_Sloppy())
    _s_dots = _pp.render(_eng['label.pdf'], 1, 812, 1218)
    _s_shown = _pp.preview(_eng['label.pdf'], 1, 300)
    check("what an engine draws is made 1-bit at exactly the size asked, and its "
          "Crop window picture grey at the size asked",
          _s_dots.mode == '1' and _s_dots.size == (812, 1218)
          and _s_shown.mode == 'L' and _s_shown.size == (200, 300))

    # An engine that raises has no answer, and a warning says why
    class _Failing(pdf_samples.ShapesEngine):
        def page(self, path, number):
            if os.path.basename(path) == 'other.pdf':
                raise ValueError("cannot parse")
            return super().page(path, number)

        def render(self, path, number, width, height, crop):
            raise MemoryError("page too big")
    _pp.set_engine(_Failing())
    with _warnings.catch_warnings(record=True) as _caught:
        _warnings.simplefilter('always')
        _fail_problem = _e_doc.image_problem(_eng['other.pdf'])
        _fail_el = _e_doc.add_image_element(_eng['label.pdf'])
        _fail_dots = _fail_el.get_print_bitmap()
    _fail_said = [str(w.message) for w in _caught if issubclass(w.category, RuntimeWarning)]
    check("an engine that raises counts as having no answer: a PDF it can't measure "
          "is refused as unreadable, a page it can't draw has no dots, and a "
          "warning names each failure",
          _fail_problem == "other.pdf isn't a PDF LinuxZPL can read: it may be damaged, "
                           "or locked with a password."
          and _fail_dots is None
          and any("_Failing.page failed" in s and "cannot parse" in s for s in _fail_said)
          and any("_Failing.render failed" in s and "page too big" in s for s in _fail_said),
          (_fail_problem, _fail_said))

    # Without an engine that can draw, its own message
    class _Off(_pp.PdfEngine):
        missing = "Turn PDFs on in Settings."
    _pp.set_engine(_Off())
    _off_err = None
    try:
        _e_doc.add_image_element(_eng['label.pdf'])
    except _pp.PopplerMissing as _e:
        _off_err = _e
    _off_problem = _e_doc.image_problem(_eng['label.pdf'])
    _pp.set_engine(_pp.PdfEngine())
    _bare_problem = _e_doc.image_problem(_eng['label.pdf'])
    check("with an engine that can't draw, a PDF is refused with the engine's own "
          "message, and a bare PdfEngine refuses every PDF",
          str(_off_err) == "Turn PDFs on in Settings." == _off_problem
          and _bare_problem == _pp.PdfEngine.missing
          and str(_pp.PopplerMissing("given")) == "given",
          (_off_err, _off_problem, _bare_problem))
    _pp.set_engine(None)
    check("set_engine(None) puts poppler-utils back, its message with it",
          type(_pp.engine()) is _pp.Poppler and str(_pp.PopplerMissing()) == _pp.MISSING
          and _e_doc.image_problem(_eng['label.pdf']) == _pp.MISSING)
    _real_missing = _pp.MISSING
    _pp.MISSING = "Ask IT to install poppler-utils."
    try:
        _reworded = (str(_pp.PopplerMissing()), _e_doc.image_problem(_eng['label.pdf']))
    finally:
        _pp.MISSING = _real_missing
    check("poppler-utils' message is MISSING as it is when raised, so it can be reworded",
          _reworded == ("Ask IT to install poppler-utils.",) * 2, _reworded)
finally:
    os.environ['PATH'] = _eng_real_path
    _pp.set_engine(None)


if not _pp.available():
    print("SKIPPED: PDF pages - poppler-utils (pdftoppm, pdfinfo) is not installed")
else:
    import pdf_engine_checks
    pdf_engine_checks.run(check, tempfile.mkdtemp(prefix="linuxzpl-pdf-"), "poppler-utils")

    # The same checks through an engine that hands every call on to
    # poppler-utils: the core reaches PDFs only through the engine
    _through = pdf_samples.PassThrough(_pp.Poppler())
    _pp.set_engine(_through)
    try:
        pdf_engine_checks.run(check, tempfile.mkdtemp(prefix="linuxzpl-pdf-"),
                              "through set_engine")
    finally:
        _pp.set_engine(None)
    check("through set_engine, every call reached the engine given",
          all(_through.counts.values()), _through.counts)

    # poppler-utils itself
    _pdir = tempfile.mkdtemp(prefix="linuxzpl-pdf-")
    _pdfs = pdf_samples.make(_pdir)
    check("poppler-utils marks a page turned a quarter, for pdftoppm's sake",
          _pp.page(_pdfs['turned']).turned and not _pp.page(_pdfs['label']).turned)
    # Dot for dot what pdftoppm draws 1-bit without anti-aliasing at 203
    # dpi, where an inch of the page is exactly 203 dots: the drawing is
    # poppler's, from the page, not a picture of it scaled and dithered
    _pdots = Document(812, 1218, dpi=203).add_image_element(_pdfs['label']).get_print_bitmap()
    import subprocess as _sp
    import io as _pio
    _direct = Image.open(_pio.BytesIO(_sp.run(
        ['pdftoppm', '-cropbox', '-mono', '-aa', 'no', '-aaVector', 'no', '-r', '203',
         _pdfs['label']], capture_output=True, check=True).stdout))
    check("a PDF page's dots are poppler's own, drawn 1-bit and unsmoothed at the "
          "size it prints", _direct.size == (812, 1218)
          and _direct.convert('1').tobytes() == _pdots.tobytes())

    # pdftoppm and pdfinfo found on PATH but not programs count as missing,
    # rather than letting a PDF through to an image with no picture
    _fake_dir = tempfile.mkdtemp(prefix="linuxzpl-fakepoppler-")
    for _name in _pp.PROGRAMS:
        _fake = os.path.join(_fake_dir, _name)
        with open(_fake, 'w') as _f:
            _f.write("not a program\n")
        os.chmod(_fake, 0o755)
    _real_path = os.environ.get('PATH', '')
    _fake_doc = Document(812, 1218, dpi=203)
    _fake_err = None
    os.environ['PATH'] = _fake_dir
    try:
        _fake_on = _pp.available()
        try:
            _fake_doc.add_image_element(_pdfs['label'])
        except _pp.PopplerMissing as _e:
            _fake_err = _e
    finally:
        os.environ['PATH'] = _real_path
        _pp._pages.clear()
    check("poppler-utils on PATH that won't run counts as missing: adding a PDF raises "
          "PopplerMissing, saying so, and adds nothing",
          not _fake_on and str(_fake_err) == _pp.MISSING and "won't run" in _pp.MISSING
          and _fake_doc.elements == [], (_fake_on, _fake_err))
    check("and with PATH finding the real ones again, they count as there",
          _pp.available() and _fake_doc.image_problem(_pdfs['label']) is None)

# --- an image's proportions: Lock Ratio, and Actual Size ---------------------
from zplcore import properties as _lk_props
_lk_dir = tempfile.mkdtemp(prefix="linuxzpl-lock-")
_lk_wide = os.path.join(_lk_dir, 'wide.png')
Image.new('RGB', (400, 100), (255, 255, 255)).save(_lk_wide)
_lk_tall = os.path.join(_lk_dir, 'tall.png')
Image.new('RGB', (100, 300), (255, 255, 255)).save(_lk_tall)
_lk_doc = Document(812, 1218, dpi=203)
_lk = _lk_doc.add_image_element(_lk_wide)
_lk_t = _lk_doc.add_image_element(_lk_tall)
check("a new picture starts locked, in its own shape, 200 dots on its longer side",
      _lk.ratio_locked and (_lk.width, _lk.height) == (200, 50)
      and _lk_t.ratio_locked and (_lk_t.width, _lk_t.height) == (67, 200),
      ((_lk.width, _lk.height), (_lk_t.width, _lk_t.height)))
check("an image made in code starts unlocked, as it always did",
      not ImageElement(0, 0, 40, 40).ratio_locked)
_lk_props.find('width').write(_lk_doc, [_lk], 300)
_lk_w_then = (_lk.width, _lk.height)
_lk_props.find('height').write(_lk_doc, [_lk], 100)
check("locked, a typed Width or Height brings the other along",
      _lk_w_then == (300, 75) and (_lk.width, _lk.height) == (400, 100),
      (_lk_w_then, (_lk.width, _lk.height)))
check("unlocking changes nothing, and then a side stretches on its own",
      _lk_doc.set_image_locked(_lk, False) and (_lk.width, _lk.height) == (400, 100))
_lk_props.find('height').write(_lk_doc, [_lk], 300)
check("...so the picture can be stretched", (_lk.width, _lk.height) == (400, 300)
      and not _lk.in_shape())
_lk_doc.set_image_locked(_lk, True)
check("locking a stretched picture puts its height back in proportion to its width",
      _lk.ratio_locked and (_lk.width, _lk.height) == (400, 100) and _lk.in_shape())
_lk_snap = _lk_doc.snapshot()
_lk_doc.set_image_locked(_lk, False)
_lk_doc.restore(_lk_snap)
_lk = [el for el in _lk_doc.elements if el.image_path == _lk_wide][0]
check("the lock is part of the label's history", _lk.ratio_locked)

# The canvas's handles, locked: the side the handle moves decides, and at a
# corner the side moved further; the edges the handle leaves stay put
_lk.x, _lk.y, _lk.width, _lk.height = 100, 100, 400, 100
_lk_o = geometry.resize_origin(_lk)
geometry.resize_by_handle(_lk_doc, _lk, 'mr', 200, 0, _lk_o)
_lk_mr = (_lk.x, _lk.y, _lk.width, _lk.height)
geometry.resize_by_handle(_lk_doc, _lk, 'bm', 0, 50, _lk_o)
_lk_bm = (_lk.x, _lk.y, _lk.width, _lk.height)
geometry.resize_by_handle(_lk_doc, _lk, 'tl', 40, 0, _lk_o)
_lk_tl = (_lk.x, _lk.y, _lk.width, _lk.height)
check("locked, a side handle's side decides and the other follows the shape",
      _lk_mr == (100, 100, 600, 150) and _lk_bm == (100, 100, 600, 150),
      (_lk_mr, _lk_bm))
check("locked, a corner keeps the opposite corner where it was",
      _lk_tl == (140, 110, 360, 90), _lk_tl)
geometry.resize_by_handle(_lk_doc, _lk, 'br', 5000, 5000, _lk_o)
check("locked, a drag past the label stops where the label stops either side",
      (_lk.x, _lk.y, _lk.width, _lk.height) == (100, 100, 712, 178)
      and _lk.in_shape(), (_lk.x, _lk.y, _lk.width, _lk.height))
_lk.width, _lk.height = 400, 100
_lk_doc.set_image_locked(_lk, False)
_lk_o = geometry.resize_origin(_lk)
geometry.resize_by_handle(_lk_doc, _lk, 'bm', 0, 50, _lk_o)
check("unlocked, a handle still stretches it", (_lk.width, _lk.height) == (400, 150))
_lk_doc.set_image_locked(_lk, True)

# A group scaled out of shape, and a smaller label: a locked image keeps its
# own, an unlocked one goes with the box
_lk_free = ImageElement(0, 0, 100, 100, image_path=_lk_tall)
geometry.scale_element(_lk_doc, _lk, 0, 0, 2.0, 1.0)
geometry.scale_element(_lk_doc, _lk_free, 0, 0, 2.0, 1.0)
check("scaled with a group, a locked image follows the height in its own shape",
      (_lk.width, _lk.height) == (400, 100) and (_lk_free.width, _lk_free.height) == (200, 100),
      ((_lk.width, _lk.height), (_lk_free.width, _lk_free.height)))
_lk.x, _lk.y = 100, 100
_lk_doc.set_label_size(300, 1218)
check("a smaller label shrinks a locked image with its shape kept",
      (_lk.x, _lk.y, _lk.width, _lk.height) == (100, 100, 200, 50),
      (_lk.x, _lk.y, _lk.width, _lk.height))
_lk_doc.set_label_size(812, 1218)

# Replace keeps a locked image's width and takes the new picture's shape
_lk.x, _lk.y, _lk.width, _lk.height = 100, 100, 400, 100
_lk_doc.replace_image(_lk, _lk_tall)
# 400 wide, three times as tall: 1200, so up the label until it ends on it
check("replacing a locked image keeps its width, in the new picture's shape",
      (_lk.x, _lk.y, _lk.width, _lk.height) == (100, 18, 400, 1200),
      (_lk.x, _lk.y, _lk.width, _lk.height))

# Reopened: locked if saved in its own shape, unlocked if saved stretched
_lk_save = Document(812, 1218, dpi=203)
_lk_in = _lk_save.add_image_element(_lk_wide)
_lk_out = _lk_save.add_image_element(_lk_tall)
_lk_save.set_image_locked(_lk_out, False)
_lk_out.width = 150
_lk_back = [el for el in zpl_parser.parse_zpl(_lk_save.to_zpl())[0].elements
            if isinstance(el, ImageElement)]
check("reopened, an image saved in its own shape is locked, one saved stretched isn't",
      [el.ratio_locked for el in _lk_back] == [True, False],
      [(el.width, el.height, el.ratio_locked) for el in _lk_back])

if _pp.available():
    _lk_pdfs = pdf_samples.make(tempfile.mkdtemp(prefix="linuxzpl-lockpdf-"))
    _lk_pd = Document(812, 1218, dpi=203)
    _lk_page = _lk_pd.add_image_element(_lk_pdfs['pages'], page=2)
    check("a PDF page starts locked, at its actual size",
          _lk_page.ratio_locked and (_lk_page.width, _lk_page.height) == (609, 406)
          and _lk_page.actual_size(203) == (609, 406))
    _lk_pd.set_image_locked(_lk_page, False)
    _lk_page.x, _lk_page.y, _lk_page.width, _lk_page.height = 30, 40, 200, 500
    check("Actual Size puts a stretched PDF page back to its true size, where it is",
          _lk_pd.actual_size_image(_lk_page)
          and (_lk_page.x, _lk_page.y, _lk_page.width, _lk_page.height) == (30, 40, 609, 406))
    check("...and changes nothing when it is there already",
          not _lk_pd.actual_size_image(_lk_page))
    _lk_pd.crop_image(_lk_page, (0.0, 0.0, 0.5, 0.5))
    _lk_page.width, _lk_page.height = 100, 100
    _lk_pd.actual_size_image(_lk_page)
    # Half of 609 dots is 304.5, which rounds to the even 304
    check("a cropped page's Actual Size is the part kept at its true size",
          (_lk_page.width, _lk_page.height) == (304, 203), (_lk_page.width, _lk_page.height))
    _lk_big = _lk_pd.add_image_element(_lk_pdfs['letter'])
    _lk_pd.actual_size_image(_lk_big)
    check("Actual Size of a page bigger than the label fits it, its shape kept",
          (_lk_big.x, _lk_big.width, _lk_big.height) == (0, 812, 1050), (_lk_big.width, _lk_big.height))
    _lk_reopened = [el for el in zpl_parser.parse_zpl(_lk_pd.to_zpl())[0].elements
                    if isinstance(el, ImageElement)]
    check("a picture, or a PDF image opened again, has no actual size to go back to",
          _lk.actual_size(203) is None
          and all(el.actual_size(203) is None for el in _lk_reopened)
          and not _lk_pd.actual_size_image(_lk_reopened[0]))

print()
print(("ALL CHECKS PASSED" if not fails else f"{len(fails)} FAILED: {fails}"))
sys.exit(1 if fails else 0)