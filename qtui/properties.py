"""
The Properties panel: the selection's rows, edited live.

One panel, docked beside the canvas or floating, in place of an editor window
per element. Docked, it always shows the selection; floating, it stays away
until it is asked for (a double click, Properties, Alt+Enter) and then follows
the selection the same way.

What it shows:

- one element: X, Y and Print This Element, then that element's own editor
  rows - the same EditorForm an editor window would hold;
- several (a group, or loose elements): X, Y and Print This Element for the
  selection as a whole, then the rows every one of them shares
  (zplcore.properties);
- nothing: a line saying so.

An edit is written to the element as it is made and the canvas redrawn, but
recorded as an undo entry only once a burst of them ends - focus leaving the
panel, Enter, a second without a change, a different selection, or any
command, click or undo before something else can act on the edited elements.
Escape throws away the burst in progress instead. Like a held arrow key, a
burst is one entry however many changes it took.
"""


from PySide2.QtCore import Qt, QTimer
from shiboken2 import isValid
from PySide2.QtWidgets import (QAbstractSpinBox, QApplication, QCheckBox,
                               QComboBox, QDockWidget, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QScrollArea, QSizePolicy, QSpinBox,
                               QStyle, QVBoxLayout, QWidget)

from zplcore import geometry, helpdocs, imagecrop, pdfpage
from zplcore import properties as zpl_props
from zplcore import tips as zpl_tips
from zplcore.model import ImageElement

from . import dialogs as qt_dialogs

# How long a pause in editing ends a burst, in milliseconds
QUIET_MS = 1000

# What a row shows for a value the selected elements disagree on
MIXED_TEXT = "Mixed"

HINT = ("Text, data and symbology settings are each element's own: "
        "Ctrl-click one to edit it.")


def _narrow(rows: QFormLayout) -> None:
    """Fit the rows to a panel narrower than an editor window: a row too wide
    puts its field under its label, and a list asks for room for a few
    characters rather than for its longest choice - Symbology's run long."""
    rows.setRowWrapPolicy(QFormLayout.WrapLongRows)
    holder = rows.parentWidget()
    for combo in holder.findChildren(QComboBox) if holder is not None else ():
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(10)


def _same(a, b) -> bool:
    """The same elements, the same objects, in the same order."""
    return len(a) == len(b) and all(x is y for x, y in zip(a, b))


