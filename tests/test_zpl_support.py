"""ZPL_SUPPORT.md against the program: the file that tells people which ZPL is
handled has to name every command that is, and none that isn't.

It checks which commands are listed and under which heading, not the notes
beside them. Needs no toolkit and no display.
"""
import os
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import _isolate  # noqa: F401

import make_zip
from zplcore import parser, workflow

failures = 0


def check(name, cond, extra=""):
    global failures
    print(('ok   ' if cond else 'FAIL ') + name + (f"  [{extra}]" if not cond and extra != "" else ""))
    if not cond:
        failures += 1


ROOT = Path(__file__).resolve().parent.parent
COMMAND = re.compile(r'`([\^~][A-Z][A-Z0-9@]?)`')


def rows(text):
    """The cells of each table row that starts with a command. A | in a cell
    is written \\|, as Markdown has it."""
    for line in text.splitlines():
        cells = [c.strip() for c in re.split(r'(?<!\\)\|', line)[1:-1]]
        if cells and COMMAND.match(cells[0]):
            yield cells


page = (ROOT / 'ZPL_SUPPORT.md').read_text(encoding='utf-8')
handled_part, _, dropped_part = page.partition('\n## Not supported\n')
check("the file has its Not supported section", bool(dropped_part))
handled_rows, dropped_rows = list(rows(handled_part)), list(rows(dropped_part))
handled = Counter(c for row in handled_rows for c in COMMAND.findall(row[0]))
dropped = Counter(c for row in dropped_rows for c in COMMAND.findall(row[0]))

# What the program reads: the commands a save keeps, and those that
# unsupported_commands() settles before it looks at that list - the fonts, ^GF,
# and the three that move a control character (parser.canonicalise).
READ = workflow.MODELLED | {'^A', '^A@', '^GF', '^CC', '^CT', '^CD'}

check("every command the program reads has a row in ZPL_SUPPORT.md",
      not READ - set(handled), sorted(READ - set(handled)))
check("and every row is for a command it reads",
      not set(handled) - READ, sorted(set(handled) - READ))
check("no command is listed twice",
      max((handled + dropped).values()) == 1,
      [c for c, n in (handled + dropped).items() if n > 1])

for row in handled_rows:
    if len(row) != 4 or row[2] not in ('Yes', 'Mostly', 'Kept'):
        check(f"{row[0]} has a name, a support word and a note", False, row)
    elif row[2] == 'Mostly' and not row[3]:
        check(f"{row[0]} is Mostly, so its note says what differs", False)
check("the support words are the three the file explains",
      all(f"| **{word}** |" in page for word in ('Yes', 'Mostly', 'Kept', 'No')))

unnamed = [c for c in dropped if workflow.unsupported_commands(f'^XA{c}^XZ') != [c]]
check("opening a file names each command listed as not supported", not unnamed, unnamed)
kept = [c for c in dropped if c in parser.parse_zpl(f'^XA{c}^XZ')[0].to_zpl()]
check("and a save leaves it out", not kept, kept)

check("the README links to the file",
      '](ZPL_SUPPORT.md)' in (ROOT / 'README.md').read_text(encoding='utf-8'))
check("and the zip carries it", ROOT / 'ZPL_SUPPORT.md' in make_zip.collect())

print()
print("ALL ZPL SUPPORT CHECKS PASSED" if not failures else f"{failures} FAILED")
sys.exit(1 if failures else 0)
