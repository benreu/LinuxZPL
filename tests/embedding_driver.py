#!/usr/bin/env python3
"""
Run one scripted session against one frontend through the API a program
embedding the designer window is given (README, "Embedding the designer
window"), and print each check's result as JSON.

tests/test_embedding.py runs this against both frontends and fails if either
fails a check or the two ran different checks: the same names have to work
the same way in both windows. The sessions touch the window only through
those documented names, plus the window's own menu commands (Add Text, Undo,
New, + Image, Help > Contents) and the panel's buttons to stand in for a
user - so a rename of anything an embedder relies on fails here rather than
in the embedder. The file chooser, the warning a refused file brings and
helpdocs.launch are stubbed: nothing waits for a user, and no help viewer is
started.

Each frontend runs in its own process, as in conformance_driver.py.
"""

import argparse
import gc
import json
import os
import shutil
import sys
import tempfile
import weakref
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import _isolate  # a throwaway settings file, before any frontend is imported
from zplcore import helpdocs, workflow
from zplcore.embedding import DocumentHandler
from zplcore.history import History
from zplcore.model import Document

LABEL_ZPL = "^XA\n^FO20,20^A0N,30,30^FDFrom a file^FS\n^XZ\n"
TEXT_ZPL = "^XA\n^FO20,20^A0N,30,30^FDFrom text^FS\n^FO20,80^GB100,50,3^FS\n^XZ\n"
# One image, an 8 x 8 square from ^GF: no file behind it
IMAGE_ZPL = "^XA\n^FO20,20^GFA,8,8,1,FFFFFFFFFFFFFFFF^FS\n^XZ\n"
NOTE = "embedder_note"


def _same_folder(a, b):
    return bool(a) and bool(b) and os.path.realpath(a) == os.path.realpath(b)


