from datetime import datetime, timezone
from typing import Any


def report_html(packet: dict[str, Any]) -> str:
    def esc(value: Any) -> str:
        text = "" if value is None else str(value)
        for old, new in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ('"', "&quot;"), ("'", "&#39;")):
            text = text.replace(old, new)
        return text

    def link(url: Any, label: str, prefix: tuple[str, ...]) -> str:
        if isinstance(url, str) and url.startswith(prefix):
            return f'<a href="{esc(url)}" rel="noopener">{esc(label)}</a>'
        return ""

    generated = datetime.now(timezone.utc).isoformat()
    book_rows = "".join(
        "<tr>"
        f"<td>{esc(book.get('id'))}</td>"
        f"<td>{esc(book.get('title') or 'Unidentified book')}<br>{esc(book.get('author'))}</td>"
        f"<td>{esc(book.get('status'))}</td>"
        f"<td>{esc(book.get('spine_height_cm'))}</td>"
        f"<td>{esc(book.get('spine_thickness_cm'))}</td>"
        f"<td>{esc((book.get('replacement_cost') or {}).get('amount'))} "
        f"({esc((book.get('replacement_cost') or {}).get('source'))}; "
        f"{link((book.get('replacement_cost') or {}).get('url'), 'source', ('https://', 'http://'))})</td>"
        f"<td>{esc((book.get('used_value') or {}).get('amount'))} "
        f"({esc((book.get('used_value') or {}).get('source'))}; "
        f"{link((book.get('used_value') or {}).get('url'), 'source', ('https://', 'http://'))})</td>"
        f"<td>{link(book.get('frame_ref'), 'frame', ('/evidence/',))}</td></tr>"
        for book in packet["books"]
    )
    item_rows = "".join(
        "<tr>"
        f"<td>{esc(item.get('id'))}</td><td>{esc(item.get('category'))}</td>"
        f"<td>{esc(item.get('description'))}</td><td>{esc(item.get('status'))}</td>"
        f"<td>{esc((item.get('replacement_cost') or {}).get('low'))}–"
        f"{esc((item.get('replacement_cost') or {}).get('high'))} "
        f"({esc((item.get('replacement_cost') or {}).get('source'))}; "
        f"{link((item.get('replacement_cost') or {}).get('url'), 'source', ('https://', 'http://'))})</td>"
        f"<td>{link(item.get('frame_ref'), 'frame', ('/evidence/',))}</td></tr>"
        for item in packet["items"]
    )
    review_rows = "".join(
        f"<li><strong>{esc(item.get('ref_id'))}:</strong> {esc(item.get('reason'))}</li>"
        for item in packet["review_queue"]
    )
    room, totals = packet["room"], packet["totals"]
    total_labels = (
        ("book_count", "Books counted"),
        ("books_identified", "Books identified"),
        ("books_unidentified", "Books unidentified"),
        ("shelf_run_m", "Shelf run (m)"),
        ("books_replacement_cost", "Book replacement total"),
        ("books_used_value", "Book used-value total"),
        ("items_replacement_cost_low", "Other-item replacement low total"),
        ("items_replacement_cost_high", "Other-item replacement high total"),
        ("excluded_from_totals", "Lines excluded from totals"),
    )
    totals_html = "".join(
        f"<li>{esc(label)}: {esc(totals[key])}</li>" for key, label in total_labels
    )
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><title>Library claim report</title>
<style>body{{font:16px system-ui;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#17212b}}
table{{border-collapse:collapse;width:100%;margin:1rem 0 2rem}}th,td{{border:1px solid #ccd5dc;padding:.45rem;text-align:left}}th{{background:#f3f6f8}}</style>
<h1>Home library contents report</h1><p>Generated {esc(generated)}. Empty or unavailable values are not estimates.</p>
<h2>Sweep</h2><p>ID: {esc(packet['sweep']['id'])}; captured: {esc(packet['sweep']['captured_at'])};
country/currency: {esc(packet['sweep']['country'])}/{esc(packet['sweep']['currency'])}</p>
<h2>Room</h2><p>Floor: {esc(room['floor_area_m2'])} m² / {esc(room['floor_area_ft2'])} ft²;
walls: {esc(room['wall_area_m2'])} m² / {esc(room['wall_area_ft2'])} ft²;
shelved walls: {esc(room['shelved_wall_area_m2'])} m² / {esc(room['shelved_wall_area_ft2'])} ft².
Scale: {esc(room['scale_method'])}</p>
<h2>Books ({totals['book_count']})</h2><table><thead><tr><th>ID</th><th>Title</th><th>Status</th>
<th>Spine height cm</th><th>Spine thickness cm</th><th>Replacement</th><th>Used</th><th>Frame</th></tr></thead><tbody>{book_rows}</tbody></table>
<h2>Other items ({len(packet['items'])})</h2><table><thead><tr><th>ID</th><th>Category</th><th>Description</th><th>Status</th>
<th>Replacement range</th><th>Frame</th></tr></thead><tbody>{item_rows}</tbody></table>
<h2>Totals ({esc(packet['sweep']['currency'])})</h2><ul>{totals_html}</ul>
<h2>Review queue ({len(packet['review_queue'])})</h2><ul>{review_rows}</ul></html>"""
