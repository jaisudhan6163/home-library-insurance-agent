from __future__ import annotations

from typing import Callable

import numpy as np

from live.gemini_client import GeminiRequestError
from measure.spines import box_iou


CONFIDENCE_THRESHOLD = 0.8


def _normalized_box(box: tuple[int, int, int, int], width: int, height: int):
    x, y, box_width, box_height = box
    return (
        max(0.0, x / width),
        max(0.0, y / height),
        min(1.0, (x + box_width) / width),
        min(1.0, (y + box_height) / height),
    )


def read_spines(
    image: np.ndarray,
    proposals: list[tuple[int, int, int, int]],
    *,
    client,
    sweep_id: str,
    fallback: Callable | None = None,
) -> list[dict]:
    """Read proposed spines with Gemini; use optional OCR only if Gemini is unavailable."""
    height, width = image.shape[:2]
    proposed = [_normalized_box(box, width, height) for box in proposals]
    try:
        import cv2

        encoded, buffer = cv2.imencode(".jpg", image)
        if not encoded:
            raise ValueError("Could not encode the spine frame.")
        response = client.generate_json(
            "Read visible book spines in this frame. Return a JSON array, one object per "
            "clearly detected spine, with bbox_norm [x1,y1,x2,y2] in normalized frame "
            "coordinates, text, author, publisher, orientation, legible, and confidence "
            "from 0 to 1. Include Latin, Tamil, Hindi, and other scripts when legible. "
            "If uncertain or unreadable, set legible false and text empty. Never infer "
            "missing words or identity.",
            sweep_id=sweep_id,
            stage="spine_reading",
            image_bytes=buffer.tobytes(),
        )
        if not isinstance(response, list):
            raise ValueError("Spine reader response must be a JSON array.")
    except (GeminiRequestError, ValueError):
        if fallback is None:
            return [
                {"bbox_px": list(box), "text": "", "author": "", "publisher": "",
                 "orientation": "", "legible": False, "confidence": 0.0,
                 "error": "Gemini spine reader is unavailable."}
                for box in proposals
            ]
        return [
            {"bbox_px": list(box), **fallback(image, box)}
            for box in proposals
        ]

    results = []
    for index, box in enumerate(proposals):
        match = None
        best_iou = 0.0
        for candidate in response:
            if not isinstance(candidate, dict):
                continue
            bbox = candidate.get("bbox_norm")
            if not isinstance(bbox, list) or len(bbox) != 4:
                continue
            try:
                normalized = tuple(float(value) for value in bbox)
            except (TypeError, ValueError):
                continue
            if any(value < 0 or value > 1 for value in normalized):
                continue
            overlap = box_iou(proposed[index], normalized)
            if overlap > best_iou:
                best_iou, match = overlap, candidate
        if match is None or best_iou < 0.3:
            if fallback is not None:
                results.append({"bbox_px": list(box), **fallback(image, box)})
            else:
                results.append({
                    "bbox_px": list(box), "text": "", "author": "", "publisher": "",
                    "orientation": "", "legible": False, "confidence": 0.0,
                })
            continue
        confidence = match.get("confidence", 0)
        confident = (
            isinstance(confidence, (int, float))
            and not isinstance(confidence, bool)
            and confidence >= CONFIDENCE_THRESHOLD
        )
        legible = match.get("legible") is True and confident
        results.append({
            "bbox_px": list(box),
            "text": match.get("text", "") if legible and isinstance(match.get("text"), str) else "",
            "author": match.get("author", "") if legible and isinstance(match.get("author"), str) else "",
            "publisher": match.get("publisher", "") if legible and isinstance(match.get("publisher"), str) else "",
            "orientation": match.get("orientation", "") if isinstance(match.get("orientation"), str) else "",
            "legible": legible,
            "confidence": float(confidence) if confident else 0.0,
        })
    return results
