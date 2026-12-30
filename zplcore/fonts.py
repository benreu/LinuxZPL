"""
ZPL Fonts - font discovery, naming, and printer font management.

Keeps the rules for turning a local font file into a printer object name in one
place, and wraps the ZPL commands for uploading, listing and deleting fonts on
the printer.
"""

import ctypes
import os
import re
from pathlib import Path
from typing import Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

from PIL import ImageFont

from . import connection, font0
from .connection import Printer, PortProblem
from .graphic_store import DEVICES

# Fonts are 8.3 TrueType objects, and ~DY can write one to any of the four
# devices DEVICES lists - the same four Graphics offers, and for the same
# reason Z: is not among them: it is read-only factory content ~DY cannot
# write and ^ID will not delete. E: is the default because that is where this
# app has always put them, and the value every caller falls back to when no
# device is chosen; ZPL's own default for an omitted one is R:, which is not
# the same thing and is never relied on here - every command below spells the
# device out.
DEFAULT_FONT_DEVICE = 'E'
FONT_EXTENSION = '.TTF'
MAX_NAME_LEN = 8

# ~HI reports head resolution in dots per mm
DOTS_PER_MM_TO_DPI = {6: 152, 8: 203, 12: 300, 24: 600}
SUPPORTED_DPI = (203, 300, 600)
DEFAULT_DPI = 203

# Styles preferred when a family ships several faces
_PREFERRED_STYLES = ('regular', 'book', 'roman', 'normal')
_UNSAFE_CHARS = re.compile(r'[^A-Z0-9_-]')
# Anchored on the literal '*' that starts every object line in a real ^HW
# reply (confirmed in this file's own hardware-captured test fixture), with
# an optional device prefix before the name - not a bare, unanchored scan
# for an 8-char-capped run of identifier characters, which used to slide a
# 9+ character name forward by one and quietly return a wrong, truncated
# one instead. See zplcore.printer_objects._OBJECT_SPEC for the same fix
# and its full reasoning. The name itself is uncapped for the same reason;
# only the extension stays a fixed literal, since each regex exists to pick
# out one specific object type.
_OBJECT_NAME = re.compile(r'\*\s*(?:[A-Za-z]:)?([A-Za-z0-9_\-]+)\.TTF',
                          re.IGNORECASE)
_FONT_OBJECT_NAME = re.compile(r'\*\s*(?:[A-Za-z]:)?([A-Za-z0-9_\-]+)\.FNT',
                               re.IGNORECASE)

# Zebra's standard resident fonts - built into printer firmware, not objects
# that can be uploaded or deleted. Matrix/kind are from the ZPL Programming
# Guide's font table; unlike the TrueType fonts above, there is no local file
# for these, so nothing here can be rendered - only reported.
RESIDENT_FONTS = [
    {'code': '0', 'name': 'Font 0', 'matrix': 'Scalable',
     'kind': 'Scalable outline (CG Triplet)'},
    {'code': 'A', 'name': 'Font A', 'matrix': '9 x 5', 'kind': 'Fixed bitmap'},
    {'code': 'B', 'name': 'Font B', 'matrix': '11 x 7', 'kind': 'Fixed bitmap'},
    {'code': 'C', 'name': 'Font C', 'matrix': '18 x 10', 'kind': 'Fixed bitmap'},
    {'code': 'D', 'name': 'Font D', 'matrix': '18 x 10', 'kind': 'Fixed bitmap'},
    {'code': 'E', 'name': 'Font E', 'matrix': '28 x 15', 'kind': 'OCR-B'},
    {'code': 'F', 'name': 'Font F', 'matrix': '26 x 13', 'kind': 'Fixed bitmap'},
    {'code': 'G', 'name': 'Font G', 'matrix': '60 x 40', 'kind': 'Fixed bitmap'},
    {'code': 'H', 'name': 'Font H', 'matrix': '21 x 13', 'kind': 'OCR-A'},
    {'code': 'GS', 'name': 'Font GS', 'matrix': '24 x 24', 'kind': 'Symbols'},
]

# The resident bitmap fonts' base character cell, H x W in dots, per head
# resolution (the Programming Guide's Tables 35-37), and the fixed gap between
# characters and the baseline's depth in the cell (Table 33). A bitmap font is
# magnified by whole numbers only - ^AFN,36,20 prints F's 26 x 13 cell once
# down and twice across, 26 x 26, with twice F's 3-dot gap after each
# character - so a field in one is a row of cells, not a string that scales
# to whatever ^A asks. Confirmed on a 203 dpi printer for F, in all three ^FP
# directions: the gap runs along a row and never down a column.
#
# Table 33 gives one gap and baseline per font, measured against the 203 dpi
# cell. Only E and H have a bigger cell at 300 and 600 dpi, and theirs are
# scaled from it here - inferred, not from the manual; see FUNCTIONAL_SPEC.md
# section 18. Fonts P to V are font 0 at sizes of their own (font0.fixed), and
# GS is ^GS's own, so none of them is here.
_BITMAP_203 = {'A': (9, 5, 1, 7), 'B': (11, 7, 2, 11), 'C': (18, 10, 2, 14),
               'D': (18, 10, 2, 14), 'E': (28, 15, 5, 23), 'F': (26, 13, 3, 21),
               'G': (60, 40, 8, 48), 'H': (21, 13, 6, 21)}
