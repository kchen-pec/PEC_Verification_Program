# Panel Part Verification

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
The **Nameplate Rule** tab checks the first selected DXF, shown in its results.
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
A detail without related parts remains visible. Source-linked report components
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
Importing an All Parts report enables **Use report mounting/model pages** and
**Read scanned PDFs (slower)**. Readable checks appear first; OCR follows for
selected scanned pages. Known dimension pages are included, while manually
selected page ranges stay unchanged. Unconfirmed family/type references retain
readable values under **MODEL REVIEW** and wait for model confirmation before
automatic scan OCR. With scan reading disabled, unreadable pages remain
**Needs OCR** with a count in the status line. OCR failures retain readable
results and a review warning. An incomplete or canceled batch cannot be exported
as a finished report. The page option includes identified mounting pages and
bookmarked mechanical drawing sections when available.
The Review table and saved JSON list selected and unchecked PDF pages. Select a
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
part preview highlights the area; the Review table and saved JSON record the
scope and unchecked pages. Area selection does not approve dimensions, the
model or physical placement. **Use report pages (remove saved area)** restores
the report's page selection; explicitly changing **Review selected PDF pages**
also clears that part's mounting area. The source PDF is never rewritten.

PDF and exploded DXF annotations share parsing for fractions, explicit units,
hole quantities and thread callouts. A separate PDF hole count is attached only
to one clearly nearby feature, with its text and bounds retained as evidence.
Conflicting counts, unknown units, unreadable threads and OCR readings stay
pending review; enable **Read scanned PDFs** or inspect the source manually.

All Parts exports retain BOM and native parts-list rows and omit the separate
outline material list. Outline material rows remain available for internal
checks. Source occurrences and conflicting model numbers stay separate. A report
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
stay linked as **Needs review**. References outside those folders, including
Downloads, remain in the inventory but are omitted from the report.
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

## Drawing catalogue and PDF search quality

After **Find part PDFs**, open **Drawing catalogue** in **Parts & PDFs**:

1. **Export drawing list / request missing PDFs (CSV)** includes each distinct BOM part,
   saved links and reviewed PDFs. Give this list to engineering to fill in missing
   PDF paths or drawing numbers. Original PDFs and folder names are unchanged.
2. **Import engineering drawing list (CSV)** saves those links locally and reruns
   discovery. A direct path can point to an authorized PDF outside the search
   folders. A drawing number is matched as a whole identifier against filenames
   in the configured folders. Use **Refresh folders** after adding library files.
3. Open each suggested PDF, check its model, revision and applicable pages, then
   **Review PDF → Confirm PDF** with a review note. Imported CSV status/hash
   columns never grant approval. Saved approvals are reused only for the same
   part identity and current PDF bytes; missing or changed files require review.
   Unresolved parts continue through the existing folder search.

The exported CSV is the template. Its columns are `part_number`,
`manufacturer_info`, `drawing_number`, `revision`, `path`, `pages`,
`document_type`, `review_note`, `project_key`, `status`, and `sha256`.
Keep the BOM part number and manufacturer information unchanged. Enter a shared
or local PDF path, or leave `path` blank and enter a drawing number. Relative
paths are relative to the CSV folder. Pages are one-based, separated by commas
(for example `1,3` in a quoted CSV cell); blank pages require manual selection.
`document_type` can describe mounting, cutout, drilling, dimensional or reference
documents. Unfilled request rows are ignored on import. Keep `project_key` when
returning a list: internal-only links remain scoped to that BOM; explicit
manufacturer/model identities can be reused across projects. Import does not
download files or obtain access to restricted folders.

Part PDF discovery and All Parts retain every distinct qualified PDF per part.
The preferred drawings appear first; expand **more matching PDFs** to load
alternatives for that part. Open groups and selected references survive live
updates in Parts & PDFs and All Parts. **Show more PDFs** also exposes rejected candidates
and other leads; comparison views can retain a compact shortlist.
Reasons identify links needing review and catalogue files that are unavailable.
An engineering link is a lead and never establishes dimensional compatibility.

**Test search against known drawings (CSV)** compares current suggestions with
an independently completed drawing list. Fill in the correct PDF paths for a
representative set before running it. It reports how often the correct document
appears in the first two suggestions among parts with accessible reference PDFs,
and separately counts inaccessible answers and parts outside this BOM. Identical
PDF bytes count as the same document. This measures document retrieval, not
page selection, model/revision approval or measurement accuracy. Drawing-number
only rows cannot establish a known answer and are excluded from the test.
Search ranking points are ordering rules, not accuracy percentages. Do not use
an unreviewed suggestion export as the answer list for measuring accuracy.

Run `run_app_tests.bat` from a terminal to test PEC automatically. It opens the
real application window for the nameplate UI checks and runs the full regression
suite. For only the new application checks, run
`venv\Scripts\python.exe -m pytest tests/test_nameplate_checks_ui.py -v`.
The UI checks load temporary drawings, invoke the actual controls, confirm
PASS/FAIL/REVIEW results and unit conversion, and verify exported reports without
changing project drawings. File pickers are substituted; visual appearance and
OS mouse interactions are not checked. An interactive Windows desktop is required.

