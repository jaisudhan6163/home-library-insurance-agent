import base64
import json
import unittest

import cv2
import numpy as np

from app import CLAIM_DIR, EVIDENCE_DIR, app, create_calibration_matrix, measure_rectangle
from measure.room import measure_wall, room_from_walls


class MeasurementTests(unittest.TestCase):
    def test_wall_measurement_uses_a4_scale_and_missing_orientations_stay_empty(self):
        a4 = [(0, 0), (210, 0), (210, 297), (0, 297)]
        wall_width, wall_height = measure_wall(a4, a4)
        self.assertAlmostEqual(wall_width, 0.21, places=3)
        self.assertAlmostEqual(wall_height, 0.297, places=3)

        room, review = room_from_walls([{
            "orientation": "length",
            "width_m": 4.0,
            "height_m": 2.5,
            "shelved": True,
        }])
        self.assertEqual(room["length_m"], 4.0)
        self.assertIsNone(room["width_m"])
        self.assertEqual(room["shelved_wall_area_m2"], 10.0)
        self.assertTrue(any("width-oriented" in reason for reason in review))

    def test_a4_corners_map_to_known_physical_rectangle(self):
        corners = [(100, 100), (310, 100), (310, 397), (100, 397)]
        matrix = create_calibration_matrix(corners)

        width, height = measure_rectangle((110, 110, 200, 210), matrix)

        self.assertAlmostEqual(width, 9.0, places=2)
        self.assertAlmostEqual(height, 10.0, places=2)

    def test_rejects_non_convex_calibration_points(self):
        with self.assertRaises(ValueError):
            create_calibration_matrix([(0, 0), (100, 100), (0, 100), (100, 0)])

    def test_rejects_empty_measurement_rectangle(self):
        matrix = np.eye(3, dtype=np.float32)
        with self.assertRaises(ValueError):
            measure_rectangle((20, 10, 20, 50), matrix)

    def test_flask_calibration_measurement_and_csv_export(self):
        client = app.test_client()

        rejected = client.post("/api/measure", json={"box": [110, 110, 200, 210]})
        self.assertEqual(rejected.status_code, 400)

        calibrated = client.post(
            "/api/calibrate",
            json={"corners": [[100, 100], [310, 100], [310, 397], [100, 397]]},
        )
        self.assertEqual(calibrated.status_code, 200)

        result = client.post(
            "/api/measure",
            json={"box": [110, 110, 200, 210], "frame": 12},
        )
        self.assertEqual(result.status_code, 200)
        self.assertAlmostEqual(result.json["width_cm"], 9.0, places=2)
        self.assertAlmostEqual(result.json["height_cm"], 10.0, places=2)

        export = client.get("/api/export")
        self.assertEqual(export.status_code, 200)
        self.assertIn(b"spine,frame,width_cm,height_cm", export.data)
        self.assertIn(b"1,12,9.00,10.00", export.data)

    def test_sweep_evidence_room_and_claim_packet(self):
        client = app.test_client()
        page = client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Home library claim intake", page.data)

        start = client.post(
            "/api/sweep/start",
            json={"country": "US", "currency": "USD", "device": "Test camera"},
        )
        self.assertEqual(start.status_code, 200)

        encoded_ok, encoded_image = cv2.imencode(
            ".jpg", np.full((100, 100, 3), 255, dtype=np.uint8)
        )
        self.assertTrue(encoded_ok)
        image_data = base64.b64encode(encoded_image.tobytes()).decode("ascii")
        evidence = client.post(
            "/api/evidence",
            json={"frame": 4, "image": f"data:image/jpeg;base64,{image_data}"},
        )
        self.assertEqual(evidence.status_code, 200)
        filename = evidence.json["frame_ref"].rsplit("/", 1)[-1]
        evidence_path = EVIDENCE_DIR / filename
        self.addCleanup(lambda: evidence_path.unlink(missing_ok=True))
        evidence_response = client.get(evidence.json["frame_ref"])
        self.assertEqual(evidence_response.status_code, 200)
        evidence_response.close()

        client.post(
            "/api/calibrate",
            json={"corners": [[100, 100], [310, 100], [310, 397], [100, 397]]},
        )
        measured = client.post(
            "/api/measure",
            json={
                "box": [110, 110, 200, 210],
                "frame": 4,
                "frame_ref": evidence.json["frame_ref"],
            },
        )
        self.assertEqual(measured.status_code, 200)
        room = client.post(
            "/api/sweep/room",
            json={
                "length_m": 4,
                "width_m": 3,
                "height_m": 2.5,
                "shelved_wall_area_m2": 10,
            },
        )
        self.assertEqual(room.status_code, 200)
        self.assertIn("User-entered override", room.json["room"]["scale_method"])

        packet_response = client.get("/api/claim-packet")
        self.assertEqual(packet_response.status_code, 200)
        packet = json.loads(packet_response.data)
        self.assertEqual(packet["sweep"]["country"], "US")
        self.assertEqual(packet["room"]["floor_area_m2"], 12)
        self.assertEqual(packet["totals"]["book_count"], 1)
        self.assertEqual(packet["books"][0]["status"], "unidentified")
        self.assertEqual(packet["books"][0]["frame_ref"], evidence.json["frame_ref"])

        identified = client.patch(
            "/api/books/book-0001",
            json={"title": "Verified title", "author": "Verified author", "identified": True},
        )
        self.assertEqual(identified.status_code, 200)
        priced = client.post(
            "/api/books/book-0001/valuation",
            json={
                "replacement_cost": {
                    "amount": 20,
                    "source": "Retailer",
                    "url": "https://example.test/new",
                    "retrieved_at": "2026-12-08",
                },
                "used_value": {
                    "amount": 8,
                    "source": "Used marketplace",
                    "url": "https://example.test/used",
                    "retrieved_at": "2026-12-08",
                    "condition_assumed": "Good",
                },
            },
        )
        self.assertEqual(priced.status_code, 200)
        packet = json.loads(client.get("/api/claim-packet").data)
        self.assertEqual(packet["totals"]["books_replacement_cost"], 20)
        self.assertEqual(packet["totals"]["books_used_value"], 8)

        portrait = client.post(
            "/api/items",
            json={
                "category": "Portrait",
                "description": "Framed portrait",
                "frame_ref": evidence.json["frame_ref"],
            },
        )
        self.assertEqual(portrait.status_code, 201)
        self.assertEqual(portrait.json["item"]["status"], "needs_appraisal")
        self.assertIsNone(portrait.json["item"]["replacement_cost"]["low"])

        lamp = client.post(
            "/api/items",
            json={
                "category": "Lighting",
                "description": "Desk lamp",
                "frame_ref": evidence.json["frame_ref"],
                "replacement_cost": {
                    "low": 10,
                    "high": 20,
                    "source": "Retailer",
                    "url": "https://example.test/lamp",
                    "retrieved_at": "2026-12-08",
                },
            },
        )
        self.assertEqual(lamp.status_code, 201)
        packet = json.loads(client.get("/api/claim-packet").data)
        self.assertEqual(packet["totals"]["items_replacement_cost_low"], 10)
        self.assertEqual(packet["totals"]["items_replacement_cost_high"], 20)

        finished = client.post("/api/sweep/finish", json={})
        self.assertEqual(finished.status_code, 200)
        sweep_dir = CLAIM_DIR / start.json["id"]
        packet_path = sweep_dir / "claim_packet.json"
        report_path = sweep_dir / "report.html"
        self.addCleanup(lambda: sweep_dir.rmdir() if sweep_dir.exists() else None)
        self.addCleanup(lambda: report_path.unlink(missing_ok=True))
        self.addCleanup(lambda: packet_path.unlink(missing_ok=True))
        self.assertTrue(packet_path.is_file())
        self.assertTrue(report_path.is_file())

        report = client.get("/api/report")
        self.assertEqual(report.status_code, 200)
        self.assertIn(b"Home library contents report", report.data)


if __name__ == "__main__":
    unittest.main()