class QtUI:
    """The Qt window, and how a user's commands reach it."""

    def __init__(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide2.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        from qtui import window
        self.window = window.ZPLDesignerWindow()
        self.window._save_settings = lambda *a: None
        # What the stubbed file chooser hands back; None cancels it
        self.pick = None

    def title(self):
        return self.window.windowTitle()

    def document(self):
        return self.window.document

    def elements(self):
        return self.window.document.elements

    def to_zpl(self):
        return self.window.document.to_zpl()

    def add_text(self):
        self.window.on_add_text()

    def undo(self):
        self.window.on_undo()

    def redo(self):
        self.window.on_redo()

    def new(self):
        self.window.on_new()

    def add_image(self):
        self.window.on_add_image()

    def spin(self):
        for _ in range(10):
            self.app.processEvents()

    def show_panel(self):
        self.window.show()
        self.window.properties.show()
        self.spin()

    def select(self, element):
        self.window.document.select(element)
        self.window.properties.refresh()
        self.spin()

    def id_box(self, form):
        from PySide2.QtWidgets import QLineEdit
        return form.body.findChild(QLineEdit, "element_id")

    def add_note(self, form):
        from PySide2.QtWidgets import QLabel
        note = QLabel("A row of the embedder's own")
        note.setObjectName(NOTE)
        form.rows.addRow(note)

    def note_shown(self):
        from PySide2.QtWidgets import QLabel
        note = self.window.properties.findChild(QLabel, NOTE)
        return note is not None and note.isVisible()

    def type_in_id_box(self, text):
        from PySide2.QtWidgets import QLineEdit
        box = self.window.properties.findChild(QLineEdit, "element_id")
        box.setFocus()
        box.setText(text)
        self.spin()

    def click_replace_image(self):
        from PySide2.QtWidgets import QPushButton
        self.window.properties.findChild(QPushButton, "replace_image").click()
        self.spin()

    def stub_image_chooser(self):
        """The folders the chooser was asked to open in, None for none. It
        hands back self.pick."""
        from qtui import dialogs
        asked = []
        ui = self

        class Chooser:
            @staticmethod
            def getOpenFileName(parent, title, start, file_filter):
                asked.append(start or None)
                return ui.pick or "", ""

        dialogs.QFileDialog = Chooser
        return asked

    def choose_printer_dpi(self, dpi):
        """File > Choose Printer..., accepted with another resolution."""
        from qtui import dialogs
        w = self.window
        dialogs.choose_printer_dialog = lambda *a, **k: (
            (w.printer_connection, dpi, w.printer_font_device), False)
        w.on_choose_printer()

    def stub_dpi_question(self):
        """The window's own resolution question, answered Keep Dots; what it
        was asked, in a list."""
        from qtui import dialogs
        asked = []
        dialogs.ask_dpi_rescale = lambda parent, *a: asked.append(a) or 'keep'
        return asked

    def stub_warnings(self):
        """The text of each warning shown from now on, in a list."""
        from qtui import dialogs
        shown = []
        dialogs.QMessageBox.warning = staticmethod(
            lambda parent, title, text, *a: shown.append(text))
        return shown

    def messages_during(self, action):
        """The (text, detail) of each message box `action` brings up, closed
        as it appears."""
        from qtui import dialogs
        shown, real = [], dialogs.QMessageBox

        class Box(real):
            def exec_(self):
                shown.append((self.text(), self.informativeText()))
                return real.Ok

        dialogs.QMessageBox = Box
        try:
            action()
        finally:
            dialogs.QMessageBox = real
        return shown


class GtkUI:
    """The GTK window, and how a user's commands reach it."""

    def __init__(self):
        import gi
        gi.require_version('Gtk', '3.0')
        from gtkui import window
        self.window = window.ZPLViewerWindow()
        self.window._save_settings = lambda *a: None
        # What the stubbed file chooser hands back; None cancels it
        self.pick = None

    def title(self):
        return self.window.get_title()

    def document(self):
        return self.window.design_canvas.document

    def elements(self):
        return self.window.design_canvas.document.elements

    def to_zpl(self):
        return self.window.design_canvas.document.to_zpl()

    def add_text(self):
        self.window.on_add_text_clicked(None)

    def undo(self):
        self.window.on_undo()

    def redo(self):
        self.window.on_redo()

    def new(self):
        self.window.on_new_clicked()

    def add_image(self):
        self.window.on_add_image_clicked(None)

    def spin(self):
        from gi.repository import Gtk
        for _ in range(20):
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)

    def show_panel(self):
        self.window.show_all()
        self.window.properties.set_shown(True)
        self.spin()

    def select(self, element):
        self.window.design_canvas.document.select(element)
        self.window.properties.refresh()
        self.spin()

    def _named(self, root, name):
        from gi.repository import Gtk
        if root.get_name() == name:
            return root
        if isinstance(root, Gtk.Container):
            for child in root.get_children():
                found = self._named(child, name)
                if found is not None:
                    return found
        return None

    def id_box(self, form):
        return self._named(form.body, "element_id")

    def add_note(self, form):
        from gi.repository import Gtk
        note = Gtk.Label(label="A row of the embedder's own")
        note.set_name(NOTE)
        form.body.pack_start(note, False, False, 0)

    def note_shown(self):
        note = self._named(self.window.properties, NOTE)
        return note is not None and note.get_visible()

    def type_in_id_box(self, text):
        box = self._named(self.window.properties, "element_id")
        box.grab_focus()
        box.set_text(text)
        self.spin()

    def click_replace_image(self):
        self._named(self.window.properties, "replace_image").clicked()
        self.spin()

    def stub_image_chooser(self):
        """The folders the chooser opened in. GTK knows the folder only once
        the dialog is on screen, so the stub shows it before reading it. It
        hands back self.pick."""
        from gi.repository import Gtk
        asked = []
        ui = self

        def run(dialog):
            dialog.show()
            ui.spin()
            asked.append(dialog.get_current_folder())
            return Gtk.ResponseType.OK if ui.pick else Gtk.ResponseType.CANCEL

        Gtk.FileChooserDialog.run = run
        Gtk.FileChooserDialog.get_filename = lambda dialog: ui.pick
        return asked

    def choose_printer_dpi(self, dpi):
        """File > Choose Printer..., accepted with another resolution."""
        from gtkui import window
        w = self.window
        window._choose_printer_dialog = lambda *a, **k: (
            (w.printer_connection, dpi, w.printer_font_device), False)
        w.on_choose_printer_clicked(None)

    def stub_dpi_question(self):
        """The window's own resolution question, answered Keep Dots; what it
        was asked, in a list."""
        from gi.repository import Gtk
        asked = []

        def run(dialog):
            asked.append(dialog.props.text)
            return Gtk.ResponseType.NO

        Gtk.MessageDialog.run = run
        return asked

    def stub_warnings(self):
        """The text of each warning shown from now on, in a list."""
        from gi.repository import Gtk
        shown = []

        def run(dialog):
            shown.append(dialog.props.text)
            return Gtk.ResponseType.OK

        Gtk.MessageDialog.run = run
        return shown

    def messages_during(self, action):
        """The (text, detail) of each message box `action` brings up, closed
        as it appears."""
        from gi.repository import Gtk
        shown, was = [], Gtk.MessageDialog.run

        def run(dialog):
            shown.append((dialog.props.text, dialog.props.secondary_text))
            return Gtk.ResponseType.OK

        Gtk.MessageDialog.run = run
        try:
            action()
        finally:
            Gtk.MessageDialog.run = was
        return shown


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


