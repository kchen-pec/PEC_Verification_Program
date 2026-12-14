Panel Part Verification for Windows
Report Matching build 2026-11-03

Extract this ZIP into a new folder and run PanelPartVerification.exe.
The title should include Report Matching 2026-11-03.
Keep the whole extracted folder together.

COMPARE A PANEL WITH PARTS (Verification tab)
1. Click Choose Panel DXFs and select all relevant panel sheets.
2. Click Add Part Drawings and select part DXFs, PDFs or reviewed JSON files.
3. Click Prepare and Assign Parts. Select each detail and the part drawings
   that belong to it, then click Verify assigned details.
4. Check the results and source previews. Use Assign Detail Components to
   assign single dimensions and Manual Correction to fix misread values.
5. Click Save JSON Report.

PASS means the panel values in scope match the part values. A panel dimension
that could not be read or verified keeps the detail at REVIEW until you correct
it. PASS does not approve the model, revision or physical placement.

FIND PART PDFs (BOM Verification tab)
1. Under Project files choose the material list, BOM PDFs and outline, and
   enter the material pages and the outline label page. Open PDF search folders
   to set the folders to search.
2. Click Run workflow. It compares the material list with the BOM, builds the
   parts from the outline, searches for part PDFs and writes All Parts.pdf.
   It then switches to Verification and loads those parts, asking for the panel
   DXFs if none are chosen. If Verification already has results, the PDF opens
   instead; click Verify parts to replace them.
3. Use 1. Material & BOM to review differences and 2. Parts & PDFs to review
   drawings: Choose BOM match, Open PDF, Add PDF, Review PDF, Reject PDF.
4. Turn on Details / settings for outline groups, control switches and search
   issues. Use Refresh folders after PDFs are added, moved or replaced.
5. Use Project > Save project / Load project to keep your reviews.

VERIFY AN ALL PARTS REPORT
In Verification, choose the panel DXFs, then click Import All Parts PDF and
choose the report. The app compares every listed PDF with the selected details.
The report links to the original PDFs, so their folders must stay available.

The first OCR run may need internet access to download recognition models.
Your drawings are not included. Source PDFs are never modified.
