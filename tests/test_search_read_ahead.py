from input.pdf_search import _read_ahead


def test_read_ahead_keeps_order_and_each_file_keeps_its_own_error():
    def look(path):
        if path == 3:
            raise OSError('unreadable')
        return path * 2

    seen = []
    for path, future in _read_ahead(range(30), look):
        seen.append((path, 'error' if future.exception() else future.result()))
    assert seen == [(n, 'error' if n == 3 else n * 2) for n in range(30)]
