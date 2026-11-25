# Workflow edge cases

Run `venv\Scripts\python.exe -m unittest tests.test_workflow_edge_cases -v`.

These regression cases were added after reproducing failures in the existing implementation:

`test_staged_pdf_search.py` replays Pompano NP8's `73-151-146-001` lookup
with a scanned drawing nested under Master File. It must publish the reference
before broad content searching, retain `Needs review`, and reuse the lookup on
repeat runs. Exact filenames across configured libraries precede supplier PDFs.
Found PDFs, including non-dimensional references, stay out of later normal
search layers and OCR queries. Repeat searches reuse their saved lookups, and
the standard search stops after Phil's and Master File even when an older saved
Engineering archive index contains another matching PDF.

`test_extraction_ownership_coverage.py` covers explicit and conflicting units,
fractional hole callouts, separate native/OCR counts, unreadable threads,
unconfirmed automatic owners across reruns, unloaded sibling DXFs, bookmarked
mounting sections, page-range edits/cancellation, and cache invalidation.
Reviewing PDF page selection never approves measurements or another report row.

`test_model_ocr_catalogue_speed.py` checks that readable catalogue pages crop OCR
to their image area while sparse pages and full-page scans retain full-page OCR.
It covers multiple images, rotation, all orientation retries, repeat lookup and
reuse of older full-page OCR cache entries without rerunning recognition.

`test_native_first_pdf_lookup.py` covers native-first ordering across PDFs,
live matches before slow OCR finishes, unresolved-only OCR, vendor aliases,
changed-file invalidation, cancellation, incomplete-export rejection, deep
scans across later folders, and reuse of completed OCR after a native lookup.

PDF coverage checks retain every qualified alternative in discovery and exports,
including non-dimensional review references and distinct page scopes in one PDF.
Report references remain within the configured-library scope; rejected,
wrong-model, project and downloaded references stay excluded.
Changed alternatives abort export without replacing the previous output.

`test_large_scan_responsiveness.py` exercises 100,000 queued progress updates,
latest-snapshot coalescing, preservation of individual results, bounded polling,
cancel acknowledgement, no redraws for nonmatches, and cache-filter equivalence
for escaped text and Unicode case expansion. These simulate large scans without
performing 100,000 NAS reads or OCR calls.

| Input or situation | Required behavior |
| --- | --- |
| Zero, negative, fractional, Boolean, or infinite quantities | Cannot erase or satisfy a requirement; report invalid evidence |
| Negative, nonfinite, Boolean, or overflowing measurement values | REVIEW, no numeric match |
| Unsupported units or angle/length unit conflicts | REVIEW |
| Missing/invalid thread text or quantity | Validation result, no callback crash |
| Hole-only requirements without a measurement comparison | REVIEW, no empty PASS |
| Enough verified matches plus an unrelated unverified duplicate | PASS remains possible |
| Part has a different cutout size plus a matching overall size | Overall size cannot replace the explicitly identified cutout |
| CUTOUT text without a uniquely associated dimension | Keep unresolved CUTOUT evidence visible for review |
| All requirements assigned to a passing part, with another unused part loaded | Unused part does not prevent the detail from completing |
| Duplicate PDF candidate IDs or malformed review decisions | Reject with a validation error |
| Same PDF measurement imported twice | Count its evidence once |
| Two distinct PDF measurements with the same value | Preserve both occurrences |

The suite includes parameterized inputs within tests. The existing real DXF/PDF workflow and unit tests run alongside it. This is a bounded regression suite, not a claim that every possible drawing or OCR error has been covered.

`test_outline_pdf_search.py` checks NP priority, printed outline callouts,
exclusion of equipment internals, retained unlinked NP labels, preserved BOM/PDF
choices, changed-outline rejection, two candidate PDFs per missing part, and
model-field OCR limited to two pages. Pompano retains its 63 canonical BOM rows
while selecting 11 outline part numbers, including the NP7 and NP8 switches.
`test_complete_pdf_search.py` also covers native identifiers in generic files,
legacy full-document cache compatibility, changed scan bytes, cancellation,
BOM/assembly mentions, and dimensions belonging to a different model.
OCR remains reference-only and cannot approve dimensions.

## Extraction, preview, and desktop failure cases

These cases are also exercised automatically by `pytest`:

| Input or situation | Required behavior |
| --- | --- |
| PDF extraction canceled before page 1, at page progress, or during an OCR tile | Raise `PdfExtractionCancelled`; do not return a partial page result |
| Corrupt page-cache JSON | Recompute that page and replace the unusable cache entry |
| Password-protected PDF | Stop with an actionable password error before extraction |
| Unsupported OCR mode, Boolean/noninteger DPI, or DPI outside 150–600 | Raise `ValueError` instead of a type error or starting extraction |
| Highlight box crosses a PDF page edge | Clip to the page and render the visible portion |
| Highlight has an invalid page or malformed box | Raise a clear `ValueError` |
| Panel source preview fails while a measurement row is selected | Report the preview failure in the app status instead of crashing the UI callback |
| Multi-page project part has no page selection or duplicate page numbers | Reject before creating the output folder |
| Project references a missing parts folder | Reject before creating output |

## PDF keyword and internal-number discovery

`test_keyword_pdf_search.py` covers these regressions:

| Input or situation | Required behavior |
| --- | --- |
| HMI BOM code without a manufacturer model | Find whole HMI filename tokens and device-name synonyms; show a reviewable lead |
| Ohmite, Kleinschmidt or HMI2 in a filename | Do not treat a substring as HMI |
| Internal number in a filename or ancestor part folder | Exact filenames rank first; folder matches require model review |
| Longer/different internal number or a W-number folder | Do not confuse identifiers or search the W internal number |
| Ground switch, capacitor bank, circuit breaker equipment | Shared broad words cannot suggest unrelated outlets, small capacitors or miniature breakers |
| Many keyword matches, manuals or a stronger model match | Show a few useful leads only when no stronger source exists; retain original indices and all results |
| Keyword/folder suggestion without a reviewed choice | Plausible mounting PDFs get separate numeric checks; comparison never automatically chooses a model/revision |
| Recursive roots, missing roots, overlapping roots, access denial or cancellation | Record folder coverage, deduplicate files, continue readable roots and report incomplete searches |
| Parsed HMI BOM through inventory persistence and the desktop tree | Keep its candidate, show the PDF and folder counts, and preserve search coverage |

## Numeric PASS for candidate mounting PDFs

`test_bom_measurement_pass.py` checks separate results for multiple family-only plate PDFs, complete 5.47 x 7.36 cutout matching, changed axes, unrelated overall dimensions, corrupted candidates, ambiguous/distant/rotated CUTOUT labels, unknown units, OCR and edited readings. Numeric PASS retains model/placement review and leaves original extraction verification flags unchanged. Matching PDFs appear in the default tree and selected rows show that PDF's evidence.

## Search audit and scattered supplier documents

`test_pdf_search_audit.py` verifies BOM type codes, supplier spelling/separators,
shared internal drawing numbers, automatic native PDF contents lookup, document-ID
filenames in mixed supplier libraries, and the distinction between targeted and
full content search. W-number lookup never uses the W identifier. Longer model
variants, unrelated type mentions and MCB pushbutton contacts cannot become
approved part identities. It also covers corrupt SQLite cache fallback, changed
PDFs during text extraction, blank/broken PDFs, flat-folder cancellation, retained
PDF choices after a root change, unlimited lookup candidates, and rejected UI
results when the BOM, folders or search mode changes during a search.

The live audit indexes both actual NAS roots and checks the complete 63-row
Pompano BOM using real PDF extraction and the actual Swing Panels DXF. The
packaged smoke workflow starts Find part PDFs through the normal GUI worker,
checks previously missed supplier sources, and requires both SEL Pompano plates
to show PASS / DETAIL A in the default tree. Source documents are not modified.

### Outline switch to BOM Location lookup

`test_switch_links.py` covers all seven Pompano switch tags, exact Location
matching with ranges and preserved zeros, rejected prefix/O-versus-zero matches,
incorrect material-to-BOM suggestions, missing PDFs, and multiple switch parts
at one Location. Model differences remain review issues after a link is reviewed.
Saved mappings survive the same-source tree refresh; clearing or manually
correcting one mapping preserves other devices and canonical BOM/PDF records.
Whole-outline click boxes follow recorded NP coordinates, PDF rotation, zoom,
and pan. Dragging does not select a label, and changed source PDFs reject links.

The default outline tree must also show switch parts and expanded PDF choices
under NP5/NP6/NP7/NP8/NP9/NP10/NP12 before any tag is confirmed. Paired device
tags stay review candidates and refer to a single canonical BOM row. Tests check
PDF-found counts independently of reviewed-PDF status, alternative BOM parts,
and suppression of a tag already reviewed under another nameplate. Release
checks assert this initial tree before exercising the separate tag selector.