class Keeper(DocumentHandler):
    """A handler that keeps each picture chosen in a folder of its own, as a
    program whose labels name files every computer can reach might. Its
    answer is 'copy' for the copy, or what it gives back as it is."""

    def __init__(self, folder):
        self.folder = folder
        self.asked = []
        self.answer = 'copy'

    def image_chosen(self, path):
        self.asked.append(path)
        if self.answer != 'copy':
            return self.answer
        kept = os.path.join(self.folder, os.path.basename(path))
        shutil.copyfile(path, kept)
        return kept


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


class Historian(DocumentHandler):
    """A handler that keeps a note of its own beside each undo entry, and can
    tidy the label as an entry is recorded."""

    def __init__(self, window):
        self.window = window
        self.events = []
        self.tidy = None

    def opened(self, filepath):
        self.events.append(('opened', None))

    def recording(self, entry):
        self.events.append(('recording', entry, self.window.history.current))
        if self.tidy:
            self.tidy()

    def restored(self, entry):
        self.events.append(('restored', entry))

    def history_started(self, entry):
        self.events.append(('started', entry))

    def take(self):
        events, self.events = self.events, []
        return events


def history_session(ui, check):
    """Undo entries a program can keep state beside, and another document of
    the same label put on the canvas."""
    w = ui.window
    folder = tempfile.mkdtemp(prefix='linuxzpl-history-')
    path = os.path.join(folder, 'label.zpl')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(LABEL_ZPL)
    h = Historian(w)
    w.set_document_handler(h)

    w.load_zpl_file(path)
    events = h.take()
    first = w.history.current
    check("a load starts the history afresh, before opened",
          events == [('started', first), ('opened', None)], events)

    # --- entries -----------------------------------------------------------
    h.tidy = lambda: setattr(ui.elements()[0], 'x', 77)
    ui.add_text()
    h.tidy = None
    events = h.take()
    second = w.history.current
    check("a change is announced once, before it is recorded, with the entry "
          "it becomes", events == [('recording', second, first)]
          and second is not first, events)
    check("the history lists the entry before it", w.history.undo == [first],
          w.history.undo)
    ui.undo()
    events = h.take()
    check("undo gives back the entry it goes to", events == [('restored', first)],
          events)
    check("and undoes what the handler did as it was recorded",
          ui.elements()[0].x == 20 and len(ui.elements()) == 1,
          ui.elements()[0].x)
    ui.redo()
    events = h.take()
    check("redo gives back the same entry", events == [('restored', second)],
          events)
    check("and brings back what the handler did",
          ui.elements()[0].x == 77 and len(ui.elements()) == 2,
          ui.elements()[0].x)
    ui.redo()
    check("redo with nothing to redo says nothing", not h.take())
    beside = weakref.WeakKeyDictionary({first: 'first', second: 'second'})
    ui.undo()
    del second, events
    h.take()
    ui.add_text()
    h.take()
    gc.collect()
    check("what is kept beside an entry in a WeakKeyDictionary goes when a "
          "new change discards it", list(beside.values()) == ['first'],
          list(beside.values()))

    # --- another document of the same label ----------------------------------
    ui.show_panel()
    shown, its_history = ui.document(), w.history
    ui.select(ui.elements()[0])
    w.save_zpl_file(path, ui.to_zpl())
    depth = len(its_history.undo)
    ui.type_in_id_box("pending")
    h.take()
    other = Document(600, 900, dpi=300)
    other.add_text_element("Other")
    before = History(other.snapshot())
    other.add_text_element("Another")
    given = History(other.snapshot(), undo=[before.current])
    w.show_document(other, given)
    events = h.take()
    check("show_document records a pending edit for the document it replaces",
          [e[0] for e in events] == ['recording']
          and len(its_history.undo) == depth + 1
          and shown.elements[0].element_id == "pending", events)
    check("and puts the other on the canvas with the history given",
          ui.document() is other and w.history is given)
    check("still the same label: its file and unsaved flag are kept",
          w.current_filepath == path and w.unsaved_changes,
          (w.current_filepath, w.unsaved_changes))
    check("the document's own resolution is left alone", other.dpi == 300,
          other.dpi)
    ui.undo()
    events = h.take()
    check("undo goes back through the history given",
          events == [('restored', before.current)] and len(ui.elements()) == 1,
          (events, len(ui.elements())))

    w.unsaved_changes = False
    w.show_document(shown, its_history)
    check("the first comes back with its own history, and an unsaved flag "
          "that is off stays off", ui.document() is shown
          and w.history is its_history and not w.unsaved_changes)
    ui.undo()
    check("which undoes the edit that was pending",
          not ui.elements()[0].element_id, ui.elements()[0].element_id)
    h.take()
    w.show_document(other)
    check("without a history it gets a fresh one, and no hook is called",
          not w.history.undo and not w.history.redo and not h.take())
    ui.spin()
    w.set_document_handler(None)
    ui.undo()
    w.unsaved_changes = False


