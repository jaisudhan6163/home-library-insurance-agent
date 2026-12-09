import unittest

from claim_packet import build_claim_packet, report_html


class ClaimPacketTests(unittest.TestCase):
    def test_computes_totals_from_only_sourced_values(self):
        packet = build_claim_packet(
            {
                "id": "test-sweep",
                "captured_at": "2026-12-08T10:00:00+00:00",
                "country": "US",
                "currency": "USD",
                "room": {
                    "length_m": 4,
                    "width_m": 3,
                    "height_m": 2.5,
                    "shelved_wall_area_m2": 10,
                    "scale_method": "Reported dimensions",
                    "confidence": 0.4,
                },
                "books": [
                    {
                        "id": "book-1",
                        "status": "identified",
                        "title": "Verified title",
                        "id_confidence": 1,
                        "spine_height_cm": 22,
                        "spine_thickness_cm": 3,
                        "frame_ref": "/evidence/frame.jpg",
                        "replacement_cost": {
                            "amount": 20,
                            "source": "Store",
                            "url": "https://example.test/book",
                            "retrieved_at": "2026-12-08",
                        },
                        "used_value": {
                            "amount": 8,
                            "source": "Marketplace",
                            "url": "https://example.test/used",
                            "retrieved_at": "2026-12-08",
                            "condition_assumed": "Good",
                        },
                    },
                    {
                        "id": "book-2",
                        "status": "unidentified",
                        "title": "",
                        "id_confidence": 0,
                        "spine_height_cm": 18,
                        "spine_thickness_cm": 2,
                        "frame_ref": "",
                        "replacement_cost": {"amount": 999},
                        "used_value": {},
                    },
                ],
                "items": [
                    {
                        "id": "item-1",
                        "category": "Lamp",
                        "description": "Desk lamp",
                        "status": "range",
                        "frame_ref": "/evidence/item.jpg",
                        "replacement_cost": {
                            "low": 10,
                            "high": 20,
                            "source": "Retailer",
                            "url": "https://example.test/lamp",
                            "retrieved_at": "2026-12-08",
                        },
                    }
                ],
            }
        )

        self.assertEqual(packet["room"]["floor_area_m2"], 12)
        self.assertEqual(packet["room"]["wall_area_m2"], 35)
        self.assertEqual(packet["totals"]["book_count"], 2)
        self.assertEqual(packet["totals"]["books_identified"], 1)
        self.assertEqual(packet["totals"]["books_unidentified"], 1)
        self.assertEqual(packet["totals"]["shelf_run_m"], 0.05)
        self.assertEqual(packet["totals"]["books_replacement_cost"], 20)
        self.assertEqual(packet["totals"]["books_used_value"], 8)
        self.assertEqual(packet["totals"]["items_replacement_cost_low"], 10)
        self.assertEqual(packet["totals"]["items_replacement_cost_high"], 20)
        self.assertEqual(packet["totals"]["excluded_from_totals"], 1)
        self.assertTrue(packet["review_queue"])

    def test_report_escapes_user_text(self):
        packet = build_claim_packet(
            {
                "sweep": {},
                "books": [],
                "items": [],
                "room": {},
            }
        )
        packet["items"] = [{"id": "x", "description": "<script>alert(1)</script>"}]

        report = report_html(packet)

        self.assertNotIn("<script>", report)
        self.assertIn("&lt;script&gt;", report)


if __name__ == "__main__":
    unittest.main()