# The two whose backslash prints as one whatever the ^CI, where every other
# font has a cent sign for it under ^CI28 (fields.keep_characters)
WITH_BACKSLASH = 'EH'
_BITMAP_LARGER = {'E': (42, 20), 'H': (34, 22)}      # at 300 and 600 dpi
MAX_MAGNIFICATION = 10


class BitmapCell(NamedTuple):
    """One character of a resident bitmap font as it prints: its magnified
    cell, the gap after it along a row, and the baseline's depth in it."""
    height: int
    width: int
    gap: int
    baseline: int


def _bitmap_base(code: str, dpi: int = DEFAULT_DPI):
    """A resident bitmap font's unmagnified (height, width, gap, baseline) at
    this resolution, or None for a font that is not one."""
    base = _BITMAP_203.get((code or '').upper())
    if base is None:
        return None
    base_h, base_w, gap, baseline = base
    if dpi >= 300 and code.upper() in _BITMAP_LARGER:
        larger_h, larger_w = _BITMAP_LARGER[code.upper()]
        gap = int(round(gap * larger_w / base_w))
        baseline = int(round(baseline * larger_h / base_h))
        base_h, base_w = larger_h, larger_w
    return base_h, base_w, gap, baseline


def matrix(code: str, dpi: int = DEFAULT_DPI) -> Optional[Tuple[int, int]]:
    """The (height, width) a font's size is a whole-number magnification of -
    a resident bitmap font's, or one of fonts P to V's - or None for a font
    that prints at any size."""
    base = _bitmap_base(code, dpi)
    return base[:2] if base else font0.fixed_matrix((code or '').upper())


def magnified(code: str, height: int, width: int,
              dpi: int = DEFAULT_DPI) -> Optional[Tuple[int, int]]:
    """The whole magnification of its matrix ^A<code>,<height>,<width> prints
    at, as the (height, width) to write for it, or None for a font that
    prints at any size."""
    base = matrix(code, dpi)
    return base and (base[0] * magnification(height, base[0]),
                     base[1] * magnification(width, base[1]))


def fixed_size(code: str, height: int, width: int) -> Optional[font0.Fixed]:
    """What ^A<code>,<height>,<width> prints in one of fonts P to V, or None
    for any other. Their matrices are the same at every resolution."""
    base = font0.fixed_matrix((code or '').upper())
    return base and font0.fixed(code.upper(), magnification(height, base[0]),
                                magnification(width, base[1]))


def bitmap_size(code: str, dpi: int = DEFAULT_DPI) -> Tuple[int, int]:
    """A resident bitmap font's own (height, width), unmagnified."""
    return _bitmap_base(code, dpi)[:2]


def magnification(value, size) -> int:
    """The whole-number magnification a bitmap font is printed at for a size
    asked of it: the nearest, from 1 to 10. ^GS's symbols take it too
    (graphic_symbols.cell)."""
    return max(1, min(MAX_MAGNIFICATION, int(max(0, value or 0) / size + 0.5)))


def bitmap_cell(code: str, height: int, width: int,
                dpi: int = DEFAULT_DPI) -> Optional[BitmapCell]:
    """The cell ^A<code>,<height>,<width> prints, or None for a font that
    is not a resident bitmap font.

    "The value is rounded to the nearest integer multiple of the font's base
    height, then divided by the font's base height to give a magnification",
    and the same across, from 1 to 10 - so ^AF,36 is 26 dots tall, not 36,
    and ^AF,52 and ^AF,54 are the same 52.
    """
    base = _bitmap_base(code, dpi)
    if base is None:
        return None
    base_h, base_w, gap, baseline = base
    down = magnification(height, base_h)
    across = magnification(width, base_w)
    return BitmapCell(base_h * down, base_w * across, gap * across,
                      baseline * down)


def other_size(code: str, height: Optional[int] = None,
               width: Optional[int] = None,
               dpi: int = DEFAULT_DPI) -> Tuple[int, int]:
    """(height, width) for an ^A or ^CF that gave only one of the two.

    "If you specify only the height or width value, the standard matrix for
    that font automatically determines the other value" (^A), and "defining
    only the height or width forces the magnification to be proportional to
    the parameter defined" (^CF). So the size left out follows the one given,
    not whatever ^CF last set: a bitmap font takes the same whole-number
    magnification on both axes, and the scalable font 0 - and anything else
    without a fixed cell - the same number.

    Printed on a 203 dpi printer, against what this read before: ^ADN,36
    came out 91 dots wide, font D doubled both ways, not 46; ^ADN,54 after
    ^CFD,36,20 came out 136, tripled both ways - ^CF's width of 20 played no
    part; and a field under ^CF0,89 printed exactly as ^A0N,89,89 did, where
    this wrote ^A0N,89,5. The width a file leaves out is written back
    resolved, and prints the same: font D's 20 is double its cell, as 36 is.
    """
    base = matrix(code, dpi)
    if width is None:
        if base is None:
            return height, height
        return height, base[1] * magnification(height, base[0])
    if base is None:
        return width, width
    return base[0] * magnification(width, base[1]), width


