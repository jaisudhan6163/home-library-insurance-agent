import re
from difflib import SequenceMatcher

import numpy as np
from measure.calibration import measure_rectangle


def box_iou(
    left: tuple[float, float, float, float],
    right: tuple[float, float, float, float],
) -> float:
    left_x1, left_y1, left_x2, left_y2 = left
    right_x1, right_y1, right_x2, right_y2 = right
    intersection_width = max(0.0, min(left_x2, right_x2) - max(left_x1, right_x1))
    intersection_height = max(0.0, min(left_y2, right_y2) - max(left_y1, right_y1))
    intersection = intersection_width * intersection_height
    left_area = max(0.0, left_x2 - left_x1) * max(0.0, left_y2 - left_y1)
    right_area = max(0.0, right_x2 - right_x1) * max(0.0, right_y2 - right_y1)
    union = left_area + right_area - intersection
    return intersection / union if union else 0.0


def duplicate_spine(
    existing_books: list[dict],
    *,
    shelf: str,
    bbox_norm: tuple[float, float, float, float],
    text: str,
    iou_threshold: float = 0.6,
    text_threshold: float = 0.9,
) -> bool:
    normalized_text = " ".join(re.findall(r"[a-z0-9]+", text.casefold()))
    for book in existing_books:
        if book.get("shelf") != shelf:
            continue
        existing_box = book.get("bbox_norm")
        if existing_box and box_iou(tuple(existing_box), bbox_norm) >= iou_threshold:
            return True
        existing_text = " ".join(
            re.findall(r"[a-z0-9]+", str(book.get("spine_text") or book.get("title") or "").casefold())
        )
        if normalized_text and existing_text and SequenceMatcher(
            None, normalized_text, existing_text, autojunk=False
        ).ratio() >= text_threshold:
            return True
    return False


def measure_spine(
    box: tuple[int, int, int, int], matrix: np.ndarray | None
) -> tuple[float | None, float | None]:
    if matrix is None:
        return None, None
    x, y, width, height = box
    thickness, spine_height = measure_rectangle(
        (x, y, x + width, y + height), matrix
    )
    return spine_height, thickness