The release smoke also opens the actual three switch PDFs, filters each of the
seven tags through the desktop tree, checks persisted review data in memory,
renders all seven clickable outline labels and exercises their selection callback.
It retains the normal NAS rescan and both SEL plate PASS / DETAIL A checks.
Switch PDFs containing only scanned images still require the scanned-PDF reader
for dimensions; locating them does not approve their model or mounting placement.

### Group comparison summaries

`test_bom_comparison_summary.py` checks a group's complete PDF result list,
multi-PDF parts, PASS versus failed versions, scans, unreadable PDFs, pending
sources, filtered devices, shared canonical BOM references, excluded parts,
Windows path aliases, older single-source results and hidden PDF suggestions.
Counter clicks use the clicked group despite an older selection. Summary PDF
double-clicks open the clicked file without approving a model. Streamed checks
refresh the open window; changing the DXF clears stale results, and replacing
the BOM cannot reuse another inventory's row indexes. The release workflow
opens actual NP7 and SEL summaries and checks every row against its source result.

### Manual Windows release checks

`test_bom_workflow.py` runs the four BOM steps through the real GUI workers using
independent drawing files and native word evidence in place of the OCR model.
It verifies one shared PDF search, matching and wrong dimensions, cross-view
navigation to the exact PDF, material differences surviving a measurement PASS,
unlinked material rows, repeated BOM part numbers, shared identity/type reviews,
save/load and project isolation, canceled/changed inputs, stale source content,
and preservation of the main Verification tab's files and results. Rerun cases
retain reviewed links on identical source evidence, discard cutout reviews for
changed panels, and keep manual part types across rescans and worker snapshots.

Path regressions run the full connected workflow with native Windows paths,
Browse-style forward slashes and mixed styles, including a zero-padded outline
page. They preserve the material report and shared outline tree while searching
only once. Outline reuse also checks that slash differences do not trigger OCR.
Changed-file and changed-input cases still reject stale results.

`test_useful_drawings.py` checks mounting/cutout/drilling/dimensional priorities,
elementary-diagram filtering, original candidate indices, explicit PDF selections,
revision ambiguity and retained historical checks. Strong model evidence remains
ahead of uncertain family leads, and all saved PASS/error results keep their counts.

`test_project_independence.py` also uses an independent project with a reordered,
shifted, rotated BOM, item 1042, N1005 on outline page 3, device S401, another
supplier and part number, and DETAIL Q's 8.13 by 4.27 inch cutout. Two mounting
PDFs must pass and a wrong height must not pass. Other cases cover table scale,
wrapped headings/rows, vendor/model columns, optional fields, alphanumeric item
IDs, unrecognized continuation pages, missing part cells, brand-only references,
equipment IDs without a T prefix, saved-project isolation and retained same-source
reviews when the outline parser version changes.

`test_bom_live_results.py` uses the real extractor options and worker with a blocked OCR reader to verify that native PASS rows appear before OCR completes, cancellation keeps finished checks, progress is above the tree, stale input results are ignored and global source errors discard streamed results. Release validation also runs the complete actual Pompano BOM through the packaged desktop's normal workers and checks both SEL plate tree rows.

`test_saved_bom_checks.py` covers cold/warm equality, changed PDF contents with
unchanged size/timestamp, new DXF contents reusing PDF dimensions, page/DPI/code
invalidation, current review identity, changed reviewed PDFs, corrupt/checksum/
swapped/unwritable caches, cancellation and changed sources during cache reads,
OCR failure retries, strongest mounting sources, complete retained candidates,
action reasons and grouped PDF selection/navigation across the four BOM steps.
The 1,351-result streaming case also checks all results inside a choice group.

`test_pdf_shortlist.py` checks byte-copy grouping versus distinct same-name files,
project-independent filename context, W manufacturer lookup, module/HMI conflicts,
supporting BOM/comment documents, original indices and complete inventories,
manual choices, stale computed hints, cancellation and limited default display.