# Where fonts live when fc-list can't be asked - fontconfig missing, broken,
# or just not installed on a minimal system. Module-level so tests can
# monkeypatch them without touching the real filesystem.
FALLBACK_FONT_DIRS = ('/usr/share/fonts', '/usr/local/share/fonts',
                      '~/.fonts', '~/.local/share/fonts')
FALLBACK_BUNDLED_ROOT = '/opt'
FALLBACK_BUNDLED_GLOB = '*/usr/share/fonts'
# One folder of the user's choosing (Settings > Extra Font Folder...), scanned
# with the ones above. '' means none. Set through set_extra_font_dir().
EXTRA_FONT_DIR = ''


class ScannedDir(NamedTuple):
    """One directory the fallback scanner looked at."""
    path: str
    exists: bool
    font_count: int


class FontScanReport(NamedTuple):
    """What the fallback directory scan found, for the fallback itself and
    for the Local Fonts... diagnostic dialog."""
    dirs: List[ScannedDir]
    families: Dict[str, str]   # same shape as list_ttf_families()
    files: List[str]           # same shape as _all_ttf_paths()


_families_cache: Optional[Dict[str, str]] = None
_paths_cache: Optional[list] = None
_scan_cache: Optional[FontScanReport] = None


# --- the printer name map ----------------------------------------------------
#
# A name derived from a filename is only as unique as the first 8 characters
# of that filename: every Liberation face gives LIBERATI, every DejaVu Sans
# face DEJAVUSA. A font_names.ini in the Extra Font Folder fixes names by
# hand instead - NAME = file - and is consulted before anything is derived,
# so a mapped name means exactly one file on every machine that has the map.

FONT_NAME_MAP_FILE = 'font_names.ini'
_VALID_NAME = re.compile(r'[A-Z0-9_-]{1,%d}' % MAX_NAME_LEN)


class NameMap(NamedTuple):
    """What font_names.ini says, and what in it could not be used."""
    source: Optional[str]      # the map file read, or None when there is none
    names: Dict[str, str]      # NAME -> real path of its .ttf
    by_path: Dict[str, str]    # real path -> NAME
    problems: List[str]        # one line per skipped entry, with its line number


_EMPTY_MAP = NameMap(None, {}, {}, [])
_name_map_cache: Optional[NameMap] = None


def read_name_map(map_path: str) -> NameMap:
    """Parse one font_names.ini.

    Line by line rather than with configparser, so a problem can say which
    line it is on. A bad line is skipped and reported, never guessed at: the
    first entry for a name or a file wins, and a later one that repeats either
    is a problem rather than a silent override.
    """
    path = Path(map_path)
    folder = path.parent
    names: Dict[str, str] = {}
    by_path: Dict[str, str] = {}
    problems: List[str] = []
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError as error:
        return NameMap(str(path), {}, {}, [f"could not read it: {error}"])

    for number, raw in enumerate(lines, 1):
        line = raw.split('#', 1)[0].strip()
        if not line or (line.startswith('[') and line.endswith(']')):
            continue
        where = f"line {number}"
        if '=' not in line:
            problems.append(f"{where}: no '=' in {raw.strip()!r}")
            continue
        name, _, file = (part.strip() for part in line.partition('='))
        name = name.upper()
        if not _VALID_NAME.fullmatch(name):
            problems.append(f"{where}: {name!r} is not 1-{MAX_NAME_LEN} of "
                            f"A-Z 0-9 _ -")
            continue
        if not file:
            problems.append(f"{where}: {name} names no file")
            continue
        target = Path(file).expanduser()
        if not target.is_absolute():
            target = folder / target
        if target.suffix.lower() != '.ttf':
            problems.append(f"{where}: {name} = {file} is not a .ttf")
            continue
        if not target.is_file():
            problems.append(f"{where}: {name} = {file} does not exist")
            continue
        real = os.path.realpath(target)
        if name in names:
            problems.append(f"{where}: {name} is already mapped, to "
                            f"{names[name]}")
            continue
        if real in by_path:
            problems.append(f"{where}: {file} already has the name "
                            f"{by_path[real]}")
            continue
        names[name] = real
        by_path[real] = name
    return NameMap(str(path), names, by_path, problems)


def font_name_map(refresh: bool = False) -> NameMap:
    """The map in the Extra Font Folder, or an empty one when there is none.

    Read whether or not fc-list works: unlike the folder's fonts, which only
    the fallback scan needs, the names have to agree on every machine.
    """
    global _name_map_cache
    if _name_map_cache is not None and not refresh:
        return _name_map_cache
    result = _EMPTY_MAP
    if EXTRA_FONT_DIR:
        candidate = Path(EXTRA_FONT_DIR).expanduser() / FONT_NAME_MAP_FILE
        if candidate.is_file():
            result = read_name_map(str(candidate))
    _name_map_cache = result
    return result


class MappedFont(NamedTuple):
    """One usable font_names.ini entry, as a chooser lists it."""
    name: str
    family: str
    style: str
    path: str


