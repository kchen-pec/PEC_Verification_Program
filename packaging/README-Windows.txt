Panel Part Verification for Windows
Report Matching build 2026-11-03

Extract this ZIP into a new folder and run PanelPartVerification.exe.
The title should include Report Matching 2026-11-03.

R10 shows one or two best drawing suggestions per part. It ranks the part/model,
mounting/cutout purpose and current project evidence. Byte-identical copies with
the same page coverage are grouped; same-name files with different bytes remain
distinct. Project BOMs and comment packs stay outside the drawing shortlist.
Suggestions do not approve a model/revision or physical location. Originals stay
accessible through Show more PDFs and Use selected PDF. Every BOM row/device
location and existing manual choice/review is retained. Verification is unchanged.

R9 remembers PDF dimensions and completed numerical checks locally. Repeated
runs validate source contents before reuse. Changed PDFs/pages/settings/code
invalidate extraction; changed DXF contents/rules invalidate numerical results.
Damaged/unwritable caches fall back to fresh checks; failed OCR is retried.
The status reports saved checks reused. Cache location:
  %TEMP%\PanelPartVerification\bom-checks

Exact model mounting/cutout/dimensional drawings take priority over generic
references and weaker family leads. Explicit selections and reviews win.
Every original BOM row and PDF candidate stays in the inventory. Show more
PDFs and Use selected PDF allow checking deferred drawings.

Ambiguous drawings are grouped under Choose drawing. Parts show a simple
next action and a reason: Missing PDF, Choose drawing, Dimensions need review,
Measurement mismatch or Measurements match. Matching dimensions do not
approve the model/revision or physical placement. Verification is unchanged.

R8 keeps PDF checking responsive by updating measurement rows in place.
Each live worker message contains the newly checked PDF, rather than copying
all earlier checks. The event loop processes bounded batches so clicks and
scrolling can run. Results, counts, source guards and cancel behavior remain
intact; OCR updates replace the same PDF's result. Filename-purpose caching
is bounded and does not cache measurements or approve identity.
Large/scanned PDF extraction still takes time. Open PDF remains available
during checking. The independent Verification controls are unchanged.

R7 batches PDF-text cache writes while keeping all search matches. Damaged or
locked caches no longer make readable PDFs look missing. Cached text is
checked for source changes, and mounting-first order survives content search.
Corrupt outline/material OCR caches are regenerated. Invalid page ranges
are rejected before allocating them. Outline file/page settings are saved
even before grouping succeeds. Failed saves keep the previous project file;
inventory saving accepts JSON and cannot overwrite a source PDF.
If no legend is found, the message identifies the selected PDF page and
points to Project files > Label page. For Pompano, the legend is on page 12.

R6 reduces PDF search work by parsing filenames once for all BOM rows and
reusing supplier-folder checks. Search coverage and candidate results are
preserved. Large filename and folder passes can now be canceled promptly.
PDF text matches reuse existing candidate lookups and keep manual choices.
Server scans and reading uncached PDF contents still take time.

R5 prioritizes mounting, cutout, drilling and dimensional drawings that already
match the part/model. This order is shared by searches, Part Tree, BOM Part PDFs
and Checks. Elementary diagrams join manuals, wiring and schematics as supporting
references. Show more PDFs or a filename search makes those references accessible;
explicitly selected/reviewed PDFs remain visible. Existing checked results and
counts are preserved. Drawing-purpose words do not approve a model or revision.

R4 adds \\Synology_NAS\Engineering to the default PDF search folders.
Searches include its subfolders. Overlapping folders are scanned once after
successful coverage; inaccessible folders remain reported as search issues.
Saved projects keep their chosen folder lists. Add the Engineering path to
an existing saved project's folder list and search again to include it.

R3 fixes Browse-style Windows paths being incorrectly treated as changed
inputs. Forward and backward slashes now identify the same source file;
material results and outline links stay connected during Run workflow.

One connected workflow inside BOM Verification:
1. Choose the material list, actual BOM, outline and panel DXF in Project files.
   Enter material pages and the outline Label page for this project.
   Open PDF search folders to edit the folder list (one path per line).
2. Click Run workflow. It compares the material list, builds the outline part
   tree, searches for BOM PDFs once, and compares available measurements.
3. Select a part and use Material row, Part tree, Part PDFs or Checks to follow
   that same row, including its chosen PDF. Missing links stay visible for review.
4. Checks lists material/BOM results beside each PDF's measurement result and
   matching DXF detail. A measurement PASS does not clear a material difference.
5. PDF additions, identity reviews and part-type corrections are shared across
   the BOM tools. Identity review does not confirm a physical cutout placement.
