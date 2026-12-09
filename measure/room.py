import math

import cv2
import numpy as np

from measure.calibration import create_calibration_matrix


def measure_wall(
    a4_corners: list[tuple[float, float]],
    wall_corners: list[tuple[float, float]],
) -> tuple[float, float]:
    """Measure a wall polygon in meters using an A4 reference on the same plane."""
    matrix = create_calibration_matrix(a4_corners)
    if len(wall_corners) != 4:
        raise ValueError("Select exactly four wall corners.")
    try:
        corners = np.asarray(wall_corners, dtype=np.float32)
    except (TypeError, ValueError) as error:
        raise ValueError("Wall corners must be numeric coordinates.") from error
    if corners.shape != (4, 2) or not np.isfinite(corners).all():
        raise ValueError("Wall corners must be four finite x/y coordinates.")
    if not cv2.isContourConvex(corners.reshape((-1, 1, 2))):
        raise ValueError("Wall corners must form a convex polygon.")
    mapped = cv2.perspectiveTransform(corners.reshape((1, 4, 2)), matrix)[0]
    top = float(np.linalg.norm(mapped[1] - mapped[0]))
    bottom = float(np.linalg.norm(mapped[2] - mapped[3]))
    left = float(np.linalg.norm(mapped[3] - mapped[0]))
    right = float(np.linalg.norm(mapped[2] - mapped[1]))
    width_m = (top + bottom) / 2000
    height_m = (left + right) / 2000
    if not math.isfinite(width_m) or not math.isfinite(height_m):
        raise ValueError("Wall corners could not be measured.")
    return width_m, height_m


def room_from_walls(walls: list[dict]) -> tuple[dict, list[str]]:
    """Aggregate saved wall captures; absent orientations remain explicitly unknown."""
    grouped = {"length": [], "width": []}
    heights = []
    shelved_area = 0.0
    for wall in walls:
        orientation = wall.get("orientation")
        if orientation not in grouped:
            continue
        width_m = wall.get("width_m")
        height_m = wall.get("height_m")
        if not isinstance(width_m, (int, float)) or not isinstance(height_m, (int, float)):
            continue
        grouped[orientation].append(float(width_m))
        heights.append(float(height_m))
        if wall.get("shelved") is True:
            shelved_area += float(width_m) * float(height_m)
    length = sum(grouped["length"]) / len(grouped["length"]) if grouped["length"] else None
    width = sum(grouped["width"]) / len(grouped["width"]) if grouped["width"] else None
    height = sum(heights) / len(heights) if heights else None
    reviews = []
    if length is None:
        reviews.append("A length-oriented wall capture is missing.")
    if width is None:
        reviews.append("A width-oriented wall capture is missing.")
    if height is None:
        reviews.append("Room height is unknown because no wall was measured.")
    return (
        {
            "length_m": length,
            "width_m": width,
            "height_m": height,
            "shelved_wall_area_m2": shelved_area if shelved_area else None,
            "scale_method": "A4 scale from saved wall captures",
            "confidence": 0.5 if not reviews else 0.25,
        },
        reviews,
    )
