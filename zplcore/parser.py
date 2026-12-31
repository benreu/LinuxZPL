"""
Reading a .zpl file back into a Document.

Parsing is deliberately tolerant: an unrecognised command is skipped rather
than treated as an error, and a missing parameter falls back to the element
default, so ZPL written by another tool still opens.
"""

import base64
import io
import os
import re
from typing import Optional, Tuple

from . import databar
from . import fields as zpl_fields
from . import geometry
from . import fonts as zpl_fonts
from . import graphic_store
from . import graphics
from . import symbology as symbologies
from . import transforms as zpl_transforms
from .model import (MAX_SERIES_ORIGINS, ID_TAG, ORIENTATIONS, BarcodeElement,
                    CircleElement, DiagonalLineElement, Document,
                    EllipseElement, FieldBlock, FrameElement,
                    GraphicSymbolElement, ImageElement, StoredGraphicElement,
                    TextBlock, TextElement)

NOPRINT_KEY = '^FXDESIGNER_NOPRINT:'
NOPRINT_MARKER = '^FXDESIGNER_NOPRINT'
DPI_KEY = '^FXDESIGNER_DPI:'
PREVIEW_KEY = '^FXDESIGNER_PREVIEW:'
PATH_KEY = '^FXDESIGNER_PATH:'
GROUP_KEY = '^FXDESIGNER_GROUP:'
# Every key the designer writes starts with this; an ^FX that does not is the
# author's own comment.
DESIGNER_KEY = '^FXDESIGNER_'

# The same keys as the tokeniser sees them: ^FX is the command, the rest is
# its parameters.
NOPRINT_PARAM = NOPRINT_MARKER[len('^FX'):]
DPI_PARAM = DPI_KEY[len('^FX'):]
PREVIEW_PARAM = PREVIEW_KEY[len('^FX'):]
PATH_PARAM = PATH_KEY[len('^FX'):]
GROUP_PARAM = GROUP_KEY[len('^FX'):]
DESIGNER_PARAM = DESIGNER_KEY[len('^FX'):]

# (no-print flag, group id) - what the designer markers ahead of a field ask
# of it, and the value of having asked nothing.
_NO_PENDING = (False, None)


def parse_label_size(zpl_content: str) -> Tuple[Optional[int], Optional[int]]:
    """The ^PW / ^LL label size recorded in the file, if it has one."""
    pw = re.search(r'\^PW(\d+)', zpl_content)
    ll = re.search(r'\^LL(\d+)', zpl_content)
    return (int(pw.group(1)) if pw else None,
            int(ll.group(1)) if ll else None)


COMMAND = re.compile(
    r'([\^~])([A-Za-z0-9@]{2})((?:(?!\^|~[A-Za-z0-9@]{2})[\s\S])*)', re.S)

# The codec a file's ^CI names, for one that is not UTF-8. The single-byte
# sets: 0-12 are Code Page 850 with a few national replacements (which are
# ASCII positions, so cp850 reads their bytes as the printer stores them), 13
# is CP850 itself, 27 and 31-36 the Windows code pages the manual lists, and
# 15 Shift-JIS, which Python knows. Not here, and so refused rather than
# guessed: 14, 16, 24 and 26, whose meaning is a *.DAT table on the printer,
# and 28-30, which are Unicode and so already tried. No ^CI at all reads as 0,
# the power-up value - a printer given such a file would read it that way.
_CODE_PAGES = {**{n: 'cp850' for n in range(14)},
               15: 'shift_jis', 27: 'cp1252', 31: 'cp1250', 33: 'cp1251',
               34: 'cp1253', 35: 'cp1254', 36: 'cp1255'}
_FIRST_ENCODING = re.compile(rb'\^CI(\d+)')


def decode_file(raw: bytes) -> Tuple[str, Optional[str]]:
    """The text of a .zpl file's bytes, and the code page it had to be read
    with - None for a UTF-8 file, which is every file this designer writes.

    Every read used to be open(..., encoding='utf-8'), so a file whose
    accents were single bytes - a ^CI0 file with é as 0x82, the way a printer
    at power-up reads it, or a ^CI27 one with é as 0xE9 - did not open at all.
    Now the ^CI the file declares picks the codec, and the caller says which
    one was used: the saved file will be UTF-8 with ^CI28 (see
    Document._encoding_zpl), which prints the same glyphs, but a file that
    relied on a printer's saved setting rather than its own ^CI will have
    been read as CP850 and may show the wrong accents - worth a look before
    a save converts them.

    A BOM is honoured first, as the manual's own alternative to ^CI: UTF-16
    by its BOM, and utf-8-sig so a UTF-8 BOM is dropped rather than left as
    a stray character ahead of ^XA. A ^CI whose bytes cannot be read - one of
    the table-driven Asian sets, or a ^CI28 that is not UTF-8 - raises rather
    than guesses, since a wrong guess would be written back as real text on
    the next save.
    """
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return raw.decode('utf-16'), None
    try:
        return raw.decode('utf-8-sig'), None
    except UnicodeDecodeError:
        pass
    match = _FIRST_ENCODING.search(raw)
    number = int(match.group(1)) if match else 0
    codec = _CODE_PAGES.get(number)
    if codec is None:
        raise ValueError(f"not UTF-8, and its ^CI{number} encoding is not one "
                         f"this designer can read")
    try:
        return raw.decode(codec), codec
    except UnicodeDecodeError as e:
        raise ValueError(f"not UTF-8, and does not read as ^CI{number} "
                         f"({codec}) either: {e}") from e


def read_file(path: str) -> Tuple[str, Optional[str]]:
    """A .zpl file as text, and the code page it had to be read with, if any.
    See decode_file."""
    with open(path, 'rb') as f:
        return decode_file(f.read())

# ZPL's own factory default font, used by any field that carries neither an ^A
# of its own nor a ^CF before it. No orientation: ^CF has no such parameter,
# and a field relying on it turns with ^FW alone.
DEFAULT_FONT = {'code': 'A', 'height': 9, 'width': 5, 'name': None,
                'spec': None, 'matrix': False}

# ^FW's power-up value: the orientation of every field that has an orientation
# parameter and leaves it out - an ^A with no letter, a field with no ^A at
# all, a barcode command with no letter. A running default like ^CF and ^BY.
DEFAULT_ORIENTATION = 'N'
_ORIENTATION_LETTERS = frozenset(code for _label, code in ORIENTATIONS)

# ^BY's running defaults, which every later barcode inherits unless it is
# followed by another ^BY. `height` is None rather than a number to record that
# no ^BY has given one, which is a different thing from one having given 100.
DEFAULT_BARCODE = {'module_width': 2, 'ratio': 3.0, 'height': None}

# The height ^BY has when a printer is switched on, which a QR code's ^FO is
# measured by (geometry.named_offset).
POWER_UP_BY_HEIGHT = 10

# What a ^BC with no height of its own draws when no ^BY supplied one either.
# ZPL's power-up default is 10 dots, which a printer honours and which would
# make such a barcode a hairline on the canvas, so this is deliberately not it.
# Recorded as a deviation in FUNCTIONAL_SPEC.md section 18.
DESIGNER_BAR_HEIGHT = 100

# Commands the parser can skip without choking. Whether skipping one is worth
# telling the user about is a separate question, answered by workflow.MODELLED.
STRUCTURAL = {'^XA', '^XZ', '^FS', '^FX', '^CI', '^CF', '^LH', '^PR', '^MD',
              '^LT', '^LS', '^PO', '^MN', '^MM', '^MT', '^JM', '^FW'}

# The printer's own settings a format can change: print speed (^PR), darkness
# relative to the configured value (^MD), what happens to a label once printed
# (^MM), how the media is tracked (^MN) and whether it takes a ribbon (^MT).
# Each stays in force after the job that set it, and none says anything about
# where a field sits.
MEDIA_SETTINGS = ('^PR', '^MD', '^MM', '^MN', '^MT')

# The commands that say something about a field, and so open one at the
# running field origin when no ^FO/^FT has opened it yet. The ^A fonts and the
# ^B symbologies are matched by prefix in _belongs_to_field; ^BY is not a
# field command, and is read before anything reaches that test.
FIELD_COMMANDS = frozenset({'^FB', '^TB', '^FP', '^FR', '^GS', '^GB', '^GC',
                            '^GD', '^GE', '^GF', '^IM', '^XG', '^FN', '^SN',
                            '^SF', '^FC', '^FH', '^FD', '^FV'})


def _belongs_to_field(cmd: str) -> bool:
    return cmd in FIELD_COMMANDS or cmd[:2] in ('^A', '^B')


# The commands that give a format something to print, or to store: the ones
# _has_content finds a field drawn by, and the two that recall what the
# printer holds. A format with none of them is set-up.
CONTENT_COMMANDS = frozenset({'^FD', '^FV', '^FN', '^SN', '^GB', '^GC', '^GD',
                              '^GE', '^GF', '^IM', '^XG', '^IL', '^XF'})


def count_labels(zpl_content: str) -> int:
    """How many of the text's ^XA...^XZ formats are labels in themselves.

    parse_zpl reads every format in a file onto one Document. That is right
    for a format that only sets the printer up - ZebraDesigner writes one
    ahead of every label, and its ^MN and ^PR belong to that label - so those
    are not counted. It is wrong for two that each print, or for a template
    and the format that recalls it, and a count above one is how a caller
    knows (workflow.warn_several_labels).
    """
    tokens = tokenise(_expand_hidden(canonicalise(zpl_content)[0]))
    labels, counted = 0, True       # nothing before the first ^XA is a format
    for cmd, _ in tokens:
        if cmd == '^XA':
            counted = False
        elif not counted and cmd in CONTENT_COMMANDS:
            labels, counted = labels + 1, True
    return labels