**Verification → Nameplate Rule** uses a built-in reference for every project: each circular
hole must be 0.22 inch in diameter, its rim must be 1/8 inch from the nearest left/right plate edge, and its center
must be at half the plate height. **Choose Panel DXFs** loads the rule automatically
using the same panel as the other Verification checks; no part PDF is needed.
Nameplate labels/layers trigger checks automatically. Select other rectangular candidates and click
**Check selected outlines** to identify unlabeled plates. Results list every
hole's actual clearance and vertical position and can be saved as JSON with the
reference and drawing hash. The main verification JSON report also includes the
nameplate rule evidence. Confirm units for unitless drawings. Only numerical
rounding (0.000001 inch) is allowed; no manufacturing tolerance is assumed.
This checks native axis-aligned rectangular LINE/closed-polyline outlines and
CIRCLE holes. Missing holes, nested outlines, recovered drawings and layouts
with block references require review. PDFs, rotated or curved outlines require
manual review; the report does not certify complete drawing coverage.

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
list, with drawing highlights visible beside it. **Read outline** builds or
refreshes the outline associations; **Find part PDFs** discovers the references.
Selecting any part or its PDF also searches the outline for its exact device
tags, even without a built nameplate tree. Searchable labels are used first;
CAD lettering uses cached OCR on detected layout sheets (or the selected label
page when no layout sheet is identified). Multiple occurrences stay selectable
in the preview dropdown. Reference-table hits are labeled as references with
physical placement unresolved; a missing tag never highlights an unrelated part.
Only the active evidence tab loads a preview. Recent previews and table geometry
are reused while the PDF contents remain unchanged, and changing the selection
cancels obsolete lookup work between processing steps. First-time OCR can still
take longer than a cached or searchable drawing.
The Checks tab and automatic
measurement comparisons are removed from this workflow. Results show part manuals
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
Run **Find part PDFs** again for older inventories to screen their stored leads.
Image-bearing pages are searched with cached OCR, including later pages in
scan-only manuals. OCR matches remain **Needs review**; check model, revision
and applicable mounting dimensions in **Verification**.
The default PDF view focuses on the part, drawing status, location, model and next action.
For HMI parts, only the first qualifying dimensional PDF in the ranked results
is shown. An explicitly selected source takes priority. Other candidates remain
stored; showing one reference does not confirm an unspecified HMI model.
Use **Details / settings** for full paths, reasons and outline linking.
Project load/save controls are shared above the two workflow tabs.

Panel Part Verification compares dimensions in labeled panel details with dimensions from part drawings. The desktop app accepts a **panel DXF** and part **DXF, PDF, or reviewed JSON** files. It shows the source drawings beside the comparison so you can inspect each result.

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

BOM measurement checks share an OCR engine and the same validated PDF page/tile
cache used by Verification. For mixed pages with readable native dimensions,
Verification retains the native evidence and OCRs the image bounds; sparse text,
outlined content outside those bounds and explicit full-page OCR retain the full
scan. Every rotation and PDF evidence coordinate is preserved.

Local measurements are saved under `artifacts/qa/workflow-speed-*.json` and
`artifacts/qa/mixed-ocr-speed.json`. A 63-row, 600-PDF cold discovery benchmark
more than halved its runtime with identical matches. A mixed-page live OCR check
with both paths warmed fell from 95.98 seconds to 5.34 seconds while retaining
native dimensions and recovering the scanned cutout. These measurements do not establish a runtime
for the complete Pompano network library or the packaged Windows EXE.

For unresolved parts, normal PDF search checks every PDF in each searched library,
prioritizing likely supplier and mounting drawings before generic filenames. Native text and
cached OCR of image-bearing pages locate whole part/model identifiers. The first
scan search can be slow; repeat searches reuse content-validated results. Manual
choices and reviews are retained. BOM and unrelated assembly mentions cannot
become automatic comparison sources. Catalogue dimensions must be connected to
the model's page or a printed family mounting plan; other pages remain references
for manual checking. OCR never approves a model or dimension.

During content search, repeated BOM models share identifier and manufacturer
matches within each PDF. During comparison, repeated uses of the same drawing,
part number, pages and OCR mode reuse the numeric check within that run, even
without a saved-check cache. File hashes are still validated and each row retains
its own identity-review state. Cross-referencing also avoids copying the entire
panel extraction for each component.
Repeated filename lookups also share a catalogue scan within one search run,
while candidate lists remain independent for manual edits. Reviewed cutout links
are indexed by BOM identity and checked against the complete row before use.

### From source

