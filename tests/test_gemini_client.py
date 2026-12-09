import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from live.gemini_client import GeminiClient, GeminiRequestError


class GeminiClientTests(unittest.TestCase):
    def test_parses_fenced_json_archives_usage_latency_and_not_api_key(self):
        def transport(**kwargs):
            return SimpleNamespace(
                text='```json\n{"say":"Ready","items":[]}\n```',
                usage_metadata=SimpleNamespace(
                    prompt_token_count=12,
                    candidates_token_count=5,
                    total_token_count=17,
                ),
            )

        with tempfile.TemporaryDirectory() as directory:
            client = GeminiClient(
                api_key="do-not-archive-this",
                transport=transport,
                archive_root=Path(directory),
                min_interval_s=0,
            )
            result = client.generate_json(
                "Prompt",
                sweep_id="sweep/one",
                stage="frame",
                image_bytes=b"fake-frame",
            )
            archives = list(Path(directory).rglob("*.json"))
            archive_text = archives[0].read_text(encoding="utf-8")
            record = json.loads(archive_text)

        self.assertEqual(result["say"], "Ready")
        self.assertEqual(record["usage"]["total_tokens"], 17)
        self.assertGreaterEqual(record["latency_ms"], 0)
        self.assertIsNone(record["cost_usd"])
        self.assertNotIn("do-not-archive-this", archive_text)

    def test_retries_transient_transport_failure_without_logging_exception_text(self):
        calls = []

        def transport(**kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("sensitive exception detail")
            return '{"ok":true}'

        with tempfile.TemporaryDirectory() as directory:
            client = GeminiClient(
                api_key="private-key",
                transport=transport,
                archive_root=Path(directory),
                min_interval_s=0,
                max_retries=1,
                backoff_s=0,
            )
            with self.assertLogs("pipeline.gemini", level="WARNING") as logs:
                result = client.generate_json("Prompt", sweep_id="s1", stage="retry")

        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(calls), 2)
        self.assertNotIn("sensitive exception detail", "\n".join(logs.output))
        self.assertNotIn("private-key", "\n".join(logs.output))

    def test_enforces_max_concurrency(self):
        guard = threading.Lock()
        active = 0
        peak = 0

        def transport(**kwargs):
            nonlocal active, peak
            with guard:
                active += 1
                peak = max(peak, active)
            time.sleep(0.03)
            with guard:
                active -= 1
            return '{"ok":true}'

        with tempfile.TemporaryDirectory() as directory:
            client = GeminiClient(
                api_key="test-key",
                transport=transport,
                archive_root=Path(directory),
                min_interval_s=0,
                max_concurrency=2,
                max_retries=0,
            )
            threads = [
                threading.Thread(
                    target=client.generate_json,
                    args=("Prompt",),
                    kwargs={"sweep_id": f"s{index}", "stage": "test"},
                )
                for index in range(5)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(peak, 2)

    def test_missing_key_fails_without_transport(self):
        client = GeminiClient(api_key="", transport=None)
        with self.assertRaises(GeminiRequestError):
            client.generate_json("Prompt", sweep_id="s1", stage="test")


if __name__ == "__main__":
    unittest.main()
