import json
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pricing.cache import PriceCache
from pricing.quote import PriceQuote, PriceRangeQuote, UsedPriceQuote


ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "pricing.sqlite3"
RAW_DIR = ROOT / "raw" / "pricing"


class PriceCacheMiss(RuntimeError):
    pass


class PricingService:
    def __init__(
        self,
        *,
        database: Path = DB_PATH,
        raw_dir: Path = RAW_DIR,
        serpapi_key: str | None = None,
        opener: Callable = urlopen,
    ):
        self.cache = PriceCache(database, raw_dir)
        self.serpapi_key = (
            serpapi_key if serpapi_key is not None else os.getenv("SERPAPI_API_KEY", "")
        )
        self.opener = opener

    def _redact(self, value):
        if isinstance(value, dict):
            return {
                key: (
                    "[REDACTED]"
                    if str(key).casefold() in {"api_key", "apikey", "access_token"}
                    else self._redact(item)
                )
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [self._redact(item) for item in value]
        if isinstance(value, str) and self.serpapi_key:
            return value.replace(self.serpapi_key, "[REDACTED]")
        return value

    def _fetch(
        self, provider: str, cache_query: str, url: str, *, allow_network: bool = True
    ) -> tuple[dict, str]:
        cache_key = self.cache.key(provider, cache_query)
        started_at = datetime.now(timezone.utc).isoformat()
        timer = time.perf_counter()
        cached = self.cache.get(cache_key)
        if cached:
            self.cache.log_usage(
                provider, cache_key, started_at,
                (time.perf_counter() - timer) * 1000, "cache_hit", True,
            )
            return cached
        if not allow_network:
            raise PriceCacheMiss(f"No cached {provider} response is available.")
        outcome = "error"
        try:
            request = Request(url, headers={"User-Agent": "HomeLibraryInsurance/1.0"})
            with self.opener(request, timeout=10) as response:
                payload = json.loads(response.read().decode("utf-8"))
            payload = self._redact(payload)
            retrieved_at = datetime.now(timezone.utc).isoformat()
            self.cache.put(cache_key, provider, payload, retrieved_at)
            outcome = "success"
            return payload, retrieved_at
        finally:
            self.cache.log_usage(
                provider, cache_key, started_at,
                (time.perf_counter() - timer) * 1000, outcome, False,
            )

    def _fx_convert(
        self, amount: float, from_currency: str, to_currency: str, price_date: str,
        *, allow_network: bool = True,
    ) -> tuple[float, dict]:
        if from_currency == to_currency:
            return amount, {
                "converted": False,
                "original_amount": amount,
                "original_currency": from_currency,
            }
        dated = price_date[:10]
        query = f"{dated}|{from_currency}|{to_currency}"
        url = f"https://api.frankfurter.app/{dated}?" + urlencode(
            {"from": from_currency, "to": to_currency}
        )
        payload, retrieved_at = self._fetch(
            "frankfurter_fx", query, url, allow_network=allow_network
        )
        rate = payload.get("rates", {}).get(to_currency)
        if not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate <= 0:
            raise ValueError("Dated FX response has no valid target-currency rate.")
        return amount * rate, {
            "converted": True,
            "original_amount": amount,
            "original_currency": from_currency,
            "fx_rate": rate,
            "fx_date": payload.get("date", dated),
            "fx_source": "Frankfurter",
            "fx_url": url,
            "fx_retrieved_at": retrieved_at,
        }

    def quote_new_book(
        self, isbn: str, country: str, currency: str, *, allow_network: bool = True
    ) -> PriceQuote | None:
        if not isbn.strip():
            return None
        query = f"isbn:{isbn.strip()}|{country.upper()}"
        url = "https://www.googleapis.com/books/v1/volumes?" + urlencode(
            {"q": f"isbn:{isbn.strip()}", "country": country.upper(), "maxResults": 5}
        )
        try:
            payload, retrieved_at = self._fetch(
                "google_books", query, url, allow_network=allow_network
            )
        except PriceCacheMiss:
            return None
        for item in payload.get("items", []):
            info = item.get("volumeInfo") or {}
            sale = item.get("saleInfo") or {}
            price = sale.get("listPrice") or sale.get("retailPrice") or {}
            buy_url = str(sale.get("buyLink") or info.get("infoLink") or "")
            try:
                amount = float(price.get("amount"))
            except (TypeError, ValueError):
                continue
            source_currency = str(price.get("currencyCode") or "")
            if (
                amount <= 0
                or not source_currency
                or not buy_url.startswith(("https://", "http://"))
            ):
                continue
            converted_amount, fx_data = self._fx_convert(
                amount, source_currency, currency.upper(), retrieved_at,
                allow_network=allow_network,
            )
            return PriceQuote(
                amount=converted_amount,
                source="Google Books",
                url=buy_url,
                retrieved_at=retrieved_at,
                **fx_data,
            )
        return None
        return None

    def _shopping_search(
        self, query: str, country: str, currency: str
    ) -> tuple[dict, str, str]:
        if not self.serpapi_key:
            raise RuntimeError("SERPAPI_API_KEY is required for marketplace pricing.")
        cache_query = f"{query}|{country.upper()}|{currency.upper()}"
        params = {
            "engine": "google_shopping",
            "q": query,
            "gl": country.lower(),
            "hl": "en",
            "currency": currency.upper(),
            "api_key": self.serpapi_key,
        }
        url = "https://serpapi.com/search.json?" + urlencode(params)
        payload, retrieved_at = self._fetch("serpapi_shopping", cache_query, url)
        display_url = "https://www.google.com/search?" + urlencode(
            {"tbm": "shop", "q": query}
        )
        return payload, retrieved_at, display_url

    def quote_used_book(
        self, query: str, country: str, currency: str, condition_assumed: str
    ) -> UsedPriceQuote | None:
        if not condition_assumed.strip():
            raise ValueError("Used-book condition_assumed is required.")
        payload, retrieved_at, search_url = self._shopping_search(
            f"used {query}", country, currency
        )
        for item in payload.get("shopping_results", []):
            description = " ".join(
                str(item.get(key) or "") for key in ("title", "snippet", "condition")
            ).casefold()
            if "used" not in description and "pre-owned" not in description:
                continue
            try:
                amount = float(item.get("extracted_price"))
            except (TypeError, ValueError):
                continue
            source = str(item.get("source") or item.get("seller") or "").strip()
            url = str(item.get("link") or "").strip()
            if amount <= 0 or not source or not url.startswith(("https://", "http://")):
                continue
            return UsedPriceQuote(
                amount=amount,
                source=source,
                url=url,
                retrieved_at=retrieved_at,
                condition_assumed=condition_assumed.strip(),
                converted=False,
                search_url=search_url,
            )
        return None

    def quote_item_range(
        self, query: str, country: str, currency: str
    ) -> PriceRangeQuote | None:
        payload, retrieved_at, search_url = self._shopping_search(query, country, currency)
        evidence = []
        for item in payload.get("shopping_results", []):
            try:
                amount = float(item.get("extracted_price"))
            except (TypeError, ValueError):
                continue
            source = str(item.get("source") or item.get("seller") or "").strip()
            url = str(item.get("link") or "").strip()
            if amount > 0 and source and url.startswith(("https://", "http://")):
                evidence.append({"amount": amount, "source": source, "url": url})
        if not evidence:
            return None
        return PriceRangeQuote(
            low=min(entry["amount"] for entry in evidence),
            high=max(entry["amount"] for entry in evidence),
            source="Google Shopping via SerpAPI",
            url=search_url,
            retrieved_at=retrieved_at,
            evidence=evidence,
        )