class Resolver(Historian):
    """A handler that answers the resolution question, with an answer or by
    calling something that gives one."""

    answer = None

    def resolution_differs(self, document_dpi, printer_dpi, assumed):
        self.events.append(('differs', document_dpi, printer_dpi, assumed))
        return self.answer() if callable(self.answer) else self.answer


def resolution_session(ui, check):
    """A label drawn for another resolution than the printer's."""
    w = ui.window
    own = ui.stub_dpi_question()
    h = Resolver(w)
    w.set_document_handler(h)
    printer_before = w.printer_dpi
    w.printer_dpi = 203
    drawn = "^XA^PW600^LL900\n^FXDESIGNER_DPI:300\n^FO60,60^A0N,30,30^FDx^FS\n^XZ"

    def state():
        doc = ui.document()
        return doc.dpi, doc.label_width, doc.elements[0].x

    def differs():
        return [e for e in h.take() if e[0] == 'differs']

    # --- loading -----------------------------------------------------------
    w.load_text(drawn)
    asked = differs()
    check("a load asks the handler about the resolution, then, given None, "
          "asks its own question", asked == [('differs', 300, 203, False)]
          and len(own) == 1, (asked, own))
    own.clear()
    h.answer = 'rescale'
    w.load_text(drawn)
    check("'rescale' rescales, an unsaved change",
          state() == (203, 406, 41) and w.unsaved_changes, state())
    h.answer = 'keep'
    w.load_text(drawn)
    check("'keep' keeps the dots, for this printer",
          state() == (203, 600, 60) and not w.unsaved_changes, state())
    h.answer = 'handled'
    w.load_text(drawn)
    check("'handled' leaves the label at its own resolution",
          state() == (300, 600, 60) and not w.unsaved_changes, state())
    check("none of them brings the window's own question", not own, own)
    h.take()
    w.load_text(TEXT_ZPL)
    w.printer_dpi = 300
    w.load_text(TEXT_ZPL)
    asked = differs()
    check("a label that does not say is assumed to be 203 dpi",
          asked == [('differs', 203, 300, True)], asked)
    w.printer_dpi = 203

    # --- a label with nothing on it ------------------------------------------
    def size():
        doc = ui.document()
        return doc.dpi, doc.label_width, doc.label_height

    blank = "^XA^PW1200^LL1800\n^FXDESIGNER_DPI:300\n^XZ"
    h.answer = None
    own.clear()
    h.take()
    kept = w.history
    kept_snapshot = kept.current.snapshot
    w.load_text(blank)
    asked = differs()
    check("a load asks the handler about an empty label too",
          asked == [('differs', 300, 203, False)], asked)
    check("and given None keeps its size on paper, with no question and "
          "nothing unsaved", size() == (203, 812, 1218) and not own
          and not w.unsaved_changes, (size(), own, w.unsaved_changes))
    check("the last label's history is not touched by it",
          kept.current.snapshot is kept_snapshot)
    ui.choose_printer_dpi(300)
    asked = differs()
    check("Choose Printer does the same: the handler is asked, the size on "
          "paper kept", asked == [('differs', 203, 300, False)]
          and size() == (300, 1200, 1800) and not own, (asked, size(), own))
    check("with nothing unsaved and nothing to undo",
          not w.unsaved_changes and not w.history.undo)
    ui.add_text()
    ui.undo()
    check("and undoing what is added next leaves the label that size",
          size() == (300, 1200, 1800) and not ui.elements(), size())
    h.answer = 'handled'
    ui.choose_printer_dpi(203)
    check("'handled' leaves an empty label alone", size() == (300, 1200, 1800),
          size())
    w.printer_dpi = 203

    # --- the handler shows another document from the question ----------------
    def swap():
        w.show_document(other, its_history)
        return 'handled'

    ui.show_panel()
    w.load_text(TEXT_ZPL)
    ui.select(ui.elements()[0])
    ui.type_in_id_box("the last label's")
    other = Document(406, 609, dpi=203)
    other.add_text_element("Drawn for 203")
    its_history = History(other.snapshot())
    h.answer = swap
    h.take()
    loaded = w.load_text(drawn)
    events = [e[0] for e in h.take()]
    check("a document shown from the question is the label loaded",
          loaded and ui.document() is other and w.history.current is not None
          and not w.unsaved_changes)
    check("and an edit pending in the last label is not recorded into it",
          events == ['differs', 'started', 'opened'], events)

    # --- the printer's resolution changes ------------------------------------
    h.answer = 'handled'
    w.apply_label_settings(900, 1200, 300, 3.0, 4.0)
    check("a label left at its own resolution takes the size typed in inches",
          (other.dpi, other.label_width, other.label_height) == (203, 609, 812),
          (other.dpi, other.label_width, other.label_height))
    w.printer_dpi = 203
    big = Document(1200, 1800, dpi=300)
    big.add_text_element("Drawn for 300")
    big.transform.home = (15, 15)
    big_history = History(big.snapshot())

    def show_big():
        w.show_document(big, big_history)
        return 'handled'

    h.answer = show_big
    typed = other.transform.copy()
    home = other.transform.home
    w.apply_label_settings(900, 1200, 300, 3.0, 4.0, typed)
    check("a document shown from the question takes the size, as one entry",
          ui.document() is big and w.history is big_history
          and (big.label_width, big.label_height) == (900, 1200)
          and len(big_history.undo) == 1,
          (big.label_width, big.label_height, len(big_history.undo)))
    check("and keeps its own label home when none was typed",
          big.transform.home == (15, 15), big.transform.home)
    w.printer_dpi = 203
    w.show_document(other, its_history)
    typed = other.transform.copy()
    typed.home = (9, 9)
    w.apply_label_settings(900, 1200, 300, 3.0, 4.0, typed)
    check("a label home typed there goes to the document shown, not the one "
          "it replaced", big.transform.home == (9, 9)
          and other.transform.home == home,
          (big.transform.home, other.transform.home))
    check("still without the window's own question", not own, own)
    w.set_document_handler(None)
    w.printer_dpi = printer_before
    w.unsaved_changes = False
    ui.new()
    w.unsaved_changes = False