On Windows, double-click `run_desktop_app.bat`. To launch it from PowerShell with the project's virtual environment:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe desktop_app.py
```

To run the tests, install `requirements-dev.txt` instead, then run `run_app_tests.bat`.

## Compare a panel with parts

Use the top-level **Verification** tab for panel and part drawings. Its Matched, Review, Missing, and Panel Layout views belong to this workflow.

1. Click **Choose Panel DXF** and select the panel drawing. The desktop app requires a DXF for the panel. Export DWG files to DXF in your CAD application before selecting them.
2. Click **Add Part Drawings** and select one or more part DXFs, PDFs, or reviewed JSON files. You can add files in multiple batches. Click **Clear Parts** to start a different set.
3. Choose **Displayed values** or **Verified measurements**. Displayed values is the default desktop mode. Verified measurements requires reviewed evidence and applies stricter checks.
4. Click **Compare Parts**. Select a detail or part in the results list to see the panel detail, the part drawing, and their measurement tables.
5. Resolve uncertain PDF evidence, assign requirements to the correct parts, and correct extraction mistakes as needed. The result updates after you apply an assignment or correction.
6. Click **Save JSON Report** to save the current comparisons, assignments, layout review, and manual corrections.

**Choose Panel DXF** accepts only DXF. **Extract PDF Dimensions** is for *part* PDF evidence and can be used before you choose a panel. The separate command-line `prepare` workflow can extract configured panel PDF pages, but that does not make a panel PDF a desktop comparison input.

## Find reference PDFs from an engineering BOM

On the top-level **BOM Verification** tab, enter the project files and PDF search folders, then choose **Find part PDFs** in **3. BOM Part PDFs**. The folder list starts with the existing engineering libraries and can be changed for any project. The reader detects actual BOM columns from recognized headings and table geometry, then searches the folders recursively without modifying server files. Scanned BOMs or unsupported headings need another extraction method or review.

### Connected BOM workflow

The **R8** Windows build updates measurement rows in place during PDF checking and streams each changed result once. It processes event batches without rebuilding the part trees, keeps the Checks view current, preserves selection and source checks, and replaces OCR results without duplicates. A bounded cache reuses filename-purpose classifications; it does not cache dimensions or approve models.

The **R7** Windows build batches native-text cache writes, recovers from damaged or locked search caches, checks cached text for source changes, and retains mounting-first priority after content search. Corrupt OCR caches are regenerated. Outline inputs survive saving before grouping succeeds; inventory saves protect the previous file and reject PDF destinations. Invalid page ranges are rejected before allocating them. Outline errors identify the selected PDF page and point to **Project files → Label page**.

The **R6** Windows build reduces repeated filename parsing and supplier-folder checks during PDF search. One catalogue is reused across all BOM rows; native text search reuses candidate lookups. Every filename and the same relevant content shortlist remain searchable, manual choices are retained, and long filename/folder passes support cancellation. Server traversal and reading uncached contents still take time.

The **R5** Windows build puts matching mounting, cutout, drilling and dimensional drawings first throughout the BOM tools. Elementary diagrams are supporting references, available through **Show more PDFs** or a filename search. Previously checked results and explicit PDF choices remain visible. Family/variant mounting leads still need model review; drawing-purpose words do not establish identity or select a revision.

The **R4** Windows build includes `\\Synology_NAS\Engineering` in the default PDF search folders and searches all its subfolders. Successfully searched overlapping roots are not scanned twice. Existing saved projects retain their folder lists; add the Engineering root to a saved project and rerun its PDF search to expand its coverage.

The **R3** Windows build fixes Browse-style paths being incorrectly treated as changed inputs. Windows paths with forward or backward slashes identify the same source file, so the material report and outline links stay connected through the workflow.

Choose the **material list**, **actual BOM**, **outline**, **panel DXF**, **material pages**, and **Label page** once in **Project files**. Open **PDF search folders** to configure multiple roots. **Run workflow** runs the four steps in order: **1. Material List / BOM → 2. Part Tree → 3. BOM Part PDFs → 4. Checks**. The part tree uses the canonical BOM search results instead of indexing the folders separately.

Select a material row, tree part, PDF or check, then use the bottom **Material row**, **Part tree**, **Part PDFs** and **Checks** buttons to follow the same evidence. Connections use the complete BOM row and source identities; repeated part numbers at different locations stay separate. Missing and ambiguous associations remain visible. A part without a link in the next view is reported as unresolved.

PDF additions and identity reviews are shared with their corresponding tree/BOM parts. Part-type corrections also update the material result. **Checks** lists each PDF measurement result and DXF detail beside its material/BOM status. Matching measurements do not resolve material typos, model ambiguity or placement review. Its filters show all results, attempts, pending PDFs, or items needing attention; double-click a PDF to open it.

**Save project / Load project** uses one inventory containing the material report, outline tree, PDF reviews, search folders and completed measurements. Old inventories are accepted; **Run workflow** fills missing material evidence. Changing project sources rejects stale worker results and clears affected links. The standalone top-level **Verification** tab retains its own inputs, controls and results. BOM comparisons stay in **4. Checks**.

Rerunning the workflow retains reviewed equipment, placement and PDF links when the same source evidence still matches. A changed panel requires placement review again. Manual part-type corrections survive a PDF rescan and a comparison finishing in the background.

For a PEC drawing number such as `73-253-913-001`, it searches filenames for that part number first and can also suggest a file containing the full manufacturer model. For a `W-` part number, it searches both the exact internal number and the BOM row's manufacturer model, including numbers found inside searchable PDFs. Punctuation differences in identifiers are allowed, but a longer model variant is not treated as an exact match. A shortened model or family number is suggested only when the filename also contains the manufacturer; those results are labeled for variant review. Generic codes such as `HMI` are not treated as unique part numbers. The results show the BOM item, quantity, part number, manufacturer information, page, and candidate PDF paths. Double-click a candidate to open it, or copy its path.

Filename results are suggestions. Open each PDF and check its product identity, revision, and applicable cutout information before using it as part evidence. A missing or ambiguous result remains unresolved; the finder does not create a comparison PASS.

## Collect actual BOM part PDFs and compare their dimensions to the panel DXF

Open **BOM Verification > BOM Part PDFs**. This workflow starts from **every actual BOM row** and requires the actual BOM and panel DXF.

1. Choose the actual BOM PDF and panel DXF. Enter server search folders, one per line (semicolons also work), then click **Find part PDFs**. Every configured folder is searched recursively. The status shows the folder/PDF counts; **Details / settings > Search issues** lists each folder's result, including unavailable folders.
2. **Automatically compare available PDFs to DXF** is enabled by default. A single PDF matching a full part/model number is extracted and compared automatically. Lookup uses both the exact part number (including `W-` numbers) and manufacturer/model information. Missing PDFs do not block available parts. **Add PDF** also triggers comparison.
3. See **Measurements vs DXF** for each item, then select its row to see the PDF values, source pages, DXF detail names, possible matches and missing measurements. The comparator checks cutouts/diameters, supported quantities and unit conversions. Extraction and physical placement remain subject to review; **POSSIBLE MATCH** does not approve a dimension or assign a cutout.

PDF results appear as they finish, with progress above the tree. Readable PDFs compare first. Scanned or outlined drawings show **Dimensions need review** with a reason explaining that text recognition is needed; enable **Details / settings > Read scanned PDFs (slower)** for a second OCR stage. Already completed results remain visible during that stage, and **Open PDF** stays available. Cancel retains completed checks; changed inputs reject results from an older job.
4. Internal part numbers match whole identifiers in filenames. Numbered part folders and keywords such as **HMI** also produce suggestions; keyword matching does not confuse HMI with Ohmite. Plausible mounting drawings and multiple full-model PDFs are compared independently, including plate/cutout drawings whose filenames omit the full model number. Each PDF shows **PASS** when clear native or reviewed mounting measurements satisfy a DXF detail's cutout requirements; partial matches cannot pass. Matching PDFs stay visible automatically. Model/revision selection and physical placement review remain separate from numeric PASS. **Show more PDFs** retains other suggestions and supporting documents. Select a candidate, enter its applicable pages (or `all`), and click **Use selected PDF** to compare your explicit selection. **Search inside PDFs too** finds models in searchable catalogs and uses the matching pages; scanned or ambiguous/edited readings still need evidence review.
5. To review a source, open its PDF, check the exact model/revision/pages, enter a review note, and click **Confirm PDF**. **Open reviewed comparison** sends the currently reviewed PDFs to the main Verification view; remaining BOM items stay visible in the inventory and report. There is no need to wait for every PDF.
6. **Exclude / include item** records why an item has no mounting requirement on this panel. **Save / Load inventory** retains provisional selections, PDF reviews and automatic comparison evidence. Use **Recompare available** after changing a source file in place, or **Find all BOM PDFs** again when the server library changes. Changing the selected DXF or PDF selection triggers another automatic comparison.

R9 remembers extracted dimensions and completed checks in `%TEMP%\PanelPartVerification\bom-checks`. Repeated runs check the source contents before reusing evidence. Changing PDF contents, selected pages, OCR mode, extraction DPI, extraction code or relevant library versions invalidates extraction reuse; changing DXF contents or comparison rules invalidates result reuse. A changed DXF can reuse unchanged PDF dimensions. Corrupt/unwritable caches fall back to fresh checks, and failed OCR attempts are retried. The final status reports how many saved PDF checks were reused. This cache is disposable and does not store model or placement approval.

When exact part/model mounting, cutout, drilling or dimensional drawings exist, automatic checking defers generic references and weaker family suggestions. Explicit PDF selections and reviews take priority. Every BOM row and candidate remains in the inventory; **Show more PDFs** and **Use selected PDF** keep deferred sources accessible. Multiple applicable revisions remain unresolved rather than choosing the newest filename automatically.

The part rows show **Missing PDF**, **Choose drawing**, **Dimensions need review**, **Measurement mismatch** or **Measurements match**, with a visible reason. Ambiguous candidates are grouped under **Choose drawing**. Individual PDFs retain their own numerical results, and the Checks view keeps ambiguous drawing choices under **Needs attention** even when dimensions match. **Measurements match** means numeric compatibility with a DXF detail; the correct model/revision and physical placement still require review. The independent Verification tab is unchanged.

R10 narrows each part to **one or two drawing suggestions**. It uses the internal part number (manufacturer/model for W parts), drawing purpose and current project identifiers from the BOM/outline filenames. Copies are grouped only after their PDF bytes and applicable page sets agree; same-name files with different contents stay distinct. Whole-project BOMs, comment packs and other references no longer fill the part-drawing queue, and HMI system views are not suggested as internal-module drawings. Explicit choices/reviews take priority. The selected leads are checked automatically; other originals remain available through **Show more PDFs** and **Use selected PDF**. Every BOM item and its device locations remain represented. Suggestions retain identity/placement review rather than selecting a model solely because its dimensions match.

### Organize BOM parts using the outline

The workflow uses the selected project's documents. Searchable BOM columns are detected from their headings and table geometry, including reordered columns and separate manufacturer/model fields. Unknown layouts and incomplete rows stop extraction rather than silently omit parts. Choose the actual outline label page; the initial value is 1. N and NP labels and equipment identifiers come from drawing evidence. Manufacturer names without a model/part identifier receive Review regardless of vendor. A separate BOM file does not inherit the previous project's reviewed PDFs; loading an inventory clears drawings that it does not specify. Old outline data refreshes under the current parser while retaining reviews supported by the same source evidence.

Choose the **Outline PDF** and its **Label page** in **BOM Part PDFs** (page 12 for Pompano), then **Organize from outline**. Selecting an outline before **Find all BOM PDFs** also prepares the groups automatically. The app reuses compatible Part Tree evidence and reviewed equipment links; otherwise it reads the outline and material list with the existing parsers. If the material list is in a separate PDF, choose it and its pages in **Material List / BOM** first.

The hierarchy follows the outline's labels: **NP7: CIRCUIT BREAKER T018P8 ? R2-1 ? bulb / red pilot-light BOM items ? candidate PDFs**, with measurement results on each part row. Equipment rows show PDF and comparison counts. Select a device to see its outline highlight and all material rows beside the tree; select a part to focus its individual source row. Search by outline label, device, part number, model or PDF name. Searching `R2-1` keeps NP7 visible without showing other devices merely because they share a BOM item.

Shared BOM items can appear under several physical devices; each row refers to the same canonical BOM record, so quantity, PDF reviews and scope stay consistent. Every actual BOM item remains represented. **Parts without an outline link / Review** contains the unresolved items. Material rows without an actual BOM match are shown as **MATERIAL ONLY / REVIEW** under their devices. Empty outline labels stay visible to expose missing associations.

Click an equipment or device group's **X/Y parts checked** count in **Cutout check**, or select it and click **Comparison summary**, to see every checked PDF and its own result/DXF detail together. The summary updates while comparison runs; **All** and **Not checked** show what is still waiting. Shared BOM references count once and multiple PDF results remain separate. Scans needing OCR and errors count as attempted checks and are labeled separately from PASS. Double-click a summary row to open its PDF.

To correct a grouping, select the device or BOM part, choose **Outline group**, click **Set group**, and record the drawing evidence. Moving a device updates its assembly parts while preserving other devices and PDF reviews. A BOM-only item can receive a reviewed outline link. Grouping does not approve a physical DXF cutout assignment. Save/Load inventory retains the outline sources, groups and review notes.

CS device entries (such as `CS-QZ1`, `CS-QA1` and `CS204`) appear at the same
tree level as NP nameplates. Their parts and PDFs remain underneath the CS entry;
the display position does not change recorded equipment links or review status.

### Find a control switch from the outline

Control switch parts and their PDF choices appear directly under the outline groups, before any tag is confirmed. Paired tags such as `01G3 / 01G4` share one canonical BOM row beneath each possible nameplate and remain **Needs review**. The group count reports **PDFs found**, independently of PDF identity reviews and measurement PASS. Reviewed or manually corrected individual tag mappings limit the other groups' suggestions; local changes retain unrelated mappings and PDF selections.

In **BOM Part PDFs**, choose **Outline switch**, then **Device tag**. **Show switches** displays the whole outline with clickable blue boxes around detected switch nameplate labels. These boxes use drawing evidence; legend-only labels have no invented physical location. Zoom and drag to pan as usual.

The lookup follows **Outline switch → device tag → exact BOM Location → part number → PDF**. Location matches expand ranges and match complete tags, so `01` does not match `01D1`, and `01G1` does not match `01G10`. The filtered tree shows every BOM row at that location and that row's PDF choices. Double-click a PDF to open it; available drawings still compare automatically against the DXF.

For Pompano, `01` resolves to item 97 / `73-253-913-001`; `01D1`, `01D2`, `01G1`, and `01G2` resolve to item 99 / `73-151-146-001`; `01G3` and `01G4` resolve to item 144 / `73-254-099-001`. The outline prints NP labels rather than these switch tags. Suggested tags follow the material-list device type and equipment evidence; paired tags are never assigned by their order. Choose the tag from your equipment evidence and use **Confirm link** with a review note to save its mapping. **Clear link** removes only that mapping; **All parts** clears the filter. Multiple switch parts at a location remain review choices. Material-list/BOM model differences remain visible even after the outline link is confirmed or measurements pass. Save/Load inventory and a rescan of the same BOM/outline retain reviewed switch links.

The search keeps original server PDFs unchanged. Unreviewed dimensions and PDF identities remain **REVIEW**. Missing, ambiguous and unreadable PDFs remain visible with an item-specific status. Reviewed comparison page copies retain original-to-copy page mapping, source hashes and complete BOM coverage in the saved report.

## Compare a material list with the actual BOM

Open the top-level **BOM Verification** tab. Choose the scanned material-list drawing and the searchable actual BOM PDF, enter the material-reference page number (page 1 for the Pompano drawing), and click **Compare**. The tab OCRs the full selected page and finds material tables by their column headers, so the table can move on the page. It compares each device's manufacturer reference with the BOM item, location, and description. Use **Search parts** to filter the results as you type by device, PEC part number, manufacturer model, or description. **Issues only** shows differences and rows needing review; turn it off to include matched parts in your search. Select a row to see both source descriptions, PDF pages, and the BOM item. Use **Open material list** and **Open BOM** to inspect the originals, or **Save JSON** for a report with source coordinates and file hashes.

**DIFFERENCE** flags a conflicting model or a recognized temperature-range conflict. **NOT FOUND** means no plausible BOM row was found. **REVIEW** covers different printed voltage values, ambiguous matches, OCR uncertainty, missing device tags, and Hitachi internal breaker or switch components that may not have separate Phoenix BOM rows. These are leads for checking the PDFs; OCR and table coverage are not automatically approved. The material table has no explicit quantities, so this tab does not confirm BOM quantities. The existing panel-to-part comparison remains separate.

### Trace the parts needed for panel cutouts

Both **Material List / BOM** and **Part Tree** show a **Part type** column and filter. **Electrical** covers circuit components such as bulbs, relays, fuses and wiring parts. **Mechanical** covers mounting plates, brackets, holders, labels and fasteners. **Both** covers operator or actuator devices such as pilot lights, control switches, motors and displays. **Review** means the component descriptions are unclear, conflict between documents or have low OCR confidence. These labels describe the component's role; electrical parts can still have mechanical mounting dimensions that need checking.

Filters select one exact category; **All** restores the complete list. Part Tree keeps equipment parents visible when showing a filtered child. Select a part to read its classification reason. In Part Tree, choose a **Part type** and click **Set type** to record a correction with a review note. That correction applies to instances of the same material row, preserving other assembly parts and existing cutout/PDF confirmations. Types, source descriptions and corrections are retained in the saved JSON. A type label does not approve electrical connectivity or mechanical dimensions.

After running the material-list/BOM comparison, open **BOM Verification → Part Tree**. Choose the scanned outline PDF and the panel DXF, then enter the outline's nameplate page. For Pompano, the nameplate legend is on PDF page 12. The optional reviewed layout map can connect nameplate locations to DXF details; `examples/pompano_layout_bindings.json` covers only the reviewed `MK.001` Pompano placements. The app checks that a map's panel mark matches the selected DXF; do not use this example map with an `MK.003` DXF. A saved material-list/BOM report is not a layout map. Without a map, the program shows outline labels as placement-review items until you choose a detail. Enter one or more PDF search folders separated by semicolons.

Select a device group, inventory part or candidate to see **Drawing evidence** beside the tree. The **Outline** and **Material list** tabs highlight the saved source coordinates. A device group shows all its material/BOM parts in the evidence dropdown; a candidate selects just its row. **Focus evidence** shows a close-up; uncheck it for the whole page. Use Fit, zoom and drag to inspect the drawing. Missing locations remain unresolved. A nameplate legend is clearly labeled as context when the device's physical location is unresolved. Changed source PDFs require rebuilding the tree.

For Pompano, select `R2-1` under NP7 to review its outline location on page 12 and material rows on page 1.

Click **Build parts** to OCR the nameplate legend, rank material-list rows by printed device codes and descriptions, and follow their actual BOM matches. **Find part PDFs** supplies the shared candidate PDFs from the configured folders. If the search misses a PDF, select the material/BOM candidate and click **Add PDF** to choose it manually. Select a candidate and choose its panel detail, then click **Confirm part link** and record why the link is correct. Open a PDF candidate, check its exact model, variant, and revision, then click **Review PDF**. Enter only the applicable PDF pages and a review note. The tree retains source pages, PDF hashes and both confirmations. These identity reviews appear in **BOM Part PDFs**; measurements remain separate from identity and placement review.

The tree includes **every parsed material-list row**, including devices that outline OCR did not locate and rows without a BOM match. Device ranges expand into individual tags; merged cells retain both the pilot-light assembly and its bulb. The status line reports represented rows against parsed rows. This confirms inventory inclusion, while source OCR coverage still needs review.

Equipment groups use printed device identities and material-table section headings detected from the page. Component types constrain nameplate suggestions: a ground-switch label cannot suggest an outlet, and a capacitor-bank label cannot suggest a small component capacitor. Compatible material candidates are not truncated to five. For Pompano, the circuit-breaker section groups `R2-1`, `R1-1`, and `G1-1` under **NP7: CIRCUIT BREAKER T018P8**, with the section evidence retained. Higher resolution OCR near recognized sibling tags can recover small labels such as `R2-1`; these crop positions follow source evidence rather than fixed page regions. Equipment groups inferred from a section remain **REVIEW**, and an unresolved physical location remains **LOCATION REVIEW**.

When several equipment labels are plausible, the device remains under **Equipment unassigned / review**. Select an inventory part, choose its **Equipment group**, and click **Confirm equipment** to record outline or material-list evidence. A correction updates the assembly's material parts while preserving unrelated devices. Search by part or equipment code; searching for a device keeps its equipment parent visible, and searching an equipment label shows its child devices. Rerun the material/BOM comparison and rebuild the tree after updating the app; old saved trees are not migrated automatically.

**Compare confirmed** shares the tree's reviewed PDF identities with the BOM inventory and opens **4. Checks**, where the available sources compare with the BOM project's DXF. It does not change the main **Verification** tab. PDF identity and physical placement reviews remain separate from numerical compatibility. The current tree uses OCR and code/description ranking; semantic AI ranking is not enabled until an AI service is configured and validated on drawing examples. The Pompano layout map is partial: `MK.002`, `MK.003`, some pilot-light/nameplate holes, and other fabrication details still need associations.

## Review part PDFs

The PDF review step is useful when a drawing is scanned, contains multiple products, or has annotations that need human confirmation.

1. Click **Extract PDF Dimensions** and select one or more PDFs. Choose a parent folder for the reports. The progress bar shows page-level progress; **Abort PDF extraction** stops between OCR steps/pages, then re-enables extraction so you can retry. Any reports completed before you canceled remain in the chosen folder. The app creates a separate `pdf-review-*` folder for each completed PDF and opens its `index.html` after the batch finishes normally.
2. In each report, inspect the highlighted source before accepting a candidate. You can search and filter candidates, correct a value or unit, reject a candidate, and enter a missed measurement. Check that each accepted value applies to the part you are reviewing.
3. Give accepted measurements a unit and a feature or applicability description. When correcting source evidence, confirm the correction against the drawing and enter the reason requested by the reviewer.
4. Mark **All selected pages reviewed** only after checking the selected pages for missing annotations. Pending candidates must be resolved or rejected before coverage can be confirmed.
5. Click **Download reviewed JSON**. The browser downloads `<part-name>-reviewed.json`.
6. Back in the desktop app, click **Add Part Drawings**, select the downloaded JSON, and run **Compare Parts**. The reviewed JSON includes its extraction evidence. For an older review file without that evidence, the app asks for the matching `extraction.json`.

An `extraction.json` contains candidates, not approved dimensions. Possible matches from unreviewed PDF evidence appear under **Pending Review** and cannot create a PASS. OCR or native PDF text can miss or misread annotations, so inspect the drawing even when the reviewer finds candidates.

## Read the results

The left pane groups results by panel detail. A detail heading summarizes its comparison across the loaded parts; a part row shows that part's own result. Selecting either shows the panel detail beside the relevant part drawing.

| Result | Meaning |
| --- | --- |
| **PASS** | The applicable comparable requirements are satisfied in the selected scope. |
| **MISSING** | No comparable required values match, or a listed required value has no match. |
| **REVIEW** | Some evidence matches, but a requirement or its evidence still needs attention. |
| **FAIL** | A checked requirement conflicts with reviewed reference evidence in a mode that can establish a failure. |

The panel-to-part comparison in **Verification** has four result tabs:

- **Matched** lists matches from the loaded part drawings for the selected detail. Each row retains its source file; counts from different candidate parts are not added together.
- **Review** groups possible PDF matches that still need approval, extraction and coverage issues, and additional values found in the selected part drawing.
- **Missing** lists required values not satisfied by their assigned part. Unassigned values remain visible until you assign them. When you select a part row, this tab lists values missing from that part.
- **Panel Layout** lists spacing, offsets, and other requirements assigned to the panel assembly rather than to a part.

Select a measurement row to highlight its source on the drawing previews. PDF evidence opens at its source page and location; DXF evidence highlights its source entity.

Repeated requirements count separately. A match in one part file does not automatically establish that the part belongs to the panel detail. A value-match PASS does not by itself verify the drawing's geometry, extraction coverage, or part applicability.

## Assign a requirement to a part

After comparing, click **Assign Detail Components** to review the app's suggested owners. For each panel requirement, choose the relevant part, **Panel layout / spacing**, or **Unassigned**, then click **Apply reviewed assignments**. The app recalculates the affected details.

Use **Panel layout / spacing** for dimensions defined by the panel design rather than by a purchased part. These values remain visible in the Panel Layout tab for separate review. When a detail contains more than one physical part, assign each requirement to the part that must satisfy it. Assignments are retained during the session when you rerun the same unchanged inputs.

## Correct a measurement

Select a detail or part, then click **Manual Correction**. Choose a panel or part measurement, enter the corrected value, unit, type, quantity, and feature, and give a reason. Check the source-confirmation box and click **Confirm and recalculate**. You can also assign the selected panel measurement to a part in this dialog with **Apply assignment**.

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

The `prepare` command produces extraction candidates with source pages and coordinates. It does not approve dimensions or compare parts. PDFs in `parts_dir` are included automatically; multi-page part PDFs need an explicit `part_pages` entry.

### Compare reviewed project data

`examples/reviewed_measurements.json` shows the format for a fully reviewed BOM, parts, and component instances. It is example data, not a general parts database. Run the verified comparator with:

```powershell
.\venv\Scripts\python.exe main.py compare examples\reviewed_measurements.json --output artifacts\example-report.json
```

This comparator requires explicit units, feature identities, verified evidence, and coverage. It uses exact values; a rounded metric value is not silently treated as an equal inch value. Missing, ambiguous, or unverified evidence requires REVIEW rather than an assumed PASS.

## Build a Windows package

On 64-bit Windows with Python 3.11, install the packaging dependencies and build the folder distribution:

```powershells
python -m pip install -r packaging\requirements.txt
pyinstaller --noconfirm --clean --onedir --windowed --name PanelPartVerification `
  --collect-data paddlex --collect-binaries paddle --collect-all paddleocr `
  --copy-metadata paddleocr --copy-metadata paddlex `
  --copy-metadata imagesize --copy-metadata opencv-contrib-python `
  --copy-metadata pyclipper --copy-metadata pypdfium2 `
  --copy-metadata python-bidi --copy-metadata shapely desktop_app.py
Compress-Archive -Path dist\PanelPartVerification -DestinationPath PanelPartVerification-Windows-x64.zip
```

