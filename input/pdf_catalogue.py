"""Filename metadata shared across BOM rows during one complete search."""

from bisect import bisect_right
from pathlib import Path
import re
from typing import NamedTuple


def check_search_cancel(cancel):
    if cancel is not None and cancel.is_set():
        from input.pdf_dimensions import PdfExtractionCancelled

        raise PdfExtractionCancelled("PDF search canceled")


class PdfRecord(NamedTuple):
    path: Path
    text: str
    name: str
    folder: Path
    folder_text: str
    compact_name: str


class PdfCatalogue:
    """Parse paths once; share folder metadata without reading any PDF."""

    def __init__(self, paths, *, cancel=None):
        self.records = []
        self.candidate_matches = {}
        self._search_index = None
        folders = {}
        for index, path in enumerate(paths):
            if index % 256 == 0:
                check_search_cancel(cancel)
            path = path if isinstance(path, Path) else Path(path)
            parent = path.parent
            metadata = folders.get(parent)
            if metadata is None:
                metadata = folders[parent] = (parent, str(parent).upper())
            folder, folder_text = metadata
            name = path.stem.upper()
            self.records.append(
                PdfRecord(
                    path, str(path), name, folder, folder_text,
                    re.sub(r'[^A-Z0-9]', '', name),
                )
            )
        check_search_cancel(cancel)

    def matching_records(self, name_keys, folder_pattern, *, cancel=None):
        """Filter in one text scan; callers still prove matches with their rules."""
        check_search_cancel(cancel)
        if self._search_index is None:
            names, starts, folders = [], [], {}
            offset = 0
            for index, record in enumerate(self.records):
                if index % 256 == 0:
                    check_search_cancel(cancel)
                starts.append(offset)
                names.append(record.compact_name)
                offset += len(record.compact_name) + 1
                folders.setdefault(record.folder_text, []).append(index)
            self._search_index = ('\n'.join(names), starts, folders)
        names, starts, folders = self._search_index
        selected = set()
        if name_keys:
            pattern = re.compile('|'.join(map(re.escape, name_keys)))
            for index, match in enumerate(pattern.finditer(names)):
                if index % 256 == 0:
                    check_search_cancel(cancel)
                selected.add(bisect_right(starts, match.start()) - 1)
        if folder_pattern:
            for index, (folder, positions) in enumerate(folders.items()):
                if index % 256 == 0:
                    check_search_cancel(cancel)
                if folder_pattern.search(folder):
                    selected.update(positions)
        check_search_cancel(cancel)
        return [self.records[index] for index in sorted(selected)]

    def __iter__(self):
        return (record.path for record in self.records)

    def __len__(self):
        return len(self.records)
