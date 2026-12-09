import argparse
import csv
import json
import math
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse


PASS_BARS = (
    "Book count",
    "Title identification",
    "Spine dimensions",
    "Book prices",
    "Non-book items",
    "Floor area",
    "Wall area",
    "Time to packet",
)


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _normalized(value):
    return " ".join(re.findall(r"[a-z0-9]+", str(value or "").casefold()))


def _host(url):
    return (urlparse(str(url or "")).hostname or "").casefold()


def _timestamp(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _result(
    check, data_mode, measured, threshold, evidence, status, true="", percent_error=""
):
    if data_mode == "MOCKED" and status in {"PASS", "FAIL"}:
        evidence = f"MOCKED data only; not a pass-bar result. {evidence}"
        status = "BLOCKED"
    return {
        "Check": check,
        "Status": status,
        "Data mode": data_mode,
        "Measured": measured,
        "True": true,
        "% error": percent_error,
        "Pass bar": threshold,
        "Evidence": evidence,
    }


def compare(packet, rows, data_mode="REAL"):
    mode = str(data_mode).upper()
    if mode not in {"REAL", "MOCKED"}:
        raise ValueError("data_mode must be REAL or MOCKED.")
    if not packet or not rows:
        return [
            _result(check, mode, "", "", "Packet or ground-truth CSV data is missing.", "BLOCKED")
            for check in PASS_BARS
        ]

    books = packet.get("books") or []
    items = packet.get("items") or []
    book_by_id = {str(book.get("id", "")): book for book in books}
    book_by_position = {
        (str(book.get("shelf", "")).casefold(), str(book.get("position", ""))): book
        for book in books
    }
    item_by_id = {str(item.get("id", "")): item for item in items}
    book_rows = [row for row in rows if str(row.get("record_type", "")).casefold() in {"book", "books", "spine"}]
    item_rows = [row for row in rows if str(row.get("record_type", "")).casefold() in {"item", "items", "nonbook", "non_book", "non-book"}]
    results = []

    true_count = 0.0
    counted_shelves = set()
    for row in book_rows:
        shelf = str(row.get("shelf", "")).casefold()
        shelf_count = _number(row.get("hand_count"))
        if shelf_count is not None and (not shelf or shelf not in counted_shelves):
            true_count += shelf_count
            if shelf:
                counted_shelves.add(shelf)
        elif "hand_count" not in row:
            true_count += 1
    observed_count = len(books)
    if true_count <= 0:
        status, evidence, measured = "BLOCKED", "No positive hand-count in ground truth.", ""
    else:
        error = abs(observed_count - true_count) / true_count
        status = "PASS" if error <= 0.05 else "FAIL"
        evidence = f"Packet {observed_count}; hand count {true_count:g}; relative error {error:.1%}."
        measured = f"{observed_count} / {true_count:g}"
    results.append(_result("Book count", mode, measured, "within 5%", evidence, status,
                           true=f"{true_count:g}",
                           percent_error=f"{error:.1%}" if true_count > 0 else ""))

    legible = [
        row for row in book_rows
        if _normalized(row.get("truth_title"))
        and str(row.get("legible", "y")).casefold() in {"y", "yes", "true", "1"}
    ]
    correct = confident_wrong = 0
    for row in legible:
        book = book_by_id.get(str(row.get("item_id", ""))) or book_by_position.get(
            (str(row.get("shelf", "")).casefold(), str(row.get("position", "")))
        )
        if not book:
            continue
        matches = _normalized(book.get("title")) == _normalized(row.get("truth_title"))
        if matches:
            correct += 1
        if not matches and (_number(book.get("id_confidence")) or 0) >= 0.75:
            confident_wrong += 1
    if not legible:
        status, evidence, measured = "BLOCKED", "No hand-read legible titles in ground truth.", ""
    else:
        accuracy = correct / len(legible)
        wrong_rate = confident_wrong / len(legible)
        status = "PASS" if accuracy >= 0.70 and wrong_rate <= 0.03 else "FAIL"
        evidence = (
            f"{correct}/{len(legible)} legible titles correct ({accuracy:.1%}); "
            f"{confident_wrong} confidently wrong ({wrong_rate:.1%})."
        )
        measured = f"correct={accuracy:.1%}; confident_wrong={wrong_rate:.1%}"
    results.append(
        _result("Title identification", mode, measured, ">=70% correct; <=3% confidently wrong",
                evidence, status, true=f"{len(legible)} legible titles",
                percent_error=f"{1 - accuracy:.1%}" if legible else "")
    )

    dimension_samples = []
    for row in book_rows:
        truth_height = _number(row.get("hand_height_cm"))
        truth_thickness = _number(row.get("hand_thickness_cm"))
        book = book_by_id.get(str(row.get("item_id", ""))) or book_by_position.get(
            (str(row.get("shelf", "")).casefold(), str(row.get("position", "")))
        )
        if not book or not truth_height or not truth_thickness:
            continue
        height = _number(book.get("spine_height_cm"))
        thickness = _number(book.get("spine_thickness_cm"))
        if height is not None and thickness is not None:
            dimension_samples.append((
                abs(height - truth_height) / truth_height,
                abs(thickness - truth_thickness) / truth_thickness,
            ))
    if len(dimension_samples) < 20:
        status = "BLOCKED"
        evidence = f"Only {len(dimension_samples)} paired hand-measured spines; 20 required."
        measured = str(len(dimension_samples))
        mean_error = (
            sum(height_error + thickness_error for height_error, thickness_error in dimension_samples)
            / (2 * len(dimension_samples))
            if dimension_samples else None
        )
    else:
        within = sum(height_error <= 0.15 and thickness_error <= 0.15
                     for height_error, thickness_error in dimension_samples)
        status = "PASS" if within == len(dimension_samples) else "FAIL"
        mean_error = sum(h + t for h, t in dimension_samples) / (2 * len(dimension_samples))
        evidence = f"{within}/{len(dimension_samples)} paired spines are within 15% on both dimensions."
        measured = f"{within}/{len(dimension_samples)}"
    results.append(_result("Spine dimensions", mode, measured, "20 samples; each within 15%",
                           evidence, status, true=f"{len(dimension_samples)} hand-measured spines",
                           percent_error=f"{mean_error:.1%}" if mean_error is not None else ""))

    price_samples = []
    for row in book_rows:
        truth = _number(row.get("hand_replacement_amount"))
        book = book_by_id.get(str(row.get("item_id", ""))) or book_by_position.get(
            (str(row.get("shelf", "")).casefold(), str(row.get("position", "")))
        )
        cost = (book or {}).get("replacement_cost") or {}
        amount = _number(cost.get("amount"))
        truth_host = _host(row.get("price_source_url"))
        actual_host = _host(cost.get("url"))
        same_type = (
            _normalized(cost.get("source")) == _normalized(row.get("truth_source_type"))
            if row.get("truth_source_type") else bool(truth_host and actual_host == truth_host)
        )
        if truth and amount and same_type:
            price_samples.append(abs(amount - truth) / truth <= 0.25)
    if len(price_samples) < 15:
        status = "BLOCKED"
        evidence = f"Only {len(price_samples)} same-source-host hand-checked prices; 15 required."
        measured = str(len(price_samples))
    else:
        within = sum(price_samples)
        status = "PASS" if within == len(price_samples) else "FAIL"
        evidence = f"{within}/{len(price_samples)} same-source-host prices are within 25%."
        measured = f"{within}/{len(price_samples)}"
    results.append(_result("Book prices", mode, measured,
                           "15 samples; each within 25%, same source type", evidence,
                           status, true=f"{len(price_samples)} hand-checked prices",
                           percent_error=f"{1 - sum(price_samples) / len(price_samples):.1%}"
                           if price_samples else ""))

    if not item_rows:
        item_status, item_evidence, item_measured = "BLOCKED", "No non-book ground-truth rows.", ""
    else:
        observed_categories = Counter(_normalized(item.get("category")) for item in items)
        found = 0
        for row in item_rows:
            category = _normalized(row.get("truth_category"))
            if category and observed_categories[category] > 0:
                found += 1
                observed_categories[category] -= 1
        ratio = found / len(item_rows)
        item_status = "PASS" if ratio >= 0.80 else "FAIL"
        item_evidence = f"{found}/{len(item_rows)} ground-truth items found with the correct category ({ratio:.1%})."
        item_measured = f"{ratio:.1%}"
    results.append(_result("Non-book items", mode, item_measured,
                           ">=80% found with correct category", item_evidence, item_status,
                           true=f"{len(item_rows)} hand-listed items",
                           percent_error=f"{1 - found / len(item_rows):.1%}" if item_rows else ""))

    dimensions = next(
        (
            (_number(row.get("room_length_m")), _number(row.get("room_width_m")),
             _number(row.get("room_height_m") or row.get("ceiling_height_m")))
            for row in rows
            if _number(row.get("room_length_m")) and _number(row.get("room_width_m")) and _number(row.get("room_height_m"))
        ),
        None,
    )
    room = packet.get("room") or {}
    for check, key, truth in (
        ("Floor area", "floor_area_m2", dimensions[0] * dimensions[1] if dimensions else None),
        ("Wall area", "wall_area_m2", 2 * (dimensions[0] + dimensions[1]) * dimensions[2] if dimensions else None),
    ):
        observed = _number(room.get(key))
        if truth is None or observed is None or truth <= 0:
            status, evidence, measured, threshold = "BLOCKED", "Room dimensions or packet area are missing.", "", ""
        else:
            error = abs(observed - truth) / truth
            threshold = "within 10%" if check == "Floor area" else "within 15%"
            limit = 0.10 if check == "Floor area" else 0.15
            status = "PASS" if error <= limit else "FAIL"
            evidence = f"Packet {observed:g} m²; tape-derived {truth:g} m²; relative error {error:.1%}."
            measured = f"{error:.1%} error"
        results.append(_result(check, mode, measured, threshold, evidence, status,
                               true=f"{truth:g} m²" if truth is not None else "",
                               percent_error=f"{error:.1%}" if truth and observed is not None else ""))

    sweep = packet.get("sweep") or {}
    ended = _timestamp(sweep.get("finished_at"))
    generated = _timestamp(sweep.get("packet_generated_at"))
    if ended is None or generated is None:
        status, evidence, measured = "BLOCKED", "Sweep end or packet-generation timestamp is missing.", ""
    else:
        latency = (generated - ended).total_seconds()
        status = "PASS" if 0 <= latency < 300 else "FAIL"
        evidence = f"Packet generated {latency:.2f} seconds after sweep end."
        measured = f"{latency:.2f} s"
    results.append(_result("Time to packet", mode, measured, "<300 seconds after sweep end",
                           evidence, status, true="<300 seconds"))

    return results


def read_ground_truth(paths):
    sources = {}
    for path in paths:
        with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
            sources[Path(path).stem.casefold()] = list(csv.DictReader(stream))
    if not any(name in sources for name in ("books", "spines", "room", "items", "prices")):
        return [row for rows in sources.values() for row in rows]

    spines = {
        (str(row.get("shelf", "")).casefold(), str(row.get("position", ""))): row
        for row in sources.get("spines", [])
    }
    prices = {
        (str(row.get("shelf", "")).casefold(), str(row.get("position", ""))): row
        for row in sources.get("prices", [])
    }
    rows = []
    for book in sources.get("books", []):
        shelf = str(book.get("shelf", "")).strip()
        position = str(book.get("position", "")).strip()
        key = (shelf.casefold(), position)
        spine = spines.get(key, {})
        price = prices.get(key, {})
        rows.append({
            "record_type": "book",
            "shelf": shelf,
            "position": position,
            "truth_title": book.get("title", ""),
            "legible": book.get("legible", ""),
            "hand_count": book.get("shelf_count", ""),
            "hand_height_cm": spine.get("height_cm", ""),
            "hand_thickness_cm": spine.get("thickness_cm", ""),
            "hand_replacement_amount": price.get("amount", ""),
            "truth_source_type": price.get("source_type", ""),
            "price_source_url": price.get("url", ""),
        })
    for item in sources.get("items", []):
        rows.append({
            "record_type": "item",
            "truth_category": item.get("category", ""),
            "truth_brand": item.get("brand_if_visible", ""),
        })
    room_rows = sources.get("room", [])
    if room_rows:
        room = room_rows[0]
        rows.append({
            "record_type": "room",
            "room_length_m": room.get("length_m", ""),
            "room_width_m": room.get("width_m", ""),
            "room_height_m": room.get("ceiling_height_m", ""),
        })
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compare a claim packet to hand-collected ground truth.")
    parser.add_argument("--packet", type=Path)
    parser.add_argument("--ground-truth", type=Path, default=Path(__file__).parent / "ground_truth")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--data-mode", required=True, choices=("REAL", "MOCKED"))
    args = parser.parse_args(argv)
    packet = json.loads(args.packet.read_text(encoding="utf-8")) if args.packet and args.packet.is_file() else None
    paths = sorted(args.ground_truth.glob("*.csv")) if args.ground_truth.is_dir() else []
    rows = compare(packet, read_ground_truth(paths), args.data_mode)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    for row in rows:
        print(f"{row['Check']}: {row['Status']} ({row['Data mode']}) — {row['Evidence']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
