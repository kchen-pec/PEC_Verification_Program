"""Shared PDF support."""


def check_pdf_diagnostics(location):
    """Reject partial reads while allowing unsupported interactive 3D content."""
    import pymupdf

    messages = [
        line
        for line in pymupdf.TOOLS.mupdf_warnings().splitlines()
        if line.strip()
        and 'cannot create appearance stream for 3d annotations'
        not in line.lower()
    ]
    if messages:
        raise ValueError(
            f'PDF {location} needs review: {messages[0][:240]}'
            + (f' ({len(messages)} diagnostics)' if len(messages) > 1 else '')
        )
