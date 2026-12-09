import math
from typing import Any


SQM_TO_SQFT = 10.76391041671


def number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) and result >= 0 else None


def sourced_amount(cost: dict[str, Any], key: str = "amount", *, condition=False):
    amount = number(cost.get(key))
    url = cost.get("url")
    if (
        amount is None
        or amount <= 0
        or not cost.get("source")
        or not isinstance(url, str)
        or not url.startswith(("https://", "http://"))
        or not cost.get("retrieved_at")
        or (condition and not cost.get("condition_assumed"))
    ):
        return None
    return amount


def room_areas(room: dict[str, Any]) -> dict[str, float | None]:
    length, width, height = (
        number(room.get(key)) for key in ("length_m", "width_m", "height_m")
    )
    floor = length * width if length is not None and width is not None else None
    walls = (
        2 * (length + width) * height
        if length is not None and width is not None and height is not None
        else None
    )
    shelved = number(room.get("shelved_wall_area_m2"))
    return {
        "floor_area_m2": floor,
        "wall_area_m2": walls,
        "shelved_wall_area_m2": shelved,
        "floor_area_ft2": floor * SQM_TO_SQFT if floor is not None else None,
        "wall_area_ft2": walls * SQM_TO_SQFT if walls is not None else None,
        "shelved_wall_area_ft2": (
            shelved * SQM_TO_SQFT if shelved is not None else None
        ),
    }


def compute_totals(books: list[dict], items: list[dict]) -> dict[str, int | float]:
    replacement_total = used_total = shelf_run_cm = 0.0
    identified = unidentified = excluded = 0
    for book in books:
        status = book.get("status", "unidentified")
        if status == "identified":
            identified += 1
        elif status == "unidentified" or not book.get("title"):
            unidentified += 1
        thickness = number(book.get("spine_thickness_cm"))
        if thickness is not None:
            shelf_run_cm += thickness
        replacement = sourced_amount(book.get("replacement_cost") or {})
        used = sourced_amount(book.get("used_value") or {}, condition=True)
        if replacement is not None and status != "needs_appraisal":
            replacement_total += replacement
        else:
            excluded += 1
        if used is not None and status != "needs_appraisal":
            used_total += used

    item_low_total = item_high_total = 0.0
    for item in items:
        cost = item.get("replacement_cost") or {}
        low = sourced_amount(cost, "low")
        high = sourced_amount(cost, "high")
        if (
            low is not None
            and high is not None
            and high >= low
            and item.get("status") != "needs_appraisal"
        ):
            item_low_total += low
            item_high_total += high
        else:
            excluded += 1

    return {
        "book_count": len(books),
        "books_identified": identified,
        "books_unidentified": unidentified,
        "shelf_run_m": shelf_run_cm / 100,
        "books_replacement_cost": replacement_total,
        "books_used_value": used_total,
        "items_replacement_cost_low": item_low_total,
        "items_replacement_cost_high": item_high_total,
        "excluded_from_totals": excluded,
    }