def read_field_origin(params: str) -> tuple:
    """^FOx,y,z (and ^FT's same three) - as (x, y, justification), each None
    where the file gave none.

    The field origin is printer state rather than part of one field: it
    survives ^FS, so a field with no ^FO of its own prints at the last one
    set, and at 0,0 when none has been since ^XA. The manual's ^IS example
    (page 243) prints both: its border has no ^FO anywhere before it, and
    ^FDARTICLE#^FS lands at the ^FO15,180 an earlier, empty field set.

    What a coordinate left out means is the command's: ^FO's is 0, so
    ^FO,20,20 (page 127's own spelling) is 0,20, while ^FT's is wherever the
    last field ended (page 200). Demanding two numbers did not degrade such a
    field - it dropped every command up to its ^FS, silently, and the next
    save or print made that permanent.
    """
    parts = params.split(',')

    def number(index):
        if len(parts) > index:
            match = re.match(r'\s*(-?\d+)', parts[index])
            if match:
                return int(match.group(1))
        return None

    return number(0), number(1), number(2)


def read_multiple_origins(params: str) -> tuple:
    """^FMx1,y1,x2,y2,... - one (x, y) for each symbol of a series, or None
    for one the file excludes with e.

    A pair that is not two numbers excludes its symbol as e does: the manual
    gives no default ("a value must be specified"), and a symbol with half an
    origin has nowhere to print. An ^FM with nothing after it names no
    origins at all, and places nothing.
    """
    if not params.strip():
        return ()
    parts = [part.strip() for part in params.split(',')]
    origins = []
    # At most sixty, as the manual says.
    for index in range(0, min(len(parts), 2 * MAX_SERIES_ORIGINS), 2):
        pair = (parts[index:index + 2] + [''])[:2]
        try:
            origins.append((int(pair[0]), int(pair[1])))
        except ValueError:
            origins.append(None)
    return tuple(origins)


def tokenise(zpl_content: str):
    """Every command in the source, as (name, parameters) pairs.

    A ZPL command is a caret (or tilde) plus exactly two characters, and its
    parameters run to the next caret - wherever the newlines happen to fall.
    Reading line by line missed any command that did not start one, which is
    how `^FO45,50^BY3` lost its module width and `^A0N,70,70^BCN,...` lost
    both of its commands.

    Two characters is also what makes the font family fall out for free: ^A0,
    ^AF and ^A@ are one command whose second character is the font.
    """
    return [(m.group(1) + m.group(2).upper(), m.group(3))
            for m in COMMAND.finditer(zpl_content)]


# The three characters ZPL parses by rather than reads as data, and the
# command that moves each. ^CC, ^CT and ^CD (and their ~ twins) take one
# character - the new value - and it is in force from the very next byte:
# `^CC/` is followed by `/FO`, not `^FO`, and put back with `/CC^`.
REDEFINES = {'CC': 'format', 'CT': 'control', 'CD': 'delimiter'}
_DEFAULT_CHARACTERS = {'format': '^', 'control': '~', 'delimiter': ','}

# What COMMAND accepts as the two characters of a name. A prefix that is not
# followed by two of these starts nothing: the regex skips it, and so a bare
# `~` in ^FC's parameters is data rather than the start of a tilde command.
_NAME_CHARS = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789@')

# Commands whose parameters are free text rather than a delimited list. The
# delimiter is never rewritten inside them: a `;` in ^FD data under ^CD; is
# a semicolon, and ^FXDESIGNER_GROUP:1,2 keeps its own comma.
_FREE_TEXT = {'FD', 'FV', 'FX', 'FN'}

# Commands that begin with a delimited list and end with a data payload - hex
# or :Z64: - in which nothing is a delimiter, however it is currently spelled.
# Only this many leading parameters are rewritten.
_LEADING_PARAMETERS = {'GF': 4, 'DG': 3, 'DY': 5}

# The ^FH escape for each default character a field's data may hold literally
# once that character no longer starts a command.
_ESCAPES = {'^': '5E', '~': '7E', '_': '5F'}


def canonicalise(zpl_content: str) -> tuple:
    """The text with ZPL's default control characters restored, and every
    ^CC/^CT/^CD (or ~) that moved one, as written, in the order found.

    The tokeniser above knows only the defaults. Rather than teach it, and
    every parameter split after it, that `,` might be `;` today, a label that
    moves a character is rewritten once, here, into the label it would have
    been with the defaults - and the redefinitions themselves are left out,
    since that label no longer needs them. Everything downstream, the writer
    included, then sees ordinary ZPL: a save writes the standard characters
    and no redefinition, so the saved file prints the same label but no longer
    changes the printer's settings, which the load notice says.

    This is a scan and not a regex because the second redefinition is spelled
    with the first one's character: after `^CC/` the restoring command is
    `/CC^`, which no fixed pattern sees. The characters in force are tracked
    from the start of the text, where they are always the defaults - nothing
    but these commands can change them, so the first one is always spelled
    with `^` or `~`, and a text holding none of the six spellings holds no
    redefinition at all. That check is the fast path: it returns the text it
    was given, the same object, and every file that never used the feature
    takes it.

    The scan mirrors COMMAND, so a label it does rewrite tokenises as the
    printer would have read it: a prefix starts a command only when two name
    characters follow, and parameters run to the next format prefix or to a
    control prefix that starts a command. A prefix that starts nothing is
    written as its default and skipped by the regex exactly as a stray `^` is
    today. The text is scanned as a printer scans it, so a `^CC` inside ^FD
    data counts, because on the printer it would; a redefinition with no
    character after it, or a whitespace one, is recorded by its bare spelling
    and changes nothing - Zebra disallows it, and there is no printer
    behaviour to mirror.

    Field data is the one place the rewrite is not a substitution. The point
    of ^CC is to put a literal `^` in a field, and once `^` is the prefix
    again that byte would end the field, so any default character the data
    holds *while it is not in force* becomes the ^FH escape for it - under
    the field's own indicator if it has a ^FH, else under `_` with a ^FH
    supplied ahead of the ^FD, and any `_` already in the data escaped too so
    the new indicator cannot invent an escape. A ^FH written after its ^FD,
    against the manual, is not seen; a ^FX comment gets a space for each such
    character instead, since its content is not modelled and a `^` in it
    would end the comment early.
    """
    if not any(prefix + name in zpl_content
               for prefix in (_DEFAULT_CHARACTERS['format'],
                              _DEFAULT_CHARACTERS['control'])
               for name in REDEFINES):
        return zpl_content, []

    chars = dict(_DEFAULT_CHARACTERS)
    found = []
    out = []
    indicator = None    # the ^FH of the field being read, if it has one
    i, n = 0, len(zpl_content)

    def starts_command(at):
        """Whether the prefix at `at` begins a command, by COMMAND's rule."""
        return (at + 2 < n and zpl_content[at + 1] in _NAME_CHARS
                and zpl_content[at + 2] in _NAME_CHARS)

    def parameters_end(at):
        """Where the parameters that begin at `at` stop."""
        while at < n:
            ch = zpl_content[at]
            if ch == chars['format']:
                return at
            if ch == chars['control'] and starts_command(at):
                return at
            at += 1
        return n

    while i < n:
        ch = zpl_content[i]
        if ch != chars['format'] and ch != chars['control']:
            out.append(ch)
            i += 1
            continue
        default = (_DEFAULT_CHARACTERS['format'] if ch == chars['format']
                   else _DEFAULT_CHARACTERS['control'])
        if not starts_command(i):
            out.append(default)
            i += 1
            continue
        name = zpl_content[i + 1:i + 3]
        upper = name.upper()
        role = REDEFINES.get(upper)
        if role is not None:
            new = zpl_content[i + 3:i + 4]
            if new and not new.isspace():
                found.append(zpl_content[i:i + 4])
                chars[role] = new
                i += 4
            else:
                found.append(zpl_content[i:i + 3])
                i += 3
            continue
        end = parameters_end(i + 3)
        params = zpl_content[i + 3:end]
        i = end
        if upper in ('FO', 'FT', 'FM', 'FS'):
            indicator = None
        elif upper == 'FH':
            indicator = zpl_fields.read_hex_indicator(params)
        # The default characters that may sit in data as literals: each one
        # that is not, at this moment, what starts a command.
        literal = [c for c, role in (('^', 'format'), ('~', 'control'))
                   if chars[role] != c]
        if upper in ('FD', 'FV'):
            if any(c in params for c in literal):
                if indicator is None:
                    indicator = '_'
                    out.append(default + 'FH' + indicator)
                    literal.append('_')
                params = ''.join(indicator + _ESCAPES[c] if c in literal else c
                                 for c in params)
        elif upper == 'FX':
            params = ''.join(' ' if c in literal else c for c in params)
        elif upper not in _FREE_TEXT and chars['delimiter'] != ',':
            keep = _LEADING_PARAMETERS.get(upper)
            if keep is None:
                params = params.replace(chars['delimiter'], ',')
            else:
                # A bounded split touches only the first `keep` delimiters;
                # the payload, whatever it holds, stays in the last piece.
                params = ','.join(params.split(chars['delimiter'], keep))
        out.append(default + name + params)
    return ''.join(out), found


def control_redefinitions(zpl_content: str) -> list:
    """Every ^CC/^CT/^CD (or ~) in the text, as written, in the order found."""
    return canonicalise(zpl_content)[1]


def _expand_hidden(zpl_content: str) -> str:
    """Decode ^FXDESIGNER_NOPRINT payloads back into the line stream, in place.

    In place, because list position is z-order: a hidden element expanded at
    the end would come back on top of everything it was drawn behind. The
    marker line tells the parser to flag whatever the next block builds.
    """
    lines = []
    for raw in zpl_content.split('\n'):
        stripped = raw.strip()
        if stripped.startswith(NOPRINT_KEY):
            try:
                body = base64.b64decode(stripped[len(NOPRINT_KEY):]).decode('utf-8')
            except Exception:
                continue
            lines.append(NOPRINT_MARKER)
            lines.extend(body.split('\n'))
        else:
            lines.append(raw)
    return '\n'.join(lines)


