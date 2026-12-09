import json
import tempfile
import unittest
from io import BytesIO
from urllib.error import URLError

from identify.service import CatalogResolver


def catalog_response(request, timeout):
    if "openlibrary.org" in request.full_url:
        body = {
            "docs": [
                {
                    "title": "The Left Hand of Darkness",
                    "author_name": ["Ursula K. Le Guin"],
                    "isbn": ["9780441478125"],
                    "publisher": ["Ace"],
                    "key": "/works/OL59686W",
                }
            ]
        }
    else:
        body = {
            "items": [
                {
                    "volumeInfo": {
                        "title": "The Left Hand of Darkness",
                        "authors": ["Ursula K. Le Guin"],
                        "publisher": "Ace",
                        "industryIdentifiers": [
                            {"type": "ISBN_13", "identifier": "9780441478125"}
                        ],
                        "infoLink": "https://books.google.com/books?id=example",
                    }
                }
            ]
        }
    return BytesIO(json.dumps(body).encode("utf-8"))


class IdentifyTests(unittest.TestCase):
    def test_resolves_from_catalogue_data_and_reuses_saved_raw_responses(self):
        with tempfile.TemporaryDirectory() as directory:
            requests = []

            def opener(request, timeout):
                requests.append(request.full_url)
                return catalog_response(request, timeout)

            resolver = CatalogResolver(cache_dir=directory, opener=opener)
            identity = resolver.identify(
                "The Left Hand of Darkness Ursula K Le Guin"
            )
            self.assertIsNotNone(identity)
            self.assertEqual(identity.title, "The Left Hand of Darkness")
            self.assertEqual(identity.isbn, "9780441478125")
            self.assertGreaterEqual(identity.confidence, 0.8)
            self.assertEqual(len(requests), 2)

            cached = CatalogResolver(
                cache_dir=directory,
                opener=lambda *_args, **_kwargs: (_ for _ in ()).throw(
                    AssertionError("saved raw responses should be reused")
                ),
            ).identify("The Left Hand of Darkness Ursula K Le Guin")
            self.assertEqual(cached, identity)

    def test_below_threshold_and_empty_text_return_none(self):
        with tempfile.TemporaryDirectory() as directory:
            resolver = CatalogResolver(
                cache_dir=directory, opener=catalog_response, threshold=0.8
            )

            self.assertIsNone(resolver.identify("unreadable arbitrary spine"))
            self.assertIsNone(resolver.identify(""))

    def test_rejects_invalid_confidence_threshold(self):
        with self.assertRaises(ValueError):
            CatalogResolver(threshold=1.1)


if __name__ == "__main__":
    unittest.main()
