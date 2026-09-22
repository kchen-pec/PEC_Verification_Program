# DXF regression suite

Run from the project folder:

```powershell
.\run_dxf_tests.bat
```

Or run Python directly:

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -p test_dxf_regression.py -v
```

The suite contains **76 independently reported tests**:

| Coverage | Cases |
| --- | ---: |
| Displayed values, diameter/radius spellings, Unicode, unsupported annotations | 24 |
| Comparison of two separately generated DXFs: PASS, FAIL, REVIEW, duplicates, quantities, units, precision | 24 |
| Native linear and X/Y ordinate dimensions, display overrides, rounding and units | 12 |
| Actual captions versus repeated full-panel references, entity order and positive/negative coordinates | 8 |
| Five existing DXFs in `cad/`, including swing-panel and camera-port dimensions | 5 |
| PNG previews rendered from generated DXFs at three coordinate locations | 3 |

Fixtures are real DXF files written into temporary folders and cleaned up after each test. Existing `cad/` files are read only. The tests do not use PDFs, OCR, network services, files in Downloads, or the GUI.

Every parameterized case has a separate descriptive unittest name. Expected values and statuses are specified in the test data, rather than copied from the extractor's results. The source drawings in `cad/` are required; a missing regression drawing fails its test.

Unsupported slots, chamfers, tolerances, and ambiguous annotations must stay REVIEW. A PASS in displayed-values mode means the displayed requirements match, not that CAD geometry or unspecified units have been verified. These tests cover known regressions and representative cases; they do not certify every possible DXF layout.