def mapped_fonts() -> List[MappedFont]:
    """Every usable entry in font_names.ini, by name.

    The family choosers stop at the family, so they cannot tell
    LIBSANR from LIBSANB; this is the list that can.
    """
    entries = []
    for name, path in sorted(font_name_map().names.items()):
        try:
            family, style = _name_and_style(path)
        except Exception:
            family, style = '', ''
        entries.append(MappedFont(name, family or Path(path).stem,
                                  style or '', path))
    return entries


def name_map_report(refresh: bool = False) -> List[str]:
    """The Local Fonts... dialog's account of font_names.ini, as lines."""
    name_map = font_name_map(refresh=refresh)
    lines = ["Printer name map", "-" * 60, ""]
    if name_map.source is None:
        where = (Path(EXTRA_FONT_DIR).expanduser() / FONT_NAME_MAP_FILE
                 if EXTRA_FONT_DIR else None)
        lines.append(f"No {FONT_NAME_MAP_FILE} at {where}" if where else
                     f"No Extra Font Folder, so no {FONT_NAME_MAP_FILE}")
        return lines
    lines.append(f"Read: {name_map.source}")
    lines.append(f"  {len(name_map.names)} name(s) mapped")
    for name, path in sorted(name_map.names.items()):
        lines.append(f"  {name:<8} = {path}")
    if name_map.problems:
        lines.append("")
        lines.append(f"  {len(name_map.problems)} line(s) skipped:")
        lines.extend(f"  {problem}" for problem in name_map.problems)
    return lines


def mapped_name_for_file(font_path: Optional[str]) -> Optional[str]:
    """The name font_names.ini gives this file, or None."""
    if not font_path:
        return None
    return font_name_map().by_path.get(os.path.realpath(font_path))

# Font files this session has registered, and the subset Qt has been given.
# Kept apart because Qt cannot be told about a font until it has an
# application; see register_app_fonts_with_qt().
_app_fonts: Set[str] = set()
_qt_registered: Set[str] = set()


# --- installed system fonts -------------------------------------------------

def _style_rank(style: str) -> int:
    try:
        return _PREFERRED_STYLES.index(style.lower())
    except ValueError:
        return len(_PREFERRED_STYLES)


