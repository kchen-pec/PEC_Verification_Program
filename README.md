# Panel dimension validation

This project extracts PDF drawing evidence and compares reviewed part dimensions
with individual panel components through the bill of materials (BOM).
Wiring diagrams and electrical connectivity checks are out of scope for now.

## Run the desktop application

The native Windows interface accepts one panel DXF and multiple part DXF/PDF files,
runs the existing extractors and subset comparison, and shows PASS/FAIL/REVIEW,
matched, missing, and additional requirements. It also renders each panel detail
beside the corresponding part drawing.

The desktop app compares cutouts and diameters by default. When a detail has
explicitly labeled cutouts, additional diameters stay outside that check unless
explicitly assigned to a part; they remain visible in Panel Layout. Spacing is compared
only when panel and part measurements have the same feature label, such as
`mounting-hole spacing` (case and punctuation are normalized). A matching number
without a corresponding spacing label is not sufficient. Other spacing/offsets
appear automatically in **Panel Layout**.

The desktop app uses displayed-value comparison: a part and its detail show
**PASS** once every comparable required value, repeated occurrence, and thread
quantity is matched. A detail shows **MISSING** when none of its comparable
requirements match across all loaded part files, and **REVIEW** when some match
but requirements remain unsatisfied. The heading includes matches from files
filtered out of the visible part list; each part row shows its own result.
Possible PDF matches awaiting approval do not count as matched measurements.
Empty or invalid requirements still require review. Additional part values do
not prevent PASS. Extraction,
geometry, coverage, and ownership review notes remain visible separately, so a
value-match PASS is not confirmation that all drawing evidence is verified.
Pending PDF candidates do not count as matches until approved. Empty requirements
or malformed comparison entries cannot produce PASS. When requirements are
assigned to multiple parts, every participating part must satisfy its assigned
scope; without assignments, one part must satisfy the whole detail. The CLI's
default verified comparison retains its stricter review rules.

Select a detail heading to see **Matched — all parts**, a combined list of
matched measurements and threads from every loaded part file for that detail.
Each row shows its source part/file and the count in that source. Alternative
matches from different files remain separate rows; their counts are not added
together. Select a part underneath the detail to inspect its drawing and its
**Missing**, **Pending Review**, **Additional**, and **Review** tabs. These tabs
are labeled **selected part**; the Matched list continues to show all parts.
Saved comparison reports include the combined lists under `detail_matches`.
Part rows marked **MISSING** are hidden within each detail, leaving the matching
and partially matching parts visible. A detail with no matching parts remains
visible with its MISSING status. Hidden comparisons remain in saved reports and
are still available when assigning components.

Exact numeric and thread matches are automatically assigned to their source
part after comparison. Unique matches are assigned first. If multiple files can
satisfy a requirement, the app prefers a part already established by another
match, then the part covering the most requirements. Source occurrences are
never reused to satisfy duplicate requirements. Possible PDF matches awaiting
review, incomplete evidence, and unsupported callouts remain unassigned.

Use **Assign Detail Components** to review or correct the automatic choices and
to separate part dimensions from panel design dimensions. Assign a mounting-hole
or cutout requirement to its source part, and choose **Panel layout / spacing**
for spacing and offsets you define in the panel design. Unassigned cutouts stay
in the part comparison; unassigned diameters also stay unless the detail has
explicitly labeled cutouts. Spacing without corresponding reference labels
remains in Panel Layout.

For example, assign a detail's 0.88-inch mounting-hole requirement to the
correct pilot-light reference and keep panel-designed offsets in **Panel layout / spacing**. The results
then show **Part compatibility: PASS** when the hole requirement matches, with
**Panel layout: REVIEW** in a separate column. The **Panel Layout — detail** tab
preserves the layout dimensions, units, quantities, and source handles for review
against your own design specification. Classifying spacing does not approve it.
A detail containing only layout requirements has no applicable part check.
Saved component reports include `part_compatibility`, `panel_layout`, and an
`overall_status` that remains REVIEW while layout requirements need review.

**Manual Correction** lets you select a panel or part measurement, edit its
value, unit, type, quantity, and feature label, and explicitly confirm the source
with a reason. Comparisons recalculate immediately. Original evidence and the
before/after values remain in `manual_corrections` in saved reports. Corrections
remain active during this session when the underlying source files are unchanged;
the original drawings and review files are not rewritten.

