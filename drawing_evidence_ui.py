"""Asynchronous PDF evidence previews beside the part inventory."""

from pathlib import Path
from collections import OrderedDict
import json
import queue
import threading
from tkinter import ttk, BooleanVar, StringVar

from drawing_preview import ZoomablePreview
from input.pdf_dimensions import file_digest
from rendering.drawing import render_drawing_png
from input.pdf_open import reading_pdf


def render_evidence(entry, focus=True):
    """Verify the document is still the source used to build the evidence."""
    path = Path(entry["path"])
    if not path.is_file():
        raise ValueError(f"Source PDF is unavailable: {path}")
    if entry.get("sha256") and file_digest(path) != entry["sha256"]:
        raise ValueError(
            "Source PDF changed. Rebuild the tree before reviewing its coordinates."
        )
    return render_drawing_png(
        path,
        page_number=entry["page"],
        highlight_bbox=entry["bbox"],
        focus=focus,
        highlight_space=entry.get("coordinate_space", "unrotated"),
    )


def render_switch_overview(entry):
    """Whole displayed page with only evidence-backed switch labels selectable."""
    import math
    import pymupdf

    path = Path(entry["path"])
    if file_digest(path) != entry["sha256"]:
        raise ValueError(
            "Outline PDF changed. Organize parts again before selecting a switch."
        )
    with reading_pdf(path) as document:
        if document.needs_pass:
            raise ValueError("Outline PDF requires a password")
        if type(entry["page"]) is not int or not 1 <= entry["page"] <= len(
            document
        ):
            raise ValueError("Outline page is outside the PDF")
        page = document[entry["page"] - 1]
        markers = []
        for switch in entry["switch_choices"]:
            source = switch.get("source") or {}
            box = source.get("bbox") or {}
            if source.get("page") != entry["page"] or not all(
                isinstance(box.get(k), (int, float)) and math.isfinite(box[k])
                for k in ("x0", "y0", "x1", "y1")
            ):
                continue
            rect = pymupdf.Rect(*(box[k] for k in ("x0", "y0", "x1", "y1")))
            if source.get("coordinate_space", "display") == "unrotated":
                rect = rect * page.rotation_matrix
            rect &= page.rect
            if not rect.is_empty:
                markers.append(
                    {
                        "key": switch["np_tag"],
                        "bbox": [
                            rect.x0 / page.rect.width,
                            rect.y0 / page.rect.height,
                            rect.x1 / page.rect.width,
                            rect.y1 / page.rect.height,
                        ],
                    }
                )
        png = page.get_pixmap(
            matrix=pymupdf.Matrix(1.5, 1.5), alpha=False
        ).tobytes("png")
    if file_digest(path) != entry["sha256"]:
        raise ValueError("Outline changed while loading. Organize parts again.")
    return png, markers


