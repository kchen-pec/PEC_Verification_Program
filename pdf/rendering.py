"""PDF page rendering."""

import cv2
import fitz
import numpy as np


def render_page(
    page,
    dpi
):

    zoom = (
        dpi
        / 72
    )

    matrix = fitz.Matrix(
        zoom,
        zoom
    )

    pixmap = page.get_pixmap(
        matrix=matrix,
        alpha=False
    )

    image = np.frombuffer(
        pixmap.samples,
        dtype=np.uint8
    )

    image = image.reshape(
        pixmap.height,
        pixmap.width,
        pixmap.n
    )

    image = cv2.cvtColor(
        image,
        cv2.COLOR_RGB2BGR
    )

    return image