Automatically assigned numeric matches are association-confirmed by the selected
best-fit source. Review ambiguous choices in **Assign Detail Components** and
correct them when necessary. Assignments survive rerunning the same inputs during
a session when the panel and loaded part files are unchanged.

PDF extraction now reads both vertical text orientations and recognizes explicit
millimeter/parenthesized-inch conventions. Missing tolerance glyphs remain flagged.
In PDF review, changes to a readable number or established unit, or simultaneous
changes to an unknown unit and dimension type, require a source-confirmation
checkbox and explanation before counting as approved matches. The original
annotation is shown alongside the correction. Existing approvals in older review
files are honored, with source conflicts retained as review notes. Newly generated
reviews explicitly record the source-confirmation requirement. Shared units can be
selected for otherwise unspecified values. Re-extract PDFs to use the improved
OCR/parser; existing extraction fingerprints and old evidence are preserved.

Install dependencies once, then double-click `run_desktop_app.bat` or launch it
from PowerShell:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe desktop_app.py
```

### Download a Windows package

The project builds a portable Windows ZIP with GitHub Actions. Open the
repository's **Actions** tab and run **Windows package** to create a temporary
downloadable artifact. To publish a version under **Releases**, push a version
tag:

```powershell
git tag v0.1.0
git push origin v0.1.0
```

Download the ZIP from the release, extract it, and run
`PanelPartVerification.exe`. The first PDF OCR run needs internet access so
PaddleOCR can download its recognition models. The ZIP includes the application
and Python dependencies; it does not include your drawings or project data.

To build the same package locally on 64-bit Windows with Python 3.11 and an
internet connection:

```powershell
python -m pip install -r packaging/requirements.txt
pyinstaller --noconfirm --clean --onedir --windowed --name PanelPartVerification `
  --collect-data paddlex --collect-binaries paddle --collect-all paddleocr `
  --copy-metadata paddleocr --copy-metadata paddlex `
  --copy-metadata imagesize --copy-metadata opencv-contrib-python `
  --copy-metadata pyclipper --copy-metadata pypdfium2 `
  --copy-metadata python-bidi --copy-metadata shapely desktop_app.py
Compress-Archive -Path dist/PanelPartVerification -DestinationPath PanelPartVerification-Windows-x64.zip
```

## Prepare a drawing project

Create a project configuration such as `project.json`; paths are relative to the
configuration file:

```json
{
  "parts_dir": "parts",
  "bom": {"pdf": "drawings/bom.pdf", "pages": [1]},
  "panel": {"pdf": "drawings/panel.pdf", "pages": [1, 2, 3]},
  "layout": {"pdf": "drawings/layout.pdf", "pages": [12]},
  "part_pages": {
    "multipage-catalog.pdf": [25, 54]
  }
}
```

Then run from this folder in PowerShell:

```powershell
.\venv\Scripts\python.exe main.py prepare project.json --output-dir artifacts/project
```

The `layout` entry is optional. PDFs in `parts_dir` are included automatically;
single-page PDFs are selected automatically, while multi-page PDFs need an
explicit `part_pages` entry. Page numbers are PDF page numbers, and unselected
pages are never passed to OCR.

Output is `extraction_candidates.json`, with native text or OCR text, coordinates,
dimension candidates, and source pages. Scanned pages use the existing PaddleOCR
engine. `--native-only` skips OCR and flags empty pages for review. Native text can
omit embedded image text; it is not proof of complete dimension coverage.
Choose a new output directory for each run; existing results are not overwritten.

## Extract a native CAD drawing

Export a DWG drawing to DXF in the source CAD application, preferably preserving
model space, paper-space layouts, blocks, attributes, dimensions, layers, and the
drawing units. DWG is not read directly. Then run:

```powershell
.\venv\Scripts\python.exe main.py cad-extract path\to\panel.dxf --output artifacts\panel-cad.json
```

The JSON contains native `DIMENSION`, `INSERT`, text, circle, arc, line, point,
and polyline data. It also includes non-anonymous block definitions, block
attributes such as device tags or part numbers, layouts, layers, insertion
coordinates, rotations, scales, entity handles, units, and DXF audit results.
Unsupported entities are listed under `other_entities` with their provenance.

