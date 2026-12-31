"""
The decisions that determine whether a label prints correctly.

Each one takes an `ask` callback, so the prompt itself stays native to its
toolkit while the rule about when to ask and what to do with the answer is
shared. These are exactly the places where two frontends drifting apart would
not raise an error - it would print the wrong label - so they live here rather
than being written twice.
"""

import configparser
import os.path
import re
from pathlib import Path

from . import fields as zpl_fields
from . import fonts, printer_io, symbology

# Distinguishes "the printer's resolution changed under an open document" from
# "a file was opened that recorded no resolution", which are answered
# differently: the first knows the document's dpi, the second has to assume.
_FROM_DOCUMENT = object()


def parse_field_args(args) -> list:
    """The (number, data) pairs `N=DATA` strings give, or ValueError.

    Split on the first '=' only, so the data may contain one. The message names
    the argument at fault, since it is shown to someone at a command line.
    """
    pairs = []
    for arg in args or []:
        number, equals, data = arg.partition('=')
        if not equals or not number.strip().isdigit() \
                or not 1 <= int(number) <= zpl_fields.MAX_NUMBER:
            raise ValueError(
                f"--field {arg!r}: expected N=DATA, with N from 1 to "
                f"{zpl_fields.MAX_NUMBER}")
        pairs.append((int(number), data))
    return pairs


def apply_field_data(document, pairs) -> None:
    """Give the numbered fields of `document` the data in `pairs`.

    A later pair for the same number wins. Numbers the template does not use
    are kept in the table and ignored, as a recall call's would be.
    """
    for number, data in pairs:
        document.fields.set_value(number, data)


def fill_template(document, pairs) -> None:
    """Turn a template into the label it prints once `pairs` are applied.

    Writing a numbered field back gives ^FN with no ^FD (Document.to_zpl only
    writes the table for a recall document), so the data would be lost. Each
    numbered field is made an ordinary one holding its data instead, and the
    ^DF is dropped, since a stored format is kept by the printer, not printed.

    A field no pair or table entry reaches keeps whatever literal it had. A
    value given under a ^FH of its own brings that ^FH with it, since its
    escapes mean nothing under another indicator or none.
    """
    apply_field_data(document, pairs)
    for element in document.elements:
        number = getattr(element, 'field_number', None)
        if number is None:
            continue
        value = document.fields.value(number)
        if value is not None and element.data_attribute:
            setattr(element, element.data_attribute, value)
            indicator = document.fields.indicator(number)
            if indicator:
                element.hex_indicator = indicator
        element.field_number = None
        element.field_prompt = None
    document.stored_format = None


TEMPLATE_DEVICES = (('E', 'Flash'), ('R', 'RAM'))
TEMPLATE_NAME_MAX = 16


def template_name_problem(name):
    """Why `name` cannot name a stored format, or None when it can.

    ^DF takes 1 to 16 alphanumerics; the extension is always .ZPL here.
    """
    if not name:
        return "Enter a name for the template."
    if len(name) > TEMPLATE_NAME_MAX:
        return f"The name can be at most {TEMPLATE_NAME_MAX} characters."
    if not (name.isascii() and name.isalnum()):
        return "The name can only contain letters and digits."
    return None


def default_template_name(document, filepath=None) -> str:
    """The name offered for a template: its ^DF name, else the file's, else TEMPLATE."""
    stored = document.stored_format
    if stored:
        stem = os.path.splitext(stored.split(':', 1)[-1])[0]
        if template_name_problem(stem) is None:
            return stem
    if filepath:
        stem = ''.join(c for c in os.path.splitext(os.path.basename(filepath))[0]
                       if c.isascii() and c.isalnum())[:TEMPLATE_NAME_MAX]
        if stem:
            return stem
    return 'TEMPLATE'