def several_labels_session(ui, check):
    """Opening ZPL that holds more than one label says they were merged."""
    w = ui.window
    two = LABEL_ZPL + TEXT_ZPL
    folder = tempfile.mkdtemp()
    try:
        path = os.path.join(folder, 'two.zpl')
        Path(path).write_text(two)
        told = ui.messages_during(lambda: w.load_zpl_file(path))
    finally:
        shutil.rmtree(folder)
    check("opening a file of two labels says so, once",
          len(told) == 1 and told[0][0].startswith("2 labels "), told)
    check("and what a save would do", told and "Saving writes" in told[0][1],
          told)
    check("with both labels' fields on the canvas, and nothing unsaved",
          len(ui.elements()) == 3 and not w.unsaved_changes,
          (len(ui.elements()), w.unsaved_changes))
    told = ui.messages_during(lambda: w.load_text(two))
    check("text of two labels says the same",
          len(told) == 1 and told[0][0].startswith("2 labels "), told)
    told = ui.messages_during(lambda: w.load_text("^XA^MNW^PR6,6^XZ" + TEXT_ZPL))
    check("a label with a set-up format ahead of it says nothing", not told,
          told)


def extras_session(ui, check):
    """The Properties panel's form hook, where the image choosers open, and
    the help handler."""
    w = ui.window
    panel = w.properties
    ui.show_panel()
    w.load_text(TEXT_ZPL)
    text, box = ui.elements()

    # --- the Properties panel's forms --------------------------------------
    ui.select(text)
    seen = []

    def hook(element, form):
        seen.append((element, form))
        ui.add_note(form)

    panel.add_form_hook(hook)
    ui.spin()
    check("adding a form hook builds the panel again, and the hook is given "
          "the selected element and its form",
          len(seen) == 1 and seen[0][0] is text, seen)
    check("the form's body holds the ID box, named element_id",
          bool(seen) and ui.id_box(seen[0][1]) is not None)
    check("what the hook adds is shown with the rows", ui.note_shown())
    seen.clear()
    panel.refresh()
    ui.spin()
    check("refresh() builds the panel again, and the hook runs again",
          len(seen) == 1 and seen[0][0] is text, seen)
    seen.clear()
    panel.add_form_hook(hook)
    ui.spin()
    check("a hook added twice runs once", len(seen) == 1, seen)
    seen.clear()
    ui.select(box)
    check("selecting another element runs it on that element's form",
          [e for e, _f in seen] == [box], seen)
    seen.clear()
    panel.remove_form_hook(hook)
    ui.spin()
    check("removing it builds the panel again without what it added",
          not ui.note_shown() and not seen, seen)
    panel.refresh()
    ui.spin()
    panel.remove_form_hook(hook)
    ui.spin()
    check("and it runs no more, nor is removing it again an error", not seen,
          seen)

    # --- where the image choosers open -------------------------------------
    folder = tempfile.mkdtemp(prefix='linuxzpl-images-')
    asked = ui.stub_image_chooser()
    ui.add_image()
    check("with no image_start_dir, + Image leaves the folder to the chooser",
          len(asked) == 1 and not _same_folder(asked[0], folder), asked)
    w.image_start_dir = folder
    ui.add_image()
    check("+ Image opens in image_start_dir",
          len(asked) == 2 and _same_folder(asked[1], folder), (asked, folder))
    w.load_text(IMAGE_ZPL)
    ui.select(ui.elements()[0])
    ui.click_replace_image()
    check("and so does the panel's Replace Image",
          len(asked) == 3 and _same_folder(asked[2], folder), (asked, folder))
    w.image_start_dir = None

    # --- the file + Image and Replace Image chose ---------------------------
    pictures = tempfile.mkdtemp(prefix='linuxzpl-chosen-')
    shared = tempfile.mkdtemp(prefix='linuxzpl-shared-')
    wide = os.path.join(pictures, 'wide.png')
    tall = os.path.join(pictures, 'tall.png')
    broken = os.path.join(pictures, 'broken.png')
    Image.new('L', (40, 20)).save(wide)
    Image.new('L', (20, 40)).save(tall)
    with open(broken, 'w', encoding='utf-8') as f:
        f.write("not a picture")
    warned = ui.stub_warnings()

    def images():
        return [e for e in ui.elements() if hasattr(e, 'image_path')]

    w.load_text(TEXT_ZPL)
    w.set_document_handler(DocumentHandler())
    ui.pick = wide
    ui.add_image()
    check("with a bare handler, + Image adds the file chosen",
          [e.image_path for e in images()] == [wide], images())

    keeper = Keeper(shared)
    w.set_document_handler(keeper)
    w.load_text(TEXT_ZPL)
    ui.add_image()
    kept = os.path.join(shared, 'wide.png')
    check("the handler's image_chosen is asked about the file chosen, once",
          keeper.asked == [wide], keeper.asked)
    check("and + Image adds the file it gives back",
          [e.image_path for e in images()] == [kept], images())
    check("which the saved label names",
          f"^FXDESIGNER_PATH:{kept}" in ui.to_zpl())

    image = images()[0]
    ui.select(image)
    ui.pick = tall
    keeper.asked.clear()
    ui.click_replace_image()
    check("Replace Image asks it too, and puts in the file it gives back",
          keeper.asked == [tall]
          and image.image_path == os.path.join(shared, 'tall.png'),
          (keeper.asked, image.image_path))

    keeper.answer = None
    w.unsaved_changes = False
    count = len(ui.elements())
    ui.add_image()
    check("its None stops + Image: nothing is added",
          len(ui.elements()) == count and not w.unsaved_changes,
          (count, ui.elements()))
    before = image.image_path
    ui.select(image)
    ui.click_replace_image()
    check("and stops Replace Image: nothing is changed",
          image.image_path == before and not w.unsaved_changes,
          image.image_path)
    check("with nothing said", not warned, warned)

    keeper.answer = 'copy'
    keeper.asked.clear()
    ui.pick = broken
    ui.add_image()
    ui.select(image)
    ui.click_replace_image()
    check("it is never asked about a file that can't be drawn, which both "
          "refuse first", not keeper.asked and len(warned) == 2
          and len(ui.elements()) == count and image.image_path == before,
          (keeper.asked, warned))

    warned.clear()
    keeper.answer = broken
    ui.pick = wide
    ui.add_image()
    ui.select(image)
    ui.click_replace_image()
    check("a file it gives back that can't be drawn is refused by both, "
          "saying why", len(warned) == 2
          and all('broken.png' in text for text in warned)
          and len(ui.elements()) == count and image.image_path == before
          and not w.unsaved_changes, warned)
    w.set_document_handler(None)
    ui.pick = None

    # --- the help ----------------------------------------------------------
    launched = []

    def launch(topic=helpdocs.CONTENTS, *args, **kwargs):
        launched.append(topic)
        return helpdocs.Launch(None, None, topic)

    helpdocs.launch = launch
    helpdocs.follow = lambda _launched, _elapsed: None
    given = []
    helpdocs.set_help_handler(lambda parent, topic: given.append((parent, topic)) or True)
    w.on_help_contents()
    check("the help handler is given Help > Contents, with the window, and "
          "nothing is launched",
          given == [(w, helpdocs.CONTENTS)] and not launched, (given, launched))
    panel.open_help()
    topic = panel.help_topic()
    check("and the panel's Help, with the page for what it shows",
          len(given) == 2 and given[1][1] == topic != helpdocs.CONTENTS
          and not launched, (given, launched))
    helpdocs.set_help_handler(lambda parent, topic: False)
    w.on_help_contents()
    check("a false answer falls through to LinuxZPL's own viewer",
          launched == [helpdocs.CONTENTS], launched)
    helpdocs.set_help_handler(None)
    panel.open_help()
    check("with the handler taken away, the window launches the help itself",
          launched == [helpdocs.CONTENTS, topic], launched)
    ui.spin()

    # --- quitting with the window open -------------------------------------
    # The program ends here with an edit still pending in the panel and the
    # window never closed; test_embedding.py fails if anything goes wrong on
    # the way out, as nothing here can see it.
    w.load_text(TEXT_ZPL)
    ui.select(ui.elements()[0])
    ui.type_in_id_box("left pending")
    check("an edit is pending in the panel as the program quits", panel.pending)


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
    history_session(ui, check)
    resolution_session(ui, check)
    several_labels_session(ui, check)
    extras_session(ui, check)
    json.dump({'frontend': args.frontend, 'checks': checks}, sys.stdout)


if __name__ == '__main__':
    main()