CAD dimensions and component blocks remain `REVIEW` candidates until their units,
identities, feature meanings, and BOM associations are confirmed. A unitless DXF
is explicitly flagged. Existing output files are not overwritten. Dynamic blocks
and undocumented DWG-specific objects may not survive a third-party conversion;
compare the exported DXF visually with the source drawing.

The top-level `measurements` list uses the comparison-oriented shape: `category`,
`feature`, numeric `value`, `unit`, `quantity`, `detail`, `verified`, and a DXF
`source` containing the file, layout, layer, entity type, and handle. Native
`DIMENSION` values appear automatically, but their semantic fields are null and
`verified` is false until reviewed.

To assign semantic meaning, copy `examples/dxf_measurement_map.json`, replace its
example handle with a handle from the first extraction, and rerun:

```powershell
.\venv\Scripts\python.exe main.py cad-extract path\to\panel.dxf --measurement-map path\to\measurement-map.json --output artifacts\panel-reviewed-cad.json
```

For a `DIMENSION`, set `value_from` to `measurement`. For a `CIRCLE`, use
`diameter` or `radius`. The map supplies category, feature, quantity, detail, and
the explicit review decision. Supported categories are `mounting_hole_diameter`,
`hole_spacing`, `cutout_dimension`, and `part_dimension`. Missing or duplicate
handles, unsupported value sources, and verified measurements from unitless
drawings are rejected instead of silently producing misleading data.

CAD extraction also emits four manufacturing-evidence buckets: `dimensions`,
`hole_callouts`, `thread_callouts`, and `unresolved_dimensions`. Ordinate
dimensions (DXF type 6) are calculated from `defpoint` and `defpoint2`; DIMTYPE
bit 64 selects the X axis and its absence selects Y. The displayed text is read
from the dimension geometry block and retained beside the calculated value. A
dimension is marked verified only when drawing units are known and the displayed
and calculated values agree at the displayed precision. TEXT/MTEXT diameter,
radius, hole-count, UNC-thread, TYP, and PLCS callouts are preserved as structured
requirements. Any dimension that cannot be calculated remains in
`unresolved_dimensions` with its handle and definition points.

The separate `grouping` layer detects `MK.*`, `MACHINING *`, and `DETAIL *`
view labels, forms geometry-backed candidate regions, and assigns dimensions by
the proportion of their definition points inside each region. Assignments below
0.5 confidence or within 0.15 of another candidate remain `REVIEW`. Auxiliary
machining/detail views are intentionally not attached to an MK part without a
reviewed relationship, preventing an uncertain association from producing a
false pass. Results appear in `drawing_views`, `parts`, and each dimension's
`view`, `part_instance`, and `assignment` fields.

For the simplified panel-to-part workflow, use `detail-extract`. It emits only
labelled DETAIL regions and the measurements/callouts assigned to each region;
whole-panel, MK, and MACHINING evidence is omitted from this focused file:

```powershell
.\venv\Scripts\python.exe main.py detail-extract path\to\panel.dxf --output artifacts\panel-details.json
```

Each focused measurement includes a stable `feature` field, initially `null`,
for later classification as width, height, spacing, or offset. Equal values are
not deduplicated: separate DXF handles remain separate requirements so comparison
can use multiset semantics.

Focused extraction validates displayed values before comparison. Malformed DXF
diameter escapes and count-only text are not treated as dimensions. Suspicious,
unverified, and unresolved items are kept in separate review buckets and force
`REVIEW`; they are never allowed to create a confident `FAIL`.

Each detail stores separate `extraction_region` and `screenshot_region` boxes.
Ownership uses the larger extraction region. Desktop previews use a tighter box
built from assigned dimension definition points, callout anchors, the DETAIL
label (including reserved text width), and a 0.5 drawing-unit margin. A 25-unit
display radius rejects distant sheet dimensions without dropping larger local
cutout dimensions. When a part DXF contains the same detail label, the desktop
application displays that detail crop instead of shrinking the entire sheet.
The project drawing convention places each `DETAIL X` label below its diagram;
the label therefore acts as the screenshot's lower boundary. Dimensions below
that boundary are moved to review rather than compared under the wrong detail.