The ZIP can be copied to another Windows computer and extracted before running the EXE. Keep the whole extracted folder together.
# Batch component cross-reference

In the BOM inventory, organize the outline and choose **Cross-reference everything**.
The searchable table includes labeled BOM locations, including switches, breakers, relays, fuses and hardware, exact tag evidence
from panel DXF text and block attributes, outline links, and independent mounting
dimension results. Select a row to inspect its source handles and comparison evidence.

Use **Add component DXFs** to select individual component drawings. Their filenames must
be the exact BOM part number, for example `73-253-913-001.dxf`. Drawings with other
names are rejected rather than guessed. Existing reviewed outline/detail links scope
the dimensional check to that cutout; otherwise matching panel details are candidates
and placement remains under review. Supplier PDF results remain available in row
evidence. **Export report** saves all rows as CSV, or full evidence and unresolved
outline components as JSON. The workflow does not change existing assignments.
Rows without a device/location label are omitted from the table and exports; source BOM data is retained.

## Current part PDF discovery

Run workflow has four stages: Material & BOM, outline parts, part PDF discovery,
and an All Parts PDF with links for later manual verification.
Open a part row to use a visible drawing, or choose a PDF child when several apply.
Hidden project documents cannot override the visible choice. HMI rows show one
qualifying PDF. Check measurements manually in the separate Verification tab.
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

