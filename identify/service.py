import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable
from urllib.parse import urlencode
from urllib.request import Request, urlopen


RAW_DIR = Path(__file__).resolve().parent.parent / "raw" / "identify"
CONFIDENCE_THRESHOLD = 0.8
LOGGER = logging.getLogger("pipeline")


@dataclass(frozen=True)
class BookIdentity:
    title: str
    author: str
    edition: str
    isbn: str
    publisher: str
    confidence: float
    source: str
    url: str


def _normalized(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", value.casefold()))


class CatalogResolver:
    def __init__(
        self,
        cache_dir: Path = RAW_DIR,
        opener: Callable = urlopen,
        threshold: float = CONFIDENCE_THRESHOLD,
    ):
        if not 0 <= threshold <= 1:
            raise ValueError("Confidence threshold must be between 0 and 1.")
        self.cache_dir = Path(cache_dir)
        self.opener = opener
        self.threshold = threshold

    def _fetch_json(self, url: str) -> dict:
        cache_file = self.cache_dir / (hashlib.sha256(url.encode("utf-8")).hexdigest() + ".json")
        provider = "open_library" if "openlibrary.org" in url else "google_books"
        request_hash = cache_file.stem
        started_at = time.perf_counter()
        if cache_file.is_file():
            payload = json.loads(cache_file.read_text(encoding="utf-8"))
            LOGGER.info(
                "api_provider=%s cache_hit=true request_hash=%s duration_ms=%.2f",
                provider, request_hash, (time.perf_counter() - started_at) * 1000,
            )
            return payload
        outcome = "error"
        try:
            request = Request(url, headers={"User-Agent": "HomeLibraryInsurance/1.0"})
            with self.opener(request, timeout=8) as response:
                payload = json.loads(response.read().decode("utf-8"))
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            outcome = "success"
            return payload
        finally:
            LOGGER.info(
                "api_provider=%s cache_hit=false request_hash=%s outcome=%s duration_ms=%.2f",
                provider, request_hash, outcome, (time.perf_counter() - started_at) * 1000,
            )

    @staticmethod
    def _isbn(values: list[str]) -> str:
        return next(
            (value for value in values if isinstance(value, str) and value.strip()), ""
        )

    def _open_library(self, query: str) -> list[BookIdentity]:
        url = "https://openlibrary.org/search.json?" + urlencode(
            {"q": query, "limit": 8}
        )
        data = self._fetch_json(url)
        candidates = []
        for result in data.get("docs", []):
            title = str(result.get("title") or "").strip()
            if not title:
                continue
            authors = result.get("author_name") or []
            author = "; ".join(str(item) for item in authors[:3])
            key = str(result.get("key") or "").strip()
            candidates.append(
                BookIdentity(
                    title=title,
                    author=author,
                    edition="",
                    isbn=self._isbn(result.get("isbn") or []),
                    publisher=str((result.get("publisher") or [""])[0]),
                    confidence=0,
                    source="Open Library",
                    url=f"https://openlibrary.org{key}" if key.startswith("/") else "",
                )
            )
        return candidates

    def _google_books(self, query: str) -> list[BookIdentity]:
        url = "https://www.googleapis.com/books/v1/volumes?" + urlencode(
            {"q": query, "maxResults": 8}
        )
        data = self._fetch_json(url)
        candidates = []
        for result in data.get("items", []):
            info = result.get("volumeInfo") or {}
            title = str(info.get("title") or "").strip()
            if not title:
                continue
            authors = info.get("authors") or []
            identifiers = [
                entry.get("identifier", "")
                for entry in info.get("industryIdentifiers") or []
            ]
            candidates.append(
                BookIdentity(
                    title=title,
                    author="; ".join(str(item) for item in authors[:3]),
                    edition="",
                    isbn=self._isbn(identifiers),
                    publisher=str(info.get("publisher") or ""),
                    confidence=0,
                    source="Google Books",
                    url=str(info.get("infoLink") or ""),
                )
            )
        return candidates

    def identify(self, spine_text: str) -> BookIdentity | None:
        query = " ".join(spine_text.split())
        if not query:
            return None
        candidates = self._open_library(query) + self._google_books(query)
        candidates = [
            candidate
            for candidate in candidates
            if candidate.url.startswith(("https://", "http://"))
        ]
        normalized_query = _normalized(query)
        if not normalized_query:
            return None
        ranked = []
        for candidate in candidates:
            comparable = _normalized(" ".join((candidate.title, candidate.author)))
            confidence = SequenceMatcher(
                None, normalized_query, comparable, autojunk=False
            ).ratio()
            ranked.append(
                (
                    confidence,
                    BookIdentity(
                        title=candidate.title,
                        author=candidate.author,
                        edition=candidate.edition,
                        isbn=candidate.isbn,
                        publisher=candidate.publisher,
                        confidence=confidence,
                        source=candidate.source,
                        url=candidate.url,
                    ),
                )
            )
        if not ranked:
            return None
        confidence, identity = max(ranked, key=lambda match: match[0])
        return identity if confidence >= self.threshold else None
