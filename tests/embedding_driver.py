#!/usr/bin/env python3
"""
Run one scripted session against one frontend through the API a program
embedding the designer window is given (README, "Embedding the designer
window"), and print each check's result as JSON.

tests/test_embedding.py runs this against both frontends and fails if either
fails a check or the two ran different checks: the same names have to work
the same way in both windows. The session touches the window only through
those documented names, plus the window's own menu commands (Add Text, Undo,
New) to stand in for a user - so a rename of anything an embedder relies on
fails here rather than in the embedder.

Each frontend runs in its own process, as in conformance_driver.py.
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import _isolate  # a throwaway settings file, before any frontend is imported
from zplcore import workflow
from zplcore.embedding import DocumentHandler

LABEL_ZPL = "^XA\n^FO20,20^A0N,30,30^FDFrom a file^FS\n^XZ\n"
TEXT_ZPL = "^XA\n^FO20,20^A0N,30,30^FDFrom text^FS\n^FO20,80^GB100,50,3^FS\n^XZ\n"


class QtUI:
    """The Qt window, and how a user's commands reach it."""

    def __init__(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide2.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        from qtui import window
        self.window = window.ZPLDesignerWindow()
        self.window._save_settings = lambda *a: None

    def title(self):
        return self.window.windowTitle()

    def elements(self):
        return self.window.document.elements

    def to_zpl(self):
        return self.window.document.to_zpl()

    def add_text(self):
        self.window.on_add_text()

    def undo(self):
        self.window.on_undo()

    def new(self):
        self.window.on_new()


class GtkUI:
    """The GTK window, and how a user's commands reach it."""

    def __init__(self):
        import gi
        gi.require_version('Gtk', '3.0')
        from gtkui import window
        self.window = window.ZPLViewerWindow()
        self.window._save_settings = lambda *a: None

    def title(self):
        return self.window.get_title()

    def elements(self):
        return self.window.design_canvas.document.elements

    def to_zpl(self):
        return self.window.design_canvas.document.to_zpl()

    def add_text(self):
        self.window.on_add_text_clicked(None)

    def undo(self):
        self.window.on_undo()

    def new(self):
        self.window.on_new_clicked()


class Recorder(DocumentHandler):
    """A handler that writes down what it heard, and names the label the way
    a program keeping labels in a database might: its own name, with a star
    while there are unsaved changes."""

    def __init__(self, window):
        self.window = window
        self.events = []
        self.answer = None

    def opened(self, filepath):
        # What the window looks like by the time it is told
        self.events.append(('opened', filepath, self.window.current_filepath,
                            self.window.unsaved_changes))

    def saved(self, filepath):
        self.events.append(('saved', filepath))

    def dirty_changed(self, dirty):
        self.events.append(('dirty', dirty))

    def title(self):
        self.events.append(('title',))
        return "Stored label" + (" *" if self.window.unsaved_changes else "")

    def check_unsaved(self):
        self.events.append(('check',))
        return self.answer

    def take(self, kind=None):
        """The events since the last take, all or of one kind."""
        events, self.events = self.events, []
        return [e for e in events if kind is None or e[0] == kind]


def session(ui, check):
    w = ui.window
    folder = tempfile.mkdtemp(prefix='linuxzpl-embedding-')
    file_a = os.path.join(folder, 'a.zpl')
    file_b = os.path.join(folder, 'b.zpl')
    with open(file_a, 'w', encoding='utf-8') as f:
        f.write(LABEL_ZPL)

    h = Recorder(w)
    w.set_document_handler(h)
    check("setting a handler names the label at once",
          ui.title() == "Stored label", ui.title())
    h.take()

    # --- a file ------------------------------------------------------------
    loaded = w.load_zpl_file(file_a)
    opened = h.take('opened')
    check("load_zpl_file says it loaded", loaded is True, loaded)
    check("the handler hears the file opened, once, with the label in place",
          opened == [('opened', file_a, file_a, False)], opened)
    check("the title is still the handler's", ui.title() == "Stored label",
          ui.title())
    check("the file is in Open Recent", w.recent_files()[:1] == [file_a],
          w.recent_files())

    # --- text with no file -------------------------------------------------
    recent = w.recent_files()
    loaded = w.load_text(TEXT_ZPL)
    opened = h.take('opened')
    check("load_text says it loaded", loaded is True, loaded)
    check("the handler hears a label opened with no file",
          opened == [('opened', None, None, False)], opened)
    check("the label from text has no file", w.current_filepath is None,
          w.current_filepath)
    check("and the text's elements are on the canvas", len(ui.elements()) == 2,
          len(ui.elements()))
    check("Open Recent is left as it was", w.recent_files() == recent,
          (w.recent_files(), recent))

    # --- editing -----------------------------------------------------------
    ui.add_text()
    events = h.take()
    check("an edit turns the unsaved flag, and the handler hears it",
          w.unsaved_changes and ('dirty', True) in events, events)
    check("the title follows the flag", ui.title() == "Stored label *",
          ui.title())
    ui.add_text()
    events = h.take()
    check("a second edit is not a second turn",
          not [e for e in events if e[0] == 'dirty'], events)
    check("but the title is asked again after it", ('title',) in events, events)
    ui.undo()
    events = h.take()
    check("undo asks for the title again and leaves the label unsaved",
          ('title',) in events and w.unsaved_changes
          and not [e for e in events if e[0] == 'dirty'], events)

    # --- saving ------------------------------------------------------------
    saved = w.save_zpl_file(file_b, ui.to_zpl())
    events = h.take()
    check("save_zpl_file says it saved", saved is True, saved)
    check("the handler hears the save and the flag turning back",
          ('saved', file_b) in events and ('dirty', False) in events, events)
    check("the title loses its star", ui.title() == "Stored label", ui.title())
    check("the saved file is the label's now", w.current_filepath == file_b,
          w.current_filepath)

    # --- unsaved work --------------------------------------------------------
    h.answer = False
    check("the handler's False stops a check for unsaved work",
          w.check_unsaved_changes() is False)
    h.answer = True
    check("its True lets it go on", w.check_unsaved_changes() is True)
    h.answer = None
    check("its None leaves it to the window, which with nothing unsaved "
          "goes on without asking", w.check_unsaved_changes() is True)
    check("the handler is asked every time", len(h.take('check')) == 3)

    ui.add_text()
    h.answer = False
    count = len(ui.elements())
    ui.new()
    check("New stops when the handler says so",
          not h.take('opened') and len(ui.elements()) == count)
    h.answer = True
    ui.new()
    opened = h.take('opened')
    check("New goes on when it says so, and is a label opened with no file",
          opened == [('opened', None, None, False)] and not ui.elements(),
          opened)

    # --- Open Recent ---------------------------------------------------------
    w.forget_recent(file_a)
    check("forget_recent takes a file off Open Recent",
          file_a not in w.recent_files() and file_b in w.recent_files(),
          w.recent_files())
    w.forget_recent(os.path.join(folder, 'never-there.zpl'))
    check("forgetting a file that is not listed is no error",
          file_b in w.recent_files(), w.recent_files())

    # --- taking the handler away ---------------------------------------------
    w.set_document_handler(None)
    check("without a handler the window names the label itself",
          ui.title() == workflow.window_title(w.current_filepath), ui.title())
    ui.add_text()
    check("and the old handler hears nothing more", not h.take())
    w.unsaved_changes = False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--frontend', choices=('gtk', 'qt'), required=True)
    args = ap.parse_args()
    ui = GtkUI() if args.frontend == 'gtk' else QtUI()
    checks = []

    def check(name, ok, detail=""):
        checks.append({'check': name, 'ok': bool(ok),
                       'detail': "" if ok else repr(detail)[:300]})

    session(ui, check)
    json.dump({'frontend': args.frontend, 'checks': checks}, sys.stdout)


if __name__ == '__main__':
    main()
