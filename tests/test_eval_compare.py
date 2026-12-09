import unittest
import csv
import tempfile
from pathlib import Path

from eval.compare import PASS_BARS, compare, read_ground_truth


class CompareTests(unittest.TestCase):
    def test_mocked_fixture_exercises_every_bar_without_claiming_pass(self):
        books = []
        truth = []
        for index in range(1, 21):
            identifier = f"book-{index:04d}"
            books.append(
                {
                    "id": identifier,
                    "title": f"Title {index}",
                    "id_confidence": 0.9,
                    "spine_height_cm": 20,
                    "spine_thickness_cm": 2,
                    "replacement_cost": {
                        "amount": 10,
                        "url": "https://shop.example/book",
                    },
                }
            )
            truth.append(
                {
                    "record_type": "book",
                    "item_id": identifier,
                    "truth_title": f"Title {index}",
                    "hand_count": "1",
                    "hand_height_cm": "20",
                    "hand_thickness_cm": "2",
                    "hand_replacement_amount": "10" if index <= 15 else "",
                    "price_source_url": "https://shop.example/book" if index <= 15 else "",
                    "room_length_m": "4",
                    "room_width_m": "3",
                    "room_height_m": "2.5",
                }
            )
        packet = {
            "books": books,
            "items": [
                {"id": "item-1", "category": "lamp"},
            ],
            "room": {"floor_area_m2": 12, "wall_area_m2": 35},
            "sweep": {
                "finished_at": "2026-12-08T10:00:00+00:00",
                "packet_generated_at": "2026-12-08T10:00:20+00:00",
            },
        }
        truth.append(
            {
                "record_type": "item",
                "item_id": "item-1",
                "truth_category": "Lamp",
                "room_length_m": "4",
                "room_width_m": "3",
                "room_height_m": "2.5",
            }
        )

        results = compare(packet, truth, data_mode="MOCKED")

        self.assertEqual([row["Check"] for row in results], list(PASS_BARS))
        self.assertTrue(all(row["Status"] == "BLOCKED" for row in results))
        self.assertTrue(all(row["Data mode"] == "MOCKED" for row in results))
        self.assertIn("20/20", results[2]["Evidence"])
        self.assertTrue(all({"Measured", "True", "% error", "Pass bar"} <= row.keys()
                            for row in results))

    def test_missing_packet_or_ground_truth_blocks_each_pass_bar(self):
        results = compare(None, [], data_mode="REAL")

        self.assertEqual(len(results), 8)
        self.assertTrue(all(row["Status"] == "BLOCKED" for row in results))
        self.assertTrue(all(row["Data mode"] == "REAL" for row in results))

    def test_reads_handoff_templates_and_matches_shelf_position(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            content = {
                "books.csv": "shelf,position,title,author,legible,shelf_count\nA,1,Verified title,Author,y,1\n",
                "spines.csv": "shelf,position,height_cm,thickness_cm\nA,1,20,2\n",
                "room.csv": "length_m,width_m,ceiling_height_m,door_width_m,door_height_m,window_width_m,window_height_m\n4,3,2.5,,,,\n",
                "items.csv": "category,brand_if_visible\n",
                "prices.csv": "shelf,position,title,source_type,amount,currency,url,retrieved_at\n",
            }
            paths = []
            for name, text in content.items():
                path = root / name
                path.write_text(text, encoding="utf-8")
                paths.append(path)
            truth = read_ground_truth(paths)
        packet = {
            "books": [{
                "id": "book-1", "shelf": "A", "position": 1, "title": "Verified title",
                "id_confidence": 0.9, "spine_height_cm": 20, "spine_thickness_cm": 2,
            }],
            "items": [],
            "room": {"floor_area_m2": 12, "wall_area_m2": 35},
            "sweep": {"finished_at": "2026-12-08T10:00:00+00:00",
                      "packet_generated_at": "2026-12-08T10:00:20+00:00"},
        }
        results = compare(packet, truth, data_mode="REAL")
        self.assertEqual(results[0]["True"], "1")
        self.assertEqual(results[1]["Measured"], "correct=100.0%; confident_wrong=0.0%")
        self.assertEqual(results[2]["Status"], "BLOCKED")
        self.assertIn("1 paired hand-measured spines; 20 required", results[2]["Evidence"])


if __name__ == "__main__":
    unittest.main()
