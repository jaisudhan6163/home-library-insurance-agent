import io
import logging
import os
import re
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import check_gemini


class CheckGeminiTests(unittest.TestCase):
    def test_check_output_contains_only_result_and_latency(self):
        class FakeClient:
            def __init__(self, **_kwargs):
                pass

            def generate_json(self, *_args, **_kwargs):
                return {"ok": True}

        logger = logging.getLogger("pipeline.gemini")
        previous_disabled = logger.disabled
        output = io.StringIO()
        try:
            with (
                patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
                patch.object(check_gemini, "load_dotenv"),
                patch.object(check_gemini, "GeminiClient", FakeClient),
                redirect_stdout(output),
            ):
                self.assertEqual(check_gemini.main(), 0)
        finally:
            logger.disabled = previous_disabled
        self.assertRegex(output.getvalue().strip(), re.compile(r"^OK latency_ms=\d+$"))
        self.assertNotIn("test-key", output.getvalue())


if __name__ == "__main__":
    unittest.main()