Screenshot generation is hybrid: DXF remains the source of truth for labels,
coordinates, dimensions, and callouts; OpenCV examines only the rendered pixels
and trims remaining whitespace around visible ink. OCR/CV output never supplies
an engineering measurement or affects PASS/FAIL.

Extract one known part drawing into the same normalized schema, then manually
compare it with a named panel detail:

```powershell
.\venv\Scripts\python.exe main.py part-extract path\to\part.dxf --part-number ABC-123 --output artifacts\part.json
.\venv\Scripts\python.exe main.py detail-compare artifacts\panel-details.json artifacts\part.json --output artifacts\comparison.json
```

The default compares the part against every detail and reports all exact
matches. Use `--detail "DETAIL A"` to restrict a debugging run to one detail;
`--details` is accepted as an explicit all-details flag.

`part-extract` also accepts PDF files, but OCR measurements are placed in
`unresolved_dimensions` and require review before comparison can PASS. The
comparison uses three-decimal measurement multisets, preserving duplicates, and
compares normalized thread specifications and quantities separately. Panel
requirements use subset semantics: every required occurrence must exist in the
part, while additional part measurements are reported but do not cause failure.

## Review and compare

General automatic BOM row reconstruction and drawing-detail-to-component discovery
are not implemented. Reviewed bindings now connect known details to devices and
scoped BOM entries, including the page-12 Pompano mapping below.
The current dimension parser also cannot
reliably separate dual units, identify every dimension, or associate all labels
with geometry. Candidates therefore have no assumed unit or approved feature.

Create reviewed input using `examples/reviewed_measurements.json` as the format.
That example is synthetic, not Pompano data. Each input includes:

- `bom`: item number, exact part number, quantity, source, mechanical `in_scope`
  decision, and `verified`. Give excluded entries an `exclusion_reason`.
- `parts`: reference measurements keyed by part number. Set `coverage_confirmed`
  only after enumerating all applicable mounting-hole diameters, hole spacings,
  cutout dimensions, and overall part dimensions.
- `components`: a unique instance ID for each physical placement, BOM item number,
  `mapping_verified`, and the measurements from that instance's panel detail.
- `bom_coverage_confirmed`: true only after checking BOM completeness and which
  entries belong to the mechanical check. Quantities count physical instances
  across the supplied panels; drawing views of the same instance are not extras.

Measurement categories are `mounting_hole_diameter`, `hole_spacing`,
`cutout_dimension`, and `part_dimension`. Give corresponding physical features
the same `feature` name, e.g. `hole_1`, `hole_1_to_hole_2_horizontal`, or
`cutout_width`. Do not match dimensions just because their numbers are equal.
Repeated holes need distinct feature names. Measurements require `source.pdf`,
1-based `source.page`, explicit units (`inch` or `mm`), and `verified: true`.
The verification flags record upstream review; the comparator does not itself
prove that the source drawing matches the supplied data.

Use strings for exact values: `".88"`, `"3/16"`, `"1-3/16"`. Float inputs are
rejected for comparison because they may already have lost precision. If a
drawing gives both metric and inch values, choose and document the authoritative
value rather than silently substituting a rounded alternate. Under the requested
zero-tolerance rule, 22.3 mm and 0.88 inch differ and produce FAIL.

```powershell
.\venv\Scripts\python.exe main.py compare examples/reviewed_measurements.json --output artifacts/example-report.json
```

Reports contain per-component and per-feature statuses, original values and
sources, and exact normalized millimeter values/differences. Rational strings
(such as `"127/10"`) preserve exactness. A confirmed inequality is FAIL. Missing,
unverified, duplicate, or ambiguous data is REVIEW. PASS requires all mapped
features to match and coverage to be confirmed. A FAIL takes precedence over
REVIEW, but unresolved checks remain visible. Missing instances prevent the
overall report from passing, even when supplied instances pass.

## Link the supplied Pompano data

The join now uses `(bom_scope, panel_mark, item_number)`. A missing `bom_scope`
defaults to `panel` for compatibility. A panel mark can also be read from an
existing `MK.001/detail-A` instance ID. Null item numbers stay null and are never
looked up as the string `"None"`. No cross-panel fallback is used.

