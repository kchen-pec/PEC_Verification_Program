"""The project file: state plus undo/redo history, saved atomically."""

import json
import os
import tempfile
from pathlib import Path

KIND = "cli-anything-pec"
# shortcut: each step copies every extraction; store them once by hash if
# project files with many parts get slow.
HISTORY_LIMIT = 10


def empty_state():
    return {"panel": None, "parts": [], "results": None}


def _inputs_only(state):
    """History skips results: they are large and `compare` recreates them."""
    return dict(state, results=None)


class Session:
    def __init__(self, path, document):
        self.path = Path(path)
        self.document = document

    @property
    def state(self):
        return self.document["state"]

    @classmethod
    def new(cls, path, *, force=False):
        if Path(path).exists() and not force:
            raise ValueError(f"Project already exists: {path} (use --force)")
        if Path(path).exists():
            cls.open(path)  # --force replaces only our own project files.
        return cls(
            path,
            {"type": KIND, "state": empty_state(), "undo": [], "redo": []},
        )

    @classmethod
    def open(cls, path):
        try:
            document = json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ValueError(f"Project not found: {path}") from None
        if not isinstance(document, dict) or document.get("type") != KIND:
            raise ValueError(f"Not a cli-anything-pec project: {path}")
        return cls(path, document)

    def change(self, state):
        """Make `state` current, keeping the previous one for undo."""
        history = self.document["undo"] + [_inputs_only(self.state)]
        self.document.update(
            state=state, undo=history[-HISTORY_LIMIT:], redo=[]
        )

    def step(self, source, target):
        if not self.document[source]:
            raise ValueError(f"Nothing to {source}")
        self.document[target].append(_inputs_only(self.state))
        self.document["state"] = self.document[source].pop()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(
            dir=self.path.parent, suffix=".tmp"
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(self.document, stream, separators=(",", ":"))
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
