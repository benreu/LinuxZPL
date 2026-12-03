#!/usr/bin/env python3
"""
A program embedding the designer window gets the same API from both.

embedding_driver.py runs one session against one frontend through that API
and reports each check; this runs it against both and fails if either fails
a check, or if the two ran different checks. Built as test_conformance.py
is, one process per frontend.

It also fails on a traceback in a driver's output: an error inside an
event-loop callback, or in the window's teardown as the program quits, is
printed and passed over by both toolkits, so no check would see it.

Needs a display for the GTK frontend: run it under DISPLAY, or xvfb-run.
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRIVER = ROOT / 'tests' / 'embedding_driver.py'


def run(frontend):
    result = subprocess.run(
        [sys.executable, str(DRIVER), '--frontend', frontend],
        capture_output=True, text=True, cwd=str(ROOT), timeout=300)
    if result.returncode != 0:
        print(f'--- {frontend} driver failed ---')
        print(result.stderr.strip()[-2000:])
        return None
    try:
        checks = json.loads(result.stdout)['checks']
    except (json.JSONDecodeError, KeyError):
        print(f'--- {frontend} driver produced no checks ---')
        print((result.stdout or '')[-500:])
        print((result.stderr or '').strip()[-1500:])
        return None
    traceback = result.stderr.find('Traceback (most recent call last)')
    checks.append({'check': 'nothing went wrong unseen, in a callback or on '
                            'the way out',
                   'ok': traceback < 0,
                   'detail': result.stderr[traceback:][:1500] if traceback >= 0 else ''})
    return checks


def main():
    results = {frontend: run(frontend) for frontend in ('gtk', 'qt')}
    if None in results.values():
        return 1

    failures = []
    for frontend, checks in results.items():
        for c in checks:
            print(('PASS ' if c['ok'] else 'FAIL ') + f"{frontend}: {c['check']}"
                  + (f" -- {c['detail']}" if c['detail'] else ''))
            if not c['ok']:
                failures.append(f"{frontend}: {c['check']}")

    gtk_names = [c['check'] for c in results['gtk']]
    qt_names = [c['check'] for c in results['qt']]
    if gtk_names != qt_names:
        print('FAIL the two frontends ran different checks:',
              sorted(set(gtk_names) ^ set(qt_names)) or 'in a different order')
        failures.append('different checks')

    print()
    if failures:
        print(f'{len(failures)} FAILED: {failures}')
        return 1
    print(f'ALL {len(qt_names)} EMBEDDING CHECKS PASSED in both frontends')
    return 0


if __name__ == '__main__':
    sys.exit(main())
