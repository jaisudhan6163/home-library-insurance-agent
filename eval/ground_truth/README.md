# Ground truth collection

Fill these CSVs from the actual practice sweep; do not use estimates as measured truth.

- `books.csv`: one row per book, with shelf and position; write `y` or `n` for legible. Enter the exact shelf count in `shelf_count` once per shelf (leave the other rows on that shelf blank).
- `spines.csv`: hand-measure 20 books in cm and match each to its shelf and position in `books.csv`.
- `room.csv`: one row with tape-measured room dimensions and door/window measurements, all in meters.
- `items.csv`: one row per non-book item; enter a brand only when it is visibly readable.
- `prices.csv`: hand-check 15 books using the same source type as the system quote. Include the amount, currency, direct source URL, and retrieval date.

Leave unknown fields blank. Do not copy model predictions into the truth columns.
