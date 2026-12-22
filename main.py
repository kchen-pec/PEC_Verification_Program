"""Command-line entry point; see pipeline/cli.py for the commands."""

import sys

from pipeline.cli import run

if __name__ == "__main__":
    run(sys.argv[1:] or ["--help"])
