---
type: object
cluster: part-pdfs
universe: live
status: verified
entity: input/pdf_folder_index.py
description: The saved list of PDF paths in the library folders, and the saved text of those PDFs
---

# Folder index

The list of every PDF path under the search folders, saved so the network drive is not walked each time.

## Why this shape

Walking the shared drive is slow, so the list has no expiry: only a refresh finds new files. It holds paths only. File contents are always hashed again, because a replaced PDF must be noticed (see "Decisions already made" in `CLAUDE.md`).

## Shape

- One JSON per set of folders: `version`, `roots`, `created`, `paths`, `coverage`.
- Saved only if every folder was read with no error. A failed refresh leaves no old list behind.
- `staged_search_folders` splits the default Engineering folder into two libraries searched in order, then any others.
- Beside it, `bom-pdf-text.sqlite` keeps the text of each PDF. It is a separate store with its own rules (`_open_text_cache`).
- `app_cache_root` here is the base folder for every cache in the app.

Citations: `input/pdf_folder_index.py:indexed_pdfs`, `input/pdf_folder_index.py:write_snapshot`, `input/pdf_folder_index.py:app_cache_root`, `input/search_folders.py:staged_search_folders`, `input/pdf_search.py:_open_text_cache`

## Connected to

- **owned-by:** a set of search folders
- **joins:** [PDF candidate](pdf-candidate.md); [part lookup](part-lookup.md), whose generation comes from this list
- **looks-like-but-is-not:** a [part lookup](part-lookup.md) (`PartPdfIndex`), which stores answers per part, not a list of files

## If you change this

- **Hits:** the All Parts search and the BOM project build; [part lookups](part-lookup.md), which are ignored when the paths change; moving `app_cache_root` moves every cache and the saved reviews
- **Does not hit:** part drawings a person adds by hand; verdict rules

## Surfaces

| Surface | Role |
|---|---|
| **PDF search folders** button | chooses the folders |
| `%LOCALAPPDATA%\PanelPartVerification\folder-index` | saved lists |

## See

- Source: `input/pdf_folder_index.py`, `input/search_folders.py`
