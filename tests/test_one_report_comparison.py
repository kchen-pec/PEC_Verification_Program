"""UI files compare report parts through compare_report_record only.

The import, assigned-detail and manual-correction paths each had their own copy
of the rules, and the correction path once skipped them.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_ui_files_use_the_one_report_comparison():
    for path in [*ROOT.glob('*.py'), *ROOT.glob('pipeline/*.py')]:
        found = re.search(r'\bcompare_report_part\b', path.read_text('utf-8'))
        assert not found, (
            f'{path.name}: call compare_report_record from '
            'comparison/report_verification.py, not compare_report_part'
        )
