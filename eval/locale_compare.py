import argparse
import json
from pathlib import Path

from pricing.service import PriceCacheMiss, PricingService


COUNTRIES = (("IN", "INR"), ("US", "USD"))
DEFAULT_OUTPUT = Path(__file__).parent / "results" / "locale_compare.md"


def compare_locales(packet: dict, service, *, live: bool, data_mode: str) -> list[dict]:
    mode = data_mode.upper()
    if mode not in {"REAL", "MOCKED"}:
        raise ValueError("data_mode must be REAL or MOCKED.")
    books = [
        book for book in packet.get("books", [])
        if book.get("status") == "identified" and str(book.get("title") or "").strip()
    ][:10]
    rows = []
    for book in books:
        for country, currency in COUNTRIES:
            row = {
                "title": book["title"],
                "country": country,
                "currency": currency,
                "amount": "",
                "source": "",
                "url": "",
                "retrieved_at": "",
                "converted": "",
                "data_mode": mode,
            }
            isbn = str(book.get("isbn") or "").strip()
            if isbn:
                try:
                    quote = service.quote_new_book(
                        isbn, country, currency, allow_network=live
                    )
                except PriceCacheMiss:
                    quote = None
                if quote:
                    row.update(
                        amount=quote.amount,
                        source=quote.source,
                        url=quote.url,
                        retrieved_at=quote.retrieved_at,
                        converted=quote.converted,
                    )
            rows.append(row)
    return rows


def write_markdown(rows: list[dict], path: Path, *, live: bool, data_mode: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = (
        "title", "country", "currency", "amount", "source", "url",
        "retrieved_at", "converted", "data_mode",
    )
    with path.open("w", encoding="utf-8", newline="") as stream:
        stream.write(
            f"# Locale price comparison\n\nInput identity mode: **{data_mode.upper()}**. "
            f"Network requests: **{'enabled' if live else 'cache-only'}**.\n\n"
        )
        stream.write("| " + " | ".join(columns) + " |\n")
        stream.write("| " + " | ".join("---" for _ in columns) + " |\n")
        for row in rows:
            values = [str(row[column]).replace("|", "\\|").replace("\n", " ") for column in columns]
            stream.write("| " + " | ".join(values) + " |\n")
        if not rows:
            stream.write("\nNo identified books with titles were available in the packet.\n")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Compare cached or live Google Books prices across IN and US."
    )
    parser.add_argument("--packet", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--data-mode", required=True, choices=("REAL", "MOCKED"))
    parser.add_argument("--live", action="store_true", help="Allow provider network requests.")
    args = parser.parse_args(argv)
    packet = json.loads(args.packet.read_text(encoding="utf-8"))
    service = PricingService()
    rows = compare_locales(packet, service, live=args.live, data_mode=args.data_mode)
    write_markdown(rows, args.output, live=args.live, data_mode=args.data_mode)
    print(f"Wrote {len(rows)} locale rows to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
