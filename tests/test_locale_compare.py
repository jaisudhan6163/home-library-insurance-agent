import tempfile
import unittest
from pathlib import Path

from eval.locale_compare import compare_locales, write_markdown
from pricing.quote import PriceQuote
from pricing.service import PricingService


class LocaleCompareTests(unittest.TestCase):
    def test_compares_at_most_ten_identified_books_and_marks_fixture_mode(self):
        packet = {
            "books": [
                {"id": f"book-{index}", "title": f"Fixture title {index}",
                 "isbn": str(index), "status": "identified"}
                for index in range(12)
            ] + [{"title": "Unidentified", "status": "unidentified", "isbn": "x"}]
        }

        class FakePricing:
            def __init__(self):
                self.calls = []

            def quote_new_book(self, isbn, country, currency, *, allow_network):
                self.calls.append((isbn, country, currency, allow_network))
                return PriceQuote(
                    amount=10,
                    source="Fixture provider",
                    url="https://example.test/book",
                    retrieved_at="2026-12-08",
                    converted=currency == "INR",
                )

        service = FakePricing()
        rows = compare_locales(packet, service, live=False, data_mode="MOCKED")
        self.assertEqual(len(rows), 20)
        self.assertTrue(all(row["data_mode"] == "MOCKED" for row in rows))
        self.assertTrue(all(call[3] is False for call in service.calls))
        self.assertEqual({row["country"] for row in rows}, {"IN", "US"})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "comparison.md"
            write_markdown(rows, path, live=False, data_mode="MOCKED")
            self.assertIn("cache-only", path.read_text(encoding="utf-8"))

    def test_real_pricing_service_cache_only_never_calls_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            def forbidden_opener(*_args, **_kwargs):
                raise AssertionError("Cache-only mode attempted network access.")

            service = PricingService(
                database=Path(directory) / "prices.sqlite3",
                raw_dir=Path(directory) / "raw",
                opener=forbidden_opener,
            )
            quote = service.quote_new_book(
                "9780000000000", "US", "USD", allow_network=False
            )
        self.assertIsNone(quote)


if __name__ == "__main__":
    unittest.main()