PDF discovery regression cases also cover hidden saved selections in both views,
screen-size prose versus actual cutout annotations, installation manuals with
wiring titles and general-arrangement contents entries, and saved PDF replacement,
missing files, unreadable files, legacy evidence and identical size/timestamp changes.
`test_release_smoke.py` runs the three discovery steps through real workers and
checks visible/hidden PDF expectations, navigation and independent Verification.
`test_pdf_part_number_priority.py` covers exact part numbers ahead of generic
drawings, separator variations, native-text identity, folder and prefix exclusions,
saved shortlists, duplicate filenames, HMI selection, explicit choices and both views.
`test_part_reference_discovery.py` checks the ABB BA9S130 bulb case, exact vendor
and internal identifiers, native-text matches, prefix/folder exclusions, explicit
manual additions, project/unreadable filtering, reference labels, opening and loading.
The workflow smoke test also accepts references without claiming dimensional evidence.

Automated tests cannot verify Tk rendering or every bundled OCR runtime. Before distributing a new EXE, manually check:

1. Open the packaged app, load a panel and a representative DXF and reviewed-JSON part, then click rows in Matched, Review, Missing, and Panel Layout. Confirm source highlights are visible where source handles or PDF evidence coordinates exist.
2. Start extraction on multiple PDFs, abort during a scanned page, and confirm the abort control disables while stopping, the extract button resets when stopped, and extraction can be started again.
3. Confirm any report completed before abort remains readable, and check the packaged app starts on a clean Windows account without relying on the development virtual environment.

These are release checks, not yet automated GUI tests.

`test_optimization_regressions.py` compares the filename prefilter with the full
identifier-matching pass, including punctuation, complete model variants and
folder-only identities. Native LINE bounds are checked against ezdxf, including
thickness fallback. Navigation clears filters when following a selected material
row and avoids rebuilding the Parts table three times with default filters.
Project tag/detail imports cover repeated application, exact DETAIL A versus AA
highlights, unchanged source/BOM evidence, wrong revisions, missing labels,
duplicate tags, invalid JSON values and review-only placement status.
`test_drawing_catalogue.py` covers engineering CSV links outside search roots,
exact drawing-number aliases, model/project boundaries, pending imported
approvals, verified lookup reuse, explicit full-search fallback, changed bytes,
missing sources, transactional malformed/cancelled imports, atomic exports,
corrupt-store fallback, full inventory preservation, two-document presentation,
independent retrieval metrics and the actual Tk catalogue controls. Inventory
load tests verify stale approval/rejection state is removed after inspection.
These fixtures do not establish retrieval accuracy against a complete
engineering library; that needs independently confirmed part/PDF answers.

Report regression tests cover exact-model project tags, retained material rows,
database-only export, changed references and page-scoped scan-cache reuse without
new OCR. Component cases reject unrelated door switches and shaft patterns;
unitless and incomplete patterns remain review candidates without fit approval.

`test_workflow_speed_accuracy.py` and `test_mixed_pdf_ocr_speed.py` cover deferred
library discovery without false completed coverage, native-only OCR avoidance,
later scanned pages, misleading filenames, primary-model/supplier conflicts,
shared BOM/Verification OCR caches, mixed-page inference reduction, rotated
PDF coordinates, cancellation and full-page fallback for sparse/outlined content.
Workflow UI tests also check that report suggestions and coverage reach both
the BOM and material views while preserving reviewed selections.

`test_parts_report_layout.py` covers the four-column layout, retained part/model,
quantity and source data, clickable PDF page links, unapproved import metadata,
printed nameplate descriptions/pages, scoped tag display with complete embedded
outline data, and text remaining within the printable page bounds.

`test_report_found_references.py` covers green/red pilot-light PDFs found on
material or outline rows, normalized supplier spelling, PDF/ZIP deduplication,
selected pages, explicit review-only engineering links, unrelated/rejected
references, source image diagnostics, changed-file and cancellation safety,
and protection against overwriting an inherited reference PDF.

`test_outline_report_verification.py` covers retained NP labels, dimension pages
alongside model hints, preserved manual page ranges, explicit engineering-copy
import with hash/model/path validation, source-conflict and model-review states,
native values retained without automatic OCR of unconfirmed model references,
and supplied report/panel paths opening without new file dialogs.

`test_pdf_mounting_area.py` covers native and scanned mounting scopes, retained
hole quantities, all four PDF rotations, excluded native-text evidence, invalid
and out-of-page bounds, explicit page exclusions, source/model/area/unit/rule
cache separation, cancellation, saved-selection corruption and source changes,
shared PDFs with different part selections, and zoom/pan/reverse-drag selection.
Area selection must preserve source-conflict/model-review states and must not
approve physical fit or placement.