The `--workflow-smoke` release check runs these four stages and preserves
Verification state. Its manifest uses `expected_pdfs` for visible drawings and
optional `expected_hidden_pdfs` for documents that must be filtered out.


Missing part PDFs: in **Parts & PDFs**, use **Find missing online** after the local
search. PEC saves search placeholders for missing required parts and opens one
manufacturer/model search in your browser with the BOM description and remarks/location. Internal
W-/73 part numbers stay in local folder searches and are excluded from web queries. No search API key is needed. Select a missing part and use
**Attach web link** with a public HTTPS PDF or product-page URL. PEC checks for an
exact part/model identifier and can follow a matching page's PDF link. Blocked,
offline, or mismatched sources leave the existing project unchanged. Online links
remain unverified review placeholders, never dimensional approval. Add a local PDF
to run the normal comparison; local references take precedence over placeholders.


Workflow improvements:
- Supplier model matches require the complete ordered variant; extended model
  suffixes remain review leads. Internal drawing-number suffix behavior is preserved.
- Drawing evidence now includes a **Part PDF** tab with source-hashed, page-specific
  highlights for extracted dimensions. Missing coordinates remain unresolved.
- Matching measurements with unconfirmed identity show **Confirm model**;
  mismatches explain which values, units and hole quantities need attention.
