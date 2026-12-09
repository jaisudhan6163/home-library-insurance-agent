from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class Sweep(ContractModel):
    id: str = ""
    captured_at: str = ""
    device: str = ""
    duration_s: float = 0
    country: str = ""
    currency: str = ""


class Room(ContractModel):
    length_m: float | None = None
    width_m: float | None = None
    height_m: float | None = None
    floor_area_m2: float | None = None
    wall_area_m2: float | None = None
    shelved_wall_area_m2: float | None = None
    floor_area_ft2: float | None = None
    wall_area_ft2: float | None = None
    shelved_wall_area_ft2: float | None = None
    scale_method: str = ""
    confidence: float = 0


class BookCost(ContractModel):
    amount: float | None = None
    source: str = ""
    url: str = ""
    retrieved_at: str = ""
    converted: bool = False


class UsedCost(ContractModel):
    amount: float | None = None
    source: str = ""
    url: str = ""
    retrieved_at: str = ""
    condition_assumed: str = ""


class Book(ContractModel):
    id: str = ""
    shelf: str = ""
    position: int = 0
    frame_ref: str = ""
    status: Literal["identified", "unidentified", "needs_appraisal"] = "unidentified"
    title: str = ""
    author: str = ""
    edition: str = ""
    isbn: str = ""
    spine_height_cm: float | None = None
    spine_thickness_cm: float | None = None
    id_confidence: float = 0
    replacement_cost: BookCost = Field(default_factory=BookCost)
    used_value: UsedCost = Field(default_factory=UsedCost)


class Dimensions(ContractModel):
    w: float | None = None
    h: float | None = None
    d: float | None = None


class ItemCost(ContractModel):
    low: float | None = None
    high: float | None = None
    source: str = ""
    url: str = ""
    retrieved_at: str = ""


class Item(ContractModel):
    id: str = ""
    category: str = ""
    description: str = ""
    brand_model: str = ""
    frame_ref: str = ""
    dimensions_cm: Dimensions = Field(default_factory=Dimensions)
    status: Literal["priced", "range", "needs_appraisal"] = "needs_appraisal"
    replacement_cost: ItemCost = Field(default_factory=ItemCost)
    confidence: float = 0


class Totals(ContractModel):
    book_count: int = 0
    books_identified: int = 0
    books_unidentified: int = 0
    shelf_run_m: float = 0
    books_replacement_cost: float = 0
    books_used_value: float = 0
    items_replacement_cost_low: float = 0
    items_replacement_cost_high: float = 0
    excluded_from_totals: int = 0


class ReviewItem(ContractModel):
    ref_id: str = ""
    reason: str = ""


class ClaimPacket(ContractModel):
    sweep: Sweep
    room: Room
    books: list[Book]
    items: list[Item]
    totals: Totals
    review_queue: list[ReviewItem]
