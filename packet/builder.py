from packet.review import build_review_queue
from packet.schema import ClaimPacket
from packet.totals import compute_totals, number, room_areas


def build_claim_packet(sweep: dict) -> dict:
    room_data = sweep.get("room") or {}
    books = [dict(book) for book in (sweep.get("books") or [])]
    items = [dict(item) for item in (sweep.get("items") or [])]
    room = {
        "length_m": number(room_data.get("length_m")),
        "width_m": number(room_data.get("width_m")),
        "height_m": number(room_data.get("height_m")),
        **room_areas(room_data),
        "scale_method": room_data.get("scale_method", ""),
        "confidence": number(room_data.get("confidence")) or 0,
    }
    for book in books:
        book.setdefault("replacement_cost", {})
        book.setdefault("used_value", {})
    for item in items:
        item.setdefault("dimensions_cm", {})
        item.setdefault("replacement_cost", {})
    sweep_output = {
        "id": sweep.get("id", ""),
        "captured_at": sweep.get("captured_at", ""),
        "device": sweep.get("device", ""),
        "duration_s": number(sweep.get("duration_s")) or 0,
        "country": sweep.get("country", ""),
        "currency": sweep.get("currency", ""),
    }
    for field in ("finished_at", "packet_generated_at"):
        if sweep.get(field):
            sweep_output[field] = sweep[field]
    packet = {
        "sweep": sweep_output,
        "room": room,
        "books": books,
        "items": items,
        "totals": compute_totals(books, items),
        "review_queue": build_review_queue(books, items),
    }
    packet["review_queue"].extend(
        {"ref_id": "room", "reason": str(reason)}
        for reason in sweep.get("room_review", [])
    )
    return ClaimPacket.model_validate(packet).model_dump(mode="json")