def _fc_list_families() -> Dict[str, str]:
    """fc-list's view of installed families, family -> path.

    Only TrueType can be sent to the printer (~DY ...,TT,), so .otf, .pfb, .t1
    and .ttc families are deliberately left out - offering them in a chooser
    would produce fonts that cannot be uploaded.
    """
    import subprocess
    try:
        out = subprocess.run(
            ['fc-list', '-f', '%{family[0]}\t%{style[0]}\t%{file}\n'],
            capture_output=True, text=True, timeout=15, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return {}

    best: Dict[str, tuple] = {}
    for line in out.splitlines():
        parts = line.split('\t')
        if len(parts) != 3:
            continue
        family, style, path = (p.strip() for p in parts)
        if not family or not path.lower().endswith('.ttf'):
            continue
        rank = _style_rank(style)
        if family not in best or rank < best[family][0]:
            best[family] = (rank, path)

    return {family: path for family, (_, path) in best.items()}


def list_ttf_families(refresh: bool = False) -> Dict[str, str]:
    """Installed families that have a .ttf file, as family -> path.

    fc-list is asked first; if it is missing, broken, or simply reports
    nothing (a minimal or sandboxed install without fontconfig set up),
    scan_font_directories() supplies the fallback instead. Cached, because
    the chooser's filter callback runs once per family.
    """
    global _families_cache
    if _families_cache is not None and not refresh:
        return _families_cache

    families = _fc_list_families()
    if not families:
        families = scan_font_directories().families
    _families_cache = families
    return _families_cache


def file_for_family(family: str) -> Optional[str]:
    """The .ttf file for an installed family, or None if it has none.

    Deliberately an exact lookup rather than fc-match, which always returns a
    best guess and would silently substitute a different font for a name that
    is not installed.
    """
    return list_ttf_families().get(family)


def _fc_list_paths() -> List[str]:
    """fc-list's view of every installed .ttf file, not just one per family."""
    import subprocess
    try:
        out = subprocess.run(['fc-list', '-f', '%{file}\n'],
                             capture_output=True, text=True, timeout=15,
                             check=False).stdout
    except (OSError, subprocess.SubprocessError):
        out = ''
    return sorted({line.strip() for line in out.splitlines()
                   if line.strip().lower().endswith('.ttf')})


def _all_ttf_paths(refresh: bool = False) -> List[str]:
    """Every installed .ttf file, not just one per family.

    Same fc-list-first, scan_font_directories() fallback as
    list_ttf_families(), so the two stay consistent on a system where
    fc-list can't be asked.
    """
    global _paths_cache
    if _paths_cache is not None and not refresh:
        return _paths_cache
    paths = _fc_list_paths()
    if not paths:
        paths = scan_font_directories().files
    _paths_cache = paths
    return _paths_cache


def file_for_printer_name(name: str) -> Optional[str]:
    """The installed .ttf whose printer object name is `name`, if any.

    A saved .zpl only records the printer name (E:ANI.TTF), but that name is
    derived from the file, so it can be mapped back - which is what lets a
    reopened label render in its real font instead of a substitute. A name
    font_names.ini gives is answered from the map alone.
    """
    if not name:
        return None
    wanted = name.upper()
    # A mapped name is that file and nothing else. If the file has gone,
    # the answer is None: deriving instead is exactly how a name ends up
    # drawn in whichever face happens to truncate to it.
    name_map = font_name_map()
    if wanted in name_map.names:
        mapped = name_map.names[wanted]
        return mapped if Path(mapped).is_file() else None
    matches = [p for p in _all_ttf_paths() if printer_font_name(p) == wanted]
    if not matches:
        return None
    # Truncating to 8 characters is lossy, so several faces can share a name
    # (DejaVuSans and DejaVuSans-Bold both give DEJAVUSA). Prefer a face the
    # family listing already picked as canonical, then the least-suffixed
    # filename, so the base face wins over Bold/Italic variants.
    preferred = set(list_ttf_families().values())
    matches.sort(key=lambda p: (p not in preferred, len(Path(p).stem), p))
    return matches[0]


def _name_and_style(font_path: str) -> Tuple[str, str]:
    """The family and style recorded inside a font file."""
    return ImageFont.truetype(font_path, 12).getname()


def family_for_file(font_path: str) -> str:
    """The family name recorded inside a font file."""
    return _name_and_style(font_path)[0]


# --- fallback: scanning font directories directly ---------------------------

def _fallback_directories() -> List[str]:
    """Directories the fallback scanner checks, fixed dirs then bundled ones.

    FALLBACK_FONT_DIRS and FALLBACK_BUNDLED_ROOT are module globals so a test
    can point this at a throwaway tree instead of the real filesystem.
    """
    fixed = [str(Path(d).expanduser()) for d in FALLBACK_FONT_DIRS]
    bundled = sorted(str(p) for p in
                     Path(FALLBACK_BUNDLED_ROOT).glob(FALLBACK_BUNDLED_GLOB))
    extra = []
    if EXTRA_FONT_DIR:
        folder = str(Path(EXTRA_FONT_DIR).expanduser())
        if folder not in fixed + bundled:
            extra = [folder]
    return fixed + bundled + extra


def set_extra_font_dir(path: str):
    """Choose the one extra folder the fallback scan covers ('' for none).

    Its fonts are scanned only by the fallback, so with a working fc-list
    they add nothing to the chooser - but a font_names.ini in it is read
    either way (font_name_map). The scan, the map and the lookups built on
    them are dropped, so the next call sees the new folder.
    """
    global EXTRA_FONT_DIR, _families_cache, _paths_cache, _scan_cache
    global _name_map_cache
    path = (path or '').strip()
    if path == EXTRA_FONT_DIR:
        return
    EXTRA_FONT_DIR = path
    _families_cache = _paths_cache = _scan_cache = None
    _name_map_cache = None
    _resident_cache.clear()


def scan_font_directories(refresh: bool = False) -> FontScanReport:
    """Find .ttf files directly, for when fc-list can't be asked.

    Used both as the actual fallback inside list_ttf_families()/
    _all_ttf_paths() and, unconditionally, by the Local Fonts... dialog - so
    there is exactly one place that walks the filesystem. Cached like the
    fc-list-backed lookups; refresh=True forces a fresh walk (the dialog's
    Rescan button).
    """
    global _scan_cache
    if _scan_cache is not None and not refresh:
        return _scan_cache

    dirs: List[ScannedDir] = []
    files: List[str] = []
    best: Dict[str, tuple] = {}

    for directory in _fallback_directories():
        path = Path(directory)
        exists = path.is_dir()
        count = 0
        if exists:
            try:
                found = [p for p in path.rglob('*')
                        if p.is_file() and p.suffix.lower() == '.ttf']
            except OSError:
                found = []
            for font_path in found:
                count += 1
                fp = str(font_path)
                files.append(fp)
                try:
                    family, style = _name_and_style(fp)
                except Exception:
                    continue
                if not family:
                    continue
                rank = _style_rank(style)
                if family not in best or rank < best[family][0]:
                    best[family] = (rank, fp)
        dirs.append(ScannedDir(path=directory, exists=exists, font_count=count))

    families = {family: fp for family, (_, fp) in best.items()}
    _scan_cache = FontScanReport(dirs=dirs, families=families,
                                 files=sorted(files))
    return _scan_cache


def font_discovery_status(refresh: bool = False) -> Tuple[bool, FontScanReport]:
    """Whether fc-list is currently supplying fonts, and what the directory
    scan finds regardless - what the Local Fonts... dialog shows.

    fc-list is always re-checked live (cheap, and the point of the dialog is
    to be trustworthy about the system's current state); the directory walk
    itself only re-runs when refresh=True, so opening the dialog is free and
    Rescan is the only thing that costs a fresh walk. The scan runs even when
    fc-list is healthy, so the dialog is useful before fc-list ever breaks,
    not just after.
    """
    fc_list_ok = bool(_fc_list_families())
    return fc_list_ok, scan_font_directories(refresh=refresh)


# --- a stand-in for the resident scalable font ------------------------------

# Font 0 is CG Triumvirate Bold Condensed, in the printer's firmware, so there
# is no file of it here to draw with. How wide it prints is known (font0), so
# what is needed is letters to put in those widths. Nimbus Sans Narrow Bold
# (Debian's fonts-urw-base35) is the nearest to its shapes, and DejaVu Sans
# draws it where that is not installed.
#
# Only the OpenType file of Nimbus Sans Narrow, which is the one its cap height
# was read from. The Type 1 files the same package installs are what fc-match
# offers first.
_RESIDENT_STANDINS = {'0': ('Nimbus Sans Narrow', 'Bold',
                            'NimbusSansNarrow-Bold.otf')}
# Font 0's capitals printed 0.745 of the height ^A asked for (29.8 dots at 40),
# so each stand-in is opened at the size that makes its own that tall: these
# are their cap heights, in ems.
_FONT0_CAP_HEIGHT = 0.745
_NIMBUS_CAP_HEIGHT = 0.718
_DEJAVU_CAP_HEIGHT = 0.729


class ResidentFace(str):
    """The path of a face that draws a font the printer holds and this machine
    has no file of. A path like any other to whatever opens it; being one of
    these is what says the font's widths are the printer's, not this file's. `em_scale` is how much bigger than ^A's height to open it."""

    def __new__(cls, path: str, em_scale: float = 1.0):
        face = super().__new__(cls, path)
        face.em_scale = em_scale
        return face


_resident_cache: Dict[str, Optional[ResidentFace]] = {}


def _fc_list_standin(family: str, style: str, filename: str) -> Optional[str]:
    """fc-list's OpenType file for a family and style, if it has one."""
    import subprocess
    try:
        out = subprocess.run(
            ['fc-list', f'{family}:style={style}:fontformat=CFF',
             '-f', '%{file}\n'],
            capture_output=True, text=True, timeout=15, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    paths = sorted(line.strip() for line in out.splitlines()
                   if line.strip().lower().endswith('.otf'))
    # The file that was measured, if fontconfig knows several
    paths.sort(key=lambda p: Path(p).name != filename)
    return paths[0] if paths else None


def _scan_standin(filename: str) -> Optional[str]:
    """The stand-in's file found by name in the fallback directories, for
    when fc-list can't be asked."""
    for directory in _fallback_directories():
        try:
            for path in sorted(Path(directory).rglob(filename)):
                if path.is_file():
                    return str(path)
        except OSError:
            continue
    return None


def resident_face(code: str) -> Optional[ResidentFace]:
    """The installed face that draws a resident scalable font, or None: for
    font 0, and fonts P to V, which are font 0 at sizes of their own, Nimbus
    Sans Narrow Bold's OpenType file, or DejaVu Sans where that is not
    installed, and None for every other font.

    Never a font_path of its own: a field's font_path is a font this app
    uploads and reports missing, and font 0 is already in the printer.
    Cached, since every text field asks it on every measure.
    """
    code = (code or '').upper()
    if font0.fixed_matrix(code):
        code = '0'
    if code not in _resident_cache:
        _resident_cache[code] = _find_resident_face(code)
    return _resident_cache[code]


def _find_resident_face(code: str) -> Optional[ResidentFace]:
    standin = _RESIDENT_STANDINS.get(code)
    if standin is None:
        return None
    path = _fc_list_standin(*standin) or _scan_standin(standin[2])
    if path:
        return ResidentFace(path, _FONT0_CAP_HEIGHT / _NIMBUS_CAP_HEIGHT)
    path = file_for_family('DejaVu Sans')
    return (ResidentFace(path, _FONT0_CAP_HEIGHT / _DEJAVU_CAP_HEIGHT)
            if path else None)


def missing_face() -> Optional[str]:
    """The installed face that stands in for a downloaded font (^A@) that is
    not installed here, or None: DejaVu Sans, which also draws such a field.

    How wide the font's own letters are is not known, only that downloaded
    fonts are nearly all proportional: six measured on 2026-12-29 averaged
    0.50 to 0.60 of the font width a character, DejaVu Sans 0.58. Taking the
    whole font width, as a fixed-width font would be, drew them twice as wide.

    Never a font_path, as for resident_face: the field's own font is still the
    one the label names and the printer has to have.
    """
    return file_for_family('DejaVu Sans')


def font_row_text(path: Optional[str], family: Optional[str],
                  name: Optional[str], label_family: Optional[str]) -> str:
    """What a text editor's Font row shows for a field's own font - its file,
    family and printer name - on a label whose font is `label_family`."""
    if family or path:
        family = family or Path(path).stem
        mapped = mapped_name_for_file(path)
        return f"{family} ({mapped})" if mapped else family
    if name:
        return f"{name} (not installed)"
    return f"Default ({label_family})" if label_family else "Default"


def em_size(font_path: Optional[str], height) -> float:
    """The size to open `font_path` at for text `height` dots tall.

    The height itself for any font the printer is sent, which it scales to
    exactly that; for a face standing in for font 0, the size that gives it the
    cap height font 0 prints with - not a whole number, which rounded would be
    1.2% out at 40 dots and more at smaller sizes.
    """
    height = max(1, int(height))
    if isinstance(font_path, ResidentFace):
        return height * font_path.em_scale
    return height


# --- printer object naming --------------------------------------------------

def printer_font_name(font_path: str, taken: Iterable[str] = ()) -> str:
    """ZPL object name for a font file: at most 8 upper-case safe characters.

    The name is embedded in a ~DY header and in every ^A@ reference, so any
    character outside [A-Z0-9_-] would corrupt those commands - a space in a
    family like "Catrina Demo" being the common case. Truncation also makes
    collisions easy (DejaVuSans and DejaVuSans-Bold both start DEJAVUSA), so a
    name already in `taken` gets a numeric suffix instead of overwriting it.

    A file font_names.ini names gets that name, whatever `taken` says - it is
    the one name that file has everywhere. Every other file treats all the
    mapped names as taken, so it can never be derived onto one of them.
    """
    mapped = mapped_name_for_file(font_path)
    if mapped:
        return mapped
    stem = Path(font_path).stem.upper()
    stem = stem.encode('ascii', 'ignore').decode('ascii')
    name = _UNSAFE_CHARS.sub('', stem)[:MAX_NAME_LEN] or 'FONT'

    used = {t.upper() for t in taken} | set(font_name_map().names)
    if name not in used:
        return name
    for n in range(2, 1000):
        suffix = str(n)
        candidate = name[:MAX_NAME_LEN - len(suffix)] + suffix
        if candidate not in used:
            return candidate
    return name


def printer_font_path(name: str, device: str = DEFAULT_FONT_DEVICE) -> str:
    """Full printer path for a font object, e.g. E:DEJAVUSA.TTF."""
    return f"{device}:{name}{FONT_EXTENSION}"


# --- printer I/O ------------------------------------------------------------

def split_font_spec(spec: str) -> Tuple[str, str]:
    """A 'd:NAME.TTF' spec as (device, name), for a caller that has to hand
    the two to upload_font or delete_printer_font separately.

    Its own function rather than graphic_store.split_device_spec, which
    defaults a spec with no device to 'R' and its extension to 'GRF': both
    are right for a graphic and wrong here, where a missing device should
    mean the font default rather than some other drive.
    """
    device, _, rest = (spec or '').partition(':')
    if not rest:
        device, rest = DEFAULT_FONT_DEVICE, (spec or '')
    return device.upper() or DEFAULT_FONT_DEVICE, rest.rsplit('.', 1)[0]


def build_font_upload(font_path: str, name: str,
                      device: str = DEFAULT_FONT_DEVICE) -> bytes:
    """The ~DY payload that stores a font file on the printer.

    ~DYd:f,b,x,t,w,data - only `d` is chosen here. `b` and `x` are left at
    the A,TT this app has always sent, which real hardware accepts, though
    the manual's own tables give B for "uncompressed (.TTE, .TTF, binary)"
    and T for TrueType and list no TT at all. Changing them is a question
    for a printer, not for a reading of the manual, so it is not changed
    here on the way past.
    """
    data = Path(font_path).read_bytes()
    header = f"~DY{device}:{name},A,TT,{len(data)},{len(data)},".encode('ascii')
    return header + data


def upload_font(printer: Printer, font_path: str, name: str,
                device: str = DEFAULT_FONT_DEVICE, timeout: float = 30,
                cancel=None) -> None:
    """Store a local font file on the printer as <device>:<name>.TTF."""
    connection.send(printer, build_font_upload(font_path, name, device),
                    timeout, cancel=cancel)


def query_printer_fonts(printer: Printer, timeout: float = 5,
                        cancel=None) -> Optional[Set[str]]:
    """Every font object on the printer as 'd:NAME.TTF', across all of
    DEVICES, with the devices that could not be read, or None if the printer
    could not be asked at all.

    Specs rather than bare names, because the same name on two devices is two
    objects and only one of them is the one a label asked for: a ^A@ naming
    E:MYFONT.TTF is not satisfied by an R:MYFONT.TTF, and a check keyed on
    the name alone would call it present and let the print fall back to a
    substitute.

    None and an empty set mean different things and callers rely on the
    difference: an empty set is "the printer has no fonts", None is "the
    printer could not be asked" - unreachable, or no ^HW support.

    Answers `(specs, unreadable)` rather than the specs alone: `unreadable` is
    every device that errored or said nothing, so a caller can say which
    drives a listing is short of rather than present a partial one as
    complete. It is not an error in itself - a drive that is simply not
    fitted looks exactly like this - which is why it rides alongside the
    result instead of replacing it.

    A failure to *connect* on the very first attempt is decisive - that is
    the socket, not a drive - and returns None straight away, which is what
    keeps a dead host failing fast rather than timing out once per device.
    Silence is a weaker signal and is not treated the same way: R: is asked
    first, and a printer with nothing on R: - or no R: at all - is not an
    unreachable printer, so a device that says nothing is skipped and only a
    run in which *no* device said anything at all reads as unreachable. A
    device that answers, even to list nothing, is proof the printer is there
    and understood the question.

    graphic_store.query_printer_graphics and
    printer_objects.query_printer_objects judge it the same way, for the
    same reason.

    A PortProblem is raised, not read as None: a USB printer that is not
    plugged in, has no driver, is in use or may not be opened is something
    the user can put right, and they need its advice rather than "could not
    reach the printer". Every query here and in those modules does the same.
    """
    specs: Set[str] = set()
    unreadable: List[str] = []
    answered = False
    for index, device in enumerate(DEVICES):
        payload = f'^XA^HW{device}:*.TTF^XZ'.encode('ascii')
        try:
            reply = connection.send(printer, payload, timeout,
                                    read_reply=True, cancel=cancel)
        except PortProblem:
            raise
        except OSError:
            if index == 0:
                return None  # the connection itself failed
            unreadable.append(device)
            continue
        if not reply:
            unreadable.append(device)
            continue
        answered = True
        text = reply.decode('ascii', 'replace')
        for m in _OBJECT_NAME.finditer(text):
            specs.add(f"{device}:{m.group(1).upper()}{FONT_EXTENSION}")
    return (specs, unreadable) if answered else None


def query_resident_fonts(printer: Printer, timeout: float = 5,
                         cancel=None) -> Optional[Set[str]]:
    """Resident font codes the printer reports on its read-only Z: memory.

    Best-effort: Zebra's built-in fonts (A-H, 0, GS - see RESIDENT_FONTS)
    conventionally show up as .FNT objects on Z: when a printer answers ^HW
    for it, but this is not guaranteed on every model or firmware. Same
    None-vs-empty-set contract as query_printer_fonts: None means the printer
    could not be asked, not that it reported nothing.
    """
    try:
        reply = connection.send(printer, b'^XA^HWZ:*.FNT^XZ', timeout,
                                read_reply=True, cancel=cancel)
    except PortProblem:
        raise
    except OSError:
        return None
    if not reply:
        return None
    text = reply.decode('ascii', 'replace')
    return {m.group(1).upper() for m in _FONT_OBJECT_NAME.finditer(text)}


def query_printer_dpi(printer: Printer, timeout: float = 5,
                      cancel=None) -> Optional[int]:
    """The printer's resolution in dpi, or None if it could not be asked.

    ~HI answers with model, firmware and the head resolution in dots per mm,
    which is the field of interest: 6 -> 152, 8 -> 203, 12 -> 300, 24 -> 600.
    Returns None rather than a guess so the manual setting stays authoritative
    when the printer is unreachable or answers in an unexpected shape.
    """
    try:
        reply = connection.send(printer, b'~HI', timeout, read_reply=True,
                                cancel=cancel)
    except PortProblem:
        raise
    except OSError:
        return None
    if not reply:
        return None
    text = reply.decode('ascii', 'replace')
    for dots_per_mm, dpi in sorted(DOTS_PER_MM_TO_DPI.items()):
        # the resolution appears as its own comma-separated field
        if re.search(rf'(?:^|,)\s*{dots_per_mm}\s*(?:,|$)', text, re.M):
            return dpi
    return None


def delete_printer_font(printer: Printer, name: str,
                        device: str = DEFAULT_FONT_DEVICE,
                        timeout: float = 10, cancel=None) -> None:
    """Delete a font object from the printer.

    Name and device, not a d:o.x spec: graphic_store.split_device_spec would
    read a bare name as R:, and a delete aimed at the wrong device is one
    that quietly removes nothing, or the wrong thing.
    """
    payload = f"^XA^ID{printer_font_path(name, device)}^FS^XZ".encode('ascii')
    connection.send(printer, payload, timeout, cancel=cancel)


# --- local rendering --------------------------------------------------------

def register_app_font(font_path: str) -> None:
    """Make a font file visible to the toolkits that have to draw with it.

    A font chosen for a label may not be one fontconfig or Qt already knows
    about, and neither will load a face by path on its own. Registering with
    both keeps the canvas drawing the real face instead of a substitute, which
    is the difference between a proof and an approximation.
    """
    try:
        fc = ctypes.CDLL("libfontconfig.so.1")
        fc.FcConfigAppFontAddFile.restype = ctypes.c_int
        fc.FcConfigAppFontAddFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        fc.FcConfigAppFontAddFile(None, font_path.encode())
    except Exception:
        pass

    _app_fonts.add(font_path)
    register_app_fonts_with_qt()


def register_app_fonts_with_qt() -> None:
    """Hand Qt every font registered so far, once there is an application.

    QFontDatabase reaches into the platform integration, which does not exist
    until a QGuiApplication does; calling it before then aborts the process
    rather than raising, so it cannot simply be wrapped in try/except. Fonts
    registered before the application starts are therefore remembered and
    handed over on the first call that finds one running - which is why the
    window calls this during startup.
    """
    try:
        from PySide2.QtGui import QFontDatabase, QGuiApplication
        if QGuiApplication.instance() is None:
            return
        for path in sorted(_app_fonts - _qt_registered):
            QFontDatabase.addApplicationFont(path)
            _qt_registered.add(path)
    except Exception:
        pass
