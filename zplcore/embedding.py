"""
What a program that embeds the designer window hears about the label, and
the two answers it may give in the window's place.

Either frontend's window takes one with set_document_handler(): a program
that keeps labels somewhere other than files - a database, say - learns when
one is opened, saved or edited, names it in the title bar, and asks its own
question before unsaved work is lost. Subclass DocumentHandler and override
what is needed; every default leaves the window doing what the standalone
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
