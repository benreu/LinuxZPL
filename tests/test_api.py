"""The Python API: zplcore.Label."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import _isolate  # noqa: F401

from PIL import ImageChops

from zplcore import Label, fonts, parser, renderer

failures = 0


def check(name, cond):
    global failures
    print(('ok   ' if cond else 'FAIL ') + name)
    if not cond:
        failures += 1


def raises(exc, fn, *args, **kw):
    try:
        fn(*args, **kw)
    except exc:
        return True
    except Exception:
        return False
    return False


import linuxzpl
check("no GUI toolkit was imported",
      not any(m in sys.modules for m in ('gi', 'PySide2', 'tkinter')))
check("linuxzpl re-exports Label", linuxzpl.Label is Label)

TEMPLATE = ("^XA^DFFMT^FS\n^FO10,10^A0N,30,30^FN1\"name\"^FS\n"
            "^FO10,60^A0N,30,30^FN2^FS\n^FO10,110^A0N,30,30^FDFixed^FS\n"
            "^FO10,160^A0N,30,30^FD0001^SN0001,1,Y^FS\n^XZ")
label = Label.from_zpl(TEMPLATE)

check("field_numbers", label.field_numbers == [1, 2])

label[1] = "Hello"
label.fill({2: "World"})
zpl = label.to_zpl()
check("^FN data is written as ^FD", '^FDHello' in zpl and '^FDWorld' in zpl)
check("no ^FN or ^DF is left", '^FN' not in zpl and '^DF' not in zpl)

label.fill(f1="Again")
check("keyword fields: f1", '^FDAgain' in label.to_zpl())
label[1] = 42
check("a non-str is written as text", '^FD42' in label.to_zpl())

other = Label.from_zpl(TEMPLATE)
other[1] = "Other"
check("fill twice does not leak", 'Hello' not in other.to_zpl()
      and '^FN1' in Label.from_zpl(TEMPLATE).to_zpl(template=True))
check("the template is untouched by an output",
      label.to_zpl() == label.to_zpl() and label.field_numbers == [1, 2])

tpl = Label.from_zpl(TEMPLATE)
tpl.set_prompt(1, "who")
out = tpl.to_zpl(template=True)
check("template=True keeps ^FN and ^DF and writes prompts",
      '^FN1"who"' in out and '^DFFMT' in out)
tpl.set_prompt(1, 'Lot^No "A"')
check("a prompt's ^, ~ and \" are written as spaces, which ZPL can carry",
      '^FN1"Lot No  A "^FS' in tpl.to_zpl(template=True))

label.copies = 5
check("copies writes ^PQ5", '^PQ5' in label.to_zpl())

label.set_data("Fixed", "Changed")
check("set_data by text", '^FDChanged' in label.to_zpl() and 'Fixed' not in label.to_zpl())
label.set_data(2, "ByIndex")
check("set_data by index", '^FDByIndex' in label.to_zpl())

label.serial(start=100, increment=2, leading_zeros=False)
check("serial writes ^SN", '^SN100,2,N' in label.to_zpl())

check("bad field number", raises(ValueError, label.__setitem__, 0, 'x')
      and raises(ValueError, label.__setitem__, 10000, 'x')
      and raises(ValueError, label.__setitem__, '1', 'x'))
check("None data is refused", raises(ValueError, label.__setitem__, 1, None))
check("bad copies", raises(ValueError, setattr, label, 'copies', 0))
check("set_data finds nothing", raises(KeyError, label.set_data, 'nope', 'x'))
check("set_data on an element with no data",
      raises(IndexError, label.set_data, 99, 'x'))
check("serial on a template with none",
      raises(KeyError, Label.from_zpl("^XA^FO1,1^FDx^FS^XZ").serial, 1))
check("a missing file is OSError", raises(OSError, Label.load, '/nonexistent/l.zpl'))

# round trip, and agreement with the command line
again, _ = parser.parse_zpl(zpl, renderer.ZPLRenderer())
check("the output parses back", len(again.elements) == 4)

with tempfile.TemporaryDirectory() as d:
    src = os.path.join(d, 't.zpl')
    open(src, 'w').write(TEMPLATE)
    cli_out = os.path.join(d, 'cli.zpl')
    sys.argv = ['linuxzpl.py', '--load-file', src, '--field', '1=Hello',
                '--field', '2=World', '--save-file', cli_out]
    check("the CLI succeeds", linuxzpl.main() == 0)
    api = Label.load(src)
    api.fill({1: 'Hello', 2: 'World'})
    check("API output equals --save-file's", api.to_zpl() == open(cli_out).read())
    written = api.save(os.path.join(d, 'api'))
    check("save adds .zpl", written.endswith('api.zpl') and os.path.exists(written))

    image = api.render()
    check("render gives an image of the label's size",
          image.size == (api._template.label_width, api._template.label_height)
          and image.getbbox() is not None)
    png = os.path.join(d, 'l.png')
    api.save_image(png)
    check("save_image writes a file", os.path.getsize(png) > 0)

# A field in a downloaded font is drawn in that font, found on this machine by
# its printer name, and so in the box the element gives it. Drawn in no font of
# its own it was DejaVu Sans at one full font width per character, twice as wide.
for turn in 'NRIB':
    downloaded = Label.from_zpl(f"^XA^PW900^LL900^FO20,20^A@{turn},60,60,"
                                "E:DEJAVUSA.TTF^FDIllinois 111^FS^XZ")
    box = downloaded.elements[0]
    left, top, right, bottom = ImageChops.invert(
        downloaded.render().convert('L')).getbbox()
    along = ((left - box.x, box.x + box.width - right) if turn in 'NI' else
             (top - box.y, box.y + box.height - bottom))
    # within a dot: an l is a little taller than the 3/4 of the box over its
    # baseline, and rises out of it as it prints
    check(f"render draws ^A@{turn} text in its own font, filling its box",
          left >= box.x - 1 and top >= box.y - 1
          and right <= box.x + box.width + 1
          and bottom <= box.y + box.height + 1 and max(along) <= 10)

# A Code 128's printed line too, in the font its ^A@ names: what a text field
# in it draws, 6 dots under the bars.
line_font = fonts.file_for_family('DejaVu Serif')
if line_font:
    name = fonts.printer_font_name(line_font)
    lined = Label.from_zpl(f"^XA^PW400^LL150^FO20,20^A@N,40,40,E:{name}.TTF"
                           "^BCN,60^FD12345^FS^XZ")
    apart = Label.from_zpl("^XA^PW400^LL150^FO20,20^BCN,60,N^FD12345^FS"
                           f"^FO20,86^A@N,40,40,E:{name}.TTF^FD12345^FS^XZ")
    check("render draws a barcode's line in the font its ^A@ names",
          lined.render().tobytes() == apart.render().tobytes())
else:
    print("SKIPPED: DejaVu Serif is not installed")

IDENTIFIED = ("^XA^FO10,10^FXid:customer^A0N,30,30^FDplaceholder^FS\n"
         "^FO10,60^FX id: sku ^BCN,60^FD000000^FS\n"
         "^FO10,140^FXid:customer^A0N,30,30^FDagain^FS\n"
         "^FO10,200^FXnote only^A0N,30,30^FDkeep^FS^XZ")
tagged = Label.from_zpl(IDENTIFIED)
check("ids lists the tags once each, in order", tagged.ids == ['customer', 'sku'])
tagged['customer'] = 'ACME'
tagged.fill(sku='123456')
out = tagged.to_zpl()
check("an ID fills every element carrying it",
      out.count('^FDACME') == 2 and 'placeholder' not in out and 'again' not in out)
check("an ID fills a barcode", '^FD123456' in out)
check("an untagged element is left alone", '^FDkeep' in out)
check("the tag survives the fill", out.count('id:customer') == 2)
check("the template is not touched", 'placeholder' in Label.from_zpl(IDENTIFIED).to_zpl())
check("an ID is readable back", tagged['sku'] == '123456' and 'sku' in tagged)
check("an unknown ID is a KeyError", raises(KeyError, tagged.__setitem__, 'nope', 'x'))
check("an unknown keyword is a KeyError", raises(KeyError, tagged.fill, nope='x'))
check("an ID takes no None", raises(ValueError, tagged.__setitem__, 'sku', None))
del tagged['sku']
check("an ID can be unset", 'sku' not in tagged and '^FD000000' in tagged.to_zpl())
mixed = Label.from_zpl("^XA^DFF^FS^FO1,1^FXid:a^A0N,30,30^FN1^FS^XZ")
mixed['a'] = 'byid'
check("an ID fills an ^FN element too", '^FDbyid' in mixed.to_zpl())
mixed[1] = 'bynumber'
check("the ^FN value wins over an ID", '^FDbynumber' in mixed.to_zpl())

# Data holding ^ or ~ is written as ^FH escapes: raw, a ^XZ^XA in it split
# one label into two and a ~JR in it reset the printer.
ONE_FIELD = "^XA^FO50,50^A0N,30,30^FN1^FS^XZ"
split = Label.from_zpl(ONE_FIELD)
split[1] = "x^XZ^XA^FO0,0^FDy"
split_zpl = split.to_zpl()
split_back, _ = parser.parse_zpl(split_zpl, renderer.ZPLRenderer())
check("a ^XZ^XA in the data stays one label",
      split_zpl.count('^XA') == 1 and split_zpl.count('^XZ') == 1
      and len(split_back.elements) == 1
      and split_back.display_text(split_back.elements[0]) == "x^XZ^XA^FO0,0^FDy")
reset = Label.from_zpl(ONE_FIELD)
reset.fill({1: "Smith ^ Sons ~JR"})
reset_zpl = reset.to_zpl()
check("a ~JR in the data is no command",
      not any(cmd == '~JR' for cmd, _ in parser.tokenise(reset_zpl))
      and '^FH_^FDSmith _5E Sons _7EJR^FS' in reset_zpl)
check("and the label still renders", reset.render().getbbox() is not None)
counted = Label.from_zpl("^XA^FO50,50^A0N,30,30^FD0001^SN0001,1,Y^FS^XZ")
counted.serial(start='A^1', increment=2, leading_zeros=True)
check("a serial start holding ^ keeps its ^SN whole",
      ('^SN', 'A_5E1,2,Y') in parser.tokenise(counted.to_zpl()))
# Named by ID, by its data or as the serial field, a serial number is changed
# where the printer reads it: its ^SN, and a ^FD the file has the number in too
for field, wanted in (("^SN0001,1,Y", "^FD^SN0500,1,Y^FS"),
                      ("^FD0001^SN0001,1,Y", "^FD0500^SN0500,1,Y^FS")):
    zpl = f"^XA^FXid:no\n^FO50,50^A0N,30,30{field}^FS^XZ"
    by_id, by_data, by_serial = (Label.from_zpl(zpl) for _ in range(3))
    by_id['no'] = '0500'
    by_data.set_data('0001', '0500')
    by_serial.serial('0500', leading_zeros=True)
    check(f"a serial number of {field} is filled in every way there is",
          all(wanted in made.to_zpl() for made in (by_id, by_data, by_serial)))
    check("and drawn", by_id.render().tobytes() == Label.from_zpl(
        "^XA^FO50,50^A0N,30,30^FD0500^FS^XZ").render().tobytes())
recall = Label.from_zpl("^XA^XFE:FMT.ZPL^FS^FN1^FDold^FS^FN2^FH^FDa_41^FS^XZ")
recall.fill({1: "x^y", 2: "b~c"})
recall_zpl = recall.to_zpl()
check("a recall call's values are escaped too, under a pair's own ^FH if it has one",
      '^FN1^FH_^FDx_5Ey^FS' in recall_zpl and '^FN2^FH_^FDb_7Ec^FS' in recall_zpl
      and recall_zpl.count('^XA') == 1)

print(f"\n{failures} failure(s)" if failures else "\nall passed")
sys.exit(1 if failures else 0)
