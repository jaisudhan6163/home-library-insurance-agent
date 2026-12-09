import json
import unittest

from app import CLAIM_DIR, app
from packet.builder import build_claim_packet


class PacketContractTests(unittest.TestCase):
    def test_builds_contract_fields_and_area_conversions_from_unknown_safe_data(self):
        packet = build_claim_packet(
            {
                "room": {"length_m": 4, "width_m": 3, "height_m": 2.5},
                "books": [{"id": "book-1", "status": "unidentified"}],
                "items": [],
            }
        )

        self.assertEqual(
            set(packet),
            {"sweep", "room", "books", "items", "totals", "review_queue"},
        )
        self.assertEqual(packet["room"]["floor_area_m2"], 12)
        self.assertAlmostEqual(packet["room"]["floor_area_ft2"], 129.1669, places=3)
        self.assertIsNone(packet["room"]["shelved_wall_area_m2"])
        self.assertEqual(packet["totals"]["books_replacement_cost"], 0)
        self.assertTrue(packet["review_queue"])

    def test_end_route_writes_contract_packet_and_readable_report(self):
        client = app.test_client()
        started = client.post(
            "/api/sweep/start", json={"country": "US", "currency": "USD"}
        )
        self.assertEqual(started.status_code, 200)
        sweep_dir = CLAIM_DIR / started.json["id"]
        packet_path = sweep_dir / "claim_packet.json"
        report_path = sweep_dir / "report.html"
        self.addCleanup(lambda: sweep_dir.rmdir() if sweep_dir.exists() else None)
        self.addCleanup(lambda: report_path.unlink(missing_ok=True))
        self.addCleanup(lambda: packet_path.unlink(missing_ok=True))

        ended = client.post("/end")

        self.assertEqual(ended.status_code, 200)
        self.assertTrue(packet_path.is_file())
        self.assertTrue(report_path.is_file())
        packet = json.loads(packet_path.read_text(encoding="utf-8"))
        self.assertEqual(packet["sweep"]["id"], started.json["id"])
        self.assertIn("floor_area_ft2", packet["room"])


if __name__ == "__main__":
    unittest.main()