def build_template_upload(document, device, name) -> str:
    """The ZPL that stores `document` on the printer as `device`:`name`.ZPL.

    The document's own ^DF, if any, is replaced; the document is left as it was.
    Printing nothing is the point of ^DF, so this is sent like a label.
    """
    problem = template_name_problem(name)
    if problem:
        raise ValueError(problem)
    if device not in dict(TEMPLATE_DEVICES):
        raise ValueError(f"Unknown printer memory {device!r}")
    saved = document.stored_format
    document.stored_format = f"{device}:{name}.ZPL"
    try:
        return document.to_zpl(explicit_flips=True)
    finally:
        document.stored_format = saved


def handler_first(document, decide, ask):
    """An `ask` for reconcile_dpi that puts the question to a program
    embedding the window before anyone else: `decide(document_dpi,
    printer_dpi, assumed)` is DocumentHandler.resolution_differs, and `ask`
    the window's own question, asked when that gives None. With nothing on
    the label there are no dots to protect, so then it is rescaled unasked.

    While `decide` runs the document carries its own resolution, which a
    document just parsed does not yet, and 'handled' leaves it with that.
    """
    def asked(old, printer_dpi, assumed, w_in, h_in):
        before, document.dpi = document.dpi, old
        answer = decide(old, printer_dpi, assumed)
        if answer == 'handled':
            return answer
        document.dpi = before
        if answer is None:
            if not document.elements:
                return 'rescale'
            return ask(old, printer_dpi, assumed, w_in, h_in)
        if answer not in ('rescale', 'keep'):
            raise ValueError(f"resolution_differs gave {answer!r}, not "
                             f"'rescale', 'keep', 'handled' or None")
        return answer

    return asked


def reconcile_dpi(document, printer_dpi, ask, file_dpi=_FROM_DOCUMENT):
    """Settle a design against a printer resolution it was not drawn for.

    Dots only mean a physical size once a resolution is fixed: 1200 dots is 4in
    at 300 dpi and 5.9in at 203. So whenever the two disagree the user has to
    choose, and both entry points - opening a file, and changing the printer -
    ask the same question.

    `ask(old_dpi, printer_dpi, assumed, w_in, h_in)` returns 'rescale', 'keep'
    or 'cancel' - or, from a program embedding the window (handler_first),
    'handled', which leaves the document at its own resolution. Returns a note
    for the status bar when it rescaled, else None. A label with nothing on it
    is never worth a note: it is still blank and still the same size on paper,
    so nothing the user would save or undo has changed.
    """
    if file_dpi is _FROM_DOCUMENT:
        old, assumed = document.dpi, False
    else:
        # A file with no recorded resolution is assumed to be 203, the
        # resolution of most ZPL in the wild. Adopting the printer's setting
        # instead would stamp that guess into the file on the next save,
        # mislabelling a 203 dpi label as whatever printer happened to open it.
        assumed = not file_dpi or file_dpi <= 0
        old = fonts.DEFAULT_DPI if assumed else file_dpi

    if old == printer_dpi:
        document.dpi = printer_dpi
        # A resident bitmap font's cell is the resolution's, and so is a
        # MaxiCode's size in dots, so either can change size without a single
        # dot being rescaled
        document.sync_to_dpi()
        return None

    # What keeping the dots would physically measure on this printer
    w_in = document.label_width / printer_dpi
    h_in = document.label_height / printer_dpi

    answer = ask(old, printer_dpi, assumed, w_in, h_in)
    if answer == 'rescale':
        document.rescale(printer_dpi / old)
        document.dpi = printer_dpi
        document.sync_to_dpi()
        if not document.elements:
            return None
        return f"rescaled from {old} to {printer_dpi} dpi"

    if answer == 'handled':
        # Not this printer's, but settled at the resolution it does have
        document.sync_to_dpi()
        return None

    # Keep Dots and Cancel both leave the dots alone; the document still
    # belongs to this printer now, so it is stamped either way.
    document.dpi = printer_dpi
    document.sync_to_dpi()
    return None


