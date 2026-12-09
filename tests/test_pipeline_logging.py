import json
import tempfile
import unittest
from io import BytesIO
from unittest.mock import patch

from app import app
from identify.service import CatalogResolver


class PipelineLoggingTests(unittest.TestCase):
    def test_flask_route_logs_stage_and_elapsed_time(self):
        with self.assertLogs(app.logger, level="INFO") as captured:
            response = app.test_client().get("/")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(any("pipeline_stage=index" in line for line in captured.output))
        self.assertTrue(any("duration_ms=" in line for line in captured.output))

    def test_catalogue_call_logs_provider_usage_without_query_text(self):
        payload = {"docs": []}
        fake_response = BytesIO(json.dumps(payload).encode("utf-8"))
        with tempfile.TemporaryDirectory() as directory:
            resolver = CatalogResolver(
                cache_dir=directory,
                opener=lambda *_args, **_kwargs: fake_response,
            )
            with self.assertLogs("pipeline", level="INFO") as captured:
                resolver._fetch_json("https://openlibrary.org/search.json?q=private-title")

        self.assertTrue(any("api_provider=open_library" in line for line in captured.output))
        self.assertTrue(any("duration_ms=" in line for line in captured.output))
        self.assertFalse(any("private-title" in line for line in captured.output))


if __name__ == "__main__":
    unittest.main()