`examples/pompano_layout_bindings.json` records the reviewed association between
MK.001 details and the page-12 front elevation. NP labels identify nameplates;
their descriptions locate the actual device row in the page-1 materials BOM.
For example, Detail A -> NP1 -> annunciator 30-T018P8 -> SEL reference. Materials
rows use `bom_scope: "materials"`, separate from the fabrication parts list.
The binding file expands shared details into physical instances, so Detail D can
serve several different switch part numbers without pretending they are one part.

`parts/reference_catalog.json` supplies sourced dimensions for Electroswitch
74201E 011B-2X9, ABB MPMP4-10R, and the c3 30 mm mounting sheet. c3 model identity
remains unverified; it is a generic family sheet. ABB's page-12 device is
door-mounted and is not forced onto a swing-panel cutout. Reference coverage
remains incomplete where overall envelopes/applicable optional features are absent.
Declared part-number aliases link manufacturer identifiers to drawing numbers;
conflicting aliases produce REVIEW.

```powershell
.\venv\Scripts\python.exe main.py link examples/reviewed_measurements.json --catalog parts/reference_catalog.json --bindings examples/pompano_layout_bindings.json --output artifacts/pompano-linked-input.json
.\venv\Scripts\python.exe main.py compare artifacts/pompano-linked-input.json --output artifacts/pompano-comparison-report.json
```

Those output files have already been generated in this workspace. For another
run choose new output filenames. Your original reviewed input is preserved.
The populated input retains unexpanded details and the original expanded
templates for traceability. Unknown features and missing PDFs are not filled
using panel-side measurements. `reference_parts_needed` in the report lists
resolved device part numbers whose reference data is still missing.

The current reviewed bindings cover 12 MK.001 placements: NP1–NP10, NP12, and GFR.
MK.002/003 layout associations, ancillary pilot-light/nameplate features, and
remaining hardware remain REVIEW. NP10 and NP12 use the supplied 011B-2X9
reference. Their Detail D nominal shaft holes are 0.44 inch versus 0.88 inch in
the part drawing; mounting holes are 0.22 inch versus 0.221 inch. Under the
requested exact rule these are FAIL even though other checks remain incomplete.

To extend mappings, add a sourced material BOM row and a `layout_instances` entry
with a `template_instance_id`, unique `instance_id`, and `layout_source`. Add a
binding keyed by that instance with `bom`, `source`, `verified`, and optional
`feature_map` entries of the form `{"from": {"category": "...", "feature": "..."},
"to": {"category": "...", "feature": "..."}}`. Selectors must be unique; values
are never used to guess identity. Grouped-hole `quantity` is also compared.

## Code layout and checks