# The pre-print font check is three steps a frontend chains itself, because
# the middle one is a prompt and the other two are network calls it runs off
# the GUI thread: missing_printer_fonts (ask the printer), then - only if
# something is missing - font_problem_prompt's wording for its own ask(),
# then upload_fonts for an 'upload' answer. The rule about what counts as
# missing and what the prompt says stays here, shared, so the two frontends
# cannot drift on it.

def missing_printer_fonts(document, printer, cancel=None):
    """The label's fonts the printer does not have, as (missing, uploadable,
    unreadable) - two spec -> path dicts and the drives that could not be
    read - or None if the printer could not be asked at all.

    Specs ('d:NAME.TTF'), not bare names, on both sides of the comparison: a
    ^A@ naming E:MYFONT.TTF is not satisfied by the printer holding an
    R:MYFONT.TTF, and matching on the name alone would report it present and
    let the print fall back to a substitute typeface.

    None is not the same as "the printer has no fonts": it leads to a
    different prompt (font_problem_prompt(None)). `uploadable` is the subset
    of `missing` whose source file is known, i.e. the ones upload_fonts could
    actually send.
    """
    sources = document.font_sources()
    if not sources:
        return {}, {}, []  # nothing but built-in fonts, nothing to check
    answer = fonts.query_printer_fonts(printer, cancel=cancel)
    if answer is None:
        return None
    installed, unreadable = answer
    # Upper on both sides: the printer's own listing is upper-cased on the way
    # in, and a label may name a font in any case (see zplcore/parser.py's
    # ^A@ reading, which keeps a path exactly as the file wrote it).
    present = {spec.upper() for spec in installed}
    # A font wanted on a drive that could not be read is unknown, not missing.
    # Calling it missing would offer to upload it - to the very drive that is
    # failing - on no evidence that it is not already sitting there.
    unknown = {d.upper() for d in unreadable}
    missing = {n: p for n, p in sources.items()
               if n.upper() not in present
               and n.split(':', 1)[0].upper() not in unknown}
    uploadable = {n: p for n, p in missing.items() if p}
    return missing, uploadable, unreadable


def listing_status(where, noun, devices, specs, unreadable) -> str:
    """The line under a printer manager's list, saying what came back and
    which drives did not.

    Lives here rather than in either frontend for the reason
    font_problem_prompt does: both show this, and two copies of a sentence
    are two sentences that can drift. `where` names the printer
    (Connection.where), `noun` is the singular ("object", "font",
    "graphic"), `devices` the tuple that manager asked, and `specs` and
    `unreadable` are what its query answered.

    A drive that gave nothing is named whether it errored or was simply
    empty, since "this drive holds none of what you are looking at" is the
    thing a user wants to know either way - but the two are worded
    differently, because an empty drive is a working drive and an unreadable
    one means the list in front of them is short of something. Empty drives
    go unmentioned when nothing at all was found: the count sentence has
    already said as much, and listing every drive after it reads as an error
    rather than as an empty printer.
    """
    count = len(specs)
    sentence = (f"{count} {noun}(s) on {where}" if count
                else f"No {noun}s on {where}")

    held = {spec.split(':', 1)[0].upper() for spec in specs if ':' in spec}
    unread = set(unreadable)
    # Both lists follow `devices`, so the drives are named in the order they
    # were asked rather than the order they happened to fail in.
    unread_drives = [d for d in devices if d in unread]
    empty_drives = [d for d in devices if d not in held and d not in unread]

    clauses = []
    if count and empty_drives:
        clauses.append("nothing on " + ", ".join(f"{d}:" for d in empty_drives))
    if unread_drives:
        clauses.append(", ".join(f"{d}:" for d in unread_drives)
                       + " could not be read")
    return sentence + (" \u2014 " + "; ".join(clauses) if clauses else "")