- Nameplate extraction runs in a background worker with a bounded pending queue.
  **Cancel loading** discards its results; active native parsing finishes in the
  background. Outline file hashing also runs in the preview worker. Repeated
  geometry calculations reuse results tied to the loaded source and units.
- Under **Verification > Nameplate Rule**, select an outline for a native geometry
  preview and expected/actual hole values. **Geometry rules...** saves/loads portable
  JSON rules for circular cutout/mounting diameter, hole count, two-hole center
  distance, minimum rim clearance to every plate edge, and explicit inch tolerance.
  Apply a rule to selected rectangular outlines; results and the applied rule are
  included in the nameplate/verification JSON report. The universal nameplate rule
  stays 0.22-inch diameter, 0.125-inch horizontal rim clearance and height/2 center.
  Custom geometry rules require native circular holes in axis-aligned rectangular
  DXF outlines; unsupported, overlapping or unitless geometry stays REVIEW.


Faster folder searching: **Find part PDFs** reuses a saved local folder index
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

In **Parts & PDFs**, repeated references to one BOM item appear as one part row
per device. The selected row's details and drawing panes retain all supporting
material references; original BOM rows, quantities and files are unchanged.
Unlinked rows explain whether there is no match, one proposed match or multiple
possible matches. Select an NP equipment row and click **Choose BOM match** to
compare manufacturer, complete model, remarks/location and original BOM file/page.
Use **Show all BOM items** if the description differs. Selecting a row and entering
an evidence note saves a reviewed relationship without approving physical cutout
placement or measurements. Reviewed matches survive compatible searches and
project saves; changed outline content/pages invalidate them.

