# Working on LinuxZPL

Two frontends, one core. GTK3 and PySide2/Qt5 are both first-class; neither is
a port of the other, and both answer to `FUNCTIONAL_SPEC.md`.

## Where code goes

`zplcore/` is everything that is not a user interface: the label model, the ZPL
read and write, fonts and printer I/O, the geometry of editing, the text
raster, and the decisions in `workflow.py`. **No module in `zplcore` may import
a GUI toolkit at import time.** The core has to run headless, and a frontend
for one toolkit must never depend on the other's.

`gtkui/` and `qtui/` hold only what genuinely differs: painting, dialogs,
menus, events.

If you are unsure which side something belongs on, ask whether it could be
wrong in a way that changes what the printer produces. If it could, it belongs
in the core.

## Definition of done

A feature is finished when:

1. The behaviour, the ZPL and the geometry are in `zplcore`, with a check in
   `tests/test_core.py`.
2. **Both frontends are wired up** - or the difference is written into
   `FUNCTIONAL_SPEC.md` as deliberate. Section 18 is where behaviours that are
   decisions rather than requirements are recorded.
3. A ZPL command it reads, or stops reading, has its row in `ZPL_SUPPORT.md`,
   with a note where the design can differ from the print.
   `tests/test_zpl_support.py` checks the row is there, not what it says.
4. `tests/test_conformance.py` passes.
5. Both frontends have been run and looked at.

## Running the tests

```bash
./tests/run.sh
```

Every suite runs against a throwaway config directory (`tests/_isolate.py`), so
your own printer, label size and window geometry never change the result — a
suite that needs a particular setting sets it explicitly. Import it before the
frontend, or GTK will have cached the real directory already.

`test_core.py` and `test_deviations.py` run offscreen and need no display.
`test_conformance.py` drives both frontends, and `test_gtk_editors.py` covers
the GTK element editors that nothing else reaches; both need a display. They
run under `xvfb-run` (`apt install xvfb`), so their windows stay off your
screen and can't take the keyboard while you work; without xvfb they use
`$DISPLAY`. To watch them instead, run `LINUXZPL_TEST_DISPLAY=real
./tests/run.sh`.

Each suite is also a VS Code launch configuration, so it can be run under the
debugger with F5. Note that `test_conformance.py` runs each frontend in its own
process, so breakpoints in frontend code will not be hit from there - debug
`conformance_driver.py` against a single frontend instead, which is what the
**Conformance driver: GTK** and **Conformance driver: Qt** configurations are
for.

The conformance suite is the reason two frontends are maintainable. It runs the
same scripted editing session against both and diffs the ZPL after every step.
Duplicated behaviour does not fail loudly when it diverges - it prints a label
that is subtly wrong - so if a change makes the two disagree, that suite is
what tells you.

## When a toolkit cannot match the other

It happens. Qt5 has no font chooser that can be filtered to the TrueType
families the printer can accept, so the Qt frontend has a custom family picker
where GTK uses `Gtk.FontChooserDialog` with a filter. The spec records the
required *behaviour* - only installed TrueType families are offered - and each
frontend meets it its own way. Match behaviour, not implementation.