# Under the Objects list, once it has said what came back: the list is of
# the printer chosen in Choose Printer, and that is where to change it - a
# USB printer's files are reached by choosing it there.
OTHER_PRINTER = ("To use another printer, choose it in "
                 "File \u203a Choose Printer\u2026")


def with_other_printer(text: str) -> str:
    """`text`, then OTHER_PRINTER on a line of its own: on its own line so
    it never runs on from a sentence that ends in something to copy, as the
    no-usblp advice ends in a command."""
    return f"{text}\n{OTHER_PRINTER}"


def font_problem_prompt(missing, unreadable=()):
    """(text, detail) for the frontend's ask(); `missing` is
    missing_printer_fonts' dict, or None when the printer could not be asked.

    `unreadable` is its third value, the drives that did not answer. Fonts
    wanted there were not judged either way, so the prompt says so rather
    than leaving a user to assume every drive was checked.
    """
    if missing is None:
        return ("The printer could not be asked which fonts it has.",
                "It may be unreachable, or may not support font queries.\n"
                "Printing anyway may fall back to a substitute font.")
    # The keys are already d:NAME.TTF specs, so the drive a font is wanted on
    # is named rather than assumed.
    lines = [f"  {spec}" +
             ("" if missing[spec] else "   (source file unknown)")
             for spec in sorted(missing)]
    note = ("" if not unreadable else
            "\n\n" + ", ".join(f"{d}:" for d in unreadable)
            + " could not be read, so fonts wanted there were not checked.")
    return ("Fonts used by this label are not on the printer.",
            "\n".join(lines)
            + "\n\nMissing fonts print in a substitute typeface." + note)


def upload_fonts(uploadable, printer, on_progress=None, cancel=None):
    """Upload each font in turn. `on_progress(message)` reports each one.

    Raises OSError naming the font on the first failure - printing after a
    failed upload would use a substitute, so the caller must not carry on.
    A cancel passes through untouched, so it is not reported as a failure.
    """
    for spec, path in sorted(uploadable.items()):
        if on_progress:
            on_progress(f"Uploading {spec}...")
        # Each font goes to the drive its own ^A@ names, which is the whole
        # point of keying on the spec: uploading them all to one drive would
        # leave every label that named another still printing a substitute.
        device, name = fonts.split_font_spec(spec)
        try:
            fonts.upload_font(printer, path, name, device, cancel=cancel)
        except printer_io.Cancelled:
            raise
        except Exception as e:
            raise OSError(f"Upload of {spec} failed: {e}") from e


def unsaved_changes_gate(is_dirty, ask, save):
    """Ask what to do with unsaved work. True means it is safe to continue.

    `ask()` returns 'save', 'discard' or 'cancel'; `save()` returns whether a
    file was actually written. A cancelled or failed save must abort the
    operation rather than carry on and lose the work.
    """
    if not is_dirty:
        return True
    answer = ask()
    if answer == 'discard':
        return True
    if answer == 'save':
        return bool(save())
    return False


# The name the program goes by, shown whenever no file is open.
APP_TITLE = 'LinuxZPL'
APP_ID = 'linuxzpl'


def window_icons():
    """Small, pixel-aligned icons first. Keep larger artwork out of X11
    window properties, where each pixel costs four bytes per window.
    """
    directory = Path(__file__).with_name('icons')
    for size in (16, 20, 22, 24, 32, 48, 64, 96, 128):
        path = directory / f'{APP_ID}-{size}.png'
        if path.is_file():
            yield str(path)


def window_title(filepath) -> str:
    """What the title bar says: the file being edited, or the program's name.

    Both frontends ask here. Left to themselves they had drifted to "ZPL
    Viewer" and "LinuxZPL (Qt)" - two names for one program, neither of which
    said which of the user's labels was on screen.
    """
    return os.path.basename(filepath) if filepath else APP_TITLE


ZPL_SUFFIX = '.zpl'


