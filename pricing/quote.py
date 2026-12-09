from datetime import date, datetime
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class QuoteBase(BaseModel):
    model_config = ConfigDict(extra="allow")
    source: str = Field(min_length=1)
    url: str = Field(min_length=1)
    retrieved_at: str = Field(min_length=1)

    @field_validator("source")
    @classmethod
    def require_source(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A quote source is required.")
        return value

    @field_validator("url")
    @classmethod
    def require_http_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"https", "http"} or not parsed.netloc:
            raise ValueError("A quote URL must use HTTP or HTTPS.")
        return value

    @field_validator("retrieved_at")
    @classmethod
    def require_retrieval_date(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A quote retrieval date is required.")
        return value

    @field_validator("retrieved_at")
    @classmethod
    def require_date(cls, value: str) -> str:
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            try:
                date.fromisoformat(value)
            except ValueError as error:
                raise ValueError("retrieved_at must be an ISO date or timestamp.") from error
        return value


class PriceQuote(QuoteBase):
    amount: float = Field(gt=0, allow_inf_nan=False)
    converted: bool = False


class UsedPriceQuote(PriceQuote):
    condition_assumed: str = Field(min_length=1)


class PriceRangeQuote(QuoteBase):
    low: float = Field(gt=0, allow_inf_nan=False)
    high: float = Field(gt=0, allow_inf_nan=False)
    evidence: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def range_is_ordered(self):
        if self.high < self.low:
            raise ValueError("high must be greater than or equal to low.")
        return self