The **Issues** filter offers **Missing PDFs**, **Unlinked items**, **Needs review**
and **Failed measurements**. **Next issue** selects the next issue in the current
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

Online search follows the selected row. An equipment/nameplate row without a
unique BOM link looks for matching descriptions and remarks in the current BOM
and material rows, then uses the matching manufacturer/model and remarks/location
to narrow its search. Missing or ambiguous metadata produces a review message
instead of a generic CAMERA/I/O PROCESSOR search. Search context does not assign
physical ownership; it never falls back to the first missing BOM part.
Select a specific linked part before attaching a web reference.

For explicit project tag/detail references, use **Parts & PDFs > Load tag/detail
map** after organizing the outline. The supplied
[`examples/westport_tag_details.json`](examples/westport_tag_details.json) records
the 35 Westport tags and the 22 detail labels provided by the user. The import
checks the enclosure PDF revision, retains the original nameplate evidence and
shows the supplied detail beside each equipment row. CS, NP and other mapped
equipment tags share the same level. Select a row to highlight its detail labels
in the enclosure PDF. These highlights identify a detail reference; physical
placement and measurements still need verification. Unspecified details remain
unassigned (or retain existing assignments); spelling differences in BOM tags
require **Choose BOM match** rather than an automatic alias.

Following a material-list selection into **Parts & PDFs** clears issue and text
filters so that the selected item is visible. **Next issue** continues to follow
the current issue filter.

