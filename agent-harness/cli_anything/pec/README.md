# cli-anything-pec

Command-line harness for the PEC Panel Part Verification app. It runs the app's
`main.py` as a subprocess, so extraction and comparison are the app's own code.

## Install

From the repository root, with the app's `venv` already set up:

```powershell
.\venv\Scripts\python.exe -m pip install -e agent-harness
.\venv\Scripts\Activate.ps1
cli-anything-pec --help
```

The command is on `PATH` only while the venv is active (or call
`.\venv\Scripts\cli-anything-pec.exe`). `PEC_ROOT` points at the repository if
you install it some other way; `PEC_PYTHON` overrides the app's interpreter.

Commands, examples and limits: [skills/SKILL.md](skills/SKILL.md).

The project file is saved after every change, including in the REPL;
`--dry-run` prevents it.

## Test

```powershell
$env:CLI_ANYTHING_FORCE_INSTALLED = "1"
python -m pytest agent-harness -v -s
```

A plain `python -m pytest` runs only the app's tests.