def save_filename(name: str) -> str:
    """The path a save actually writes, given the one the chooser handed back.

    A chooser returns exactly what was typed, so "label" would be written with
    no extension and then be invisible to the *.zpl filter that has to find it
    again. Only a missing extension is filled in: someone who typed .txt meant
    it, and .ZPL is already one.

    Callers must run this *before* deciding whether the file exists. Appending
    afterwards would mean the toolkit confirmed one path and the save clobbered
    a different one.
    """
    return name if os.path.splitext(name)[1] else name + ZPL_SUFFIX


def confirm_save_path(chosen, ask, exists=os.path.exists):
    """The path to write, or None to go back to the chooser.

    `ask(path)` asks whether to replace an existing file. It is only asked when
    a suffix was added, because then the file being overwritten is not the one
    the chooser already confirmed - it never showed this name to anyone.
    """
    path = save_filename(chosen)
    if path == chosen or not exists(path):
        return path
    return path if ask(path) else None


# --- File > Open Recent --------------------------------------------------------
#
# The files last opened or saved, newest first. They are kept in settings.ini,
# so both frontends show one list and a file opened in either is offered by the
# other. The desktop's own list (recently-used.xbel) was the alternative and was
# turned down: it forgets after the desktop's age limit - a week, on the machine
# this was written on - which a template printed monthly would not survive; a
# *.zpl filter over it offers firmware images, which Firmware Update's chooser
# records there too; and Qt has no way to read it.

RECENT_MAX = 10
RECENT_SECTION = 'recent'
_RECENT_KEY = re.compile(r'file(\d+)')


def remember_recent(recent, path) -> list:
    """The list with `path` at the top, moved there if it was already listed.

    Absolute but not resolved: a file given on the command line as label.zpl
    still has to be found from wherever the next session starts, and the path
    the user knows it by is the one worth showing, symlinks and all.
    """
    path = os.path.abspath(path)
    return ([path] + [p for p in recent if p != path])[:RECENT_MAX]


def forget_recent(recent, path) -> list:
    """The list without `path`."""
    path = os.path.abspath(path)
    return [p for p in recent if p != path]


def recent_gone_message(path) -> str:
    """What choosing an entry says when its file is no longer there."""
    return (f"Cannot open {path}: it is no longer there, "
            "so it has been taken off Open Recent.")


def recent_labels(recent) -> list:
    """What each entry is called in the menu, without a mnemonic.

    The file's name, which is what anyone looks for - plus its folder, home
    shortened to ~, when another entry has the same name. Two copies of
    label.zpl listed as label.zpl twice would leave the user guessing.
    """
    names = [os.path.basename(p) for p in recent]
    home = os.path.expanduser('~')
    labels = []
    for path, name in zip(recent, names):
        if names.count(name) < 2:
            labels.append(name)
            continue
        folder = os.path.dirname(path)
        if home != os.sep and (folder == home or folder.startswith(home + os.sep)):
            folder = '~' + folder[len(home):]
        labels.append(f'{name} ({folder})')
    return labels


def load_recent(candidates) -> list:
    """The list as the settings file holds it; [] when there is none.

    `candidates` are the settings files in the order a write tries them - the
    user config directory, then the fallback. The first that has a [recent]
    section is the one read, which is the one the last write landed in; reading
    both and letting the later win, as the rest of the settings do, would let a
    stale fallback left by some earlier sandboxed run shadow every update.
    """
    for path in candidates:
        parser = configparser.ConfigParser()
        try:
            if not parser.read(path, encoding='utf-8'):
                continue
        except (configparser.Error, UnicodeDecodeError):
            continue
        if not parser.has_section(RECENT_SECTION):
            continue
        numbered = []
        for key in parser.options(RECENT_SECTION):
            match = _RECENT_KEY.fullmatch(key)
            if not match:
                continue
            try:
                # Interpolated, so the %% a save wrote comes back as %. A lone
                # % typed in by hand cannot be, and only that entry is lost.
                value = parser.get(RECENT_SECTION, key).strip()
            except configparser.Error:
                continue
            numbered.append((int(match.group(1)), value))
        recent = []
        for _, value in sorted(numbered):
            if os.path.isabs(value) and value not in recent:
                recent.append(value)
        return recent[:RECENT_MAX]
    return []


