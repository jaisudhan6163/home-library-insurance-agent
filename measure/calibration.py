import cv2
import numpy as np


A4_WIDTH_MM = 210.0
A4_HEIGHT_MM = 297.0


def create_calibration_matrix(corners: list[tuple[float, float]]) -> np.ndarray:
    """Map A4 corners (top-left, clockwise) to a 210 x 297 mm plane."""
    if len(corners) != 4:
        raise ValueError("Select exactly four A4 corners.")
    try:
        source = np.asarray(corners, dtype=np.float32)
    except (TypeError, ValueError) as error:
        raise ValueError("A4 corners must be numeric coordinates.") from error
    if source.shape != (4, 2) or not np.isfinite(source).all():
        raise ValueError("A4 corners must be finite x/y coordinates.")
    contour = source.reshape((-1, 1, 2))
    if not cv2.isContourConvex(contour):
        raise ValueError("The A4 corners must form a convex shape.")
    if abs(cv2.contourArea(contour)) < 1000:
        raise ValueError("The selected A4 area is too small.")
    target = np.asarray(
        [[0, 0], [A4_WIDTH_MM, 0], [A4_WIDTH_MM, A4_HEIGHT_MM], [0, A4_HEIGHT_MM]],
        dtype=np.float32,
    )
    return cv2.getPerspectiveTransform(source, target)


def measure_rectangle(
    box: tuple[float, float, float, float], matrix: np.ndarray
) -> tuple[float, float]:
    """Return the width and height, in cm, of an image-space rectangle."""
    try:
        x1, y1, x2, y2 = (float(value) for value in box)
    except (TypeError, ValueError) as error:
        raise ValueError("The selection must contain four numeric coordinates.") from error
    if not np.isfinite([x1, y1, x2, y2]).all():
        raise ValueError("Selection coordinates must be finite.")
    if x2 <= x1 or y2 <= y1:
        raise ValueError("The selection must have non-zero width and height.")
    corners = np.asarray(
        [[[x1, y1], [x2, y1], [x2, y2], [x1, y2]]], dtype=np.float32
    )
    mapped = cv2.perspectiveTransform(corners, matrix)[0]
    if not np.isfinite(mapped).all():
        raise ValueError("The selection cannot be measured with this calibration.")
    top = np.linalg.norm(mapped[1] - mapped[0])
    bottom = np.linalg.norm(mapped[2] - mapped[3])
    right = np.linalg.norm(mapped[2] - mapped[1])
    left = np.linalg.norm(mapped[3] - mapped[0])
    return float((top + bottom) / 20), float((left + right) / 20)