`parsing/`, `ocr/`, `pdf/`, and `detection/` handle extraction; `pipeline/` handles
workflows; `comparison/` handles exact checks. `test.py` retains legacy imports
and the single-PDF command. `python main.py drawing.pdf` also retains the old
extractor; its legacy JSON unit field assumes inches and must not be treated as
reviewed comparison input.

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
```


DETAIL crops use geometry-first bounding-box connected components in each layout. LINE, ARC, CIRCLE, POLYLINE, LWPOLYLINE, SPLINE, and ELLIPSE define the geometry; native bounds include arc sweeps and polyline bulges. Dimensions, leaders, and text attach afterward and cannot join separate geometry components. The current connection tolerance is 0.75 drawing units.

Labels are matched without a preferred direction. Duplicate names on separate regions receive suffixed output keys; `region_id`, `candidate_labels`, and `label_sources` preserve identity. Regions with multiple labels use a neutral REGION key and REVIEW status, with no selected `label_source`. Missing geometry and ambiguous ownership also require review. Connected or exploded drafting geometry can still merge views or leave detached annotation fragments; REVIEW output is not confirmation of an accurate individual detail crop.


## Multipage PDF dimension extraction

Use **Extract PDF Dimensions** in the desktop app to process a PDF without needing
an accompanying panel DXF. Choose an output parent folder; the app creates a new
report folder and opens its `index.html`. All PDF pages are processed by default.
Select a page or search an annotation, click a candidate to inspect its enlarged
source crop and page highlight, then accept, correct, or reject it. Isolated
integers are hidden initially because they can be counts or page numbers; enable
that filter to review them. **Reject shown candidates** affects the current filter.

Accepted entries require a unit and a feature/applicability description. Quantities,
values, categories, and thread specifications can be corrected. Download the review
JSON, then select that `review-decisions.json` through **Add Part Drawings**. The app
finds the corresponding `extraction.json`, or asks you to select it when necessary,
and applies the reviewed evidence in memory.
Only confirm coverage after checking every selected page for missing annotations
and confirming that the accepted dimensions belong to the requested part, especially
in catalogs containing multiple products. Pending candidates prevent coverage confirmation.

CLI equivalent:

```powershell
.\venv\Scripts\python.exe main.py part-extract "part.pdf" --part-number ABC-123 --pages all --ocr auto --output artifacts\part-pdf.json --review-dir artifacts\part-pdf-review
.\venv\Scripts\python.exe main.py pdf-review artifacts\part-pdf-review\extraction.json --decisions review-decisions.json --output artifacts\part-reviewed.json
```

`--pages 25,54` or `--pages 1-3,8` limits a large catalog to specific 1-based PDF
pages. `--ocr never` is a fast native-text pass and records pages that still need
OCR. `--ocr always` also checks pages with apparently complete native text. The
default `auto` mode uses OCR for substantial embedded images, sparse/unreadable
text, and pages without parseable native annotations. Outlined lettering can still
escape those heuristics; use `always` when source coverage is uncertain.

Native text is preferred. OCR uses overlapping 1800-pixel tiles at 300 DPI and three
orientations, keeping page raster memory bounded. `--dpi` accepts 150?600. Completed
pages are cached under `artifacts/pdf-cache` (`--cache-dir` overrides it); cache keys
include the PDF SHA-256, parser version, mode, and DPI. Failed or incomplete pages
are retried. Model initialization is lazy and reused within each document. Scanned
catalogs take longer than native-text catalogs; OCR model failures preserve native
evidence and page-level errors instead of discarding the document.

The parser preserves fractions, diameter/radius, quantities, basic threads,
symmetric/asymmetric tolerances, and bracketed alternate values. Complex annotations
remain unresolved rather than becoming guessed numbers. Repeated dimensions at
different positions remain separate; overlapping duplicate observations are merged,
and conflicting readings stay visible. Coordinates are unrotated PDF points, matching
[PyMuPDF's coordinate convention](https://pymupdf.readthedocs.io/en/latest/page.html).
Source geometry is never scaled into an engineering dimension. Drawing text is data,
not an instruction source.

OCR confidence is a transcription score, not a measured accuracy percentage. Native
text can also have missing glyphs. Values remain unverified until explicitly reviewed;
unknown units are never assumed to be inches. Incomplete PDF references force REVIEW
in comparison. Reviewed nominal lengths are converted exactly between inches, mm,
and cm; no rounding tolerance is added. Tolerances and alternate-unit evidence are
retained for inspection, but the existing comparison checks nominal values and does
not validate tolerance stacks or fits. PDF matches never claim CAD geometry verification.

Review files are tied to the exact extracted evidence, selected pages, part number,
and PDF fingerprint. Existing report folders and CLI output files are not overwritten.
The browser viewer runs locally and uses no external service. The first PaddleOCR
setup may need model downloads; existing cached models can run locally.

Comparison tables show source drawing values and units (for example, `1.00 inch`),
while JSON `key` fields retain canonical millimeter lengths for matching. The
`display_key` field carries the original numeric value and unit for display.
An unreviewed `extraction.json` contains candidates, not approved measurements.
Possible numeric matches from that file appear under **Pending Review**, with their
PDF evidence, rather than under Matched or Missing. They cannot produce PASS.
Add downloaded decisions through **Add Part Drawings**, then run the comparison.
Unknown units and isolated count/balloon candidates are never
used to infer a match. Different dimension types and unequal printed values remain
different requirements even when they look similar.


**Add Part Drawings** also accepts a downloaded `review-decisions.json`. The app
finds its matching `extraction.json` by PDF and extraction fingerprints within
the project workspace. If the report is elsewhere, it asks for that specific
`extraction.json`. The reviewed measurements are applied in memory for comparison;
the source review files are unchanged. MuPDF missing-object messages are captured
as page issues in PDF extraction reports. A page with such diagnostics still needs
visual review even when MuPDF recovers enough content to continue.
