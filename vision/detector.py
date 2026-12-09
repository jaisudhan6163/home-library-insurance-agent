import cv2
import numpy as np


def detect_a4_corners(image: np.ndarray) -> list[tuple[float, float]] | None:
    if image is None or image.ndim not in (2, 3):
        raise ValueError("A valid image is required.")
    height, width = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 40, 120)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    candidates = []
    image_area = height * width
    for contour in contours:
        perimeter = cv2.arcLength(contour, True)
        if perimeter <= 0:
            continue
        polygon = cv2.approxPolyDP(contour, 0.02 * perimeter, True)
        if len(polygon) != 4 or not cv2.isContourConvex(polygon):
            continue
        area = abs(cv2.contourArea(polygon))
        if area < image_area * 0.04:
            continue
        rect = cv2.minAreaRect(polygon)
        rect_width, rect_height = rect[1]
        if min(rect_width, rect_height) <= 0:
            continue
        ratio = min(rect_width, rect_height) / max(rect_width, rect_height)
        if abs(ratio - (210 / 297)) > 0.06:
            continue
        points = polygon.reshape(4, 2).astype(np.float32)
        center = points.mean(axis=0)
        angles = np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0])
        points = points[np.argsort(angles)]
        top_left = int(np.argmin(points[:, 0] + points[:, 1]))
        points = np.roll(points, -top_left, axis=0)
        candidates.append((area, points))
    if not candidates:
        return None
    _, points = max(candidates, key=lambda candidate: candidate[0])
    return [(float(x), float(y)) for x, y in points]


def detect_spine_boxes(image: np.ndarray) -> list[tuple[int, int, int, int]]:
    if image is None or image.ndim not in (2, 3):
        raise ValueError("A valid image is required.")
    height, width = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    threshold = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 9
    )
    kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT, (3, max(5, height // 100))
    )
    joined = cv2.morphologyEx(threshold, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(joined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for contour in contours:
        x, y, box_width, box_height = cv2.boundingRect(contour)
        if (
            box_height < max(40, height // 12)
            or box_width < max(8, width // 250)
            or box_height <= box_width * 1.35
            or box_height > height * 0.98
            or box_width > width * 0.25
        ):
            continue
        boxes.append((x, y, box_width, box_height))
    return sorted(boxes, key=lambda box: (box[1], box[0]))
