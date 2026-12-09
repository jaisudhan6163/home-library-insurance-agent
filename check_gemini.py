import os
import logging
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from live.gemini_client import GeminiClient


def main() -> int:
    load_dotenv(Path(__file__).resolve().parent / ".env")
    if not os.getenv("GEMINI_API_KEY"):
        print("FAIL latency_ms=0")
        return 1
    logging.getLogger("pipeline.gemini").disabled = True
    client = GeminiClient(max_retries=0, min_interval_s=0, timeout_s=10)
    started = time.perf_counter()
    try:
        response = client.generate_json(
            'Return exactly this JSON object: {"ok": true}',
            sweep_id="check_gemini",
            stage="healthcheck",
        )
        latency_ms = (time.perf_counter() - started) * 1000
        if response.get("ok") is True:
            print(f"OK latency_ms={latency_ms:.0f}")
            return 0
    except Exception:
        pass
    latency_ms = (time.perf_counter() - started) * 1000
    print(f"FAIL latency_ms={latency_ms:.0f}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
