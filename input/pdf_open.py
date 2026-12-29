"""Open a PDF so that a damaged one fails like any other unreadable file."""

from contextlib import contextmanager


@contextmanager
def reading_pdf(*args, **kwargs):
    """pymupdf.open, with MuPDF's own errors raised as RuntimeError.

    MuPDF's errors subclass only Exception, so one damaged PDF got past every
    handler for a bad file and aborted the whole search or report.
    """
    import pymupdf

    try:
        with pymupdf.open(*args, **kwargs) as document:
            yield document
    except pymupdf.mupdf.FzErrorBase as error:
        raise RuntimeError(f'Damaged PDF: {error}') from error
