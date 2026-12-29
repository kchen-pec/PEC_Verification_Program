from desktop_app import window_title


def test_title_shows_the_bundled_release_version(tmp_path):
    assert window_title(tmp_path) == 'Panel Part Verification'
    (tmp_path / 'version.txt').write_text('v1.2.3\r\n', encoding='utf-8')
    assert window_title(tmp_path) == 'Panel Part Verification v1.2.3'