class PropertiesPanel(QDockWidget):
    """The selection's properties, in a dock the window owns."""

    def __init__(self, window):
        super().__init__("Properties", window)
        # So the window's saveState() can name it
        self.setObjectName("properties")
        self.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self._window = window

        # What the rows were built for: the selection, as the element objects
        # themselves, and for one element the form function that built its
        # rows. None until the first build.
        self._bound = None
        self._builder = None
        self._form = None
        # [property, widget, what it last showed] for the X / Y / Print rows
        # and the shared rows, which are read again on every paint
        self._rows = []
        # A document change the panel did not make: rebuild on the next sync
        self._stale = False
        # Edits made since the last undo entry
        self._pending = False
        # What a program embedding the window asked to run on each form built
        self._form_hooks = []

        self._quiet = QTimer(self)
        self._quiet.setSingleShot(True)
        self._quiet.setInterval(QUIET_MS)
        self._quiet.timeout.connect(self.finish_edit)
        # One sync per turn of the event loop however many paints ask for one,
        # and never inside the paint or the input signal that asked.
        self._sync_timer = QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.setInterval(0)
        self._sync_timer.timeout.connect(self.sync)

        self._content = QWidget()
        layout = QVBoxLayout(self._content)
        self._title = QLabel()
        self._title.setObjectName("properties_title")
        font = self._title.font()
        font.setBold(True)
        self._title.setFont(font)
        top = QHBoxLayout()
        top.addWidget(self._title, 1)
        # A plain button with no tooltip: Help on the selection's own page.
        # It takes no focus, so pressing it leaves an edit where it was.
        self._help = QPushButton("Help")
        self._help.setObjectName("help")
        self._help.setFocusPolicy(Qt.NoFocus)
        self._help.clicked.connect(self.open_help)
        top.addWidget(self._help)
        layout.addLayout(top)
        # Why the one selected element draws a placeholder - a barcode whose
        # data does not fit, or whose encoder is missing - hidden otherwise.
        # It has no tooltip: it is already the explanation.
        self._problem_row = QWidget()
        problem = QHBoxLayout(self._problem_row)
        problem.setContentsMargins(0, 0, 0, 0)
        icon = QLabel()
        icon.setPixmap(self.style().standardIcon(
            QStyle.SP_MessageBoxWarning).pixmap(16, 16))
        icon.setAlignment(Qt.AlignTop)
        problem.addWidget(icon)
        self._problem = QLabel()
        self._problem.setObjectName("properties_problem")
        self._problem.setWordWrap(True)
        problem.addWidget(self._problem, 1)
        self._problem_row.hide()
        layout.addWidget(self._problem_row)
        self._area = QVBoxLayout()
        layout.addLayout(self._area)
        layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(self._content)
        self.setWidget(scroll)

        QApplication.instance().focusChanged.connect(self._on_focus_changed)
        window.canvas.painted.connect(self.queue_sync)
        window.canvas.pressed.connect(self.finish_edit)

    # --- help -----------------------------------------------------------------

    def help_topic(self) -> str:
        """The help page for what the panel shows: the selected element's
        kind, or the panel itself."""
        return helpdocs.element_topic(list(self._window.document.selection))

    def has_focus_within(self) -> bool:
        focus = QApplication.focusWidget()
        return focus is not None and self.isVisible() and self.isAncestorOf(focus)

    def open_help(self):
        qt_dialogs.show_help(self, self.help_topic())

    # --- following the selection --------------------------------------------

    def queue_sync(self):
        self._sync_timer.start()

    def sync(self):
        """Show the selection: rebuild if it is a different one, if its one
        element now needs a different form, or if the document changed
        behind the panel; otherwise just read the rows again."""
        self._sync_timer.stop()
        if self.isHidden():
            return
        selection = tuple(self._window.document.selection)
        if (self._stale or self._bound is None
                or not _same(selection, self._bound)
                or (len(selection) == 1
                    and qt_dialogs.form_builder(selection[0]) is not self._builder)):
            self._rebuild(selection)
        else:
            self._refresh_rows()
        self._show_problem(selection)

    def _show_problem(self, selection):
        """Say why the one selected element draws a placeholder, or hide the
        line. Read on every sync, which follows every paint: an edit that
        makes the data too long shows it, and one that fixes it hides it."""
        reason = selection[0].blank_reason() if len(selection) == 1 else None
        if reason:
            self._problem.setText(reason)
        self._problem_row.setVisible(bool(reason))

    def request(self):
        """Show the panel, on the selection, with the focus in its first row."""
        self.show()
        self.raise_()
        if self.isFloating():
            self.activateWindow()
        self.sync()
        for widget in self._content.findChildren(QWidget):
            if (widget.focusPolicy() & Qt.TabFocus and widget.isEnabled()
                    and widget.isVisibleTo(self._content)
                    and not isinstance(widget.parent(), (QAbstractSpinBox, QComboBox))):
                widget.setFocus()
                break

    def document_changed(self):
        """A change the panel did not make was recorded: rebuild from the
        document. Anything the panel had pending went into that change."""
        self._pending = False
        self._quiet.stop()
        self._stale = True
        self.queue_sync()

    # --- for a program embedding the window ---------------------------------

    def refresh(self):
        """Build the rows again from the document, on the next turn of the
        event loop - or when the panel is next shown, if it is hidden."""
        self._stale = True
        self.queue_sync()

    def add_form_hook(self, hook):
        """Run hook(element, form) each time the panel builds one element's
        editor form, after the rows are in it. form.body is the widget the
        rows are in, form.rows their QFormLayout; the ID row's line edit is
        named "element_id". The panel is built again so the hook sees the
        form showing now."""
        if hook not in self._form_hooks:
            self._form_hooks.append(hook)
        self.refresh()

    def remove_form_hook(self, hook):
        """Stop running a hook, and build the panel again without whatever
        it added. A hook that was not added is no error."""
        if hook in self._form_hooks:
            self._form_hooks.remove(hook)
        self.refresh()

    # --- the burst ----------------------------------------------------------

    def _edited(self):
        self._pending = True
        self._window.unsaved_changes = True
        self._quiet.start()
        self._window.canvas.update()

    def finish_edit(self):
        """Record the edits made since the last entry as one undo entry."""
        self._quiet.stop()
        if not self._pending:
            return
        self._pending = False
        # A program that quits with the window still open: the panel is
        # hidden and its rows lose the focus only once Qt has deleted the
        # window, and there is no history left to record the edits into.
        if isValid(self._window):
            self._window.record_panel_edit()

    def revert_edit(self):
        """Throw away the edits made since the last entry."""
        self._quiet.stop()
        if not self._pending:
            return
        self._pending = False
        self._window.revert_to_last_entry()
        self._stale = True
        self.queue_sync()

    @property
    def pending(self) -> bool:
        return self._pending

    def _on_focus_changed(self, old, new):
        if not self._pending or old is None:
            return
        try:
            leaving = self.isAncestorOf(old) and (
                new is None or not self.isAncestorOf(new))
        except RuntimeError:        # a row rebuilt away under the focus
            return
        if leaving:
            self.finish_edit()

    def keyPressEvent(self, event):
        # A line or number box passes Escape and Enter up to here; a text box
        # keeps Enter, which is a line break in it.
        if event.key() == Qt.Key_Escape:
            self.revert_edit()
            event.accept()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.finish_edit()
            event.accept()
            return
        super().keyPressEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.queue_sync()

    def hideEvent(self, event):
        self.finish_edit()
        super().hideEvent(event)

    # --- building ------------------------------------------------------------

    def _rebuild(self, selection):
        if not _same(selection, self._bound or ()):
            # The edits so far were made to the elements now being left
            self.finish_edit()
            focus = None
        else:
            focus = self._focus_memo()
        while self._area.count():
            item = self._area.takeAt(0)
            old = item.widget()
            if old is not None:
                # Out of the panel now, so nothing finds the old rows by name
                # before the event loop gets round to deleting them
                old.hide()
                old.setParent(None)
                old.deleteLater()
        self._bound = selection
        self._stale = False
        self._rows = []
        self._form = None
        self._builder = None

        if not selection:
            self._title.setText("Nothing selected")
            return

        header = QWidget()
        header_rows = QFormLayout(header)
        header_rows.setContentsMargins(0, 0, 0, 0)
        _narrow(header_rows)
        for prop in zpl_props.header_properties(selection):
            self._add_row(header_rows, prop, selection)
        self._area.addWidget(header)

        if len(selection) == 1:
            self._build_single(selection[0])
            self._run_form_hooks(selection[0])
        else:
            self._build_shared(selection)
        if focus is not None:
            self._restore_focus(focus)

    def _run_form_hooks(self, element):
        if self._form is None:
            return
        for hook in list(self._form_hooks):
            hook(element, self._form)

    def _build_single(self, element):
        self._builder = qt_dialogs.form_builder(element)
        if self._builder is not None:
            self._form = qt_dialogs.editor_form(element, self._window.document)
            self._form.on_change(self._form_changed)
            _narrow(self._form.rows)
            self._title.setText(self._form.title[len("Edit "):]
                                if self._form.title.startswith("Edit ")
                                else self._form.title)
            self._area.addWidget(self._form.body)
        elif isinstance(element, ImageElement):
            self._title.setText("Image")
            self._area.addWidget(self._image_row(element))
            self._area.addWidget(self._size_rows(element))
            self._area.addWidget(self._crop_row(element))
        else:
            self._title.setText(type(element).__name__)

    def _build_shared(self, selection):
        doc = self._window.document
        units = geometry.units_of(selection)
        top = geometry.top_group(selection[0])
        whole_group = (len(units) == 1 and top is not None
                       and len(geometry.members_of(doc.elements, top)) == len(selection))
        self._title.setText(f"Group of {len(selection)}" if whole_group
                            else f"{len(selection)} elements")
        shared = QWidget()
        shared_rows = QFormLayout(shared)
        shared_rows.setContentsMargins(0, 0, 0, 0)
        _narrow(shared_rows)
        for prop in zpl_props.shared_properties(selection):
            self._add_row(shared_rows, prop, selection)
        self._area.addWidget(shared)
        hint = QLabel(HINT)
        hint.setObjectName("properties_hint")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        self._area.addWidget(hint)

    def _image_row(self, element):
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        name = QLabel(element.file_label())
        name.setObjectName("image_path")
        # A long file name gives way to the button rather than widening the
        # panel; the whole path is on hover
        name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        name.setToolTip(element.image_path or "")
        row.addWidget(name, 1)
        button = QPushButton("Replace Image…")
        button.setObjectName("replace_image")
        qt_dialogs.set_tip(button, 'replace_image')
        button.clicked.connect(lambda _checked=False: self._replace_image(element))
        row.addWidget(button)
        return box

    def _size_rows(self, element):
        """Width and Height, with Lock Ratio as a padlock at the end of the
        two boxes, as tall as both, as a text's font sizes have it. The
        boxes are the shared Width and Height rows, so typing in one writes
        through the same Property as a multi-selection's; locked, the other
        follows when the panel next reads the rows."""
        selection = (element,)
        box = QWidget()
        form = QFormLayout(box)
        form.setContentsMargins(0, 0, 0, 0)
        _narrow(form)
        spins = [self._int_field(zpl_props.find(key), selection)
                 for key in ('width', 'height')]
        lock = qt_dialogs.padlock_button("image_ratio_locked", element.ratio_locked,
                                         'image_ratio_locked')
        lock.toggled.connect(lambda on: self._lock_image(element, on))
        qt_dialogs.padlocked_rows(form, (("Width:", spins[0]), ("Height:", spins[1])),
                                  lock)
        return box

    def _lock_image(self, element, locked):
        """Lock or unlock the image's proportions, an edit like a typed
        value: locking a stretched one brings its height back into shape."""
        self._window.document.set_image_locked(element, locked)
        self._edited()
        self._refresh_rows()

    def _crop_row(self, element):
        """Crop…, on a row of its own: a feature in its own right rather than
        a setting of the file row's. Greyed out while there is no picture to
        crop. Actual Size beside it, for a PDF page, which has a true size
        to go back to."""
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        button = QPushButton("Crop…")
        button.setObjectName("crop_image")
        qt_dialogs.set_tip(button, 'crop_image')
        button.setEnabled(element.has_picture())
        button.clicked.connect(lambda _checked=False: self._crop_image(element))
        row.addWidget(button)
        actual = QPushButton("Actual Size")
        actual.setObjectName("actual_size")
        qt_dialogs.set_tip(actual, 'actual_size')
        actual.setEnabled(element.actual_size(self._window.document.dpi) is not None)
        actual.clicked.connect(lambda _checked=False: self._actual_size(element))
        row.addWidget(actual)
        row.addStretch(1)
        return box

    def _actual_size(self, element):
        """Back to the PDF page's true size, as one change; none if it is
        there already."""
        self.finish_edit()
        if self._window.document.actual_size_image(element):
            self._window.canvas.commit()

    def _replace_image(self, element):
        self.finish_edit()
        path = qt_dialogs.choose_image_file(self.window(), "Replace Image",
                                            self._window.image_start_dir)
        document = self._window.document
        if not path or not qt_dialogs.image_usable(self.window(), document, path):
            return
        crop, page = imagecrop.FULL, 1
        if pdfpage.several_pages(path):
            # Which page, measured in the box the new file goes into
            chosen = qt_dialogs.choose_pdf_part(
                self.window(), document.pdf_pages(path, into=element))
            if chosen is None:
                return
            crop, page = chosen
        path = self._window.image_to_use(path, page, self.window())
        if path is None:
            return
        document.replace_image(element, path, page, crop)
        # One change of its own, like any other command
        self._window.canvas.commit()

    def _crop_image(self, element):
        """The Crop window over the image; its OK is one change, and an OK
        that changes nothing, like Cancel, is none."""
        self.finish_edit()
        crop = qt_dialogs.crop_image_dialog(
            self.window(), element.crop_picture(imagecrop.PICTURE_PX),
            element.uncropped_size(), element.crop)
        if crop is not None and self._window.document.crop_image(element, crop):
            self._window.canvas.commit()

    # --- the X / Y / Print rows and the shared rows -------------------------

    def _int_field(self, prop, selection):
        """A number box for `prop`, read and written as a row of the panel's
        is, for a layout of the caller's own."""
        widget = QSpinBox()
        widget.valueChanged.connect(
            lambda value, prop=prop, widget=widget: self._row_changed(prop, widget, value))
        widget.setObjectName("prop_" + prop.key)
        row = [prop, widget, None]
        self._rows.append(row)
        self._show_row(row, selection)
        return widget

    def _add_row(self, layout, prop, selection):
        if prop.kind == zpl_props.INT:
            widget = QSpinBox()
            widget.valueChanged.connect(
                lambda value, prop=prop, widget=widget: self._row_changed(prop, widget, value))
            layout.addRow(prop.title(selection), widget)
        elif prop.kind == zpl_props.BOOL:
            widget = QCheckBox(prop.title(selection))
            widget.stateChanged.connect(
                lambda state, prop=prop, widget=widget: self._row_changed(prop, widget, state))
            layout.addRow(widget)
        else:
            widget = QComboBox()
            widget.currentIndexChanged.connect(
                lambda _index, prop=prop, widget=widget:
                self._row_changed(prop, widget, widget.currentData()))
            layout.addRow(prop.title(selection), widget)
        widget.setObjectName("prop_" + prop.key)
        # The same words the row has in an element's own editor
        if zpl_tips.tip(prop.key) is not None:
            qt_dialogs.set_tip(widget, prop.key, layout)
        row = [prop, widget, None]
        self._rows.append(row)
        self._show_row(row, selection)

    def _show_row(self, row, selection):
        """Put the row's current value in its widget, if it has moved."""
        prop, widget, shown = row
        doc = self._window.document
        value = prop.value(doc, selection)
        limits = prop.limits(doc, selection)
        if shown is not None and shown[0] == value and shown[1] == limits:
            return
        row[2] = (value, limits)
        mixed = value is zpl_props.MIXED
        widget.blockSignals(True)
        try:
            if prop.kind == zpl_props.INT:
                low, high = limits
                if mixed:
                    # One below the range, shown as a word: picking a number
                    # writes it, and stepping back to the word writes nothing.
                    widget.setRange(low - 1, high)
                    widget.setSpecialValueText(MIXED_TEXT)
                    widget.setValue(low - 1)
                else:
                    widget.setSpecialValueText("")
                    # A value already outside the range - a frame narrower
                    # than its editor offers, from a file - is shown as it is
                    widget.setRange(min(low, value), max(high, value))
                    widget.setValue(value)
            elif prop.kind == zpl_props.BOOL:
                widget.setTristate(mixed)
                widget.setCheckState(Qt.PartiallyChecked if mixed
                                     else Qt.Checked if value else Qt.Unchecked)
            else:
                widget.clear()
                if mixed:
                    widget.addItem(MIXED_TEXT, None)
                for label, code in prop.choices:
                    widget.addItem(label, code)
                index = widget.findData(value) if not mixed else 0
                widget.setCurrentIndex(max(0, index))
        finally:
            widget.blockSignals(False)

    def _refresh_rows(self):
        """Read every row again, bar the one being typed into."""
        focus = QApplication.focusWidget()
        for row in self._rows:
            widget = row[1]
            if focus is not None and (focus is widget or widget.isAncestorOf(focus)):
                continue
            self._show_row(row, self._bound)

    def _row_changed(self, prop, widget, raw):
        if prop.kind == zpl_props.INT:
            if widget.specialValueText() and raw == widget.minimum():
                return                    # back on "Mixed": nothing chosen
            value = raw
        elif prop.kind == zpl_props.BOOL:
            if raw == Qt.PartiallyChecked:
                return
            # Chosen now, so it is one value from here on
            widget.setTristate(False)
            value = raw == Qt.Checked
        else:
            if raw is None:
                return
            value = raw
        prop.write(self._window.document, self._bound, value)
        self._edited()
        # A row can move another - a locked image's Width its Height - so
        # the others are read again now rather than at the next paint
        self._refresh_rows()

    # --- the element's own rows ---------------------------------------------

    def _form_changed(self):
        if self._form is None or not self._bound:
            return
        self._form.apply()
        self._edited()
        if qt_dialogs.form_builder(self._bound[0]) is not self._builder:
            # Unticking the clock, say, makes it a plain text field, which
            # has rows of its own. Not rebuilt here, inside the signal of a
            # row about to be thrown away.
            self.queue_sync()

    # --- keeping the focus across a rebuild ----------------------------------

    def _focus_memo(self):
        focus = QApplication.focusWidget()
        if focus is None or not self._content.isAncestorOf(focus):
            return None
        if isinstance(focus.parent(), QAbstractSpinBox):
            focus = focus.parent()
        cursor = None
        if isinstance(focus, QLineEdit):
            cursor = focus.cursorPosition()
        elif isinstance(focus, QPlainTextEdit):
            cursor = focus.textCursor().position()
        return focus.objectName(), cursor

    def _restore_focus(self, memo):
        name, cursor = memo
        if not name:
            return
        widget = self._content.findChild(QWidget, name)
        if widget is None:
            return
        widget.setFocus()
        if cursor is None:
            return
        if isinstance(widget, QLineEdit):
            widget.setCursorPosition(cursor)
        elif isinstance(widget, QPlainTextEdit):
            text_cursor = widget.textCursor()
            text_cursor.setPosition(min(cursor, len(widget.toPlainText())))
            widget.setTextCursor(text_cursor)
