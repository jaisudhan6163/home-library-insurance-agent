import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parent.parent
LOGGER = logging.getLogger("pipeline.gemini")
DEFAULT_MODEL = "gemini-3.5-flash-lite"


class GeminiRequestError(RuntimeError):
    pass


def _positive_float(name: str, default: float) -> float:
    value = float(os.getenv(name, str(default)))
    if value <= 0:
        raise ValueError(f"{name} must be positive.")
    return value


def _nonnegative_float(name: str, default: float) -> float:
    value = float(os.getenv(name, str(default)))
    if value < 0:
        raise ValueError(f"{name} cannot be negative.")
    return value


def _positive_int(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be at least one.")
    return value


def _nonnegative_int(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value < 0:
        raise ValueError(f"{name} cannot be negative.")
    return value


class GeminiClient:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        transport: Callable | None = None,
        archive_root: Path | None = None,
        min_interval_s: float | None = None,
        max_concurrency: int | None = None,
        timeout_s: float | None = None,
        max_retries: int | None = None,
        backoff_s: float | None = None,
    ):
        self.api_key = api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "")
        self.model = model or os.getenv("GEMINI_MODEL", DEFAULT_MODEL)
        self.transport = transport
        self.archive_root = Path(archive_root or ROOT / "raw" / "gemini")
        self.min_interval_s = (
            _nonnegative_float("GEMINI_MIN_INTERVAL_S", 0.5)
            if min_interval_s is None else min_interval_s
        )
        self.max_concurrency = (
            _positive_int("GEMINI_MAX_CONCURRENCY", 2)
            if max_concurrency is None else max_concurrency
        )
        self.timeout_s = (
            _positive_float("GEMINI_TIMEOUT_S", 20)
            if timeout_s is None else timeout_s
        )
        self.max_retries = (
            _nonnegative_int("GEMINI_MAX_RETRIES", 2)
            if max_retries is None else max_retries
        )
        self.backoff_s = (
            _nonnegative_float("GEMINI_BACKOFF_S", 0.5)
            if backoff_s is None else backoff_s
        )
        if self.min_interval_s < 0 or self.max_concurrency < 1:
            raise ValueError("Gemini throttle settings are invalid.")
        if self.timeout_s <= 0 or self.max_retries < 0 or self.backoff_s < 0:
            raise ValueError("Gemini timeout/retry settings are invalid.")
        self._semaphore = threading.BoundedSemaphore(self.max_concurrency)
        self._schedule_lock = threading.Lock()
        self._next_request_at = 0.0
        self._sdk_client = None

    def _wait_for_slot(self):
        with self._schedule_lock:
            now = time.monotonic()
            wait_s = max(0.0, self._next_request_at - now)
            self._next_request_at = max(now, self._next_request_at) + self.min_interval_s
        if wait_s:
            time.sleep(wait_s)

    def _request(self, prompt: str, image_bytes: bytes | None):
        if self.transport is not None:
            return self.transport(
                model=self.model,
                prompt=prompt,
                image_bytes=image_bytes,
                timeout_s=self.timeout_s,
            )
        if not self.api_key:
            raise GeminiRequestError("GEMINI_API_KEY is not configured.")
        if self._sdk_client is None:
            from google import genai
            from google.genai import types

            self._sdk_types = types
            self._sdk_client = genai.Client(
                api_key=self.api_key,
                http_options=types.HttpOptions(timeout=int(self.timeout_s * 1000)),
            )
        contents: list[Any] = [prompt]
        if image_bytes:
            contents.append(
                self._sdk_types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg")
            )
        return self._sdk_client.models.generate_content(
            model=self.model,
            contents=contents,
            config=self._sdk_types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0,
            ),
        )

    @staticmethod
    def _usage(response) -> dict[str, int | None]:
        usage = getattr(response, "usage_metadata", None)
        return {
            "prompt_tokens": getattr(usage, "prompt_token_count", None),
            "candidate_tokens": getattr(usage, "candidates_token_count", None),
            "total_tokens": getattr(usage, "total_token_count", None),
        }

    @staticmethod
    def _response_text(response) -> str:
        if isinstance(response, str):
            return response
        text = getattr(response, "text", None)
        if not isinstance(text, str):
            raise ValueError("Gemini response did not contain text.")
        return text

    @staticmethod
    def parse_json(raw_text: str):
        text = raw_text.strip()
        fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.IGNORECASE | re.DOTALL)
        if fenced:
            text = fenced.group(1).strip()
        return json.loads(text)

    def _archive(
        self, sweep_id: str, stage: str, raw_text: str, usage: dict, latency_ms: float
    ):
        safe_sweep_id = re.sub(r"[^A-Za-z0-9._-]", "_", sweep_id) or "unknown"
        safe_stage = re.sub(r"[^A-Za-z0-9._-]", "_", stage) or "request"
        directory = self.archive_root / safe_sweep_id
        directory.mkdir(parents=True, exist_ok=True)
        record = {
            "sweep_id": safe_sweep_id,
            "stage": safe_stage,
            "model": self.model,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "latency_ms": round(latency_ms, 2),
            "usage": usage,
            "cost_usd": None,
            "cost_note": "Provider cost was not included in the response.",
            "raw_response": raw_text,
        }
        path = directory / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}_{uuid.uuid4().hex}.json"
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        LOGGER.info(
            "provider=gemini stage=%s model=%s latency_ms=%.2f prompt_tokens=%s candidate_tokens=%s total_tokens=%s cost_usd=unknown",
            safe_stage,
            self.model,
            latency_ms,
            usage["prompt_tokens"],
            usage["candidate_tokens"],
            usage["total_tokens"],
        )

    def generate_json(
        self,
        prompt: str,
        *,
        sweep_id: str,
        stage: str,
        image_bytes: bytes | None = None,
    ):
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("A non-empty Gemini prompt is required.")
        if self.transport is None and not self.api_key:
            raise GeminiRequestError("GEMINI_API_KEY is not configured.")
        with self._semaphore:
            last_error_type = "UnknownError"
            for attempt in range(self.max_retries + 1):
                self._wait_for_slot()
                started = time.perf_counter()
                try:
                    response = self._request(prompt, image_bytes)
                    raw_text = self._response_text(response)
                    latency_ms = (time.perf_counter() - started) * 1000
                    usage = self._usage(response)
                    self._archive(sweep_id, stage, raw_text, usage, latency_ms)
                    return self.parse_json(raw_text)
                except Exception as error:
                    last_error_type = type(error).__name__
                    LOGGER.warning(
                        "provider=gemini stage=%s attempt=%s error_type=%s",
                        re.sub(r"[^A-Za-z0-9._-]", "_", stage),
                        attempt + 1,
                        last_error_type,
                    )
                    if attempt >= self.max_retries:
                        raise GeminiRequestError(
                            f"Gemini request failed ({last_error_type})."
                        ) from None
                    time.sleep(self.backoff_s * (2**attempt))
        raise GeminiRequestError("Gemini request failed.")
