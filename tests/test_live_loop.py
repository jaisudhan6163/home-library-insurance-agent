import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

import app as app_module
from app import app


class FakeAgent:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def generate_json(self, prompt, **kwargs):
        self.calls.append(kwargs)
        return next(self.responses)


def jpeg_data(image):
    encoded, buffer = cv2.imencode(".jpg", image)
    if not encoded:
        raise AssertionError("Could not encode test image.")
    return "data:image/jpeg;base64," + base64.b64encode(buffer).decode("ascii")


class LiveLoopTests(unittest.TestCase):
    def start_sweep(self, client):
        response = client.post(
            "/api/sweep/start", json={"country": "IN", "currency": "INR"}
        )
        self.assertEqual(response.status_code, 200)
        return response.json["id"]

    def test_bad_quality_frame_is_saved_and_skips_gemini(self):
        client = app.test_client()
        sweep_id = self.start_sweep(client)
        fake = FakeAgent([])
        previous = app.config.get("GEMINI_CLIENT")
        app.config["GEMINI_CLIENT"] = fake
        self.addCleanup(
            lambda: app.config.pop("GEMINI_CLIENT", None)
            if previous is None else app.config.__setitem__("GEMINI_CLIENT", previous)
        )
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(app_module, "EVIDENCE_DIR", Path(directory)):
                response = client.post(
                    f"/api/sweep/{sweep_id}/frame",
                    json={"frame": 1, "image": jpeg_data(np.full((120, 160, 3), 100, np.uint8))},
                )
                self.assertEqual(response.status_code, 200)
                self.assertTrue(Path(directory, response.json["frame_ref"].rsplit("/", 1)[1]).is_file())
        self.assertFalse(response.json["quality"]["usable"])
        self.assertEqual(fake.calls, [])
        self.assertTrue(response.json["say"])

    def test_good_frame_calls_fake_agent_and_stores_unknown_observation_with_evidence(self):
        client = app.test_client()
        sweep_id = self.start_sweep(client)
        frame_result = {
            "say": "Move along the shelf.",
            "items": [{
                "category": "book",
                "text": "Invented title",
                "legible": False,
                "confidence": 0.99,
                "bbox_norm": [0.1, 0.1, 0.2, 0.8],
            }],
            "shelf": "A",
            "corrections": [],
        }
        fake = FakeAgent([
            {"action": "set_shelf", "value": "A", "target_id": None},
            frame_result,
            frame_result,
        ])
        previous = app.config.get("GEMINI_CLIENT")
        app.config["GEMINI_CLIENT"] = fake
        self.addCleanup(
            lambda: app.config.pop("GEMINI_CLIENT", None)
            if previous is None else app.config.__setitem__("GEMINI_CLIENT", previous)
        )
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(app_module, "EVIDENCE_DIR", Path(directory)):
                shelf_response = client.post(
                    f"/api/sweep/{sweep_id}/utterance", json={"text": "Now shelf A"}
                )
                self.assertEqual(shelf_response.status_code, 200)
                response = client.post(
                    f"/api/sweep/{sweep_id}/frame",
                    json={"frame": 2, "image": jpeg_data(np.random.default_rng(4).integers(0, 180, (240, 320, 3), dtype=np.uint8))},
                )
                self.assertEqual(response.status_code, 200)
                frame_path = Path(directory, response.json["frame_ref"].rsplit("/", 1)[1])
                self.assertTrue(frame_path.is_file())
                status = client.get("/api/status")
                self.assertEqual(status.json["books"][0]["title"], "")
                self.assertEqual(status.json["books"][0]["frame_ref"], response.json["frame_ref"])
                duplicate = client.post(
                    f"/api/sweep/{sweep_id}/frame",
                    json={"frame": 3, "image": jpeg_data(np.random.default_rng(4).integers(0, 180, (240, 320, 3), dtype=np.uint8))},
                )
                self.assertEqual(duplicate.status_code, 200)
                self.assertEqual(duplicate.json["inventory_delta"], [])
        self.assertEqual(response.json["inventory_delta"][0]["category"], "book")
        self.assertEqual(len(fake.calls), 3)

    def test_utterance_applies_only_validated_shelf_action(self):
        client = app.test_client()
        sweep_id = self.start_sweep(client)
        fake = FakeAgent([{"action": "set_shelf", "value": "Shelf B", "target_id": None}])
        previous = app.config.get("GEMINI_CLIENT")
        app.config["GEMINI_CLIENT"] = fake
        self.addCleanup(
            lambda: app.config.pop("GEMINI_CLIENT", None)
            if previous is None else app.config.__setitem__("GEMINI_CLIENT", previous)
        )
        response = client.post(
            f"/api/sweep/{sweep_id}/utterance", json={"text": "Now shelf B"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["current_shelf"], "Shelf B")
        self.assertEqual(response.json["correction"]["action"], "set_shelf")

    def test_unknown_action_from_model_is_rejected(self):
        client = app.test_client()
        sweep_id = self.start_sweep(client)
        fake = FakeAgent([{"action": "set_price", "value": "100", "target_id": None}])
        previous = app.config.get("GEMINI_CLIENT")
        app.config["GEMINI_CLIENT"] = fake
        self.addCleanup(
            lambda: app.config.pop("GEMINI_CLIENT", None)
            if previous is None else app.config.__setitem__("GEMINI_CLIENT", previous)
        )
        response = client.post(
            f"/api/sweep/{sweep_id}/utterance", json={"text": "Set price"}
        )
        self.assertEqual(response.status_code, 502)


if __name__ == "__main__":
    unittest.main()
