# Panel Part Verification

PEC is a Windows desktop application for comparing panel DXF details with part
drawings and finding reference PDFs from engineering BOMs. It keeps source
evidence, measurement results, and manual review decisions together. Numerical
agreement does not establish model applicability, physical fit, or electrical
connectivity.

Start with [installation](#open-the-desktop-app), then
[compare panel and part drawings](#compare-a-panel-with-parts) or
[find PDFs from a BOM](#find-reference-pdfs-from-an-engineering-bom).
Developers can use the [command-line workflows](#command-line-workflows) and
[Windows build instructions](#build-a-windows-package).

## Verification workflow and evidence

**Verification > Detail Comparison** uses an assignment-first workflow.
Choose the panel DXFs and part drawings (or import All Parts), then click
**Prepare and Assign Parts**. Preparation reads the drawings and builds previews;
it does not calculate compatibility results.

Select each detail and click all parts belonging to it; click again to deselect.
**Next Detail** and **Previous Detail** retain your selections as you navigate. The window shows
the detail and part drawings side by side; **Open outline reference** opens the
outline PDF for visual reference. Click **Verify assigned details** to compare
only those links. Unassigned parts remain unverified. Links are reused for
unchanged drawings in the current session and included in **Save JSON Report**.
Assignment confirms the chosen association, not dimensions, units or fit.
Importing All Parts keeps every eligible PDF for each part as a separate drawing
in the assignment list, including distinct page selections from the same PDF.
Repeated identical links are shown once; each drawing keeps its own review state.

In **Verification**, use **Choose Panel DXFs** and Ctrl-click or Shift-click to
select all enclosure sheets, then add the part drawings and compare. All panel
details participate; repeated detail names remain separate with their source
filenames. Previews, highlights and the saved JSON retain each detail's DXF
source. Choosing again replaces the panel selection. Export the remaining CAD
sheets to DXF first if you currently have only `Sheet_1.dxf`.
The comparison flags unloaded sibling files with the same drawing name and a
different sheet number. Only selected DXFs are checked; sibling files are never
added automatically. The saved JSON includes this coverage information.

Exact value matches suggest component owners. Suggestions remain unconfirmed
until **Assign Detail Components > Apply reviewed assignments**; rerunning or
correcting a value does not approve ownership. Numeric PASS and review quality
remain separate.

Component ownership is reused only when the panel and assigned part files match
their saved content fingerprints. Changed parts and older assignments without part
fingerprints require a fresh ownership review. Save JSON Report rejects source-file
destinations and preserves the previous report if writing the replacement fails.

Verification reuses unchanged panel extraction and previews during the app session,
including linked PDF previews when checking an All Parts report. It checks file
contents before reuse and again before publishing results; changed files are
processed again. Manual corrections and source-review requirements still apply.

**Verification > Detail Comparison** groups results by DXF detail, with related
parts and their source PDFs underneath. Matching values, pending PDF values, or
existing component assignments establish a candidate connection. Imported report
rows without a connection, including missing PDFs and scans awaiting OCR, remain
visible under **Parts without a detail match**, with their review reasons.
Details without related parts are hidden from comparison results but remain
available in the assignment window. Source-linked report components
keep their own DXF sheet when detail labels repeat across selected sheets.
The status line counts unassociated and unavailable references, and **Save JSON
Report** retains the complete inventory. These candidate connections do not approve the
model, source conflicts, or physical placement. Comparison values are indexed
once per result section, and report rows sharing the same PDF and selected pages
reuse the numerical check while retaining their separate identities.

Verification checks readable PDF text first. Imported report results appear as
each reference finishes, so you can inspect completed checks while others run.
The fast pass also reuses completed, content-validated scan readings; disabling
new scan OCR does not discard readings already available in the cache.
Importing an All Parts report turns on its mounting/model page selections and
scanned-page reading. Readable checks appear first; OCR follows for
selected scanned pages. Known dimension pages are included, while manually
selected page ranges stay unchanged. Unconfirmed family/type references retain
readable values under **MODEL REVIEW** and wait for model confirmation before
automatic scan OCR. With scan reading off, the status line counts
the checks that still need scan OCR. OCR failures retain readable
results and a review warning. An incomplete or canceled batch cannot be exported
as a finished report. The page option includes identified mounting pages and
bookmarked mechanical drawing sections when available.
The line under the result title names unread PDF pages, and the saved JSON lists
selected and unchecked pages. Select a
report PDF result and use **Review selected PDF pages** to edit its ranges or
enter `all`, then comparison reruns for that selection. Reviewing a page range
does not approve its measurements, model or placement.

For an imported All Parts report, select a PDF part row and click **Mounting
area...**. The editor shows a suggested mounting/cutout area when it finds one
unique label in readable or previously extracted text. Drag a new box to adjust
it; turn off **Draw area** to pan, and use Ctrl + mouse wheel to zoom. Choose the
PDF page and include all needed dimensions, quantities and unit notes. If the
unit note is outside the diagram, select **inch** or **mm** after checking it in
the source. Click **Use area and compare** to read only that area on that page.

Mounting-area OCR uses 450 DPI. The selected area is saved per exact part/model
and PDF SHA-256 under `%LOCALAPPDATA%\PanelPartVerification\mounting-areas`.
Completed extraction is reused for unchanged contents, area, units and extraction
rules. Different models sharing a catalogue retain separate selections. The
part preview highlights the area; the line under the result title and the saved
JSON record that only that area was read. Area selection does not approve dimensions, the
model or physical placement. **Use report pages (remove saved area)** restores
the report's page selection; explicitly changing **Review selected PDF pages**
also clears that part's mounting area. The source PDF is never rewritten.

PDF and exploded DXF annotations share parsing for fractions, explicit units,
hole quantities and thread callouts. A separate PDF hole count is attached only
to one clearly nearby feature, with its text and bounds retained as evidence.
Conflicting counts, unknown units, unreadable threads and OCR readings stay
pending review; inspect the source manually.

All Parts exports retain BOM and native parts-list rows and omit the separate
outline material list, except for an outline device whose tag no BOM row lists:
that row stays, marked Not in BOM, with any PDF found for it, even when a BOM row
for another device has the same model. Outline material
rows remain available for internal checks. A device that the outline does not
name stays on the material list tab only. Source occurrences and conflicting model numbers stay separate. A report
can carry associations to specific features of an exact panel DXF; these are checked
against its content hash and measurement handles before use. Each component is
compared only with its own features, including the printed hole quantities.
Source associations do not approve a model, substitution or physical placement.
Without an association, a single shared value is insufficient to suggest a
report part for an incomplete multi-feature pattern.

The report producer rechecks cached material/BOM associations against the current
matching rules. A project suffix such as `30-T018P8` can identify BOM tag `30`
only when the complete manufacturer model agrees. Project-added PDFs and saved
drawing-catalogue references survive regeneration. Catalogue links can identify
a full manufacturer model when a material row has no engineering stock number.
Report exports retain all distinct qualified PDFs per part from the searched database
folders, with readable dimensional drawings first. Matched PDFs without readable dimensions
stay linked as **Needs review**. Explicit engineering links can retain PDFs
outside those folders when their part identity and current contents validate.
The app keeps its own copy of each linked PDF in
`%LOCALAPPDATA%\PanelPartVerification\linked-pdfs`. If the original is gone, the
copy is used and labeled as a saved copy, so check for a newer revision.
Downloads require an explicit link to that exact file on the row; an outside
reference does not gain approval simply by being included in the report.
Report screening reuses completed scan readings without starting OCR.
Conflicting BOM variants remain in the inventory for audit; the issued material
model supplies the active reference for those conflicts.

For composite details, operator type and a mounting pattern can suggest an
individual component without requiring it to account for the entire assembly.
These suggestions remain in review. **CHECK UNITS** identifies a mounting drawing
whose nominal pattern is readable but whose units are unresolved; it does not
claim dimensional compatibility. **NEEDS DIMENSIONS** identifies a source/type
or partial-layout reference requiring the complete mounting or hole/thread drawing.
Explicit drawing legends, dual-unit captions and width/height cutout sentences
are read without guessing units. Cached source observations are reused for these
parser corrections. Imported older reports warn when a supplied source list has
no inventory rows, so it can be regenerated through **BOM Verification**.

## Part PDF search

Part PDF discovery and All Parts retain every distinct qualified PDF per part.
The preferred drawings appear first; expand **more matching PDFs** to load
alternatives for that part. Open groups and selected references survive live
updates in Parts & PDFs and All Parts. Reasons identify links needing review.

You can add both electrical and mechanical BOM PDFs to the same project.
Under **Project files > BOM PDFs (electrical / mechanical)**, click **Add BOMs**
and select both files, or add them one at a time. **Remove selected** removes a
file from the project selection. Double-click a listed filename to open its
original PDF. Then run the workflow normally.

Rows from both files participate in material comparison, part discovery, PDF
search and verification. Each row retains its original BOM filename and page;
repeated item numbers remain separate. Save/load preserves both sources. Changes
to either original invalidate old checks and are refreshed on the next run.
Keep the original PDFs available for source validation. The original files are
never edited; PEC maintains a recoverable combined copy in its local cache.

The BOM workflow discovers part PDFs for manual use in two views:
**Material & BOM** and **Parts & PDFs**. Parts and their PDF references share one
list. **Project > Read outline only** builds or
refreshes the outline associations; **Find part PDFs** (on **Material & BOM**) discovers the references.
First-time OCR can take longer than a cached or searchable drawing.
This workflow does not compare measurements. Results show part manuals
and drawings with readable mounting/cutout dimension evidence, including relay
and fuse drawings. Project BOMs, layouts and electrical drawings are excluded;
a part-number mention alone does not qualify a document. The PDF row lists its
dimensional page numbers. Model/revision still needs your review. Panel DXF input
is not required for PDF discovery.
Material comparison supports both DEVICE / DESCRIPTION / MANUFACTURER'S REF.
tables and native-grid TAG / CATALOG / MANUFACTURER / DESCRIPTION tables with
OCR text. For Westport, select `Westport 11 -Q02-1.pdf` as the material list,
set **Material pages** to `3-4`, and use `Bill_Material_westport_electrical.pdf`
as the actual BOM. Untagged accessory rows retain an empty tag; missing OCR
fields remain review items rather than inheriting the previous component's tag.
Set Westport's **Label page** to `7`. Its DEVICE / NAMEPLATE TEXT legend is a
side-by-side table, read from native PDF text before OCR. The NP labels in the
legend are kept separate from their matching labels on the panel drawing.
Open the needed drawings, then use the separate **Verification** tab to extract,
review and compare their measurements. Existing saved evidence is retained.
For each part, PDFs with the same filename across folders appear once (Windows
filename casing is ignored). A selected or reviewed source takes priority, followed
by a manually added source. All original files and candidate paths remain stored;
filename grouping does not claim that their contents are identical.
Use **Refresh PDFs** on older inventories to screen their stored leads.
Image-bearing pages are searched with cached OCR, including later pages in
scan-only manuals. OCR matches remain **Needs review**; check model, revision
and applicable mounting dimensions in **Verification**.
The default PDF view focuses on the part, drawing status, location, model and next action.
For HMI parts, only the first qualifying dimensional PDF in the ranked results
is shown. An explicitly selected source takes priority. Other candidates remain
stored; showing one reference does not confirm an unspecified HMI model.
Use **Details / settings** for full paths, reasons and outline linking.
Project load/save controls are shared above the two workflow tabs.

Panel Part Verification compares dimensions in labeled panel details with dimensions from part drawings. The desktop app accepts a panel DXF and part DXF, PDF, or reviewed JSON files. It shows the source drawings beside the comparison so you can inspect each result.

The app checks mechanical dimensions such as cutouts, diameters, and supported thread callouts. It does not check wiring or electrical connectivity. Each project can use its own set of part files; the desktop workflow does not require a shared parts database or a BOM.

## Open the desktop app

### Windows package

Download and extract `PanelPartVerification-Windows-x64.zip`, then run `PanelPartVerification.exe` inside the extracted folder. Keep the other files in that folder with the EXE. The package includes the Python dependencies, but your drawings and project data stay wherever you keep them.

The first PDF OCR run may need internet access to download recognition models. Later runs can use the cached models.

PDF dimension OCR retries vertical text in both rotation directions and keeps the
original reading unless a retry has higher confidence. Invalid confidence scores
and crops outside the page are rejected. The updated extraction cache recomputes
older PDF results. OCR readings still require review.

**Run workflow** prepares the source inventory, then searches the PDF libraries
once for the complete All Parts report. Its matches feed back into the BOM and
material-list views without replacing reviewed selections. Search coverage stays
incomplete until that search finishes. Readable PDFs without image-bearing or
unreadable pages skip the scan fallback. Printed primary-model or manufacturer
conflicts prevent automatic identity matching, even when the filename matches.

In local measurements, a 63-row, 600-PDF cold discovery benchmark
more than halved its runtime with identical matches. A mixed-page live OCR check
with both paths warmed fell from 95.98 seconds to 5.34 seconds while retaining
native dimensions and recovering the scanned cutout. These measurements do not establish a runtime
for the complete Pompano network library or the packaged Windows EXE.

For unresolved parts, normal PDF search checks every PDF in each searched library,
prioritizing likely supplier and mounting drawings before generic filenames. Native text and
cached OCR of image-bearing pages locate whole part/model identifiers. The first
scan search can be slow; repeat searches reuse content-validated results. Manual
choices and reviews are retained. BOM and unrelated assembly mentions cannot
become automatic part references. Catalogue dimensions must be connected to
the model's page or a printed family mounting plan; other pages remain references
for manual checking. OCR never approves a model or dimension.

During content search, repeated BOM models share identifier and manufacturer
matches within each PDF, and repeated filename lookups share one catalogue scan.

### From source

Use 64-bit Python 3.11 on Windows, matching the CI build. From the repository
folder in PowerShell, create the virtual environment once and install dependencies:

```powershell
py -3.11 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints.txt
.\venv\Scripts\python.exe desktop_app.py
```

After setup, double-click `run_desktop_app.bat` to launch the app. The launcher
uses this repository's `venv`; it does not install Python or dependencies.

To run the regression suite and the same lint check used by CI:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements-dev.txt -c constraints.txt
.\run_app_tests.bat
.\venv\Scripts\python.exe -m ruff check .
```

The test suite covers `tests/`.

## Compare a panel with parts

Use the top-level **Verification** tab for panel and part drawings. Its Matched, Review, Missing, and Panel Layout views belong to this workflow.

1. Click **Choose Panel DXFs** and select all relevant panel sheets with Ctrl-click or Shift-click. The desktop app requires a DXF for the panel. Export DWG files to DXF in your CAD application before selecting them.
2. Click **Add Part Drawings** and select one or more part DXFs, PDFs, or reviewed JSON files. You can add files in multiple batches. Click **Clear Parts** to start a different set.
3. The comparison matches the values printed on the drawings.
4. Click **Prepare and Assign Parts**. Select each detail and all part drawings belonging to it, then click **Verify assigned details**. Several parts can belong to one detail; unassigned parts remain unverified. You can also use **Import All Parts PDF** to load references from a PEC report before preparing assignments.
5. Inspect the results and source previews. Resolve uncertain PDF evidence, use **Assign Detail Components** to assign individual requirements, and correct extraction mistakes as needed. The result updates after you apply an assignment or correction.
6. Click **Save JSON Report** to save the current comparisons, assignments, layout review, and manual corrections.

**Choose Panel DXFs** accepts only DXF. The separate command-line `prepare` workflow can extract configured panel PDF pages, but that does not make a panel PDF a desktop comparison input.

## Find reference PDFs from an engineering BOM

On the top-level **BOM Verification** tab, enter the files under **Project files**
(material list, BOM PDFs, outline, material pages and label page) and open
**PDF search folders** to set the folders to search. The folder list starts with
the existing engineering libraries. The reader detects BOM columns from their
headings and table geometry; scanned BOMs or unsupported headings need another
extraction method or review. Server files are never modified.

**Run workflow** compares the material list with the BOM, builds the parts from
the outline, searches for part PDFs and generates the linked All Parts PDF. The
results are in two tabs, **1. Material & BOM** and **2. Parts & PDFs**. When the
run finishes, the app switches to the **Verification** tab and loads the report
for you, asking for the panel DXFs if none are chosen; there is nothing to
export or import. If Verification already has results, the PDF opens instead;
click **Verify parts** to replace them with the new report.

For a PEC drawing number such as `73-253-913-001`, it searches filenames for that part number first and can also suggest a file containing the full manufacturer model. For a `W-` part number, it searches both the exact internal number and the BOM row's manufacturer model, including numbers found inside searchable PDFs. Punctuation differences in identifiers are allowed, but a longer model variant is not treated as an exact match. A shortened model or family number is suggested only when the filename also contains the manufacturer; those results are labeled for variant review. When no exact PDF exists, a drawing shared by several component suffixes is offered as **Needs review** (`73-350-074 Rev 02` for `73-350-074-856`), unless its filename names other suffixes. A scanned series sheet such as `Vulcan OS14.pdf` is offered the same way for a Vulcan `OS1408-400B`. Generic codes such as `HMI` are not treated as unique part numbers. The results show the BOM item, quantity, part number, manufacturer information, page, and candidate PDF paths. Double-click a candidate to open it, or copy its path.

Filename results are suggestions. Open each PDF and check its product identity, revision, and applicable cutout information before using it as part evidence. A missing or ambiguous result remains unresolved; the finder does not create a comparison PASS.

In **Parts & PDFs**, use **Search parts**, **Issues** and **Next issue** to find
what needs attention. Select a part and use **Choose BOM match**, **Open PDF**,
**Add PDF**, **Review PDF** or **Reject PDF**. **Refresh PDFs** repeats the search
and **Refresh folders** picks up library changes. Use the **Project** menu to save
or load a project.

### Organize BOM parts using the outline

The workflow uses the selected project's documents. Searchable BOM columns are detected from their headings and table geometry, including reordered columns and separate manufacturer/model fields. Unknown layouts and incomplete rows stop extraction rather than silently omit parts, including a line with a quantity and part number but no item number. An item number may carry a note mark, such as 1*. Choose the actual outline label page; the initial value is 1. N and NP labels and equipment identifiers come from drawing evidence. Manufacturer names without a model/part identifier receive Review regardless of vendor. A separate BOM file does not inherit the previous project's reviewed PDFs; loading an inventory clears drawings that it does not specify. Old outline data refreshes under the current parser while retaining reviews supported by the same source evidence.

The hierarchy follows the outline's labels, for example `NP7: CIRCUIT BREAKER
T018P8 > R2-1 > BOM items > candidate PDFs`. Every actual BOM item remains
represented, and items without an outline link stay visible for review. To
correct a grouping, turn on **Details / settings**, select the device or part,
choose **Outline group**, click **Set group** and record the drawing evidence.
Grouping does not approve a physical DXF cutout assignment.

### Find a control switch from the outline

Control switch parts and their PDF choices appear directly under the outline groups, before any tag is confirmed. Paired tags such as `01G3 / 01G4` share one canonical BOM row beneath each possible nameplate and remain **Needs review**. The group count reports **PDFs found**, independently of PDF identity reviews. Reviewed or manually corrected individual tag mappings limit the other groups' suggestions; local changes retain unrelated mappings and PDF selections.

Turn on **Details / settings**, choose **Outline switch**, then **Device tag**,
and click **Find tag**. The lookup follows the device tag to its exact BOM
Location, part number and PDF choices. Tags match completely, so `01` does not
match `01D1`. Choose a paired tag from your equipment evidence and use **Confirm
link** with a review note to save it. **Clear link** removes only that mapping;
**All parts** clears the filter.

## Compare a material list with the actual BOM

Open the top-level **BOM Verification** tab. Choose the scanned material-list drawing and the searchable actual BOM PDF, enter the material-reference page number (page 1 for the Pompano drawing), and click **Compare**. The tab OCRs the full selected page and finds material tables by their column headers, so the table can move on the page. It compares each device's manufacturer reference with the BOM item, location, and description. Use **Search parts** to filter the results as you type by device, PEC part number, manufacturer model, or description. **Issues only** shows differences and rows needing review; turn it off to include matched parts in your search. Select a row to see both source descriptions, PDF pages, and the BOM item. Use **Open material list** and **Open BOM** to inspect the originals, or **Save JSON** for a report with source coordinates and file hashes.

**DIFFERENCE** flags a conflicting model or a recognized temperature-range conflict. **NOT FOUND** means no plausible BOM row was found. **REVIEW** covers different printed voltage values, ambiguous matches, OCR uncertainty, models that differ only by O/0 or I/1 (usually a scan misread), missing device tags, and Hitachi internal breaker or switch components that may not have separate Phoenix BOM rows. These are leads for checking the PDFs; OCR and table coverage are not automatically approved. The material table has no explicit quantities, so this tab does not confirm BOM quantities. The existing panel-to-part comparison remains separate.

### Part types

**Material & BOM** shows a **Part type** column and filter. **Electrical** covers
circuit components such as bulbs, relays, fuses and wiring parts. **Mechanical**
covers mounting plates, brackets, holders, labels and fasteners. **Both** covers
operator or actuator devices such as pilot lights, control switches, motors and
displays. **Review** means the descriptions are unclear, conflict between
documents or have low OCR confidence. A type label does not approve electrical
connectivity or mechanical dimensions.

## Review part PDFs

When a part has several PDFs and one shows mounting dimensions, a PDF that
clearly has none, such as a text-only specification, is left out. A scan or an
unlabelled drawing is kept, as are PDFs you approved or added yourself. A data
sheet whose numbers are drawn as lines counts if it has a "Dimensions" heading
over a drawing.
A page with two or more decimal sizes on lines of their own is never treated as
having none, however they are written (for example `4.00 in.`, `101,6` or `.875 DIA.`).

The PDF review step is useful when a drawing is scanned, contains multiple products, or has annotations that need human confirmation.

1. Create a review folder from the command line with `part-extract --review-dir`
   (see [Extract and review a part PDF](#extract-and-review-a-part-pdf)), then
   open its `index.html`.
2. In each report, inspect the highlighted source before accepting a candidate. You can search and filter candidates, correct a value or unit, reject a candidate, and enter a missed measurement. Check that each accepted value applies to the part you are reviewing.
3. Give accepted measurements a unit and a feature or applicability description. When correcting source evidence, confirm the correction against the drawing and enter the reason requested by the reviewer.
4. Mark **All selected pages reviewed** only after checking the selected pages for missing annotations. Pending candidates must be resolved or rejected before coverage can be confirmed.
5. Click **Download reviewed JSON**. The browser downloads `<part-name>-reviewed.json`.
6. Back in the desktop app, click **Add Part Drawings**, select the downloaded JSON, then **Prepare and Assign Parts** and **Verify assigned details**. The reviewed JSON includes its extraction evidence. For an older review file without that evidence, the app asks for the matching `extraction.json`.

If the PDF at its recorded location has changed in any way since it was read, even by re-saving it, the reviewed JSON is refused: extract and review it again. A moved or unreachable PDF cannot be checked, so its review still loads.

An `extraction.json` contains candidates, not approved dimensions. Possible matches from unreviewed PDF evidence appear on the **Review** tab and cannot create a PASS. OCR or native PDF text can miss or misread annotations, so inspect the drawing even when the reviewer finds candidates.

## Read the results

The left pane groups results by panel detail. A detail heading summarizes its comparison across the loaded parts; a part row shows that part's own result. Selecting either shows the panel detail beside the relevant part drawing.

| Result | Meaning |
| --- | --- |
| **PASS** | The applicable comparable requirements are satisfied in the selected scope. A panel dimension in scope that could not be read or verified keeps the detail out of PASS until it is corrected. |
| **MISSING** | No comparable required values match, and none are waiting for review. |
| **REVIEW** | Some evidence matches or is waiting for review, but a requirement or its evidence still needs attention. |
| **FAIL** | A checked requirement conflicts with reviewed reference evidence in a mode that can establish a failure. |

The panel-to-part comparison in **Verification** has four result tabs:

- **Matched** lists matches from the loaded part drawings for the selected detail. Each row retains its source file; counts from different candidate parts are not added together.
- **Review** groups possible PDF matches that still need approval, extraction and coverage issues, and additional values found in the selected part drawing.
- **Missing** lists required values not satisfied by their assigned part. Unassigned values remain visible until you assign them. When you select a part row, this tab lists values missing from that part.
- **Panel Layout** lists spacing, offsets, and other requirements assigned to the panel assembly rather than to a part. Holes and thread notes are never put there automatically: they block PASS until a part matches them or you assign them yourself.

Panel sizes without a CUTOUT label can be either spacing or the opening itself. If the part does not have those sizes, or one could not be read, a report part shows **VALUES MATCH / REVIEW** instead of **VALUES MATCH**, and the review note names the sizes to check.

A PDF size you have not reviewed counts as identified only when the drawing marks it as a cutout. If a match needs any other PDF size (it could be the body or bezel), a report part shows **VALUES MATCH / REVIEW**. This includes most hole diameters. Check the size on the drawing, then accept it in the PDF review or approve it with **Manual Correction**.

Select a measurement row to highlight its source on the drawing previews. PDF evidence opens at its source page and location; DXF evidence highlights its source entity.

Repeated requirements count separately. A match in one part file does not automatically establish that the part belongs to the panel detail. A value-match PASS does not by itself verify the drawing's geometry, extraction coverage, or part applicability.

## Assign a requirement to a part

After comparing, click **Assign Detail Components** to review the app's suggested owners. For each panel requirement, choose the relevant part, **Panel layout / spacing**, or **Unassigned**, then click **Apply reviewed assignments**. The app recalculates the affected details.

Use **Panel layout / spacing** for dimensions defined by the panel design rather than by a purchased part. These values remain visible in the Panel Layout tab for separate review. When a detail contains more than one physical part, assign each requirement to the part that must satisfy it. Assignments are retained during the session when you rerun the same unchanged inputs.

## Correct a measurement

Select a detail or part, then click **Manual Correction**. Choose a panel or part measurement, enter the corrected value, unit, type, quantity, and feature, and give a reason. Check the source-confirmation box and click **Confirm and recalculate**. You can also assign the selected panel measurement to a part in this dialog with **Apply assignment**. If you load or verify drawings again while the dialog is open, close it and select the part again.

This also works for imported All Parts report rows. Select a **Possible PDF match** row on the Review tab first, and the dialog opens on that PDF reading. Confirming it approves the value. Also tick **I also checked the model and page in this report PDF** to clear the row's reference review, so a full match shows **VALUES MATCH**. Physical placement is still not checked. Approvals are kept in **Save JSON Report** and last until you prepare the drawings again.

Corrections and assignments update the current comparison. They are recorded in the saved JSON report; the original DXF, PDF, and reviewed JSON files are not rewritten. Corrections remain available during the current session while their source files are unchanged.

## Python code style

Python source and tests use Google-style formatting through Pyink. Install the
formatter and check or apply formatting with:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements-style.txt
.\venv\Scripts\python.exe -m pyink --check .
.\venv\Scripts\python.exe -m pyink .
```

## Command-line workflows

The command-line tools are separate from the desktop comparison. They are useful for inspecting extraction results or preparing reviewed inputs. Examples below use the project's virtual environment; choose new output paths for each run because existing extraction outputs are not overwritten.

### Extract labeled details and a part

```powershell
.\venv\Scripts\python.exe main.py detail-extract path\to\panel.dxf --output artifacts\panel-details.json
.\venv\Scripts\python.exe main.py part-extract path\to\part.dxf --part-number ABC-123 --output artifacts\part.json
.\venv\Scripts\python.exe main.py detail-compare artifacts\panel-details.json artifacts\part.json --output artifacts\comparison.json
```

Use `--detail "DETAIL A"` with `detail-compare` to inspect one labeled detail. `cad-extract` can also emit native DXF entities and measurements for inspection:

```powershell
.\venv\Scripts\python.exe main.py cad-extract path\to\panel.dxf --output artifacts\panel-cad.json
```

Native CAD measurements still need their unit, feature, and part association reviewed. See `examples/dxf_measurement_map.json` for the optional handle-based measurement map.

### Extract and review a part PDF

```powershell
.\venv\Scripts\python.exe main.py part-extract path\to\part.pdf --part-number ABC-123 --pages all --ocr auto --output artifacts\part-pdf.json --review-dir artifacts\part-pdf-review
.\venv\Scripts\python.exe main.py pdf-review artifacts\part-pdf-review\extraction.json --decisions path\to\ABC-123-reviewed.json --output artifacts\part-reviewed.json
```

PDF page numbers are 1-based. Use `--pages 25,54` or `--pages 1-3,8` to limit a catalog. `--ocr never` uses native text only; `--ocr always` also checks pages that contain native text. The default `auto` mode runs OCR where the extractor detects a need. Uncertain and unresolved PDF values remain review items.

### Prepare a PDF drawing project

For batch extraction outside the desktop app, create a project configuration such as:

```json
{
  "parts_dir": "parts",
  "bom": {"pdf": "drawings/bom.pdf", "pages": [1]},
  "panel": {"pdf": "drawings/panel.pdf", "pages": [1, 2]},
  "part_pages": {"multipage-catalog.pdf": [25, 54]}
}
```

Paths are relative to the configuration file. Run:

```powershell
.\venv\Scripts\python.exe main.py prepare project.json --output-dir artifacts\project
```

The `prepare` command produces extraction candidates with source pages and coordinates. It does not approve dimensions or compare parts. A line that looks like a size but cannot be read is kept with an empty value for review. PDFs in `parts_dir` are included automatically; multi-page part PDFs need an explicit `part_pages` entry.

### Compare reviewed project data

`examples/reviewed_measurements.json` shows the format for a fully reviewed BOM, parts, and component instances. It is example data, not a general parts database. Run the verified comparator with:

```powershell
.\venv\Scripts\python.exe main.py compare examples\reviewed_measurements.json --output artifacts\example-report.json
```

This comparator requires explicit units, feature identities, verified evidence, and coverage. It uses exact values; a rounded metric value is not silently treated as an equal inch value. Missing, ambiguous, or unverified evidence requires REVIEW rather than an assumed PASS.

## Build a Windows package

On 64-bit Windows with Python 3.11, install the packaging dependencies and build the folder distribution:

```powershell
.\venv\Scripts\python.exe -m pip install -r packaging\requirements.txt -c constraints.txt
New-Item -ItemType Directory -Force -Path build\spec | Out-Null
.\venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onedir --windowed --name PanelPartVerification `
  --distpath dist --workpath build\pyinstaller --specpath build\spec `
  --collect-data paddlex --collect-binaries paddle --collect-all paddleocr `
  --copy-metadata paddleocr --copy-metadata paddlex `
  --copy-metadata imagesize --copy-metadata opencv-contrib-python `
  --copy-metadata pyclipper --copy-metadata pypdfium2 `
  --copy-metadata python-bidi --copy-metadata shapely desktop_app.py
Copy-Item packaging\README-Windows.txt dist\PanelPartVerification\README.txt
Compress-Archive -Path dist\PanelPartVerification -DestinationPath PanelPartVerification-Windows-x64.zip -Force
```

The ZIP can be copied to another Windows computer and extracted before running the EXE. Keep the whole extracted folder together.

## Current part PDF discovery

Run workflow has four stages: Material & BOM, outline parts, part PDF discovery,
and an All Parts PDF with links, which is loaded into Verification.
Open a part row to use a visible drawing, or choose a PDF child when several apply.
Hidden project documents cannot override the visible choice. HMI rows show one
qualifying PDF. Check measurements in the Verification tab.
PDFs matching the item's part number in their filename or native text appear
before generic drawings. Explicit PDF choices remain pinned.

Dimensional drawing discovery requires mounting or cutout annotations with dimensional values; screen
sizes and references to another drawing do not qualify. Wiring sections and tables
of contents do not disqualify installation manuals. Scan-only documents still need
manual review. Loading an inventory refreshes its PDF evidence in the background
using current file hashes, while retaining candidates and review notes.
An inspected manual or datasheet matching the exact part number or manufacturer
model can also appear as a part reference when readable cutout dimensions are
absent. Explicitly added part documents stay available. References are labeled
separately from dimensional drawings; project documents and unreadable PDFs stay
filtered out. This includes accessories such as LED bulbs, which may have a part
datasheet instead of an individual cutout drawing.

The `--workflow-smoke` release check runs these four stages without sending the
report to Verification. Its manifest uses `expected_pdfs` for visible drawings and
optional `expected_hidden_pdfs` for documents that must be filtered out.

Workflow improvements:
- Supplier model matches require the complete ordered variant; extended model
  suffixes remain review leads. Internal drawing-number suffix behavior is preserved.

Faster folder searching: **Refresh PDFs** reuses a saved local folder index
until **Refresh folders** is clicked, including across app restarts. It no longer
expires after one hour. The status and search Details show cached coverage and
its age. Use **Refresh folders** when PDFs are added, deleted, renamed or moved;
those changes are not discovered by the saved folder list. Changing search roots
uses a separate index. Missing/corrupt indexes and unavailable roots trigger a
live scan; partial or canceled scans are never saved as complete indexes. The
index stores paths only: PDF extraction, content-hash checks and dimensional
review still run normally. Folder indexes are stored in
`%LOCALAPPDATA%\PanelPartVerification\folder-index`, outside Windows' temporary
folder. Existing valid temporary indexes are reused during migration.
**Last refresh** beside **Refresh folders** shows when that folder list was built.
After 14 days it also warns that newer PDFs are not found.

In **Parts & PDFs**, repeated references to one BOM item appear as one part row
per device. The selected row's details retain all supporting
material references; original BOM rows, quantities and files are unchanged.
Unlinked rows explain whether there is no match, one proposed match or multiple
possible matches. Select an NP equipment row and click **Choose BOM match** to
compare manufacturer, complete model, remarks/location and original BOM file/page.
Use **Show all BOM items** if the description differs. Selecting a row and entering
an evidence note saves a reviewed relationship without approving physical cutout
placement or measurements. Reviewed matches survive compatible searches and
project saves; changed outline content/pages invalidate them.

The **Issues** filter offers **Missing PDFs**, **Unlinked items** and
**Needs review**. **Next issue** selects the next issue in the current
search/filter and opens its details. Missing PDF filtering uses the latest search
inventory; rerun search/refresh to update source availability.

For a faster first scan, use **Project files > PDF search folders** to select the
actual parts libraries. Selecting `\\Synology_NAS\Engineering` searches all its
projects, even when specific library subfolders are also listed. Remove that
parent only if the selected libraries contain all the PDFs you need. Keep
**Recheck all PDF contents (slower)** off for normal searches; the automatic
lookup covers every configured PDF and reuses valid saved lookups.
The first scan, explicit refresh and reads of uncached PDFs still depend on the
NAS/network. An IT-approved local SSD copy of the parts library can avoid those
network reads too, but must be kept up to date with the authoritative library.

Following a material-list selection into **Parts & PDFs** clears issue and text
filters so that the selected item is visible. **Next issue** continues to follow
the current issue filter.

Voltage/bus reference labels such as Westport NP5 (`115kV "RED" BUS 1`) show
**Label only; no part PDF required**. They remain visible in the outline without
component lookup or unlinked-part issues. Any older component associations stay
in the inventory under parts needing an outline link. This follows
the label description; NP5 in another project can still identify a component.

PDF searches also use the loaded drawing's material/BOM table. Configure its
**Material pages**, compare it with the actual BOM, then use **Refresh PDFs**
or **Run workflow**. Supplier models from matching table rows supplement the
filename and PDF-content search; material-only rows can show their own PDF
references while retaining **Needs BOM match**. Conflicting models remain in the
material comparison for review and do not replace the canonical BOM model.
Source PDF hashes/pages are checked, and changing material inputs discards an
older search result.

For `Westport 11 -Q02-1.pdf`, use **Material pages: 3-4** and **Label page: 7**.
The drawing table's `SC / BEETRONICS / 10VG7M / SCREEN CAMERAS, MONITOR 10"`
provides search context for the `NP10: CAMERA` label and a candidate for **Choose
BOM match**. This reference does not confirm physical placement or cutout sizes.

The **Parts & PDFs** drawing-status column shows **PDF available** for an
inspected reference matching the part/model (or one supplied manually), and
**Needs review** when that reference is missing, unreadable or still only a
possible match. Device and equipment rows show **PDF available** when all their
listed parts have matching references. Grouping review, dimension pages and
measurement/placement checks remain available in the details and Verification.

Part searches also save a JSON lookup under
`%LOCALAPPDATA%\PanelPartVerification\folder-index\parts`. Each entry contains
the BOM part number, part name, manufacturer/model, remarks and original BOM
source, plus PDF names, `file_path`, content hashes and matching evidence.
Repeat searches read this dictionary before matching library filenames or
searching PDF text. Existing matched PDFs are checked by content hash; cached
references do not confirm models, placement or dimensions. Search settings,
supplier context, folder refreshes and search-rule changes invalidate old lookups.
**Details / settings > Search issues** shows the JSON path and reused lookup
count. No files are written to the NAS.

The first search still discovers the library and builds the lookup. Use
**Refresh folders** after adding, deleting, moving or modifying library PDFs,
including when a previously unrelated PDF gains a matching part number. The app
cannot discover those changes from the saved dictionary alone. Failed or
canceled searches do not publish partial lookups, and damaged or locked JSON
falls back to normal discovery. A PDF that was deleted or is not a real PDF (for
example an empty file) is listed under **Search issues** but does not stop the
other lookups from being saved. A damaged PDF is treated the same way as any
other unreadable file: it never stops the rest of a search or a report. After repairing such a file, click
**Refresh folders**.

**Parts & PDFs** starts with all equipment, device, part and PDF branches
collapsed, including when loading a saved project or looking up a switch. Open
only the branch you need; ordinary refreshes preserve branches you opened or
closed yourself. Nameplate-table rows retain their printed order and text,
including CS switches, slash-separated tags and NP labels. Parts without an
outline link stay at the bottom. Use **Read outline only** once to rebuild older
projects with the complete DEVICE / NAMEPLATE TEXT table.

**Run workflow** and **Read outline only** cross-reference every equipment label
that needs a part reference against the full outline and canonical BOM. Opening
each row is no longer necessary. The search shares native text, OCR page reads
and one OCR model across all labels; completed searches are saved with the
project. Parts excluded from measurement checks can still have outline matches.
Missing or ambiguous matches remain available for review, and existing reviewed
BOM choices and PDF approvals are preserved. First-time reading of a large
scanned outline can still take time. Matches appear as the search progresses;
Cancel retains completed matches and page caches. Exact device tags printed
in a label can identify its BOM rows even when other drawing pages use different
descriptions; similar tags and variants remain separate.

In **Parts & PDFs**, select a PDF and open **Details / settings** to enter its
model, revision, applicable pages and review note. **Confirm PDF** remembers the
approval; **Reject PDF** remembers an incorrect match and its reason. Rejected
references remain selectable for reconsideration. Confirming one again replaces its rejection. Reviews are
saved in `%LOCALAPPDATA%\PanelPartVerification\reviewed-pdfs.sqlite` and in saved
projects, separately from the disposable search index. Exact part/model identity
and PDF content hashes control reuse; changed PDF bytes require a new review.
Several approved revisions require an explicit choice. **Choose BOM match**
nameplate mappings remain inside their project and never become global aliases.

The display groups only PDFs with known identical contents and applicable page
sets. Equal filenames alone no longer merge entries. Distinct revisions remain
selectable, and equal filenames show their parent folders to distinguish them.
Before scanning part folders, the app checks loaded BOM tables for duplicates
and conflicting models, including differences against the drawing material
table. **Details / settings > Search issues** lists both sources and the next
action. Original rows are retained; conflicting models require review before
use.
The drawing-status column still shows **PDF available** when the matching part
reference exists. Source-model warnings remain in the details and source checks;
they do not replace document-availability labels.

PDF lookup reads native text first. For up to two promising filename candidates
per BOM query, it can OCR unreadable model fields and title blocks on the first
two pages using the existing local OCR engine. Usable native regions are skipped.
Results are cached by PDF contents, crop and extraction rules under
`%LOCALAPPDATA%\PanelPartVerification\model-ocr`; an OCR failure is reported while
native search continues. Scanned identity hits remain **Needs review** until
approved. This follows the
[selective OCR approach described by PyMuPDF](https://pymupdf.readthedocs.io/en/latest/ocr/index.html).

**Parts & PDFs > All parts & PDFs** opens the outline-parts search. It searches
components tied directly to NP labels first, followed by other printed outline
callouts. Equipment association alone does not add internal relays, terminal
strips or accessories to the search. The canonical BOM and existing manual PDF
choices remain intact. NP entries without a usable part match stay visible for
review rather than disappearing from the report.

**Find outline parts & PDFs** checks the complete filename inventory and cached
native PDF text in the selected folders, then validates matching PDF contents.
Exact part numbers rank first, followed by supplier models, shared internal
drawings, and supplier/type references. This collection step uses native text
before starting model OCR. Matching PDFs and page numbers appear while the
search continues. OCR checks at most two strongest candidate PDFs per missing
part and title/model fields on the first two pages of each. Exact part-number
files take priority. There is one normal search action; no Deep scan option.
Models readable only on later scanned pages remain unresolved for manual PDF
selection. Native-only mixed documents remain references needing review until
their scanned context is checked.
Saved native and OCR lookups are checked against current PDF hashes on repeat;
unchanged PDFs reuse completed OCR. **Refresh folders** remains necessary
after changing library contents. Sources and PDFs are never changed by searching.
Canceling keeps visible matches and completed OCR cache entries. An incomplete
lookup cannot be exported as a completed All Parts report. Measurement and
placement approval remain separate from finding a model number.

Large scans keep only the latest progress message and full lookup snapshot in
the UI queue; completed comparison results are retained individually. Result
refreshes are paced and unchanged results do not rebuild the tree. Cancel
acknowledges the request immediately and takes effect between files or OCR calls.
Cached identifier lookup filters unrelated text before decoding and matching
whole identifiers; content hashes and manual review rules still apply.

**Find exact PDFs online** searches public supplier/model identifiers and checks
all pages of downloaded PDFs for identity. It never sends project descriptions,
stock numbers, device tags, or locations. Public search sites can block automated
requests; failures stay in the warnings. Downloads go to the local app
cache, and no permanent manual part-to-PDF links are created.

During scanned model lookup, readable catalogue pages use OCR only around their
embedded images; native text is already searched separately. Pages without
readable text still receive full-page OCR. All orientation retries and existing
full-page OCR cache entries remain usable, including after canceling a search.

The complete list keeps **PDF available**, **No PDF found**, and **Needs review**
separate. Family references, source-drawing specifications, conflicting models,
and readable PDFs with diagnostics require review. Their presence does not
approve dimensions or placement. Found BOM references also appear in the current
part picker without replacing selected or reviewed PDFs. **Export list + PDFs
ZIP** writes every source row as PDF/HTML/CSV, source PDFs, a provenance manifest,
and reference PDFs deduplicated by their contents. Exports validate hashes and
finish atomically; cancellation leaves the previous output intact.

**Run workflow** generates a linked **All Parts.pdf** after PDF discovery and
loads it into **Verification**. If it cannot be loaded, the PDF opens instead.
It uses the Westport example's landscape layout: blue table headers, a cover
summary, separate source-list tables, the outline tag index, numbered PDF
references with page hints, a PDF catalogue, source hashes, and page footers.
Each report part lists all distinct qualified database PDFs, preferring readable
dimensions, with manual or approved database choices and exact part matches ranked
first. Matched PDFs without readable dimensions stay linked as **Needs review**
for manual checking; their dimensional comparison is skipped in Verification.
The All parts inventory retains its other references and review selections.
Automatic references must identify the requested part or supplier model in an
individual part drawing, datasheet or manual. Project BOMs, inventory lists,
project specifications and generic keyword matches are excluded; a missing
individual PDF remains **No PDF found**.
Run workflow searches the saved database folder inventory and native-text cache.
Reports use the configured database folders and exclude Downloads and the online
download cache. Online retrieval remains an explicit inventory action. Files
are rechecked for identity, document type and content changes. Search counts
are recorded in the report; they are not fixed quotas or a coverage guarantee.
Searches first check exact part-number filenames throughout the configured
libraries, including subfolders. Scanned exact drawings receive a selective OCR
check and appear as `Needs review` references before broader content searches.
The saved folder and OCR indexes are reused on repeat searches. For remaining
parts, content searches run in stages: Phil's PDF Files, then Master File.
Any qualified individual part PDF stops that part's normal lookup, including
references without readable dimensions. A shared or series drawing known only by
its filename does not stop it; a better PDF replaces it. Found references are retained and cached;
only parts still showing **No PDF found** enter the next layer or OCR fallback.
PDF availability does not approve identity, dimensions or fit.
The default search stops after Phil's PDF Files and Master File, including their
subfolders; it does not expand into saved Engineering archive indexes. Parts
still missing remain **No PDF found**.
The broad Engineering root is replaced by those two libraries; other
explicitly configured folders are retained as local fallbacks. The BOM picker
and the final All Parts report use the same local stages, and the report records
how many rows each stage resolved.
Unchanged cached nonmatches are reused to avoid rereading the entire NAS;
**Refresh folders** forces their contents to be checked again after library edits.
Every selected reference is still checked against its current SHA-256 hash.
PDF screening records the requested identifier and its native-text page numbers.
A matching filename alone cannot qualify an automatic reference. Project BOMs,
inventory documents and assembly drawings that merely list the component are
excluded; manually added references remain available for review. Scan-only or
ambiguous identity requires manual checking.
It includes every collected BOM and outline row, plus enclosure lists selected
under **All parts & PDFs → Add enclosure parts lists** before running. The report
window shows the saved path; use **Open report** to view it or **Export All Parts
PDF** to save a copy elsewhere. Document IDs use standard file URLs, so clicking
one in Chrome opens the separate PDF instead of navigating within the report.
Click a document ID to open the separate part
PDF at its original local or network location. Part PDFs and reference pages
are not embedded or copied into this report. The original folders/NAS must
remain accessible. The report stays small and contains no part PDF pages.
The workflow status appears below the toolbar buttons. **Open last report**
and **Export All Parts PDF** are directly on the Run workflow page. Export opens
a Save As dialog for the completed linked PDF, preserving its layout, links and
importable inventory without repeating the search or appending part-PDF pages.
It remains available after closing the All Parts window and protects the input
and reference PDFs from being overwritten.
**Open last report**
opens the completed PDF. Workflow errors remain visible until the next run.

Later, use **Import All Parts PDF** in **Verification** or **BOM Verification**.
The app restores the parts list and validates the linked PDF hashes before
making them available for manual checking. Double-click a reference to open it.
Verification keeps outline/NP labels and explicitly linked engineering copies.
Rows excluded by a recorded BOM/drawing model difference show **SOURCE CONFLICT**;
matching dimensions show **VALUES MATCH** when the detail itself has nothing to
review or missing, even on a review-only reference. That does not confirm the
model, unread PDF pages or placement. Otherwise a review-only reference shows
**VALUES MATCH / REVIEW**.
Warnings about the whole drawing set, such as an unchecked DXF sheet, are listed
on the Review tab and do not change that status. Check the status bar for sheets
you have not loaded.
A detail with several different parts shows **VALUES MATCH** only when every one of
them does; several PDFs of one part count as choices, and the best one counts. The
part's row shows and opens that one.
Parts without a detail association and parts without a PDF remain visible.
Linked reports require access to the original PDFs. Older embedded reports
continue to restore their attached files.
Import does not change the current project's selections, reviews, or comparison
results. It does not approve measurements or placement. Ordinary PDFs and older
reports without the embedded inventory cannot be imported with this action.
Document IDs open the relevant page in the separate PDF when a valid page
hint is available, and otherwise open its first page. ZIP export remains
available when a copy of the reference files is needed.

New All Parts reports use a summary overview and four main columns: outline,
location and quantity; part number and description; manufacturer/model; and
PDF links with review status. An asterisk on a PDF link identifies a reference
without readable dimensions; its explanation is printed once. The outline tag
index uses printed labels and descriptions. For outline-scoped reports it shows
the tags used by the report, while the embedded inventory retains every node.
Reference filenames, source hashes, search coverage and review notes remain in
the appendix. This changes newly generated reports, not existing PDF files or
their inventory/review data.

Report export carries a found material-list or outline reference onto the
existing BOM row when the full part number and manufacturer/model agree.
This keeps pilot-light references visible without adding duplicate quantities.
Explicit engineering links outside the search folders can remain as unapproved
manual references after their content hashes are checked. Downloads require an
explicit link to the exact file on the row; unrelated models and rejected
references remain excluded. Inclusion does not approve dimensions or applicability.
Existing source diagnostics and the selected PDF pages are retained.
