"""Known word boxes reuse recognition, retaining full OCR for uncertain values."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pytest

from ocr.engine import fix_vertical_dimensions


def reader(results):
    recognize = Mock(side_effect=lambda images, **options: iter(results))
    return (
        SimpleNamespace(
            paddlex_pipeline=SimpleNamespace(text_rec_model=recognize)
        ),
        recognize,
    )


def word(text='1.25 inch'):
    return dict(
        text=text, confidence=0.6, bbox=dict(x0=10, y0=10, x1=30, y1=150)
    )


def test_known_word_reads_both_rotations_without_redetecting():
    model, recognize = reader(
        [
            dict(rec_text='1.25 inch', rec_score=0.99),
            dict(rec_text='bad', rec_score=0.2),
        ]
    )
    with patch(
        'ocr.engine.run_ocr',
        side_effect=AssertionError('Known box should not run detection again'),
    ):
        result = fix_vertical_dimensions(
            model, np.zeros((200, 100, 3), dtype=np.uint8), [word()]
        )
    assert result[0]['text'] == '1.25 inch' and result[0]['confidence'] == 0.99
    assert result[0]['bbox'] == word()['bbox']
    assert len(recognize.call_args.args[0]) == 2


def test_agreeing_reading_keeps_stronger_original_without_redetecting():
    original = word()
    original['confidence'] = 0.999
    model, _ = reader(
        [
            dict(rec_text='1.25 inch', rec_score=0.98),
            dict(rec_text='bad', rec_score=0.2),
        ]
    )
    with patch(
        'ocr.engine.run_ocr',
        side_effect=AssertionError(
            'Two agreeing strong readings do not need detection again'
        ),
    ):
        result = fix_vertical_dimensions(
            model, np.zeros((200, 100, 3), dtype=np.uint8), [original]
        )
    assert result == [original]


@pytest.mark.parametrize(
    'reading,score',
    [
        ('1.5 inch', 0.99),
        ('-1.25 inch', 0.99),
        ('1.25 mm', 0.99),
        ('1.25 inch', 0.7),
        ('1.25 inch', float('nan')),
        ('1.25 inch', True),
    ],
)
def test_changed_values_units_or_uncertainty_keep_full_ocr(reading, score):
    model, _ = reader(
        [
            dict(rec_text=reading, rec_score=score),
            dict(rec_text='bad', rec_score=0.2),
        ]
    )
    with patch(
        'ocr.engine.run_ocr',
        return_value=[dict(text='1.25 inch', confidence=0.995)],
    ) as full:
        result = fix_vertical_dimensions(
            model, np.zeros((200, 100, 3), dtype=np.uint8), [word()]
        )
    assert full.call_count == 2 and result[0]['text'] == '1.25 inch'


def test_malformed_recognizer_results_fall_back():
    model, _ = reader([dict(wrong='shape')])
    with patch('ocr.engine.run_ocr', return_value=[]) as full:
        assert fix_vertical_dimensions(
            model, np.zeros((200, 100, 3), dtype=np.uint8), [word()]
        ) == [word()]
    assert full.call_count == 2


def test_batch_progress_cancellation_propagates():
    model, _ = reader([dict(rec_text='1.25 inch', rec_score=0.99)] * 2)

    def cancel(message):
        raise InterruptedError('stop')

    with pytest.raises(InterruptedError), patch('ocr.engine.run_ocr') as full:
        fix_vertical_dimensions(
            model,
            np.zeros((200, 100, 3), dtype=np.uint8),
            [word()],
            progress=cancel,
        )
    full.assert_not_called()


def test_pdf_batch_reuses_model_and_retries_after_failure(
    tmp_path, monkeypatch
):
    from input.pdf_dimensions import extract_pdf_dimensions
    from test_bom_pdf_inventory import make_pdf

    files = [tmp_path / f'part-{index}.pdf' for index in range(3)]
    for pdf in files:
        make_pdf(pdf, ['scan'])
    image = np.zeros((40, 50, 3), dtype=np.uint8)

    def tiles(page, callback, dpi, **options):
        callback(image)
        return iter([])

    monkeypatch.setattr('input.pdf_dimensions._ocr_tiles', tiles)
    factory = Mock(side_effect=[object(), object()])
    monkeypatch.setattr('ocr.engine.create_ocr', factory)
    infer = Mock(return_value=[])
    monkeypatch.setattr('ocr.engine.run_ocr', infer)
    engine = []
    extract_pdf_dimensions(files[0], 'one', ocr_engine=engine)
    extract_pdf_dimensions(files[1], 'two', ocr_engine=engine)
    assert factory.call_count == 1 and len(engine) == 1
    infer.side_effect = RuntimeError('transient OCR failure')
    extract_pdf_dimensions(files[2], 'three', ocr_engine=engine)
    assert not engine
    infer.side_effect = None
    extract_pdf_dimensions(files[2], 'three', ocr_engine=engine)
    assert factory.call_count == 2
