import os

import cv2
import numpy as np


def assess_frame(image: np.ndarray) -> dict:
    if image is None or image.size == 0:
        raise ValueError("A decoded image is required.")
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    saturation = np.max(image, axis=2) >= 250
    glare_percent = float(np.count_nonzero(saturation) * 100 / saturation.size)
    min_blur = float(os.getenv("FRAME_MIN_LAPLACIAN_VARIANCE", "35"))
    max_glare = float(os.getenv("FRAME_MAX_GLARE_PERCENT", "20"))
    issues = []
    if blur_score < min_blur:
        issues.append("The frame is blurry; hold the camera steady and move closer.")
    if glare_percent > max_glare:
        issues.append("There is glare; tilt the camera slightly to reduce reflections.")
    return {
        "usable": not issues,
        "blur_score": round(blur_score, 2),
        "glare_percent": round(glare_percent, 2),
        "issues": issues,
    }
