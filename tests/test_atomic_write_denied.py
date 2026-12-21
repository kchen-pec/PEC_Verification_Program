import os
import subprocess
import threading

import pytest

from output.serialization import atomic_write, create_temp_file


def test_temp_files_are_unique_and_keep_the_suffix(tmp_path):
    first = create_temp_file(tmp_path, '.pdf')
    second = create_temp_file(tmp_path, '.pdf')
    assert first != second and first.suffix == '.pdf' and first.exists()


def test_atomic_write_replaces_and_leaves_no_temp_file(tmp_path):
    target = tmp_path / 'a.json'
    atomic_write(target, lambda stream: stream.write(b'x'))
    atomic_write(target, lambda stream: stream.write('y'), mode='w')
    assert target.read_text() == 'y'
    assert [p.name for p in tmp_path.iterdir()] == ['a.json']


@pytest.mark.skipif(os.name != 'nt', reason='tempfile only hangs on Windows')
def test_write_denied_folder_fails_at_once_instead_of_hanging(tmp_path):
    user = os.environ['USERNAME']
    subprocess.run(['icacls', str(tmp_path), '/deny', f'{user}:(W)'],
                   check=True, capture_output=True)
    outcome = []

    def run():
        try:
            atomic_write(tmp_path / 'x.json', lambda stream: None)
        except Exception as error:
            outcome.append(type(error))

    try:
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(10)
        assert outcome == [PermissionError]
    finally:
        subprocess.run(['icacls', str(tmp_path), '/remove:d', user],
                       capture_output=True)
