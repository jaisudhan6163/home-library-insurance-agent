from __future__ import annotations

import math

import numpy as np

from measure.calibration import measure_rectangle


ART_CATEGORIES = {"art", "portrait"}


def normalize_item_observations(
    observations: list,
    image_shape: tuple[int, ...],
    *,
    frame_ref: str,
    calibration_matrix: np.ndarray | None = None,
) -> list[dict]:
    """Convert Gemini's visual observations into packet-safe, unsourced records."""
    height, width = image_shape[:2]
    normalized = []
    for observation in observations:
        if not isinstance(observation, dict):
            continue
        category = observation.get("category")
        if not isinstance(category, str) or not category.strip():
            continue
        confidence = observation.get("confidence", 0)
        if (
            not isinstance(confidence, (int, float))
            or isinstance(confidence, bool)
            or not math.isfinite(confidence)
            or not 0 <= confidence <= 1
        ):
            confidence = 0.0
        category = category.strip()[:80]
        legible = observation.get("legible") is True and confidence >= 0.8
        dimensions = {"w": None, "h": None, "d": None}
        bbox = observation.get("bbox_norm")
        if calibration_matrix is not None and isinstance(bbox, list) and len(bbox) == 4:
            try:
                coordinates = [float(value) for value in bbox]
                if all(0 <= value <= 1 for value in coordinates):
                    w_cm, h_cm = measure_rectangle(
                        (
                            coordinates[0] * width,
                            coordinates[1] * height,
                            coordinates[2] * width,
                            coordinates[3] * height,
                        ),
                        calibration_matrix,
                    )
                    dimensions.update(w=round(w_cm, 2), h=round(h_cm, 2))
            except (TypeError, ValueError):
                pass
        item = {
            "id": "",
            "category": category,
            "description": observation.get("description", "")[:500]
            if isinstance(observation.get("description"), str) else "",
            "material": observation.get("material", "")[:120]
            if isinstance(observation.get("material"), str) else "",
            "brand_model": observation.get("brand_model", "")[:200]
            if legible and isinstance(observation.get("brand_model"), str) else "",
            "frame_ref": frame_ref,
            "dimensions_cm": dimensions,
            "confidence": float(confidence),
            "replacement_cost": {},
        }
        art_is_print = observation.get("art_type") == "print"
        item["status"] = "needs_appraisal"
        if art_is_print:
            item["art_type"] = "print"
        normalized.append(item)
    return normalized
