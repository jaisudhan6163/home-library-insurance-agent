import base64
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from pytesseract import TesseractNotFoundError

from app import EVIDENCE_DIR, app
from live.gemini_client import GeminiRequestError
from measure.spines import box_iou, duplicate_spine, measure_spine
from vision.detector import detect_a4_corners, detect_spine_boxes
from vision.ocr import read_spine_text
from vision.spine_reader import read_spines
from vision.items import normalize_item_observations


class FailingGemini:
    def generate_json(self, *_args, **_kwargs):
        raise GeminiRequestError("Mock Gemini unavailable.")


class VisionMeasureTests(unittest.TestCase):
    def test_nonbook_items_only_get_scaled_dimensions_and_legible_brand(self):
        image = np.zeros((297, 210, 3), dtype=np.uint8)
        observation = {
            "category": "Portrait",
            "description": "Visible framed portrait",
            "material": "wood",
            "brand_model": "Unreadable maker",
            "legible": False,
            "confidence": 0.95,
            "bbox_norm": [0.0, 0.0, 1.0, 1.0],
        }
        from measure.calibration import create_calibration_matrix

        matrix = create_calibration_matrix([(0, 0), (210, 0), (210, 297), (0, 297)])
        scaled = normalize_item_observations(
            [observation],
            image.shape,
            frame_ref="/evidence/sweep_frame.jpg",
            calibration_matrix=matrix,
        )[0]
        unscaled = normalize_item_observations(
            [observation], image.shape, frame_ref="/evidence/sweep_frame.jpg"
        )[0]

        self.assertAlmostEqual(scaled["dimensions_cm"]["w"], 21.0)
        self.assertAlmostEqual(scaled["dimensions_cm"]["h"], 29.7)
        self.assertEqual(scaled["brand_model"], "")
        self.assertEqual(scaled["status"], "needs_appraisal")
        self.assertEqual(unscaled["dimensions_cm"], {"w": None, "h": None, "d": None})
        self.assertNotIn("amount", unscaled["replacement_cost"])

    def test_gemini_spine_reader_cross_checks_boxes_and_rejects_low_confidence(self):
        image = np.zeros((100, 100, 3), dtype=np.uint8)

        class FakeClient:
            def generate_json(self, *_args, **_kwargs):
                return [
                    {
                        "bbox_norm": [0.1, 0.1, 0.5, 0.9],
                        "text": "Possible title",
                        "author": "Possible author",
                        "publisher": "",
                        "orientation": "vertical",
                        "legible": True,
                        "confidence": 0.79,
                    },
                    {
                        "bbox_norm": [0.7, 0.7, 0.9, 0.9],
                        "text": "Unmatched",
                        "legible": True,
                        "confidence": 0.99,
                    },
                ]

        result = read_spines(
            image,
            [(10, 10, 40, 80)],
            client=FakeClient(),
            sweep_id="test-sweep",
        )

        self.assertEqual(result[0]["text"], "")
        self.assertFalse(result[0]["legible"])
        self.assertEqual(result[0]["orientation"], "vertical")

    def test_detects_spine_candidates_and_a4_reference_on_synthetic_frame(self):
        image = np.full((500, 700, 3), 255, dtype=np.uint8)
        cv2.rectangle(image, (80, 60), (290, 357), (0, 0, 0), 3)
        cv2.rectangle(image, (400, 100), (435, 380), (0, 0, 0), -1)

        corners = detect_a4_corners(image)
        boxes = detect_spine_boxes(image)

        self.assertIsNotNone(corners)
        self.assertTrue(any(width < 100 and height > 200 for _, _, width, height in boxes))

    def test_manual_a4_scale_measures_box_and_shelf_dedup_uses_overlap(self):
        from measure.calibration import create_calibration_matrix

        matrix = create_calibration_matrix(
            [(100, 100), (310, 100), (310, 397), (100, 397)]
        )
        height_cm, thickness_cm = measure_spine((110, 110, 90, 100), matrix)

        self.assertAlmostEqual(height_cm, 10.0, places=2)
        self.assertAlmostEqual(thickness_cm, 9.0, places=2)
        self.assertGreater(box_iou((0, 0, 10, 20), (1, 1, 11, 21)), 0.6)
        self.assertEqual(box_iou((0, 0, 10, 10), (20, 20, 30, 30)), 0)

    def test_shelf_dedup_uses_fuzzy_text_when_viewpoint_changes(self):
        existing = [{
            "shelf": "A",
            "bbox_norm": [0.1, 0.1, 0.2, 0.9],
            "spine_text": "The Example Book",
        }]
        self.assertTrue(duplicate_spine(
            existing,
            shelf="A",
            bbox_norm=(0.7, 0.1, 0.8, 0.9),
            text="The Example Bokk",
        ))
        self.assertFalse(duplicate_spine(
            existing,
            shelf="B",
            bbox_norm=(0.7, 0.1, 0.8, 0.9),
            text="The Example Book",
        ))

    def test_ocr_missing_engine_returns_blank_instead_of_guessing(self):
        image = np.full((100, 40, 3), 255, dtype=np.uint8)
        with patch(
            "vision.ocr.pytesseract.image_to_data",
            side_effect=TesseractNotFoundError(),
        ):
            result = read_spine_text(image, (0, 0, 40, 100))

        self.assertEqual(result["text"], "")
        self.assertEqual(result["confidence"], 0)
        self.assertIn("not installed", result["error"])

    def test_saved_frame_scan_keeps_title_unknown_and_deduplicates_same_shelf(self):
        client = app.test_client()
        started = client.post(
            "/api/sweep/start", json={"country": "IN", "currency": "INR"}
        )
        self.assertEqual(started.status_code, 200)
        image = np.full((500, 700, 3), 255, dtype=np.uint8)
        cv2.rectangle(image, (80, 60), (290, 357), (0, 0, 0), 3)
        cv2.rectangle(image, (400, 100), (435, 380), (0, 0, 0), -1)
        ok, encoded = cv2.imencode(".jpg", image)
        self.assertTrue(ok)
        frame = client.post(
            "/api/evidence",
            json={
                "frame": 1,
                "image": "data:image/jpeg;base64,"
                + base64.b64encode(encoded.tobytes()).decode("ascii"),
            },
        )
        self.assertEqual(frame.status_code, 200)
        image_path = EVIDENCE_DIR / frame.json["frame_ref"].rsplit("/", 1)[-1]
        self.addCleanup(lambda: image_path.unlink(missing_ok=True))

        with patch(
            "app.read_spine_text",
            return_value={"text": "", "confidence": 0, "error": "OCR unavailable"},
        ), patch.dict(app.config, {"GEMINI_CLIENT": FailingGemini()}):
            first = client.post(
                "/api/vision/frame",
                json={"frame_ref": frame.json["frame_ref"], "shelf": "A"},
            )
            second = client.post(
                "/api/vision/frame",
                json={"frame_ref": frame.json["frame_ref"], "shelf": "A"},
            )

        self.assertEqual(first.status_code, 200)
        self.assertGreater(first.json["added"], 0)
        self.assertEqual(first.json["books"][0]["title"], "")
        self.assertTrue(first.json["books"][0]["frame_ref"])
        self.assertEqual(second.json["added"], 0)
        self.assertEqual(second.json["duplicates_skipped"], second.json["detected"])


if __name__ == "__main__":
    unittest.main()
