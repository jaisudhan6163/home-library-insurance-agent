# Architecture

The existing flat Flask application accepts camera keyframes, saves each JPEG, and stores sweep data in per-client state. A quality gate measures Laplacian variance and saturated-pixel glare before any vision request. When usable, Gemini Flash returns constrained JSON for short spoken guidance and visible observations; the app validates and routes observations into the claim packet. Browser Web Speech recognition sends spoken corrections through an allowlisted action parser, while speech synthesis reads the agent response. Unsupported speech APIs retain a text fallback.

OpenCV proposes spine boxes and detects A4 corners. Gemini reads spine text with confidence and bbox cross-checks; optional Tesseract is a fallback. The existing identification resolver queries Open Library and Google Books and leaves low-confidence matches unidentified. Room-wall measurement maps the A4 reference plane to centimeters, then measures selected wall corners. If scale or wall captures are missing, dimensions remain empty and enter review. User-entered room dimensions are explicitly labelled overrides. Metric-to-imperial area conversion and all value totals stay in `packet/totals.py`.

New-book prices come from Google Books sale information; used-book and non-book market prices use SerpAPI shopping results when configured. Dated currency conversion uses Frankfurter. Quotes without a source, URL and retrieval timestamp are excluded. Raw Gemini/provider JSON and cache/usage records are stored locally under ignored `raw/` and `data/` directories. Tests use fake transports and synthetic frames; they do not prove accuracy on real captures.

```mermaid
flowchart TD
  Browser[Camera + Web Speech STT/TTS] -->|JPEG every ~2 s| Flask[Flask sweep routes]
  Flask --> Save[Save frame evidence]
  Save --> Quality[Blur + glare gate]
  Quality -->|usable frame| Gemini[Gemini Flash: visible observations + speech]
  Quality -->|bad frame| Feedback[Capture instruction; no API call]
  Gemini --> Vision[Spine/item validation + OpenCV cross-check]
  Vision --> Identify[Open Library + Google Books identification]
  Identify --> Pricing[Google Books new / SerpAPI used and item ranges]
  Pricing --> FX[Frankfurter dated FX when required]
  Vision --> Scale[A4 plane: OpenCV or manual corners]
  Scale --> Room[Wall and spine measurements]
  Flask --> Packet[Pydantic packet + review queue + HTML]
  Identify --> Packet
  Pricing --> Packet
  Room --> Packet
  Packet --> Totals[packet/totals.py: sums and area conversions]
  Totals --> Output[claim_packet.json + report.html]
  Output --> Eval[Ground-truth pass-bar comparison]
```

Gemini never supplies a price or a total. A4 is the metric reference; a valid scale requires the reference and measured object on the same flat plane. Provider prices are evidence records rather than model estimates.
