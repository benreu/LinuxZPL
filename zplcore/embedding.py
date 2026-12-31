"""
What a program that embeds the designer window hears about the label, and
the answers it may give in the window's place.

Either frontend's window takes one with set_document_handler(): a program
that keeps labels somewhere other than files - a database, say - learns when
one is opened, saved or edited, names it in the title bar, asks its own
question before unsaved work is lost, chooses which file a picture added to
the label comes from, keeps state of its own beside each undo entry, and
settles a label drawn for another resolution than the printer's.
Subclass DocumentHandler and override what is needed; every default leaves the window doing what the standalone
designer does, so a window with no handler and one with a bare
DocumentHandler behave alike.

The window calls each method at the point its docstring names. None of them
is given the window: a handler is made by the program that made the window,
which can hand it over then.
"""


class DocumentHandler:
    """Override any of these; the defaults change nothing."""

    def opened(self, filepath):
        """A label has just replaced the last one: File > New, a file loaded
        (by File > Open, Open Recent or load_zpl_file), or load_text. For New
        and load_text `filepath` is None - the label has no file. Called once
        the label is in place, its history started and its unsaved flag
        settled; the title is read again after it returns."""

    def saved(self, filepath):
        """The label has just been written to `filepath`, by File > Save,
        Save As or save_zpl_file. The title is read again after it returns."""

    def dirty_changed(self, dirty):
        """The window's unsaved_changes flag has just turned to `dirty`. Only
        a change of value is reported, not every edit."""

    def title(self):
        """The window's title, or None for the window's own: the file's name,
        or the program's. Asked after every load, save, New, recorded change,
        undo and redo, and whenever the unsaved flag changes."""
        return None

    def check_unsaved(self):
        """Asked before File > New, Open, Open Recent and closing the window,
        whether anything is unsaved or not: True to go on, False to stop
        there, or None for the window's own question (asked only when the
        label has unsaved changes)."""
        return None

    def image_chosen(self, path):
        """The file + Image or Replace Image is about to put in an image,
        as the person chose it: asked once everything is chosen - for a
        PDF, its page and what to keep of it too - just before the image is
        added or changed. Return the path to use instead (a copy in a folder
        every computer can reach, say), `path` itself, or None to add or
        change nothing.

        Never asked about a file an image can't draw. Another path given
        back is checked the same way, for the page chosen, and refused,
        saying why, if it can't be drawn. A saved label names the file of
        a JPEG or PNG (^FXDESIGNER_PATH) unless it is cropped, and never a
        PDF's, so a handler may leave PDFs alone (pdfpage.is_pdf)."""
        return path

    def resolution_differs(self, document_dpi, printer_dpi, assumed):
        """The label was drawn for `document_dpi` and the printer is set to
        `printer_dpi`: asked before the window's own question, when a label
        is loaded and when the printer's resolution changes. `assumed` is
        True when the label does not say, so `document_dpi` is a guess.
        Return

        - 'rescale' to keep the label's physical size,
        - 'keep' to leave its dots as they are, now the printer's,
        - 'handled' to have the window leave the document alone, resolution
          included: the program has settled it, perhaps by calling
          show_document() here with the one drawn for this printer,
        - None for the window's own question.

        Asked about a label with nothing on it too; there None rescales it
        without a question, so it stays the same size on paper."""
        return None

    # The undo history. Each `entry` is a zplcore.history.UndoEntry, the same
    # object whenever the window comes back to that state of the label.

    def recording(self, entry):
        """A change to the label is about to be recorded as `entry`. Its
        snapshot is taken after this returns, so whatever is done to the
        document here is part of it, and undone and redone with it. Not the
        place for show_document(): the entry is half made."""

    def restored(self, entry):
        """Undo or redo has just put the label back as `entry` left it. The
        title is read again after it returns."""

    def history_started(self, entry):
        """The history has started afresh, with the label as it stands as
        `entry`: File > New, or a label loaded, just before opened(). A
        handler set on a window already open finds that window's entry in
        window.history.current."""
