from packet.totals import number, sourced_amount


def build_review_queue(books: list[dict], items: list[dict]) -> list[dict[str, str]]:
    queue = []
    for book in books:
        ref_id = str(book.get("id", ""))
        if not book.get("shelf"):
            queue.append({"ref_id": ref_id, "reason": "Shelf label is missing."})
        if not book.get("frame_ref"):
            queue.append({"ref_id": ref_id, "reason": "No saved frame evidence."})
        if book.get("spine_height_cm") is None or book.get("spine_thickness_cm") is None:
            queue.append({"ref_id": ref_id, "reason": "Spine dimensions are unknown."})
        for issue in book.get("vision_issues", []):
            queue.append({"ref_id": ref_id, "reason": str(issue)})
        if book.get("status") == "unidentified":
            queue.append(
                {"ref_id": ref_id, "reason": "Spine identity is unknown or not verified."}
            )
        if book.get("status") == "needs_appraisal":
            queue.append({"ref_id": ref_id, "reason": "Human appraisal required."})
        if (number(book.get("id_confidence")) or 0) < 0.75:
            queue.append(
                {"ref_id": ref_id, "reason": "Identification confidence is below 0.75."}
            )
        if sourced_amount(book.get("replacement_cost") or {}) is None:
            queue.append(
                {"ref_id": ref_id, "reason": "Replacement price has no verifiable sourced value."}
            )
        if sourced_amount(book.get("used_value") or {}, condition=True) is None:
            queue.append(
                {"ref_id": ref_id, "reason": "Used-market price has no verifiable sourced value."}
            )

    for item in items:
        ref_id = str(item.get("id", ""))
        cost = item.get("replacement_cost") or {}
        low, high = sourced_amount(cost, "low"), sourced_amount(cost, "high")
        if low is None or high is None or high < low:
            queue.append(
                {"ref_id": ref_id, "reason": "Item price has no verifiable sourced range."}
            )
        if not item.get("frame_ref"):
            queue.append({"ref_id": ref_id, "reason": "No saved frame evidence."})
        if (number(item.get("confidence")) or 0) < 0.75:
            queue.append(
                {"ref_id": ref_id, "reason": "Item identification confidence is below 0.75."}
            )
        if item.get("status") == "needs_appraisal":
            queue.append({"ref_id": ref_id, "reason": "Human appraisal required."})
    return queue