6. Save project / Load project retains the material report, tree, PDF reviews,
   folder list and completed checks. Older inventories can still be loaded;
   run the workflow to populate missing material evidence.

The main Verification tab keeps its independent files, controls and results.
BOM comparison buttons show the BOM Checks view without changing that tab.
Reruns retain reviews supported by the same source evidence. Changed panels
require placement review again. Manual part types survive PDF rescans/updates.

Use the same workflow for another project:
- Choose that project's actual BOM, panel DXF, outline PDF and label page.
  The initial label page is 1; set the page that contains your nameplate legend.
- BOM columns are detected from headings and table geometry. Different titles,
  positions, sizes, column order and standard heading spellings are supported.
  Vendor/model columns can be combined; unsupported or incomplete tables fail
  visibly rather than report a complete inventory.
- N and NP nameplate labels are read from the selected drawing. Equipment IDs
  come from the material section and outline; no Pompano identifiers are assumed.
- Brand-only material references need review for every manufacturer. Matching
  device evidence can still link a row; a manufacturer name alone cannot pass.
- Loading a saved project clears previous drawings and filters when the new
  inventory does not specify them. Different BOM files do not inherit PDF reviews.
- Rebuild older inventories with Find part PDFs after updating. The BOM reader
  also prevents section headings from being appended to quantities.
- Old outline parsing refreshes with the current rules. Explicit equipment and
  exact part reviews are retained when the same drawing evidence still agrees.
- Search folders remain configurable. Scanned BOMs and unsupported legends
  may need another extraction method or manual review; no schematic is required.

See all comparison results together:
- Click a group's "X/Y parts checked" count in Cutout check, or select a group
  and click Comparison summary. No need to open each part individually.
- The summary lists every checked PDF with its own result and matching DXF detail.
  Multiple PDFs for one part appear separately; shared device references count once.
- Choose All or Not checked to see the parts/PDFs still waiting.
  Read scan and PDF errors are checked attempts, never a measurement PASS.
- The window updates as checks finish. Double-click a PDF to open it.
- Counts refer to BOM parts; the summary also shows the separate PDF count.

Control switch lookup in BOM Verification > BOM Part PDFs:
- Switch part/PDF candidates appear under the NP outline groups immediately.
  The group count shows PDFs found, separately from PDF reviews or dimension PASS.
  Paired tags are shown together for review until you confirm the specific tag.
- Choose Outline switch, then Device tag. The app follows the exact BOM
  Location to its part number and PDF choices. Double-click a PDF to open it.
- Show switches displays clickable blue outline labels; zoom and pan still work.
- Pompano prints NP labels, not individual switch tags. Paired tags need your
  drawing evidence. Confirm link saves your mapping with a note. Clear link
  removes that mapping; All parts returns to the full inventory.
- Model differences and ambiguous parts remain marked for review. Numerical
  DXF comparisons keep their own results. Saved mappings survive a rescan.

Find and compare parts
1. Open BOM Verification > 3. BOM Part PDFs.
2. Choose the actual BOM, panel DXF and outline PDF in Project files.
3. Choose the correct outline label page for the project.
4. Enter PDF search folders, one per line, or use Add folder.
5. Click Find part PDFs. Measurements compare automatically when a suitable
   PDF is available. Missing PDFs do not stop the other parts.

The tree follows Equipment > Device > Part > PDF.
Search NP7, R2-1, a part number or a PDF filename.
Kind shows Electrical, Mechanical, Both or Review.
Select a device or part to see its outline and material-list highlights.
Double-click a model/part or PDF entry to open its drawing in your PDF viewer.
If several PDFs/revisions match, expand the part and double-click the PDF you
want to view. Equipment and device groups expand normally.

Less clutter
- Full part/model matches are shown first.
- The search scans every configured folder and its subfolders. The status shows
  folder/PDF counts; Details / settings > Search issues shows each folder result.
- Internal part numbers match whole numbers in filenames. PDFs in numbered
  part folders also appear as suggestions. W-number parts use manufacturer info.
- BOM type codes such as OTTA 6, RT-8 and MCB-10 are also searched. Shared
  internal drawing numbers can locate component/assembly drawings for review.
- Every configured PDF is checked automatically, with likely supplier drawings
  first and generic filenames included. Cached OCR searches image-bearing pages
  throughout each document. Exact identifiers and matching pages are recorded.
  First-time OCR can take several minutes; changed content invalidates reuse.
- OCR matches, unrelated assembly mentions and catalogue pages without applicable
  mounting dimensions need review. Search issues
  shows folder coverage, readable PDF counts and PDFs without native text.
- Generic words and shared types remain reviewable leads. A pushbutton's MCB-10
  code does not make it a miniature circuit breaker. Model/variant review is
  separate from a numeric measurement PASS.
