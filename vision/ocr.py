import cv2
import numpy as np
import pytesseract
from pytesseract import TesseractNotFoundError
from pytesseract import Output


def read_spine_text(image: np.ndarray, box: tuple[int, int, int, int]) -> dict:
    x, y, width, height = box
    crop = image[y : y + height, x : x + width]
    if crop.size == 0:
        raise ValueError("The spine crop is empty.")
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    candidates = []
    for candidate in (gray, cv2.rotate(gray, cv2.ROTATE_90_CLOCKWISE)):
        try:
            data = pytesseract.image_to_data(
                candidate,
                config="--psm 6",
                output_type=Output.DICT,
            )
        except TesseractNotFoundError:
            return {"text": "", "confidence": 0.0, "error": "Tesseract is not installed."}
        words = []
        confidences = []
        for text, raw_confidence in zip(data["text"], data["conf"]):
            text = text.strip()
            try:
                confidence = float(raw_confidence)
            except (TypeError, ValueError):
                continue
            if text and confidence > 0:
                words.append(text)
                confidences.append(confidence)
        candidates.append(
            {
                "text": " ".join(words),
                "confidence": sum(confidences) / len(confidences) / 100
                if confidences
                else 0.0,
            }
        )
    return max(candidates, key=lambda result: result["confidence"])