Voltage/bus reference labels such as Westport NP5 (`115kV "RED" BUS 1`) show
**Label only; no part PDF required**. They remain visible in the outline without
component lookup or unlinked-part issues. Any older component associations stay
in the inventory under parts needing an outline link. The nameplate's physical
holes still use the normal **Verification > Nameplate Rule** checks. This follows
the label description; NP5 in another project can still identify a component.

PDF searches also use the loaded drawing's material/BOM table. Configure its
**Material pages**, compare it with the actual BOM, then use **Find part PDFs**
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
falls back to normal discovery.

**Parts & PDFs** starts with all equipment, device, part and PDF branches
collapsed, including when loading a saved project or looking up a switch. Open
only the branch you need; ordinary refreshes preserve branches you opened or
closed yourself. Nameplate-table rows retain their printed order and text,
including CS switches, slash-separated tags and NP labels. Parts without an
outline link stay at the bottom. Use **Read outline** once to rebuild older
projects with the complete DEVICE / NAMEPLATE TEXT table.

**Run workflow** and **Read outline** now cross-reference every equipment label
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
references remain selectable for reconsideration but are omitted from automatic
measurement checks. Confirming one again replaces its rejection. Reviews are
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
automatic comparison.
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
requests; failures stay in the warnings and the existing **Find missing online**
and **Attach web link** controls remain available. Downloads go to the local app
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

**Run workflow** generates and opens a linked **All Parts.pdf** after PDF discovery.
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
references without readable dimensions. Found references are retained and cached;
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
reopens the completed PDF, and automatic opening also works after switching
tabs or minimizing the app. Workflow errors remain visible until the next run.

Later, use **Import All Parts PDF** in **Verification** or **BOM Verification**.
The app restores the parts list and validates the linked PDF hashes before
making them available for manual checking. Double-click a reference to open it.
Verification keeps outline/NP labels and explicitly linked engineering copies.
Rows excluded by a recorded BOM/drawing model difference show **SOURCE CONFLICT**;
matching dimensions on a review-only reference show **VALUES MATCH / REVIEW**.
Parts without a detail association and parts without a PDF remain visible.
Linked reports require access to the original PDFs. Older embedded reports
continue to restore their attached files.
Import does not change the current project's selections, reviews, or comparison
results. It does not approve measurements or placement. Ordinary PDFs and older
reports without the embedded inventory cannot be imported with this action.
Document IDs open the relevant page in the separate PDF when a valid page
hint is available, and otherwise open its first page. ZIP export remains
available when a copy of the reference files is needed.

For the current Pompano check, run `verify_pompano_all_parts_4.bat` to open
`Desktop\All Parts (4).pdf` against the previously used
`Downloads\73-454-699-02-03 Swing Panels.dxf` in Verification. The launcher uses
the source app and leaves both input files unchanged.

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
manual references after their content hashes are checked. Downloads, unrelated
models and rejected references remain excluded; automatic dimensional checks
still use the configured database drawings. Existing source diagnostics and
the selected PDF pages are retained.