class DrawingEvidencePane(ttk.Frame):
    """One worker, latest selection wins, all Tk work stays on the UI thread."""

    def __init__(self, parent):
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        ttk.Label(
            self, text="Drawing evidence — highlighted source locations"
        ).grid(row=0, column=0, sticky="w", pady=3)
        self.notebook = notebook = ttk.Notebook(self)
        notebook.grid(row=1, column=0, sticky="nsew")
        self.panes = {}
        self.jobs = queue.Queue(maxsize=1)
        self.results = queue.Queue()
        self.version = 0
        self.generation = {"version": 0}
        self.closed = threading.Event()
        self.on_switch = None
        for name in ("Outline", "Material list", "Part PDF"):
            frame = ttk.Frame(notebook, padding=4)
            frame.columnconfigure(0, weight=1)
            frame.rowconfigure(3, weight=1)
            notebook.add(frame, text=name)
            choice = ttk.Combobox(frame, state="readonly")
            choice.grid(row=0, column=0, sticky="ew")
            choice.bind(
                "<<ComboboxSelected>>", lambda event, n=name: self._request(n)
            )
            focus = BooleanVar(value=True)
            ttk.Checkbutton(
                frame,
                text="Focus evidence (uncheck for whole page)",
                variable=focus,
                command=lambda n=name: self._request(n),
            ).grid(row=1, column=0, sticky="w")
            status = StringVar()
            ttk.Label(frame, textvariable=status, wraplength=440).grid(
                row=2, column=0, sticky="ew"
            )
            preview = ZoomablePreview(frame)
            preview.grid(row=3, column=0, sticky="nsew")
            self.panes[name] = {
                "choice": choice,
                "focus": focus,
                "status": status,
                "preview": preview,
                "entries": [],
                "request": 0,
            }
        notebook.bind('<<NotebookTabChanged>>', lambda _: self._request())
        threading.Thread(
            target=self._worker,
            args=(self.jobs, self.results, self.closed, self.generation),
            daemon=True,
        ).start()
        self.bind("<Destroy>", self._destroyed, add="+")
        self._poll_id = self.after(60, self._poll)
        self.clear()

    def clear(self):
        self.version += 1
        self.generation["version"] = self.version
        self.on_switch = None
        for pane in self.panes.values():
            pane["entries"] = []
            pane["choice"].configure(values=[])
            pane["choice"].set("")
            pane["status"].set("")
            pane["preview"].set_message(
                "Select a part to review its drawing evidence."
            )

    def show_evidence(self, evidence):
        self.clear()
        for name, data in evidence.items():
            if name not in self.panes:
                continue
            pane = self.panes[name]
            pane["entries"] = data["entries"]
            pane["choice"].configure(
                values=[e["label"] for e in data["entries"]]
            )
            if data["entries"]:
                pane["choice"].current(0)
            else:
                pane["preview"].set_message(data["message"])
                pane["status"].set(data["message"])
        self._request()

    def show_measurements(self, result):
        from comparison.drawing_evidence import measurement_evidence
        pane = self.panes['Part PDF']
        pane['entries'] = measurement_evidence(result or {})
        pane['choice'].configure(values=[entry['label'] for entry in pane['entries']])
        if pane['entries']:
            pane['choice'].current(0)
        else:
            pane['preview'].set_message('No source-backed dimensions available. Run the comparison or review the PDF manually.')
        if self.notebook.index('current') == 2:
            self._request('Part PDF')

    def show_switches(self, outline, switches, on_select):
        self.clear()
        self.on_switch = on_select
        pane = self.panes["Outline"]
        pane["entries"] = [
            {
                **outline,
                "bbox": None,
                "switch_choices": switches,
                "label": "Click a blue switch label, or choose Outline switch above.",
            }
        ]
        pane["choice"].configure(values=[pane["entries"][0]["label"]])
        pane["choice"].current(0)
        self.notebook.select(0)
        self._request("Outline")

    def _request(self, name=None):
        names = [name] if name else [list(self.panes)[self.notebook.index('current')]]
        self.version += 1
        self.generation['version'] = self.version
        for n in names:
            pane = self.panes[n]
            pane["request"] += 1
            if pane["entries"]:
                pane["preview"].set_message("Loading drawing evidence…")
        # Hidden evidence is loaded when its tab is opened.
        tasks = []
        for n in names:
            pane = self.panes[n]
            index = pane["choice"].current()
            if 0 <= index < len(pane["entries"]):
                entry = pane["entries"][index]
                pane["status"].set(
                    f"Page {entry['page']} | {entry['path']}\n{entry['label']}"
                )
                tasks.append((n, pane["request"], entry, pane["focus"].get()))
        job = (self.version, tasks)
        try:
            self.jobs.get_nowait()
        except queue.Empty:
            pass
        self.jobs.put_nowait(job)

    @staticmethod
    def _worker(jobs, results, closed, generation):
        cache = OrderedDict()
        while not closed.is_set():
            try:
                version, tasks = jobs.get(timeout=0.2)
            except queue.Empty:
                continue
            for name, request, entry, focus in tasks:
                if closed.is_set() or version != generation["version"]:
                    break
                locations, markers, key = None, None, None
                try:
                    if entry.get('path'):
                        digest = file_digest(entry['path'])
                        if 'search_tags' in entry and not entry.get('sha256'):
                            entry = dict(entry, sha256=digest)
                        key = (json.dumps(entry, sort_keys=True), focus, digest)
                    if key is not None and key in cache:
                        png, markers, locations, error = cache[key]
                        cache.move_to_end(key)
                    else:
                        if 'search_tags' in entry:
                            from comparison.outline_locations import find_outline_locations
                            locations = find_outline_locations(
                                entry, cancelled=lambda: closed.is_set() or version != generation['version']
                            )
                            if not locations:
                                raise ValueError('No reliable printed tag found for this part on the outline pages. Check the selected outline drawing/page; location remains unresolved.')
                            entry = locations[0]
                        if closed.is_set() or version != generation['version']:
                            break
                        if "switch_choices" in entry:
                            png, markers = render_switch_overview(entry)
                        else:
                            png = render_evidence(entry, focus)
                        error = None
                except Exception as exc:
                    png, markers, error = None, None, str(exc)
                if (key is not None and version == generation['version'] and not closed.is_set()
                    and (error is None or locations == [])):
                    cache[key] = (png, markers, locations, error)
                    if len(cache) > 8:
                        cache.popitem(last=False)
                result = (version, name, request, png, error)
                if locations is not None:
                    results.put(result + (None, locations))
                    continue
                results.put(
                    result + (markers,) if markers is not None else result
                )

    def _accept_result(self, result):
        version, name, request, png, error = result[:5]
        pane = self.panes[name]
        if version != self.version or request != pane["request"]:
            return False
        if error:
            pane["preview"].set_message(error)
            pane["status"].set(error)
        else:
            if len(result) > 6 and result[6]:
                pane['entries'] = result[6]
                pane['choice'].configure(values=[entry['label'] for entry in result[6]])
                pane['choice'].current(0)
                entry = result[6][0]
                pane['status'].set(f"Page {entry['page']} | {entry['path']}\n{entry['label']}")
            pane["preview"].show_png(png)
            if len(result) > 5 and result[5] is not None:
                pane["preview"].set_hotspots(result[5], self.on_switch)
        return True

    def _poll(self):
        while True:
            try:
                self._accept_result(self.results.get_nowait())
            except queue.Empty:
                break
        if not self.closed.is_set():
            self._poll_id = self.after(60, self._poll)

    def _destroyed(self, event):
        if event.widget is self:
            self.closed.set()
            self.after_cancel(self._poll_id)