- Keywords such as HMI and specific device types can find additional PDFs.
  HMI does not match Ohmite or longer unrelated words. Plausible mounting
  drawings are compared individually even when their filename omits the full
  model number. Manuals and unrelated family documents stay behind Show more.
- Each compared PDF shows its measurement result and matching DXF detail.
  PASS means all extracted cutout requirements match that detail. A partial
  numeric match cannot pass. Model/revision and physical placement notes are
  kept separately; comparison does not choose a revision for you.
- Results appear as each PDF finishes. Other drawings cannot hold completed
  PASS results until the end of the BOM. Progress is visible above the tree.
- Readable PDFs compare first. Scanned/outlined drawings show Read scan when
  OCR is needed. Details / settings > Read scanned PDFs enables that slower
  second stage; completed results remain visible and Open PDF remains usable.
- Cancel keeps completed checks and reviewed PDF selections. Changed inputs
  reject results from older comparisons.
- Separate CUTOUT labels are linked to a unique adjacent dimension. Clear
  native PDF values can pass; OCR or ambiguous/edited readings need review.
- Matching PDFs stay visible automatically. Both Pompano SEL-2411 plate PDFs
  match DETAIL A's 5.47 x 7.36 inch cutout.
- When no full model match is found, up to three useful suggestions appear.
- Show more PDFs reveals weak matches, manuals and supporting documents.
- Details / settings reveals source paths, review notes and group controls.
- Fuses, fuse holders, fuse blocks and relays are removed from the active parts view,
  PDF search and cutout comparison. Original BOM rows remain in saved data.
- Saved/manual PDF choices stay visible.

Checking a PDF
Open PDF to check its model, revision and mounting dimensions.
Use selected PDF compares your choice. Review PDF opens pages and review notes;
Confirm PDF records your review. Compare available PDFs shows BOM Checks.
Possible match means uncertain readings need review. PASS refers to matching
mounting measurements; physical placement still needs checking. Multiple
applicable revisions are compared separately and need your model/revision choice.

Save / Load inventory keeps your folder list, grouping and PDF reviews.
Recompare available checks PDFs replaced in place. Find part PDFs searches
again when the library changes. Source PDFs are never modified.
After opening an older inventory, click Find part PDFs to run the improved search.
Current source workflow: Material & BOM, Parts, and Part PDFs are the three
discovery steps. Verify measurements manually in the separate Verification tab.
Opening a part uses its visible drawings; hidden project PDFs cannot override them.
Loading an inventory refreshes dimensional evidence in the background. Find part
PDFs still rescans the folders when documents have been added or removed.
Recompare available checks existing candidates; it does not rescan folders.

Part Tree remains available for reviewed cutout assignments. Its technical
controls are under Details / settings. No schematic is required.
Material List / BOM still checks the full material list against the actual BOM.

The first OCR run may need internet access to download recognition models.
Your drawings are not included. OCR caches use Windows Local AppData.
DRAWING CATALOGUE
In Parts & PDFs, run Find part PDFs, then open Drawing catalogue.
Export the CSV request list, ask engineering to supply PDF paths or drawing
numbers, and import their completed CSV. Imported links require model/revision
review; CSV approvals are never trusted. Confirm PDF saves a review against the
current PDF contents. Changed or unavailable files require review again.
The normal view shows up to two suggestions per part; Show more PDFs retains
access to other screened candidates. Every BOM row stays in the inventory.
Test search against known drawings accepts a separately verified CSV with PDF
paths and reports first-two retrieval separately from inaccessible references.
It does not measure mounting accuracy or grant access to restricted folders.

VERIFY AN ALL PARTS REPORT
1. Open Verification and choose the panel DXF files (select all relevant sheets).
2. Click Import All Parts PDF and choose the report exported by Run workflow.
3. The application checks every listed PDF reference and compares its extracted
   dimensions with the selected DXF details. Existing extraction/OCR caches are reused.
Shared PDFs retain separate BOM rows and model-page selections. Alternatives are
checked independently. Rows with missing or changed references stay in the results.
Expand a part and PDF to inspect the DXF detail comparisons; Save Report retains
BOM row context with each check. VALUES MATCH describes numerical agreement;
model, page applicability and physical placement still require review. OCR values
remain possible matches until their source measurements are reviewed.
The report links to original PDFs, so their local/network folders must be available.
Cancel verification stops the batch; completed extraction caches remain reusable.

To speed up report checks, enable Use model pages (faster) in Verification.
This adds known model-page selections when the report has no explicit page hint,
including mounting pages noted in a PDF filename. Pages outside the selection
are not checked; leave the option off to retain the original report page scope.
Repeated PDF previews are rendered once per file/page during the batch.
