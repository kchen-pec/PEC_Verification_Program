# Panel Part Verification

Panel Part Verification compares dimensions in labeled panel details with dimensions from part drawings. The desktop app accepts a **panel DXF** and part **DXF, PDF, or reviewed JSON** files. It shows the source drawings beside the comparison so you can inspect each result.

The app checks mechanical dimensions such as cutouts, diameters, and supported thread callouts. It does not check wiring or electrical connectivity. Each project can use its own set of part files; the desktop workflow does not require a shared parts database or a BOM.

## Open the desktop app

### Windows package

Download and extract `PanelPartVerification-Windows-x64.zip`, then run `PanelPartVerification.exe` inside the extracted folder. Keep the other files in that folder with the EXE. The package includes the Python dependencies, but your drawings and project data stay wherever you keep them.

The first PDF OCR run may need internet access to download recognition models. Later runs can use the cached models.

### From source

On Windows, double-click `run_desktop_app.bat`. To launch it from PowerShell with the project's virtual environment:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe desktop_app.py
```

## Compare a panel with parts

1. Click **Choose Panel DXF** and select the panel drawing. The desktop app requires a DXF for the panel. Export DWG files to DXF in your CAD application before selecting them.
2. Click **Add Part Drawings** and select one or more part DXFs, PDFs, or reviewed JSON files. You can add files in multiple batches. Click **Clear Parts** to start a different set.
3. Choose **Displayed values** or **Verified measurements**. Displayed values is the default desktop mode. Verified measurements requires reviewed evidence and applies stricter checks.
4. Click **Compare Parts**. Select a detail or part in the results list to see the panel detail, the part drawing, and their measurement tables.
5. Resolve uncertain PDF evidence, assign requirements to the correct parts, and correct extraction mistakes as needed. The result updates after you apply an assignment or correction.
6. Click **Save JSON Report** to save the current comparisons, assignments, layout review, and manual corrections.

**Choose Panel DXF** accepts only DXF. **Extract PDF Dimensions** is for *part* PDF evidence and can be used before you choose a panel. The separate command-line `prepare` workflow can extract configured panel PDF pages, but that does not make a panel PDF a desktop comparison input.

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

The comparison has four tabs:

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
