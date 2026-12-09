import json
import sqlite3
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

from pydantic import ValidationError

import app as app_module
from pricing.appraisal import configured_threshold, requires_appraisal
from packet.builder import build_claim_packet
from pricing.quote import PriceQuote, PriceRangeQuote
from pricing.service import PricingService


def google_book_response(request, timeout):
    return BytesIO(
        json.dumps(
            {
                "items": [
                    {
                        "volumeInfo": {
                            "title": "Catalogue-provided title",
                            "infoLink": "https://books.google.com/books?id=record",
                        },
                        "saleInfo": {
                            "listPrice": {"amount": 12.5, "currencyCode": "USD"},
                            "buyLink": "https://books.google.com/books?id=record&buy",
                        },
                    }
                ]
            }
        ).encode("utf-8")
    )


class PricingTests(unittest.TestCase):
    def test_pricequote_requires_amount_source_url_and_retrieval_date(self):
        for value in (
            {"amount": 10, "source": "Store", "url": "https://store.example"},
            {"amount": 10, "source": "Store", "retrieved_at": "2026-12-08"},
            {"amount": 10, "url": "https://store.example", "retrieved_at": "2026-12-08"},
        ):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                PriceQuote(**value)
        with self.assertRaises(ValidationError):
            PriceQuote(
                amount=10,
                source="Store",
                url="store.example",
                retrieved_at="not-a-date",
            )
        with self.assertRaises(ValidationError):
            PriceQuote(
                amount=float("inf"),
                source="Store",
                url="https://store.example",
                retrieved_at="2026-12-08",
            )
        with self.assertRaises(ValidationError):
            PriceQuote(
                amount=10,
                source=" ",
                url="https://store.example",
                retrieved_at="2026-12-08",
            )

    def test_google_books_quote_fx_conversion_and_sqlite_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            requests = []

            def opener(request, timeout):
                requests.append(request.full_url)
                if "googleapis.com" in request.full_url:
                    return google_book_response(request, timeout)
                return BytesIO(
                    json.dumps(
                        {
                            "date": "2026-12-07",
                            "rates": {"INR": 83.0},
                        }
                    ).encode("utf-8")
                )

            service = PricingService(
                database=f"{directory}\\pricing.sqlite3",
                raw_dir=f"{directory}\\raw",
                opener=opener,
            )
            quote = service.quote_new_book("9780000000000", "IN", "INR")

            self.assertIsNotNone(quote)
            self.assertEqual(quote.amount, 1037.5)
            self.assertTrue(quote.converted)
            self.assertEqual(quote.fx_source, "Frankfurter")
            self.assertTrue(quote.fx_url.startswith("https://"))
            self.assertEqual(len(requests), 2)
            self.assertEqual(len(list((Path(directory) / "raw").glob("*.json"))), 2)

            connection = sqlite3.connect(f"{directory}\\pricing.sqlite3")
            try:
                cached, calls = connection.execute(
                    "SELECT COUNT(*), (SELECT COUNT(*) FROM api_usage) FROM api_cache"
                ).fetchone()
            finally:
                connection.close()
            self.assertEqual(cached, 2)
            self.assertEqual(calls, 2)

    def test_serpapi_used_quote_and_raw_cache_redact_key(self):
        with tempfile.TemporaryDirectory() as directory:
            secret = "test-api-key-do-not-persist"

            def opener(request, timeout):
                query = parse_qs(urlparse(request.full_url).query)
                self.assertEqual(query["api_key"], [secret])
                return BytesIO(
                    json.dumps(
                        {
                            "search_metadata": {"json_endpoint": request.full_url},
                            "shopping_results": [
                                {
                                    "title": "Used copy",
                                    "condition": "Used - Good",
                                    "extracted_price": 8.5,
                                    "source": "Book shop",
                                    "link": "https://shop.example/item",
                                }
                            ],
                        }
                    ).encode("utf-8")
                )

            service = PricingService(
                database=f"{directory}\\pricing.sqlite3",
                raw_dir=f"{directory}\\raw",
                serpapi_key=secret,
                opener=opener,
            )
            quote = service.quote_used_book(
                "verified ISBN", "US", "USD", "Good"
            )

            self.assertEqual(quote.amount, 8.5)
            self.assertEqual(quote.condition_assumed, "Good")
            self.assertNotIn(secret, "".join(
                path.read_text(encoding="utf-8")
                for path in (Path(directory) / "raw").glob("*.json")
            ))

    def test_price_range_and_appraisal_rules_are_evidence_based(self):
        range_quote = PriceRangeQuote(
            low=5,
            high=15,
            source="Marketplace search",
            url="https://www.google.com/search?q=lamp",
            retrieved_at="2026-12-08",
            evidence=[
                {"amount": 5, "source": "A", "url": "https://a.example"},
                {"amount": 15, "source": "B", "url": "https://b.example"},
            ],
        )
        self.assertEqual(range_quote.high, 15)
        with self.assertRaises(ValidationError):
            PriceRangeQuote(
                low=16,
                high=15,
                source="Marketplace search",
                url="https://www.google.com/search?q=lamp",
                retrieved_at="2026-12-08",
            )
        self.assertTrue(requires_appraisal(signed=True))
        self.assertTrue(requires_appraisal(amount=250, threshold=250))
        self.assertTrue(requires_appraisal(is_art=True))
        self.assertFalse(requires_appraisal(is_art=True, art_is_print=True))
        self.assertEqual(configured_threshold("250"), 250)
        with self.assertRaises(ValueError):
            configured_threshold("")

    def test_book_price_route_uses_configured_threshold_and_sourced_quote(self):
        client = app_module.app.test_client()
        started = client.post(
            "/api/sweep/start", json={"country": "US", "currency": "USD"}
        )
        self.assertEqual(started.status_code, 200)
        client.post(
            "/api/calibrate",
            json={"corners": [[100, 100], [310, 100], [310, 397], [100, 397]]},
        )
        client.post("/api/measure", json={"box": [110, 110, 200, 210]})
        client.patch(
            "/api/books/book-0001",
            json={"title": "Verified title", "isbn": "9780000000000", "identified": True},
        )
        quote = PriceQuote(
            amount=12.5,
            source="Google Books",
            url="https://books.google.com/books?id=record",
            retrieved_at="2026-12-08T12:00:00+00:00",
        )
        with patch.dict("os.environ", {"APPRAISAL_THRESHOLD_AMOUNT": "250"}):
            with patch("app.PricingService") as service_factory:
                service_factory.return_value.quote_new_book.return_value = quote
                response = client.post("/api/books/book-0001/price/new")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["quote"]["amount"], 12.5)
        self.assertEqual(response.json["quote"]["source"], "Google Books")
        self.assertEqual(response.json["status"], "identified")

    def test_totals_exclude_an_appraisal_item_even_with_a_quote(self):
        packet = build_claim_packet(
            {
                "books": [],
                "items": [
                    {
                        "id": "art-1",
                        "status": "needs_appraisal",
                        "replacement_cost": {
                            "low": 10,
                            "high": 20,
                            "source": "Marketplace",
                            "url": "https://market.example/search",
                            "retrieved_at": "2026-12-08",
                        },
                    }
                ],
            }
        )
        self.assertEqual(packet["totals"]["items_replacement_cost_low"], 0)
        self.assertEqual(packet["totals"]["items_replacement_cost_high"], 0)
        self.assertEqual(packet["totals"]["excluded_from_totals"], 1)


if __name__ == "__main__":
    unittest.main()