def _decode_gfa_image(x: int, y: int, params: str, preview_b64, path_hint):
    """An image element from a ^GF field, best source first.

    The 1-bit data is the only thing a printer needs, but it is also the worst
    thing to edit from - it has already been dithered. So the original file
    wins, then the embedded JPEG, and the ^GF data is the last resort (and the
    only option for ZPL that came from another tool).

    The size is the image's own. ^GF rows are whole bytes, so its width is
    a multiple of 8 dots; the designer's preview is saved at the element's
    width, and says what it was - a 203 dot image came back 208 wide, and
    was drawn again stretched by the 5 dots of padding. A ^GF from another
    program has no preview, and is the whole raster it prints.

    The ^GF's dots are kept as what prints until the image is resized or
    replaced, so a label that is only opened and saved sends the same dots.
    """
    decoded = graphics.decode(params)
    header = graphics.header(params)
    bpr = decoded[1] if decoded else (header[3] if header else 0)
    if bpr <= 0:
        return None
    gf_w = bpr * 8
    # The row count comes from the data when there is data: ^GF's two byte
    # counts mean different things once it is compressed, and generators
    # disagree about which is which.
    gf_h = (len(decoded[0]) // bpr) if decoded else (header[2] // bpr)

    preview = None
    if preview_b64:
        try:
            from PIL import Image
            jpeg_data = base64.b64decode(preview_b64)
            preview = Image.open(io.BytesIO(jpeg_data)).convert('RGB')
        except Exception:
            preview = None
    width = gf_w
    if preview is not None and 0 < preview.width <= gf_w and preview.width > gf_w - 8:
        width = preview.width

    raster = None
    if decoded is not None:
        try:
            import numpy as np
            from PIL import Image
            raw = decoded[0]
            rows = len(raw) // bpr
            arr = np.frombuffer(raw[:rows * bpr], dtype=np.uint8).reshape(rows, bpr)
            unpacked = np.unpackbits(arr, axis=1)[:, :width]
            # A set bit is black; PIL's mode 1 has black as 0.
            raster = Image.fromarray(((1 - unpacked) * 255).astype(np.uint8),
                                     mode='L').convert('1')
        except Exception:
            raster = None

    def finish(element):
        if raster is not None and raster.size == (element.width, element.height):
            element._print_raster = raster
        # Locked if it is in its own shape, as an image the user adds starts:
        # one saved stretched was unlocked to stretch it. Nothing is saved
        # to say which.
        element.ratio_locked = element.in_shape()
        return element

    # 1. Original file still present - highest quality
    if path_hint and os.path.exists(path_hint):
        try:
            return finish(ImageElement(x, y, width, gf_h, image_path=path_hint))
        except Exception:
            pass

    # 2. Embedded JPEG preview - same quality as first import
    if preview is not None:
        return finish(ImageElement(x, y, width, gf_h, _pil_image=preview))

    # 3. Decode the 1-bit ^GF data - last resort
    if raster is not None:
        return finish(ImageElement(x, y, width, raster.height,
                                   _pil_image=raster.convert('RGB')))
    return None


def _capture_image_save(expanded: str, offset: int, spec: str, doc: Document) -> None:
    """^IS: flatten everything drawn before this point and store it.

    Reusing the standalone renderer rather than a third drawing
    implementation: "everything drawn before this point" is exactly what
    running it over the text up to here, and no further, produces. A
    snapshot that fails to render is skipped rather than raised - a bad ^IS
    must not be the reason the rest of the file fails to open.
    """
    from . import renderer as zpl_renderer

    prefix = expanded[:offset]
    if not prefix.rstrip().endswith('^XZ'):
        prefix += '^XZ'
    try:
        image = zpl_renderer.ZPLRenderer(
            width=doc.label_width, height=doc.label_height).render(prefix)
    except Exception:
        return
    graphic_store.store(spec, image)


def _read_stored_graphic(cmd: str, params: str):
    """The device spec and magnification an ^XG/^IM field names.

    ^IM has no magnification of its own - it is, per the ZPL manual,
    "identical to ^XG... except there are no sizing parameters" - so both are
    read the same way and ^IM's is simply always 1,1. That is what lets one
    element class serve both commands.
    """
    parts = [p.strip() for p in params.split(',')]
    spec = parts[0] if parts and parts[0] else 'R:UNKNOWN.GRF'

    def number(index):
        if len(parts) > index and parts[index]:
            try:
                return max(1, min(10, int(parts[index])))
            except ValueError:
                pass
        return 1

    mag_x = number(1) if cmd == '^XG' else 1
    mag_y = number(2) if cmd == '^XG' else 1
    return spec, mag_x, mag_y


def read_field_table(tokens):
    """The values and prompts a format's ^FN#^FD pairs give its fields.

    Read in a pass of its own because a pair can appear *after* the field that
    needs its value - that is exactly what a recall call is, a list of pairs for
    geometry declared earlier - and because one value fills every field sharing
    the number. Gathering them field by field in the main loop could only ever
    see the ones already passed.

    A ^FH in the pair, ahead of its ^FN or between it and the ^FD, is the
    pair's own, and its data is read as a field's is (_field_data).
    """
    table = zpl_fields.FieldTable()
    pending = None
    indicator = None
    for cmd, params in tokens:
        if cmd == '^FN':
            read = zpl_fields.read(params)
            pending = None
            if read is not None:
                number, prompt = read
                table.set_prompt(number, prompt)
                pending = number
        elif cmd == '^FH':
            indicator = zpl_fields.read_hex_indicator(params)
        elif cmd in ('^FD', '^FV') and pending is not None:
            table.set_value(pending, _field_data(params, indicator),
                            variable=(cmd == '^FV'))
            table.set_indicator(pending, indicator)
            pending = None
        elif cmd in ('^FS', '^FO', '^FT', '^FM', '^XA', '^XZ'):
            pending = None
            indicator = None
    return table


def parse_zpl(zpl_content: str, renderer=None) -> Tuple[Document, Optional[int]]:
    """Build a Document from ZPL text.

    Returns the document and the resolution the file records, or None when it
    records none. The caller decides what to do about a mismatch - the "assume
    203 dpi, and say it was assumed" rule lives with the prompt, not here.
    """
    # First, before the label-size regex or anything else reads the text:
    # from here on the file is spelled with ZPL's default characters.
    zpl_content, _ = canonicalise(zpl_content)
    doc = Document()
    width, height = parse_label_size(zpl_content)
    if width:
        doc.label_width = width
    if height:
        doc.label_height = height

    expanded = _expand_hidden(zpl_content)
    tokens = tokenise(expanded)
    # Same matches tokenise() itself found, kept alongside the tokens rather
    # than folded into its return value - `tokenise` is used elsewhere for
    # just the (cmd, params) pairs, and only ^IS needs to know where in the
    # text a token started (see _capture_image_save).
    token_offsets = [m.start() for m in COMMAND.finditer(expanded)]
    doc.fields = read_field_table(tokens)
    loaded_dpi = None
    # Designer markers written in front of a field, held until it is built.
    pending = _NO_PENDING
    # The author's own ^FX comments since the last element was built, held
    # for the next one. Unlike the markers, a field that builds nothing does
    # not use them up: they are prose, and dropping them loses what was said.
    comments = []
    field = None            # commands gathered since the last ^FO
    # ^CF sets the font for every field that does not name one of its own, so
    # it has to be carried between fields rather than gathered into one. ^BY is
    # the same kind of command for barcodes.
    default_font = dict(DEFAULT_FONT)
    default_barcode = dict(DEFAULT_BARCODE)
    # ^FW is the same kind of command for orientation: the turn every field
    # that leaves its own out takes, whether text or barcode.
    default_orientation = DEFAULT_ORIENTATION
    # The ^LH/^LS offset in force. Elements hold the absolute dot position, so
    # the canvas, dragging and clamping never have to know these exist.
    origin = (0, 0)
    # ^FW's justification, in force for every field that names none of its own
    default_justify = None
    home = (0, 0)           # the ^LH in force, which is not always the first
    seen_home = False
    # The last ^FO/^FT, as (x, y, typeset, justification): where a field that
    # names no origin of its own is placed. Kept across ^FS, reset at ^XA -
    # see read_field_origin. A coordinate an ^FT left out is None: the field
    # follows the one before it, which Document.follow_chains resolves once
    # every field is built.
    placed = _HOME_ORIGIN
    # The last font ^A@ named by path, as (name, spec): the one a later ^A@
    # that gives no path means - see read_font.
    named_font = None
    # How many elements came before each ^LR that turned reversing on or off
    turned = []

    def open_field(own_origin):
        opened = _new_field(0, 0, default_font, default_barcode,
                            default_orientation)
        _place(opened, placed, origin, default_justify)
        opened['own_origin'] = own_origin
        return opened

    for index, (cmd, params) in enumerate(tokens):
        if cmd == '^FX':
            key = params.strip()
            if key.startswith(DPI_PARAM):
                try:
                    loaded_dpi = int(key[len(DPI_PARAM):])
                except ValueError:
                    pass
            elif key == NOPRINT_PARAM:
                pending = (True, pending[1])
            elif key.startswith(GROUP_PARAM):
                # The path of groups the next field is in, outermost first;
                # a marker that is not all integers is ignored as a whole.
                try:
                    path = tuple(int(p) for p in key[len(GROUP_PARAM):].split(','))
                except ValueError:
                    pass
                else:
                    pending = (pending[0], path)
            elif field is not None and key.startswith(PREVIEW_PARAM):
                field['preview'] = key[len(PREVIEW_PARAM):]
            elif field is not None and key.startswith(PATH_PARAM):
                field['path'] = key[len(PATH_PARAM):]
            elif key and not key.startswith(DESIGNER_PARAM):
                # A comment the author wrote. One ahead of every field is
                # about the label as a whole - unless it is an ID, which is
                # always the next element's; any other travels with the
                # element it sits in or in front of.
                if field is None and not doc.elements \
                        and not key.startswith(ID_TAG):
                    doc.comments.append(params.rstrip())
                else:
                    comments.append(params.rstrip())
            continue

        if cmd in ('^LH', '^LS', '^LT', '^PO', '^PM', '^LR'):
            # What the format says about the label as a whole. ^LH is a running
            # origin - "this command affects only fields that come after it" -
            # so it is read wherever it appears, like ^CF and ^BY. The document
            # keeps the first one to write back; later ones still land every
            # field in the right absolute place.
            if cmd == '^LH':
                moved = zpl_transforms.read_home(params, home)
                if moved is None:       # no position; the home stays put
                    continue
                home = moved
                if not seen_home:
                    doc.transform.home, seen_home = home, True
            elif cmd == '^LS':
                shift = zpl_transforms.read_shift(params)
                if shift is None:
                    continue
                doc.transform.shift = shift
            elif cmd == '^LT':
                top = zpl_transforms.read_top(params)
                if top is None:
                    continue
                doc.transform.top = top
            elif cmd == '^PO':
                doc.transform.invert = zpl_transforms.read_flag(
                    params, 'I', doc.transform.invert)
            elif cmd == '^PM':
                doc.transform.mirror = zpl_transforms.read_flag(
                    params, current=doc.transform.mirror)
            else:
                was = doc.transform.reverse
                doc.transform.reverse = zpl_transforms.read_flag(params,
                                                                 current=was)
                if doc.transform.reverse != was:
                    turned.append(len(doc.elements))
            if cmd in ('^LH', '^LS', '^PO'):
                # ^PO is here because a shift goes the other way under ^POI.
                # ^LT is not in the offset: it registers the label against the
                # media rather than laying fields out on it, so applying it
                # would move the design on screen to describe a printer
                # adjustment. See zplcore/transforms.py.
                # Through the shared function, not spelled again here: the
                # running home and the document's differ, but a second copy of
                # the arithmetic could have a sign wrong and the round-trip
                # would still look right, since folding in and taking back out
                # would make the same mistake.
                origin = zpl_transforms.field_offset(
                    home, doc.transform.shift, doc.transform.invert)
            continue

        if cmd == '^DF':
            # Stored format: everything after it is saved on the printer rather
            # than printed, so the design this file describes *is* the template.
            doc.stored_format = params.strip() or None
            continue

        if cmd == '^XF':
            # A recall merges data into geometry held on the printer. Recorded
            # so a save writes it back: opening one used to empty the file.
            recalled = params.strip()
            if recalled:
                doc.recalls.append(recalled)
            continue

        if cmd == '^IL':
            # The graphic counterpart of ^XF: a stored image, always placed at
            # ^FO0,0, for the fields after it to overlay. Recorded rather than
            # turned into an element - like ^XF, this is data the printer
            # holds, not geometry this file drew - so a save writes it back
            # unchanged and the canvas/renderer resolve it (if this session's
            # ^IS has it) at draw time instead.
            doc.image_load = params.strip() or None
            continue

        if cmd == '^IS':
            # Saves everything drawn so far as a named image. Recorded so a
            # save writes it back, and captured into this session's graphic
            # store now, while `expanded` still has the text to render - see
            # _capture_image_save.
            saved = params.strip()
            if saved:
                doc.image_saves.append(saved)
                _capture_image_save(expanded, token_offsets[index],
                                    saved.split(',')[0].strip(), doc)
            continue

        if cmd == '^PQ':
            (doc.print_quantity, doc.print_pause_count,
             doc.print_replicates, doc.print_override_pause,
             doc.print_cut_on_error) = \
                _read_print_quantity(params)
            continue

        if cmd == '^CV':
            # A switch the printer keeps until told otherwise, so the last one
            # in the format is the state it leaves behind. Read whether or not
            # a field is open, like ^BY. Nothing to draw: it checks barcode
            # data at print time.
            doc.code_validation = zpl_transforms.read_flag(params)
            continue

        if cmd == '^CI':
            # The encoding the field data is in. The first one is kept - the
            # one the fields at the top were written under, and the ^LH rule
            # - because a trailing ^CI0 that puts the printer back before ^XZ
            # is something generators do write, and must not be the one a
            # save puts at the top. Carried verbatim, remap pairs and all;
            # nothing to draw, though the model's own rule for what is
            # written back is in Document._encoding_zpl.
            encoding = read_encoding(params)
            if encoding is not None and doc.encoding is None:
                doc.encoding = encoding
            continue

        if cmd == '^CW':
            # A letter assigned to a downloaded font, verbatim: resolving it
            # into the fields as ^CF is would have to spell the font as an
            # ^A@, which only ever writes E:NAME.TTF. A letter assigned twice
            # keeps its place and takes the last assignment - the printer's
            # own end state.
            letter = params.strip()[:1]
            if letter.isalnum():
                doc.font_identifiers[letter.upper()] = params.strip()
            continue

        if cmd == '^FL':
            # A font linked to (or unlinked from) another, for the glyphs it
            # lacks. Every one in order - an unlink after a link is not the
            # same as neither.
            if params.strip():
                doc.font_links.append(params.strip())
            continue

        if cmd in MEDIA_SETTINGS:
            # Verbatim, read wherever it appears, like ^CV. A second one of
            # the same command keeps the first one's place and takes its value:
            # two ^MDs do not add up, each is measured from the configured
            # darkness, so the last is the printer's end state. One with no
            # value is ignored, as the printer ignores it, rather than
            # wiping out one that had a value.
            if params.strip():
                doc.media_settings[cmd] = params.strip()
            continue

        if cmd == '^CF':
            default_font = _read_default_font(params, default_font,
                                              loaded_dpi or doc.dpi)
            continue

        if cmd == '^FW':
            default_orientation = read_field_orientation(params,
                                                         default_orientation)
            default_justify = read_field_justification(params, default_justify)
            continue

        if cmd == '^BY':
            # Read whether or not a field is open, because it is a running
            # default: one written before the first ^FO belongs to every
            # barcode after it. An open field also takes it immediately, so a
            # ^BY between the ^FO and the ^BC still applies to that barcode.
            default_barcode = _read_barcode_default(params, default_barcode)
            if field is not None:
                field['module_width'] = default_barcode['module_width']
                field['ratio'] = default_barcode['ratio']
                field['bar_height'] = default_barcode['height']
            continue

        if cmd == '^XA':
            # A new format starts from the printer's own field origin.
            pending = _flush(field, doc, renderer, pending, comments)
            field = None
            placed = _HOME_ORIGIN
            continue

        if cmd in ('^FO', '^FT'):
            # ^FT places a field exactly as ^FO does, but names its baseline
            # rather than its top. Opening no field on it did not degrade such
            # a label - it dropped every field in it, so a file from another
            # tool opened completely empty.
            x, y, justify = read_field_origin(params)
            if cmd == '^FO':
                x, y = x or 0, y or 0
            placed = (x, y, cmd == '^FT', justify)
            if field is not None and not _has_content(field):
                # Only its font, symbology or flags so far - ^BCN,80^FO10,10
                # ^FD123^FS is one barcode. Ending it here kept the ^FD and
                # lost the ^BC, which turned the barcode into nine-dot text.
                _place(field, placed, origin, default_justify)
                field['own_origin'] = True
            else:
                # A field that never saw ^FS still ends here, at the next one
                pending = _flush(field, doc, renderer, pending, comments)
                field = open_field(True)
            continue

        if cmd == '^FM':
            # One origin for each symbol of a series (read_multiple_origins),
            # in place of an ^FO - the manual's examples give it none. It
            # opens a field as ^FO does, and ^LH and ^LS land every origin
            # where they land one. The running origin stays where the last
            # ^FO or ^FT left it: ^FM names no single one, and is ignored for
            # anything but a PDF417 or MicroPDF417 (_build_element).
            origins = tuple(None if p is None else (p[0] + origin[0],
                                                     p[1] + origin[1])
                            for p in read_multiple_origins(params))
            if field is not None and not _has_content(field):
                field['origins'] = origins
                field['own_origin'] = True
            else:
                pending = _flush(field, doc, renderer, pending, comments)
                field = open_field(True)
                field['origins'] = origins
            continue

        if cmd == '^FS':
            pending = _flush(field, doc, renderer, pending, comments)
            field = None
            continue

        if field is None:
            if not _belongs_to_field(cmd):
                continue
            # No ^FO/^FT since the last ^FS: the field is at the last origin
            # set, which the printer keeps - see read_field_origin.
            field = open_field(False)

        if cmd.startswith('^A'):
            field['font'] = read_font(cmd[2], params, field['default_font'],
                                      default_orientation, named_font,
                                      loaded_dpi or doc.dpi)
            if cmd == '^A@' and field['font']['spec']:
                named_font = (field['font']['name'], field['font']['spec'])
        elif cmd == '^FB':
            field['block'], field['block_turn'] = FieldBlock.from_zpl(params), None
        elif cmd == '^TB':
            # The last of ^FB and ^TB is the field's block, as the last ^A is
            # its font
            field['block'] = TextBlock.from_zpl(params)
            field['block_turn'] = read_block_turn(params)
        elif cmd == '^FR':
            field['reverse'] = True
        elif cmd == '^FP':
            field['direction'], field['char_gap'] = read_field_parameter(params)
        elif cmd in BARCODE_COMMANDS:
            field['barcode'] = _read_barcode(cmd, params, field['bar_height'],
                                             default_orientation,
                                             loaded_dpi or doc.dpi)
            if cmd == '^BQ':
                # Its magnification is ^BY's module width from here on - see
                # default_after_qr.
                default_barcode = default_after_qr(field['barcode'],
                                                   default_barcode)
                field['module_width'] = default_barcode['module_width']
        elif cmd.startswith('^B'):
            # Code 49 and the rest - a symbology this designer
            # cannot draw. Recorded so the field is dropped, because falling
            # through to the text branch did not merely lose the barcode: it
            # put a text element holding the barcode's data on the label in
            # its place.
            field['symbology'] = cmd
        elif cmd == '^GS':
            # A symbol from the GS font, chosen by the field data. Its own
            # element: falling through to the text branch, as it once did,
            # made ^GSN,50,50^FDA a nine-dot text element reading "A".
            field['glyph'] = read_graphic_symbol(params, field['default_font'],
                                                 default_orientation)
        elif cmd == '^GB':
            field['frame'] = params
        elif cmd == '^GC':
            field['circle'] = params
        elif cmd == '^GD':
            field['diagonal'] = params
        elif cmd == '^GE':
            field['ellipse'] = params
        elif cmd == '^GF':
            field['graphic'] = params
        elif cmd in ('^IM', '^XG'):
            field['stored_graphic'] = (cmd, params)
        elif cmd == '^FN':
            read = zpl_fields.read(params)
            if read is not None:
                field['field_number'], field['field_prompt'] = read
        elif cmd == '^SN':
            (field['serial_start'], field['serial_increment'],
             field['serial_leading_zero']) = zpl_fields.read_serial(params)
            # ^SN's starting value is field data, read as ^FD's is
            field['serial_start'] = _field_data(field['serial_start'],
                                                field['hex_indicator'])
        elif cmd == '^SF':
            field['serial_field_raw'] = params
        elif cmd == '^FC':
            field['clock_format'] = True
            field['clock_chars'] = zpl_fields.read_clock_chars(params)
        elif cmd == '^FH':
            field['hex_indicator'] = zpl_fields.read_hex_indicator(params)
        elif cmd == '^FD':
            field['data'] = _field_data(params, field['hex_indicator'])
            field['variable_data'] = False
        elif cmd == '^FV':
            # ^FV is ^FD for a field the printer clears after printing. Reading
            # it as data is what stops such a field vanishing outright, and
            # remembering which one it was is what stops a save turning it
            # into a field that persists.
            field['data'] = _field_data(params, field['hex_indicator'])
            field['variable_data'] = True

    _flush(field, doc, renderer, pending, comments)
    _settle_reverse(doc, turned)
    doc.trailing_comments = comments
    # Every field is built, so each one whose ^FT left a coordinate out can
    # be put where the one before it ends.
    doc.follow_chains()

    doc.selected_element = None
    return doc, loaded_dpi


def _field_data(params: str, indicator) -> str:
    """A ^FD/^FV's data as a field's literal: raw, except that under ^FH the
    escape for a ^ or ~ is read as the character, which is how the model
    holds one - data_zpl() writes it as the escape again. So a ^ typed,
    saved and reopened is still a ^ in the editor. ZPL wants ^FH ahead of
    its ^FD, and one written after it is not seen here either."""
    return zpl_fields.unescape_characters(
        params, zpl_fields.COMMAND_CHARACTERS, indicator)


def _new_field(x: int, y: int, default_font=None, default_barcode=None,
               default_orientation=DEFAULT_ORIENTATION) -> dict:
    """The state gathered between a ^FO and the ^FS that ends it.

    `font` stays None until an ^A names one, because "this field named a font"
    and "this field inherits the default" are different things: a barcode with
    no ^A of its own must go on writing none, while text with no ^A prints in
    whatever ^CF last set - and turns the way ^FW last said, since ^CF has no
    orientation of its own to give it.

    The three ^BY values are not like that: ZPL has a default for each, so a
    field always has one, whether from the last ^BY or from the power-up value.
    """
    inherited = dict(default_barcode or DEFAULT_BARCODE)
    return {'x': x, 'y': y, 'block': None, 'font': None,
            'field_number': None, 'field_prompt': None,
            'serial_start': None, 'serial_increment': None,
            'serial_leading_zero': False,
            'clock_format': False, 'clock_chars': None,
            'serial_field_raw': None, 'hex_indicator': None,
            'variable_data': False,
            'module_width': inherited['module_width'],
            'ratio': inherited['ratio'],
            'bar_height': inherited['height'],
            'default_font': dict(default_font or DEFAULT_FONT),
            'default_orientation': default_orientation,
            'barcode': None, 'frame': None, 'circle': None, 'diagonal': None,
            'ellipse': None, 'graphic': None, 'glyph': None,
            'stored_graphic': None, 'data': None,
            'preview': None, 'path': None, 'typeset': False, 'justify': None,
            'symbology': None,
            'reverse': False, 'own_origin': True, 'follows': None,
            'direction': 'H', 'char_gap': 0, 'origins': None,
            'block_turn': None}


# Where a field is placed when no ^FO/^FT has been read since ^XA
_HOME_ORIGIN = (0, 0, False, None)


def _place(field, placed, origin, default_justify) -> None:
    """Put a field at an origin read by read_field_origin, plus ^LH/^LS's.

    A coordinate an ^FT left out is held at 0 and marked as following: where
    the field before it ends is not known until that field is built, and is
    Document.follow_chains's to say.
    """
    x, y, typeset, justify = placed
    field['follows'] = ((x is None, y is None)
                        if x is None or y is None else None)
    field['x'], field['y'] = (x or 0) + origin[0], (y or 0) + origin[1]
    field['typeset'] = typeset
    # ^FO's own z wins; with none, whatever ^FW last set applies. ^FW is
    # folded into each field rather than written back, so the inherited value
    # is folded in here too, the way ^FW's orientation already lands on the
    # field's own ^A.
    field['justify'] = justify if justify is not None else default_justify


def _has_content(field) -> bool:
    """Whether a field already holds something to draw, rather than only the
    font, symbology or flags it is to be drawn with.

    A field with content that meets another ^FO has lost its ^FS, and ends
    there. One without is still being described, and the ^FO only places it.
    """
    return (field['data'] is not None or field['frame'] is not None
            or field['circle'] is not None
            or field['diagonal'] is not None
            or field['ellipse'] is not None
            or field['graphic'] is not None
            or field['stored_graphic'] is not None
            or field['field_number'] is not None
            or field['serial_increment'] is not None
            or field['clock_format'])


def _read_default_font(params: str, current: dict,
                       dpi=zpl_fonts.DEFAULT_DPI) -> dict:
    """^CFf,h,w - the font every later field uses unless it names its own.

    Each parameter is optional. A font left out, or both sizes, keep their
    previous values, which is what makes a bare ^CF0 mean "font 0, sizes
    unchanged". One size left out follows the one given, in the font ^CF now
    names: "Defining only the height or width forces the magnification to be
    proportional to the parameter defined." Keeping the old width instead
    wrote the manual's own ^CF0,89 back as ^A0N,89,5 on every field - a
    printer given the original prints them as ^A0N,89,89.
    """
    parts = [p.strip() for p in params.split(',')]
    font = dict(current)
    if parts and parts[0]:
        font['code'] = parts[0][0].upper()
        font['name'] = None
        font['spec'] = None
    given = {}
    for index, key in ((1, 'height'), (2, 'width')):
        if len(parts) > index and parts[index]:
            try:
                given[key] = int(parts[index])
            except ValueError:
                pass
    font['height'], font['width'], font['matrix'] = _sizes(
        font['code'], given.get('height'), given.get('width'), current, dpi)
    return font


def _sizes(code: str, height, width, current: dict, dpi) -> tuple:
    """The (height, width, matrix) an ^A or ^CF means by the sizes it gave,
    either of which may be None: both given are taken as they are, neither is
    `current`'s - ^CF's - and one alone decides the other through the font's
    own cell.

    `matrix` is whether the font's standard matrix decided one of them, which
    is what a ratio-locked text field is (TextElement.ratio_locked) and how
    one is written. Sizes taken from `current` are its, so long as they are
    still the matrix's in this font: ^CF0,40 followed by ^ADN is font D at 40
    by 40, which is not D's shape."""
    if height is not None and width is not None:
        return height, width, False
    if height is None and width is None:
        height, width = current['height'], current['width']
        matrix = (bool(current.get('matrix'))
                  and zpl_fonts.other_size(code, height=height, dpi=dpi)[1] == width)
        return height, width, matrix
    return zpl_fonts.other_size(code, height, width, dpi) + (True,)


def read_encoding(params: str):
    """^CIa,s1,d1,... - the parameters, verbatim, or None for a ^CI that names
    no character set.

    Verbatim because everything after the number is a remap table the printer
    applies and nothing here simulates: re-spelling it could only lose a pair.
    The number itself is the one thing checked, since the manual gives `a` no
    default and a bare ^CI written back would be a command with nothing in it.
    """
    stripped = params.strip()
    try:
        int(stripped.split(',')[0])
    except ValueError:
        return None
    return stripped


def read_field_orientation(params: str, current: str) -> str:
    """^FWr - the orientation every later field turns to unless it names its
    own.

    The manual's own example is the case: after ^FWR, ^A0N,25,20 prints
    upright and ^A0,25,20 prints turned. Every barcode command defers the same
    way, and a field with no ^A at all has nothing else to defer to. Skipping
    the command did not merely draw such a field upright - a save wrote ^A0N
    back, pinning the field to a turn the file never gave it.

    Only the four letters change it. A bare ^FW, or one with a letter ZPL does
    not define, keeps the value in force: the ^CF rule for an omitted
    parameter, and the reading that never turns a field the file did not
    spell.
    """
    letter = params.strip()[:1].upper()
    return letter if letter in _ORIENTATION_LETTERS else current


def read_block_turn(params: str):
    """^TBa,b,c's rotation, a, or None where it gives none.

    The manual's default is the last ^A's, and so ^FW's when the field has
    none - which is what the field's own orientation already is. One that
    is given turns the whole field, font and all, whether it comes before
    the ^A or after it.
    """
    letter = params.strip()[:1].upper()
    return letter if letter in _ORIENTATION_LETTERS else None


def read_field_parameter(params: str) -> tuple:
    """^FPd,g - as (direction, gap).

    A field's own, not sticky: the next field starts at ZPL's H and 0 again.
    A letter ZPL does not define is read as its default, H, rather than
    turning the field some way the file never spelled, and the gap is held to
    ZPL's own 0-9999.
    """
    parts = [p.strip() for p in params.split(',')]
    letter = parts[0][:1].upper() if parts and parts[0] else 'H'
    direction = letter if letter in TextElement.DIRECTIONS else 'H'
    try:
        gap = int(parts[1]) if len(parts) > 1 and parts[1] else 0
    except ValueError:
        gap = 0
    return direction, max(0, min(gap, TextElement.MAX_CHAR_GAP))


def read_field_justification(params: str, current):
    """^FWr,z - which edge every later field's ^FO names unless it says.

    The second parameter, added in x.14 firmware. An omitted or unreadable one
    keeps the value in force, the same rule the orientation before it follows.
    None means no ^FW has set one, which leaves ZPL's own default of left.
    """
    parts = params.split(',')
    if len(parts) < 2 or not parts[1].strip():
        return current
    try:
        value = int(parts[1].strip())
    except ValueError:
        return current
    return value if value in (geometry.JUSTIFY_LEFT, geometry.JUSTIFY_RIGHT,
                              geometry.JUSTIFY_AUTO) else current


def _read_barcode_default(params: str, current: dict) -> dict:
    """^BYw,r,h - the module width, ratio and bar height later fields inherit.

    Each parameter is optional and keeps its previous value when omitted, the
    same rule ^CF follows, which is what makes a bare ^BY3 mean "module width 3,
    ratio and height unchanged".

    ZPL calls this a default and means it across fields: "it stays in effect
    until another ^BY command is encountered". Reading it only inside an open
    field dropped every ^BY written at the top of a format - which is where the
    manual's own examples put it, and where most generators emit it - so a
    barcode came back at the power-up module width of 2 and printed at half the
    width it was written at. Nothing was said, because ^BY is modelled.
    """
    parts = [p.strip() for p in params.split(',')]
    default = dict(current)

    def number(index, key, cast):
        if len(parts) > index and parts[index]:
            try:
                default[key] = cast(parts[index])
            except ValueError:
                pass

    number(0, 'module_width', int)
    number(1, 'ratio', float)
    number(2, 'height', int)
    return default


def default_after_qr(barcode: dict, current: dict) -> dict:
    """^BY's running defaults after a ^BQ.

    A printer keeps a QR code's magnification as the module width, whether the
    ^BQ gave it or left it out, so a ^BC with no ^BY of its own after a
    ^BQN,2,6 has bars 6 dots wide, and 2 after a ^BY4 and a ^BQN,2. The ratio
    and the height are left alone, and no other matrix command does it. The
    manual does not say so; a ZT410 did it.
    """
    return dict(current, module_width=barcode['magnification'])


def _read_print_quantity(params: str) -> tuple:
    """^PQq,p,r,o,e - copies, pause count, RFID replicates, override-pause
    flag and cut-on-error flag (whether the cutter still cuts after a label
    whose RFID tag was voided).

    Each is independently optional; a blank or unreadable one falls back to
    ZPL's own default rather than raising, since this is exactly the kind of
    command another tool's ZPL should not be rejected over.
    """
    parts = [p.strip() for p in (params or '').split(',')]

    def integer(index, fallback):
        if len(parts) > index and parts[index]:
            try:
                return int(parts[index])
            except ValueError:
                pass
        return fallback

    quantity = integer(0, 1) or 1
    pause_count = integer(1, 0)
    replicates = integer(2, 0)
    override_pause = len(parts) > 3 and parts[3].strip().upper() == 'Y'
    # Y is the default, so only an explicit N turns it off.
    cut_on_error = not (len(parts) > 4 and parts[4].upper() == 'N')
    return quantity, pause_count, replicates, override_pause, cut_on_error


def read_font(code: str, params: str, default_font=None,
              default_orientation=DEFAULT_ORIENTATION, named=None,
              dpi=zpl_fonts.DEFAULT_DPI) -> dict:
    """^A<code><orientation>,<h>,<w> - the font a field names for itself.

    The designator is the command's second character, so every built-in font
    is read the same way; ^A@ additionally names a font downloaded to the
    printer, e.g. ^A@N,53,19,E:DEJAVUSA.TTF.

    Every parameter is optional. The orientation left out is ^FW's. Both
    sizes left out are ^CF's; one left out follows the one given, through the
    font's own cell (zplcore.fonts.other_size) - the rule _read_default_font
    applies to ^CF itself. Demanding all three is what made ^A0N,40
    come back as ^A0N,36,20, losing the height it did give while the preview,
    which demanded nothing, drew it at 40.

    A size of 0 is a size left out: "If the value is not given or a 0 (zero)
    is entered, the height or width is determined by the standard font
    matrix." Printed from the console after ^CF0,60,60, ^A0N,40,0 and
    ^A0N,0,40 came out as ^A0N,40,40 did, ^ADN,36,0 and ^ADN,0,20 as
    ^ADN,36,20, and ^A0N,0,0 and ^ADN,0,0 at ^CF's 60,60. Taking the 0 as
    written drew ^A0N,40,0 in a box one dot wide and ^A0N,0,0 as nothing.
    ^GS, read through here, prints its 0 the same way.

    The orientation is the first parameter, and dropping it is why text was
    the one element that could not be turned: it loaded flat and saved flat.
    Reading an omitted one as N was the quieter half of the same fault: under
    ^FWR the manual's own ^A0,25,20 is turned, and came back upright.

    `named` is the (name, spec) the last ^A@ with a path gave, which an ^A@
    with none goes on meaning: "Once a value for ^A@ is defined, it represents
    that font until a new font name is specified by ^A@."
    """
    current = dict(default_font or DEFAULT_FONT)
    # The font file is split off first: its device path carries commas of its
    # own, e.g. ^A@N,53,19,E:DEJAVUSA.TTF.
    parts = [p.strip() for p in params.split(':', 1)[0].split(',')]

    def number(index, fallback):
        if len(parts) > index and parts[index]:
            try:
                return int(parts[index])
            except ValueError:
                pass
        return fallback

    letter = re.match(r'\s*([A-Za-z])', parts[0]) if parts else None
    height, width = number(1, None) or None, number(2, None) or None
    height, width, matrix = _sizes(code, height, width, current, dpi)

    name, spec = None, None
    if code == '@':
        name, spec = named or (None, None)
        # ^A@o,h,w,d:f.x - the path is the fourth parameter, taken whole and
        # kept as written, since that is what is written back (see
        # TextElement.to_zpl). Two of its three parts used to be thrown away
        # by reading it with r'[^:,]*:([^.,]+)': that pattern needs a drive to
        # be present at all, though the manual's own default is R: and a path
        # may name none - and it stops at the dot, so .FNT and .TTE both came
        # back as .TTF. A font on another device, or in another format, was
        # silently rewritten into a different object and then saved that way.
        #
        # `name` stays what it always was - drive and extension off, upper
        # case - because it is the lookup key: the renderer's font registry,
        # file_for_printer_name, and the set of names a new font must not
        # collide with. Only the written path is verbatim.
        pieces = params.split(',', 3)
        if len(pieces) > 3 and pieces[3].strip():
            spec = pieces[3].strip()
            bare = spec.split(':', 1)[1] if ':' in spec else spec
            name = bare.rsplit('.', 1)[0].upper() or None
    return {'code': code, 'height': height, 'width': width,
            'name': name, 'spec': spec, 'matrix': matrix,
            'orientation': (letter.group(1).upper() if letter
                            else default_orientation)}


def read_graphic_symbol(params: str, default_font=None,
                        default_orientation=DEFAULT_ORIENTATION) -> dict:
    """^GSo,h,w - as {'orientation', 'height', 'width'}.

    The same three parameters as an ^A, read as font 0's are, because Table 33
    lists GS beside it: the orientation left out is ^FW's, both sizes left out
    are ^CF's - which is what the manual's own example relies on, a bare ^GS
    after ^CFD - and one size given alone keeps the symbol square. A 0 is a
    size left out, as ^A's is: printed after ^CF0,72,72, ^GSN,0,48 and
    ^GSN,48,0 each came out as ^GSN,48,48 did, and ^GSN,0,0 as ^GSN,72,72. A
    letter that is not a quarter turn is ^FW's.
    """
    font = read_font('0', params, dict(default_font or DEFAULT_FONT),
                     default_orientation)
    orientation = font['orientation']
    if orientation not in _ORIENTATION_LETTERS:
        orientation = default_orientation
    return {'orientation': orientation, 'height': font['height'],
            'width': font['width']}


def _read_frame(params: str):
    """^GBw,h,t,c,r - as (width, height, thickness, colour, rounding).

    The width and the height both default to the thickness and are clamped up
    to it, which is how ZPL spells a rule: ^GB300,0,4 is a 300 x 4 line, not a
    box with no height. Demanding two numbers dropped ^GB300 and ^GB,,4
    outright, and let a rule through as a box the canvas then drew as nothing.
    """
    parts = [p.strip() for p in params.split(',')]

    def number(index, fallback):
        if len(parts) > index and parts[index]:
            try:
                return int(parts[index])
            except ValueError:
                pass
        return fallback

    thickness = max(1, number(2, 1))
    # The colour is a letter, which is why a digits-only pattern silently
    # dropped it along with the rounding after it.
    colour = parts[3][:1].upper() if len(parts) > 3 and parts[3] else 'B'
    return (max(thickness, number(0, thickness)),
            max(thickness, number(1, thickness)),
            thickness, colour, number(4, 0))


def _read_circle(params: str):
    """^GCd,t,c - as (diameter, thickness, colour).

    Every parameter optional, as ^GB's are: the diameter defaults to 3 and is
    held to 3-4095 ("larger values are replaced with 4095"), the thickness
    defaults to 1, and the colour is a letter.
    """
    parts = [p.strip() for p in params.split(',')]

    def number(index, fallback):
        if len(parts) > index and parts[index]:
            try:
                return int(parts[index])
            except ValueError:
                pass
        return fallback

    diameter = max(CircleElement.MIN_DIAMETER,
                   min(number(0, CircleElement.MIN_DIAMETER),
                       CircleElement.MAX_DIAMETER))
    colour = parts[2][:1].upper() if len(parts) > 2 and parts[2] else 'B'
    return diameter, max(1, number(1, 1)), colour


def _read_diagonal(params: str):
    """^GDw,h,t,c,o - as (width, height, thickness, colour, direction).

    Every parameter optional, as ^GB's are: the thickness defaults to 1, and
    the width and the height each default to it and are held to ^GD's own
    3-32000. The colour is a letter, and so is the direction - which ZPL also
    lets a file spell as the slash it draws, '/' for R and '\\' for L.
    """
    parts = [p.strip() for p in params.split(',')]

    def number(index, fallback):
        if len(parts) > index and parts[index]:
            try:
                return int(parts[index])
            except ValueError:
                pass
        return fallback

    def side(index):
        return max(DiagonalLineElement.MIN_SIDE,
                   min(number(index, thickness), DiagonalLineElement.MAX_SIDE))

    thickness = max(1, number(2, 1))
    colour = parts[3][:1].upper() if len(parts) > 3 and parts[3] else 'B'
    lean = parts[4][:1].upper() if len(parts) > 4 and parts[4] else 'R'
    direction = {'/': 'R', '\\': 'L'}.get(lean, lean)
    return side(0), side(1), thickness, colour, direction


def _read_ellipse(params: str):
    """^GEw,h,t,c - as (width, height, thickness, colour).

    Every parameter optional, as ^GD's are: the thickness defaults to 1, and
    the width and the height each default to it and are held to ^GE's own
    3-4095 ("larger values are replaced with 4095"). The colour is a letter.
    """
    parts = [p.strip() for p in params.split(',')]

    def number(index, fallback):
        if len(parts) > index and parts[index]:
            try:
                return int(parts[index])
            except ValueError:
                pass
        return fallback

    def side(index):
        return max(EllipseElement.MIN_SIDE,
                   min(number(index, thickness), EllipseElement.MAX_SIDE))

    thickness = max(1, number(2, 1))
    colour = parts[3][:1].upper() if len(parts) > 3 and parts[3] else 'B'
    return side(0), side(1), thickness, colour


BARCODE_COMMANDS = symbologies.COMMAND_PARAMS


def _read_barcode(cmd: str, params: str, default_height=None,
                  default_orientation=DEFAULT_ORIENTATION,
                  dpi=zpl_fonts.DEFAULT_DPI) -> dict:
    """A barcode command's own parameters, whichever command it is.

    Every parameter is carried through: the flags decide whether the digits
    print under the bars and, where a symbology has one, whether and how a
    check digit is added, and the rest - a QR code's error correction, a
    Data Matrix's quality - decide what the symbol is at all. Re-emitting a
    barcode without them would change the label. Each command spells its own
    subset in its own order, which is what zplcore.symbology's catalogue
    exists to put back into one shape: the (show, above, check, mode) order
    `options` always uses regardless of symbology, plus the rest by name.

    An omitted height is ^BY's, which is what its third parameter is for - but
    not a ^BR's, which a ZT410 drew 25 modules high after any ^BY.
    Hard-coding 100 here turned ^BY3,3.0,150^BCN into a barcode a third
    shorter than the file asked for.

    An omitted magnification is the one the manual gives for the print
    resolution - 2 at 200 dpi, 3 at 300 - since a matrix symbology has no
    ^BY to fall back on. It is resolved here rather than left blank so the
    file this designer writes states the size it is drawing, instead of
    coming back a different size on a printer with a different head.

    An omitted orientation is ^FW's, as an ^A's is. It stays the empty string
    while ^FW is at its power-up N, so a barcode a file never turned is written
    back as it was read - ^BC,100, no letter grown - and only a default that
    actually turns it is spelled out on the way back.
    """
    parts = [p.strip() for p in params.split(',')]
    names = BARCODE_COMMANDS[cmd]
    # The orientation is one letter, so whatever follows it before the comma
    # is the next parameter with its comma missing. The manual's own ^CV
    # example spells its QR code ^BQN2,3; reading the 2 as part of the
    # orientation pushed the 3 into the model and left the magnification at
    # the default, which a save then wrote back as ^BQN,2,2. Only for a
    # command that starts with one: ^BD's first parameter is its mode.
    if names[0] == 'o' and len(parts[0]) > 1 and parts[0][:1].isalpha():
        parts[0:1] = [parts[0][:1], parts[0][1:].strip()]
    symbology = symbologies.SYMBOLOGY_OF[cmd]
    # With no ^BY in force either, the designer's own default height - except
    # for a command whose manual entry names one of its own (^BF's 10).
    fallback = (symbologies.UNSET_HEIGHT.get(symbology, DESIGNER_BAR_HEIGHT)
                if default_height is None else default_height)
    fields = dict(zip(names, parts))
    # A command whose manual entry gives its defaults per print resolution -
    # ^BT's - takes them for whatever it leaves out, rather than ^BY's.
    for name, value in symbologies.dpi_defaults(symbology, dpi).items():
        if not fields.get(name):
            fields[name] = str(value)

    # ^FW turns the fields that have an orientation to take its default. A
    # command with none - ^BD, a MaxiCode read at any angle - is not turned.
    orientation = ('' if default_orientation == 'N' or 'o' not in names
                   else default_orientation)
    o = fields.get('o', '')
    if o[:1].isalpha():
        orientation = o[:1].upper()
    try:
        height = int(fields['h']) if fields.get('h') else 0
    except ValueError:
        height = 0
    if not height:
        # Left out. A PDF417's or MicroPDF417's row height means "divide
        # ^BY's whole-symbol height by however many rows there are", which
        # cannot be worked out until the data has been encoded, so it is left
        # at zero for the element to resolve. Everything else takes ^BY's
        # height as it stands.
        height = 0 if symbology in symbologies.HEIGHT_FROM_ROWS else fallback

    magnification = None
    if 'w' in names:
        try:
            magnification = int(fields['w']) if fields.get('w') else 0
        except ValueError:
            magnification = 0
        if not magnification:
            # Left out. Data Matrix means "fit the symbol into the height
            # ^BY gives", which cannot be worked out until the data has been
            # encoded, so it is left at zero for the element to resolve;
            # everything else means the manual's default for this head.
            if symbology not in symbologies.SIZED_BY_HEIGHT:
                magnification = symbologies.default_magnification(dpi)
        if symbology in symbologies.LARGEST_MODULE:
            magnification = min(magnification,
                                symbologies.largest_module(symbology))
    if symbology == 'databar':
        # ^BR's height is so many of its modules, and 25 when it is left out,
        # whatever ^BY's is
        try:
            height = int(fields.get('h') or 0)
        except ValueError:
            height = 0
        height = (height or databar.DEFAULT_HEIGHT) * magnification

    # A ratio the command carries itself - ^BT's r1, 2.0 to 3.0 in tenths -
    # rather than ^BY's; None for every command that has none.
    ratio = None
    if 'r' in names:
        try:
            ratio = float(fields.get('r') or symbologies.OWN_RATIO_DEFAULT)
        except ValueError:
            ratio = symbologies.OWN_RATIO_DEFAULT
        ratio = round(max(2.0, min(3.0, ratio)), 1)

    return {'symbology': symbology,
            'orientation': orientation,
            'height': height,
            'magnification': magnification,
            'ratio': ratio,
            'dpi': dpi,
            'options': (fields.get('f', ''), fields.get('g', ''),
                        fields.get('e', ''), fields.get('m', '')),
            'params': {name: fields.get(name, '') for name in names
                       if name not in symbologies.SHARED_PARAMS}}


def _settle_reverse(doc, turned) -> None:
    """Give a label whose ^LR covers only some of its fields an ^FR on each of
    those instead, which prints the same.

    ^LR is for the fields after it, and the document has the one switch,
    written ahead of them all: with it on for the last field alone, a save
    reversed the whole label, and with it off again at the end, none of it.
    `turned` is how many elements came before each change of it.
    """
    under = [element for number, element in enumerate(doc.elements)
             if sum(before <= number for before in turned) % 2]
    if len(under) == len(doc.elements):
        doc.transform.reverse = bool(under) or doc.transform.reverse
        return
    doc.transform.reverse = False
    for element in under:
        element.reverse_print = True


def _flush(field, doc, renderer, pending, comments) -> tuple:
    """Turn a gathered field into an element. Returns the markers still pending.

    The markers are for the next field, whatever it builds: a field that turns
    out to be something the model cannot hold uses them up all the same, so
    they cannot fall through to the supported field after it and hide or
    group one the file never meant. Only a marker with no field yet at all -
    the ^FO has not arrived - is carried.
    """
    if field is None:
        return pending

    no_print, group = pending
    before = len(doc.elements)
    element = _build_element(field, doc, renderer)
    if element is not None:
        if field['typeset']:
            _apply_typeset(element, doc)
            element.follows = field['follows']
        _apply_justification(element, field['justify'])
        element.reverse_print = field['reverse']
        doc.elements.append(element)
    if len(doc.elements) > before:
        doc.elements[before].comments = tuple(comments)
        comments.clear()
    for el in doc.elements[before:]:
        if no_print:
            el.print_enabled = False
        el.group = group
    return _NO_PENDING


def _apply_typeset(element, doc) -> None:
    """Mark an element placed by ^FT, whose point is on a baseline and not a
    corner, with how far down it that baseline runs; _apply_justification
    then moves it by that.

    The offset is kept on the element rather than normalised away, so a save
    writes the ^FT back at the point it came from. Our idea of a font's ascent
    is an estimate, and converting to ^FO would bake that estimate into the
    file every time such a label was opened and saved.
    """
    element.typeset = geometry.typeset_depth(element, doc.font_path, doc.dpi)


def _apply_justification(element, justify) -> None:
    """Move a field whose ^FO or ^FT names something other than its
    top-left: its right edge when right justified, its first character when
    right to left, and a point on its baseline, turned with it, when placed
    by ^FT (geometry.named_offset).

    Applied here rather than when the ^FO is read, because the size it turns
    on is not known until the element exists - the same reason ^FT's baseline
    offset waits for _apply_typeset. The element then holds its top-left like
    any other, and origin_zpl puts the point back on the way out.
    """
    if justify is not None:
        element.justify = justify
    dx, dy = geometry.named_offset(element)
    element.x -= dx
    element.y -= dy


def _build_element(field, doc, renderer):
    """The element a field describes, or None if it describes none.

    Decided once the whole field has been read rather than at the first
    command that looks decisive, so a ^FB sitting between the font and the
    data no longer loses the element.
    """
    x, y = field['x'], field['y']

    if field['field_number'] is not None and not field['own_origin']:
        # ^FN#^FD with no ^FO/^FT of its own is not a field but a value for
        # the fields of that number - the whole of a recall call after ^XF -
        # and read_field_table has already given it to them. Building it drew
        # an extra copy of the value at the running origin.
        return None

    # True for any field whose value the printer supplies rather than the
    # file - a recalled ^FN, an incrementing ^SN, or a clock-substituted ^FC.
    # Such a field carries no ^FD of its own, so treating it the same as one
    # with none written at all is what stops it from either vanishing (the
    # text branch below) or being handed an invented value (the barcode
    # branch), the same trap ^FN alone used to fall into.
    printer_generated = (field['field_number'] is not None
                        or field['serial_increment'] is not None
                        or field['clock_format'])

    if field['graphic'] is not None:
        # Every format reaches the decoder, so one that cannot be read fails
        # where it can be reported rather than at a regex that matched only
        # the spelling this designer writes.
        return _decode_gfa_image(x, y, field['graphic'],
                                 field['preview'], field['path'])

    if field['stored_graphic'] is not None:
        # ^XG/^IM name an image this file never carries the bytes for - only
        # this session's own ^IS can supply them (see graphic_store) - so
        # this element holds the reference, not pixels, and resolves live
        # whenever it is drawn. If this session already has it, size the box
        # to match - magnified, as ^XG asks - so the canvas lays out the rest
        # of the label the way it will really print; otherwise a placeholder
        # size, since there is nothing yet to measure.
        cmd, params = field['stored_graphic']
        spec, mag_x, mag_y = _read_stored_graphic(cmd, params)
        resolved = graphic_store.recall(spec)
        if resolved is not None:
            width, height = resolved.width * mag_x, resolved.height * mag_y
        else:
            width, height = 200, 200
        return StoredGraphicElement(x, y, width, height, command=cmd[1:],
                                    device_spec=spec, mag_x=mag_x, mag_y=mag_y)

    if field['frame'] is not None:
        return FrameElement(x, y, *_read_frame(field['frame']))

    if field['circle'] is not None:
        return CircleElement(x, y, *_read_circle(field['circle']))

    if field['diagonal'] is not None:
        return DiagonalLineElement(x, y, *_read_diagonal(field['diagonal']))

    if field['ellipse'] is not None:
        return EllipseElement(x, y, *_read_ellipse(field['ellipse']))

    if field['barcode'] is not None:
        bc = field['barcode']
        # A ^A before the ^BC selects the interpretation line's font, not a
        # text element's, so it belongs to the barcode.
        font = field['font']
        # A field whose data the printer supplies has none of its own and
        # must not be given any: `or "123456789"` is a default for a barcode
        # the user has just created, and applying it here invented a value
        # that appeared nowhere in the file and then wrote it to disk.
        value = field['data']
        if value is None:
            value = '' if printer_generated else "123456789"
        # A matrix symbology carries its own magnification and ignores ^BY's
        # module width entirely, so the command's own number wins where it
        # has one - including a zero, which is ^BX's way of saying "fit the
        # symbol into ^BY's height instead", and which the element resolves
        # once it knows how many rows the data needs.
        module_width = (bc['magnification'] if bc['magnification'] is not None
                        else field['module_width'])
        origins = None
        if field['origins'] and bc['symbology'] in symbologies.SERIES:
            # Placed by ^FM rather than by ^FO or ^FT: the element's box
            # goes round the symbols wherever they are (BarcodeElement.
            # sync_box), and an ^FO or ^FT the field also had places nothing.
            origins = field['origins']
            x = y = 0
            field['typeset'], field['follows'], field['justify'] = \
                False, None, None
        element = BarcodeElement(x, y, height=bc['height'],
                              barcode_value=value,
                              module_width=module_width,
                              params=bc['params'],
                              total_height=(
                                  POWER_UP_BY_HEIGHT
                                  if field['bar_height'] is None
                                  and bc['symbology'] == 'qr'
                                  else field['bar_height']),
                              ratio=(bc['ratio'] if bc['ratio'] is not None
                                     else field['ratio']),
                              orientation=bc['orientation'],
                              options=bc['options'],
                              symbology=bc['symbology'],
                              field_number=field['field_number'],
                              field_prompt=field['field_prompt'],
                              serial_start=field['serial_start'],
                              serial_increment=field['serial_increment'],
                              serial_leading_zero=field['serial_leading_zero'],
                              clock_format=field['clock_format'],
                              clock_chars=field['clock_chars'],
                              serial_field_raw=field['serial_field_raw'],
                              hex_indicator=field['hex_indicator'],
                              variable_data=field['variable_data'],
                              dpi=bc['dpi'],
                              origins=origins,
                              font=_font_key(font) if font else None)
        if font:
            _name_font(element, font, renderer)
        # With no ^A of its own it is left naming none, whatever ^CF says: a
        # printer sets the line in a font of its own then, and takes no notice
        # of the ^CF a text field would print in.
        return element

    if field['glyph'] is not None:
        # Nothing to print without data, as for text - unless the printer
        # supplies it.
        if field['data'] is None and not printer_generated:
            return None
        glyph = field['glyph']
        return GraphicSymbolElement(x, y, field['data'] or '',
                                    glyph['height'], glyph['width'],
                                    orientation=glyph['orientation'],
                                    field_number=field['field_number'],
                                    field_prompt=field['field_prompt'],
                                    serial_start=field['serial_start'],
                                    serial_increment=field['serial_increment'],
                                    serial_leading_zero=field['serial_leading_zero'],
                                    clock_format=field['clock_format'],
                                    clock_chars=field['clock_chars'],
                                    serial_field_raw=field['serial_field_raw'],
                                    hex_indicator=field['hex_indicator'],
                                    variable_data=field['variable_data'])

    if field['symbology'] is not None:
        # Already named in the load warning. Dropping it here is what stops a
        # Code 39 sixty dots tall from arriving as nine-dot text.
        return None

    # A field whose data the printer supplies carries no ^FD of its own -
    # that is the point of ^FN/^SN/^FC - so requiring data discarded every
    # such field in a stored format.
    if field['data'] is not None or printer_generated:
        return _build_text(x, y, field, doc, renderer)

    return None


def _font_key(font: dict) -> tuple:
    """A font as a barcode holds it: (code, height, width)."""
    return (font['code'], font['height'], font['width'])


def _name_font(element, font, renderer):
    """Give an element the downloaded font its ^A@ names, if it names one, and
    that font's file if it is installed here.

    A .zpl records only the printer font name, but that name is derived from
    the font file, so the installed .ttf can usually be found again - without
    it the label reopens in a substitute face and at the wrong width.
    """
    element.printer_font_name = font['name']
    element.printer_font_spec = font['spec']
    local = zpl_fonts.file_for_printer_name(font['name']) if font['name'] else None
    if local:
        element.font_path = local
        zpl_fonts.register_app_font(local)
        if renderer is not None:
            renderer.register_font(font['name'], local)


def _build_text(x, y, field, doc, renderer):
    """A text element, with its font found again on this machine if it can be."""
    # No ^A in the field means whatever ^CF last set, which is what the printer
    # would use. Discarding the field for want of an ^A lost it altogether.
    font = field['font'] or field['default_font']
    element = TextElement(x, y, field['data'] or '', font['height'],
                          font['width'], font_code=font['code'],
                          field_number=field['field_number'],
                          field_prompt=field['field_prompt'],
                          serial_start=field['serial_start'],
                          serial_increment=field['serial_increment'],
                          serial_leading_zero=field['serial_leading_zero'],
                          clock_format=field['clock_format'],
                          clock_chars=field['clock_chars'],
                          serial_field_raw=field['serial_field_raw'],
                          hex_indicator=field['hex_indicator'],
                          variable_data=field['variable_data'],
                          direction=field['direction'],
                          char_gap=field['char_gap'])
    # ^A's letter when the field named a font - read against the ^FW in force
    # at the ^A - and ^FW's own when it relies on ^CF, which carries none.
    element.orientation = (font['orientation'] if field['font']
                           else field['default_orientation'])
    if field['block_turn']:
        element.orientation = field['block_turn']
    element.height = font['height']
    # One size left for the font's standard matrix to decide is the font's
    # own shape, which is what a ratio-locked field writes - so it reads
    # back locked, and keeps that shape through every change of size.
    element.ratio_locked = bool(font.get('matrix'))
    element.block = field['block']
    if isinstance(element.block, TextBlock):
        element.block = element.block.for_field(field['justify'])

    _name_font(element, font, renderer)
    if element.font_path:
        try:
            element.font_family = zpl_fonts.family_for_file(element.font_path)
        except Exception:
            element.font_family = None
    doc.sync_text_width(element)
    # Sizing keeps a field's anchor where it is, which is right for an edit
    # and wrong here: until _apply_justification has run, x and y are still
    # the point the file named, not a corner to pin.
    element.x, element.y = x, y
    return element