def save_recent(candidates, recent) -> bool:
    """Write the list, leaving every other section as it was. True if written.

    The same two candidates as the rest of the settings, tried the same way,
    each with a fresh parser. Nothing is reported on failure: the open or save
    that prompted this has already succeeded, and a list that could not be
    remembered costs nothing but the convenience.
    """
    # % is doubled because the parser interpolates on the way back in. A path
    # with a line break cannot be stored in an INI value at all.
    stored = [p for p in recent if '\n' not in p and '\r' not in p][:RECENT_MAX]
    for path in candidates:
        parser = configparser.ConfigParser()
        try:
            parser.read(path, encoding='utf-8')
            parser.remove_section(RECENT_SECTION)
            parser.add_section(RECENT_SECTION)
            for number, value in enumerate(stored, 1):
                parser.set(RECENT_SECTION, f'file{number}', value.replace('%', '%%'))
            os.makedirs(os.path.dirname(os.fspath(path)), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                parser.write(f)
            return True
        except (configparser.Error, OSError, UnicodeDecodeError):
            continue
    return False


# Commands whose effect the model actually keeps: it turns them into elements,
# or they carry nothing of their own. Anything else in a file changes what
# prints and will not survive a save, because the model has nowhere to put it.
#
# This answers "is it safe to say nothing?". parser.STRUCTURAL answers the
# different question "can the parser skip it without choking?" - for a while
# ^CI could be skipped but not kept, and listing it here said otherwise, so a
# file's encoding was dropped without a word.
# ^GF is absent deliberately: whether one can be read depends on how its data
# is encoded, so unsupported_commands() asks zplcore.graphics per field.
# ^FN, ^FV, ^DF and ^XF are the stored-format family, modelled since a
# template's variable fields became real placeholders rather than either
# vanishing or being handed an invented value.
# ^LH, ^LS, ^LT, ^PO, ^PM and ^LR are the label transforms, modelled since the
# offsets became real coordinates and the flips round-trip. ^LR is modelled in
# the sense that matters here - it survives a save - though the preview does not
# simulate it; see FUNCTIONAL_SPEC.md section 18.
# ^IM, ^XG, ^IL and ^IS are the graphic counterpart of the stored-format
# family: a reference to an image the printer holds, modelled the same way -
# as a real (if only sometimes resolvable) placeholder rather than something
# a save quietly drops.
# ^PQ is how many copies the label prints, plus the pause/RFID options that
# ride along with it - modelled the way ^LT is: quantity survives a save and
# can be set from Label Settings, the rest survive a save but are carried
# only.
# ^CC, ^CT and ^CD never reach this table: parser.canonicalise reads the
# label with the characters they set and leaves them out of the text, and
# warn_unsupported reports them on their own, since what a save does with
# them - write the defaults - is a different thing from dropping a command.
# ^FW is the default orientation, resolved into each field the way ^CF is:
# every text field writes its own letter and a barcode it turned writes one
# too, so a save loses nothing by leaving the command itself out.
# ^CV asks the printer to check each barcode's data as it prints - a
# print-time switch with nothing to draw, carried the way ^LT is: it survives
# a save, and the print path states it, but no barcode is checked here; see
# FUNCTIONAL_SPEC.md section 18.
# The barcode commands are added below rather than listed here: they come
# from zplcore.symbology, which is also where the parser and both editors
# learn which symbologies exist.
# ^CI is the encoding the field data is in, carried verbatim - national
# replacements and remap pairs included, none of them simulated - and
# replaced by ^CI28 once the label holds anything outside ASCII, since what a
# save writes is UTF-8. ^CW and ^FL are the printer's font table, a letter
# assigned to a downloaded font and a font linked to another for the glyphs
# it lacks: carried verbatim, nothing to draw; see FUNCTIONAL_SPEC.md
# section 18.
# ^PR, ^MD, ^MM, ^MN and ^MT are the printer's speed, darkness, print mode,
# media tracking and media type - the settings a generator's header sets
# before the first field. Carried verbatim, the last of each, with nothing to
# draw and nothing validated; see FUNCTIONAL_SPEC.md section 18.
# ^GS is a symbol from the printer's GS font, drawn here by
# zplcore.graphic_symbols since there is no file for that font.
# ^FP is a text field's direction and character gap. It formats font fields
# only, so in any other field it has nothing to change and is not kept.
# ^FM places a PDF417 or MicroPDF417 as a series of symbols, one at each of
# its origins. Before any other barcode the printer ignores it, and so does
# the designer - not kept, as ^FP is not.
MODELLED = {'^FO', '^FT', '^FM', '^FD', '^FS', '^BY',
            '^GB', '^GC', '^GD', '^GE', '^GS', '^FB', '^TB', '^FP', '^FR',
            '^PW', '^LL', '^XA', '^XZ', '^FX', '^CF', '^FW',
            '^FN', '^FV', '^DF', '^XF',
            '^SN', '^SF', '^FC', '^FH',
            '^LH', '^LS', '^LT', '^PO', '^PM', '^LR',
            '^IM', '^XG', '^IL', '^IS', '^PQ', '^CV',
            '^CI', '^CW', '^FL',
            '^PR', '^MD', '^MM', '^MN', '^MT'}

# Every barcode command this designer draws, from the one catalogue the
# model, the parser and the preview read - so a symbology cannot be added
# without the load warning learning about it at the same time.
MODELLED |= set(symbology.COMMAND_PARAMS)


def unsupported_commands(zpl_content: str) -> list:
    """Commands in the file that a save would drop, in the order they appear.

    The designer rebuilds a file from its model rather than editing the text,
    so anything the model cannot hold is gone the moment the user saves. That
    is worth saying out loud, rather than letting someone discover it on a
    printed label.
    """
    from .parser import canonicalise, tokenise

    from . import graphics

    seen = []
    for command, params in tokenise(canonicalise(zpl_content)[0]):
        if command.startswith('^A'):        # every font is modelled
            continue
        if command == '^GF':
            # Only some spellings of ^GF can be read. One that cannot has to be
            # named, or a label loses an image and is told nothing - which is
            # what a blanket entry in MODELLED did.
            name = graphics.unsupported(params)
            if name and name not in seen:
                seen.append(name)
            continue
        if command in MODELLED or command in seen:
            continue
        seen.append(command)
    return seen


def decoded_notice(code_page: str):
    """(text, detail) for the frontend's notice that a file was not UTF-8 and
    was read by the ^CI it declares (parser.read_file's second value).

    Said out loud because a save converts the file: it comes back as UTF-8
    with ^CI28, which prints the same glyphs for a file whose ^CI was honest,
    and the wrong ones for a file that relied on a printer's saved setting
    instead - the accents are the place to look before saving.
    """
    return (f"This label was read as {code_page}, the encoding its ^CI declares.",
            "It is not UTF-8. Saving writes it as UTF-8 with ^CI28, which "
            "prints the same characters - so check that the accented "
            "characters look right before saving.")


def warn_several_labels(zpl_content: str, notify) -> int:
    """Tell the user that what they opened held several labels, now merged.

    `notify(text, detail)` shows it. Returns how many labels there were.

    Nothing else gives it away: every command may be one the model holds, so
    the unsupported list is empty, and the canvas shows only fields on top of
    each other. A save then writes the one label over all of them, with one
    ^PW, ^LL and ^PQ between them.
    """
    from .parser import count_labels

    labels = count_labels(zpl_content)
    if labels > 1:
        notify(f"{labels} labels have been opened as one.",
               "The designer works on one label at a time, so everything on "
               "them is together on the canvas, with one size and one number "
               "of copies. Saving writes that one label in place of the "
               "separate ones.\n\nTo keep them separate, close this without "
               "saving, and put each label, from its ^XA to its ^XZ, in a "
               "file of its own.")
    return labels


def warn_unsupported(zpl_content: str, notify, notify_redefined) -> list:
    """Tell the user what opening this file has quietly left behind.

    `notify(commands)` shows it however the toolkit shows things. Returns the
    commands so a caller can log or test them.

    A label that redefines a control character (^CC, ^CT, ^CD) is read with
    the characters it set (parser.canonicalise), so the canvas is right; what
    the user is owed is different, and `notify_redefined(spellings)` says it:
    a save writes the standard characters and leaves the redefinition out,
    so the saved file prints the same label but no longer changes the
    printer's settings. The ordinary list is computed on the canonical text
    and follows as usual, so a label can hear both.
    """
    from .parser import control_redefinitions

    redefined = control_redefinitions(zpl_content)
    if redefined:
        notify_redefined(redefined)
    dropped = unsupported_commands(zpl_content)
    if dropped:
        notify(dropped)
    return redefined + dropped


# --- the clipboard -------------------------------------------------------------
#
# Cut, Copy, Paste and Duplicate say what they did in the status bar, in these
# words, so the two frontends say it the same way.

NOTHING_TO_PASTE = "Nothing to paste"

# Commands a file keeps and a paste does not: they are about the label as a
# whole rather than any element on it, and the label being pasted into has
# its own. A copy made here writes none of them, so only ZPL from elsewhere
# can bring one - a whole label pasted in, say, with its ^PQ5 - and the user
# is told, as a load tells them what it could not keep.
LABEL_COMMANDS = ('^DF', '^XF', '^IL', '^IS', '^PQ', '^CV', '^PR', '^MD',
                  '^MM', '^MN', '^MT', '^LT', '^PO', '^PM', '^LR')


def elements_phrase(count: int) -> str:
    """'1 element', '3 elements'."""
    return f"{count} element{'' if count == 1 else 's'}"


def _named(noun: str, names) -> str:
    """'font Q', 'fields 1, 3'."""
    return f"{noun}{'' if len(names) == 1 else 's'} {', '.join(map(str, names))}"


def left_out_of_paste(zpl_content: str) -> list:
    """What a paste of this text leaves behind: the commands no save could
    keep either, then the ones that belong to a label rather than to the
    elements pasted into one, in the order they appear."""
    from .parser import canonicalise, tokenise

    left = unsupported_commands(zpl_content)
    for command, _params in tokenise(canonicalise(zpl_content)[0]):
        if command in LABEL_COMMANDS and command not in left:
            left.append(command)
    return left


def paste_zpl(document, text: str, renderer=None):
    """Paste ZPL into the document (Document.paste_zpl) and return the
    status-bar line for it, or None when the text held nothing to paste -
    in which case the document is untouched and there is nothing to undo."""
    pasted = document.paste_zpl(text, renderer)
    if not pasted.count:
        return None
    parts = [f"Pasted {elements_phrase(pasted.count)}"]
    if pasted.drawn_at:
        parts.append(f"rescaled from {pasted.drawn_at} to {document.dpi} dpi")
    if pasted.fonts_kept:
        parts.append(f"kept this label's {_named('font', pasted.fonts_kept)}")
    if pasted.fields_shared:
        parts.append(f"shared {_named('field', pasted.fields_shared)} with this label")
    left = left_out_of_paste(text)
    if left:
        parts.append("left out " + ", ".join(left))
    return " - ".join(parts)
