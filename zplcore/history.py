"""
The undo history of one label: the state it is in now, and those undo and
redo go to. Both windows keep one (window.history), and a program embedding
the window may build one for each of its own documents, to hand over with
show_document().
"""

UNDO_LIMIT = 50


class UndoEntry:
    """One state of the label, as undo and redo go back to it.

    `snapshot` is what Document.snapshot() gave. An entry equals only itself,
    and is the same object each time undo or redo comes to it, so a program
    can keep state of its own beside it: in a weakref.WeakKeyDictionary, that
    state goes when the history lets go of the entry.
    """

    def __init__(self, snapshot=None):
        self.snapshot = snapshot


class History:
    """`current` is the entry the label stands at; `undo` and `redo` list the
    entries either side of it, the next one to go to last."""

    def __init__(self, snapshot, undo=(), redo=(), limit=UNDO_LIMIT):
        """`snapshot` is the label as it stands, or an UndoEntry holding it."""
        self.current = (snapshot if isinstance(snapshot, UndoEntry)
                        else UndoEntry(snapshot))
        self.limit = limit
        self.undo = list(undo)[-limit:]
        self.redo = list(redo)

    def record(self, entry):
        """Make `entry` the current one. What was undone can't be redone."""
        self.undo.append(self.current)
        del self.undo[:-self.limit]
        self.redo.clear()
        self.current = entry

    def step_back(self):
        """The entry undo goes to, now the current one; None if there is none."""
        if not self.undo:
            return None
        self.redo.append(self.current)
        self.current = self.undo.pop()
        return self.current

    def step_forward(self):
        """The entry redo goes to, now the current one; None if there is none."""
        if not self.redo:
            return None
        self.undo.append(self.current)
        self.current = self.redo.pop()
        return self.current
