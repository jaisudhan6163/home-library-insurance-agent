# Home Library Insurance Claim Assistant

A local Flask application for recording a home-library contents sweep and producing an evidence-linked claim packet.

## Features

- Browser camera capture with blur and glare quality checks
- Live inventory observations and text-speech fallback
- OpenCV A4-reference calibration and spine dimensions
- Optional Gemini spine reading and optional Tesseract OCR
- Open Library and Google Books catalogue resolution
- Sourced new/used/non-book pricing with currency conversion
- Room-wall measurement and floor/wall area calculations
- JSON claim packet, HTML report, CSV export and review queue

Unknown identities, dimensions and unsupported prices remain blank or are sent to the review queue. Totals are calculated in code; a price is included only when required source evidence is available.

## Requirements

- Python 3.10 or newer
- A current Node.js installation for the optional JavaScript syntax check
- Tesseract OCR is optional and only needed when Gemini is unavailable

## Windows setup

```powershell
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.venv\Scripts\python.exe app.py
```

Open `http://127.0.0.1:5000`.

For macOS or Linux, create `.venv`, install `requirements.txt`, copy `.env.example` to `.env`, and run `.venv/bin/python app.py`.

## Configuration

Create a local `.env` file. `.env` is ignored and must never be committed.

| Variable | Purpose |
|---|---|
| `FLASK_SECRET_KEY` | Flask session signing key |
| `GEMINI_API_KEY` | Optional Gemini API key |
| `GEMINI_MODEL` | Optional Gemini model name |
| `SERPAPI_API_KEY` | Optional used-market/non-book search key |
| `APPRAISAL_THRESHOLD_AMOUNT` | Optional high-value appraisal threshold |

The application runs without provider credentials, but provider-backed identification, vision and pricing will be unavailable or fall back to local review.

## Verification

```powershell
.venv\Scripts\python.exe -m pytest -q
node --check static\app.js
```

Tests use fake providers and synthetic captures. They validate application behavior but do not establish real-world vision or price accuracy.

## Generated data

- `evidence/`: saved capture frames
- `claims/`: JSON packets and HTML reports
- `raw/`: provider response archives
- `data/`: local pricing cache

These directories are runtime output and should not be committed.

## LAN HTTPS

Browser camera access on another device requires HTTPS. See [`docs/local_https.md`](docs/local_https.md) for local certificate generation and device trust instructions. Use the development server only on a trusted network.

## Project documentation

- [`docs/architecture.md`](docs/architecture.md): system and data flow
- [`docs/failure_log.md`](docs/failure_log.md): known failure modes and validation status
- [`eval/ground_truth/README.md`](eval/ground_truth/README.md): ground-truth collection format
