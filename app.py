import csv
import base64
import binascii
import io
import json
import os
import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.error import URLError

import cv2
import numpy as np
from flask import (
    Flask,
    abort,
    g,
    jsonify,
    make_response,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
)
from dotenv import load_dotenv

from claim_packet import build_claim_packet, report_html
from capture.quality import assess_frame
from identify import CatalogResolver
from live.gemini_client import GeminiClient, GeminiRequestError
from measure.calibration import create_calibration_matrix, measure_rectangle
from measure.room import measure_wall, room_from_walls
from measure.spines import duplicate_spine, measure_spine
from packet.totals import room_areas
from pricing import PricingService
from pricing.appraisal import configured_threshold, requires_appraisal
from vision import detect_a4_corners, detect_spine_boxes, read_spine_text
from vision.spine_reader import read_spines
from vision.items import normalize_item_observations


EVIDENCE_DIR = Path(__file__).resolve().parent / "evidence"
CLAIM_DIR = Path(__file__).resolve().parent / "claims"
load_dotenv(Path(__file__).resolve().parent / ".env")


@dataclass
class Measurement:
    number: int
    frame: int
    width_cm: float
    height_cm: float
    box: tuple[float, float, float, float]


@dataclass
class ClientState:
    matrix: Optional[np.ndarray] = None
    measurements: list[Measurement] = field(default_factory=list)
    sweep: Optional[dict] = None


_client_states: dict[str, ClientState] = {}
_states_lock = threading.Lock()


def create_app() -> Flask:
    flask_app = Flask(__name__)
    flask_app.config.update(
        SECRET_KEY=os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=7 * 1024 * 1024,
    )

    @flask_app.before_request
    def start_stage_timer():
        g.pipeline_started = time.perf_counter()

    @flask_app.after_request
    def log_stage_duration(response):
        started = getattr(g, "pipeline_started", None)
        if started is not None:
            stage = request.endpoint or "unmatched_route"
            flask_app.logger.info(
                "pipeline_stage=%s duration_ms=%.2f status=%s",
                stage,
                (time.perf_counter() - started) * 1000,
                response.status_code,
            )
        return response

    def client_state() -> ClientState:
        client_id = session.get("client_id")
        if not client_id:
            client_id = secrets.token_urlsafe(24)
            session["client_id"] = client_id
        with _states_lock:
            return _client_states.setdefault(client_id, ClientState())

    def valid_frame_ref(sweep: dict, frame_ref: object) -> str:
        if not isinstance(frame_ref, str) or not frame_ref:
            return ""
        if not frame_ref.startswith("/evidence/"):
            return ""
        filename = frame_ref.removeprefix("/evidence/")
        if (
            not filename.startswith(f"{sweep['id']}_")
            or Path(filename).name != filename
            or not (EVIDENCE_DIR / filename).is_file()
        ):
            return ""
        return f"/evidence/{filename}"

    def packet_for_state(state: ClientState) -> dict:
        if not state.sweep:
            raise ValueError("No active sweep to export.")
        sweep = dict(state.sweep)
        duration = sweep.get("duration_s")
        if duration is None:
            duration = max(
                0, time.monotonic() - sweep.pop("started_monotonic")
            )
        else:
            sweep.pop("started_monotonic", None)
        sweep["duration_s"] = duration
        return build_claim_packet(sweep)

    @flask_app.get("/")
    def index():
        return render_template("index.html")

    @flask_app.get("/api/status")
    def status():
        state = client_state()
        return jsonify(
            calibrated=state.matrix is not None,
            sweep_active=state.sweep is not None,
            sweep={
                key: value
                for key, value in (state.sweep or {}).items()
                if key != "started_monotonic"
            } if state.sweep else None,
            measurements=[
                {
                    "number": item.number,
                    "frame": item.frame,
                    "width_cm": item.width_cm,
                    "height_cm": item.height_cm,
                    "box": item.box,
                }
                for item in state.measurements
            ],
            books=state.sweep.get("books", []) if state.sweep else [],
            items=state.sweep.get("items", []) if state.sweep else [],
        )

    @flask_app.post("/api/sweep/start")
    def start_sweep():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Provide sweep details."), 400
        country = str(payload.get("country", "")).strip().upper()
        currency = str(payload.get("currency", "")).strip().upper()
        if len(country) != 2 or not country.isascii() or not country.isalpha():
            return jsonify(error="Country must be a two-letter ISO code."), 400
        if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
            return jsonify(error="Currency must be a three-letter ISO 4217 code."), 400

        state = client_state()
        sweep_id = str(uuid.uuid4())
        state.matrix = None
        state.measurements.clear()
        state.sweep = {
            "id": sweep_id,
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "started_monotonic": time.monotonic(),
            "device": str(payload.get("device") or "Browser camera/video")[:120],
            "country": country,
            "currency": currency,
            "room": {},
            "books": [],
            "items": [],
            "walls": [],
            "room_review": [],
            "transcript": [],
            "current_shelf": "",
            "skipped_shelves": [],
            "corrections": [],
        }
        return jsonify(id=sweep_id, captured_at=state.sweep["captured_at"])

    @flask_app.post("/api/sweep/room")
    def update_room():
        state = client_state()
        if not state.sweep:
            return jsonify(error="Start a sweep first."), 400
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Provide room dimensions."), 400
        try:
            length = float(payload.get("length_m"))
            width = float(payload.get("width_m"))
            height = float(payload.get("height_m"))
            shelved_area = float(payload.get("shelved_wall_area_m2", 0))
        except (TypeError, ValueError):
            return jsonify(error="Room dimensions must be numeric."), 400
        if not np.isfinite([length, width, height, shelved_area]).all():
            return jsonify(error="Room dimensions must be finite."), 400
        if min(length, width, height) <= 0 or shelved_area < 0:
            return jsonify(error="Room dimensions must be positive."), 400
        wall_area = room_areas(
            {"length_m": length, "width_m": width, "height_m": height}
        )["wall_area_m2"]
        if shelved_area > wall_area:
            return jsonify(error="Shelved wall area cannot exceed total wall area."), 400
        state.sweep["room"] = {
            "length_m": length,
            "width_m": width,
            "height_m": height,
            "shelved_wall_area_m2": shelved_area,
            "scale_method": "User-entered override: policyholder-reported rectangular room dimensions",
            "confidence": 0,
        }
        state.sweep["room_review"] = []
        state.sweep["room"].update(room_areas(state.sweep["room"]))
        return jsonify(room=state.sweep["room"])

    @flask_app.post("/api/sweep/<sweep_id>/wall")
    def measure_sweep_wall(sweep_id: str):
        state = client_state()
        if not state.sweep or state.sweep["id"] != sweep_id:
            return jsonify(error="Sweep is not active or does not match this session."), 404
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Provide a saved frame and wall corner selections."), 400
        frame_ref = valid_frame_ref(state.sweep, payload.get("frame_ref"))
        if not frame_ref:
            return jsonify(error="Wall frame reference is not saved for this sweep."), 400
        wall_id = payload.get("wall_id")
        orientation = payload.get("orientation")
        if not isinstance(wall_id, str) or not wall_id.strip() or len(wall_id) > 80:
            return jsonify(error="Provide a short wall label."), 400
        if orientation not in {"length", "width"}:
            return jsonify(error="Wall orientation must be length or width."), 400
        if any(wall.get("wall_id") == wall_id.strip() for wall in state.sweep["walls"]):
            return jsonify(error="This wall has already been measured in this sweep."), 409
        image = cv2.imread(str(EVIDENCE_DIR / frame_ref.removeprefix("/evidence/")))
        if image is None:
            return jsonify(error="Saved wall frame could not be decoded."), 500
        manual_a4 = isinstance(payload.get("a4_corners"), list) and bool(payload["a4_corners"])
        a4_corners = payload.get("a4_corners") or detect_a4_corners(image)
        wall_corners = payload.get("wall_corners")
        if not isinstance(a4_corners, list) or not isinstance(wall_corners, list):
            return jsonify(error="Select A4 corners and four wall corners in the saved frame."), 400
        try:
            width_m, height_m = measure_wall(a4_corners, wall_corners)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        wall = {
            "wall_id": wall_id.strip(),
            "orientation": orientation,
            "width_m": width_m,
            "height_m": height_m,
            "shelved": payload.get("shelved") is True,
            "frame_ref": frame_ref,
            "scale_method": "A4 manual corners" if manual_a4 else "A4 OpenCV",
        }
        state.sweep["walls"].append(wall)
        room, reviews = room_from_walls(state.sweep["walls"])
        state.sweep["room"] = {**room, **room_areas(room)}
        state.sweep["room_review"] = reviews
        return jsonify(wall=wall, room=state.sweep["room"], review=reviews)

    @flask_app.post("/api/evidence")
    def save_evidence():
        state = client_state()
        if not state.sweep:
            return jsonify(error="Start a sweep before saving evidence."), 400
        payload = request.get_json(silent=True)
        image_data = payload.get("image") if isinstance(payload, dict) else None
        frame = payload.get("frame") if isinstance(payload, dict) else None
        if not isinstance(image_data, str) or not image_data.startswith("data:image/jpeg;base64,"):
            return jsonify(error="Evidence must be a JPEG data URL."), 400
        if isinstance(frame, bool) or not isinstance(frame, int) or frame < 0:
            return jsonify(error="Frame must be a non-negative integer."), 400
        try:
            encoded = image_data.split(",", 1)[1]
            image_bytes = base64.b64decode(encoded, validate=True)
        except (IndexError, binascii.Error, ValueError):
            return jsonify(error="Evidence image is not valid base64."), 400
        if not image_bytes or len(image_bytes) > 5 * 1024 * 1024:
            return jsonify(error="Evidence image must be between 1 byte and 5 MB."), 400
        image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return jsonify(error="Evidence image could not be decoded."), 400

        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        filename = f"{state.sweep['id']}_{frame:08d}_{uuid.uuid4().hex[:8]}.jpg"
        destination = EVIDENCE_DIR / filename
        if not cv2.imwrite(str(destination), image):
            return jsonify(error="Could not save evidence image."), 500
        return jsonify(frame_ref=f"/evidence/{filename}")

    @flask_app.post("/api/sweep/<sweep_id>/frame")
    def process_live_frame(sweep_id: str):
        state = client_state()
        if not state.sweep or state.sweep["id"] != sweep_id:
            return jsonify(error="Sweep is not active or does not match this session."), 404
        payload = request.get_json(silent=True)
        image_data = payload.get("image") if isinstance(payload, dict) else None
        frame_number = payload.get("frame") if isinstance(payload, dict) else None
        if not isinstance(image_data, str) or not image_data.startswith("data:image/jpeg;base64,"):
            return jsonify(error="Frame must be a JPEG data URL."), 400
        if isinstance(frame_number, bool) or not isinstance(frame_number, int) or frame_number < 0:
            return jsonify(error="Frame must be a non-negative integer."), 400
        try:
            image_bytes = base64.b64decode(image_data.split(",", 1)[1], validate=True)
        except (IndexError, binascii.Error, ValueError):
            return jsonify(error="Frame image is not valid base64."), 400
        if not image_bytes or len(image_bytes) > 5 * 1024 * 1024:
            return jsonify(error="Frame must be between 1 byte and 5 MB."), 400
        image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return jsonify(error="Frame image could not be decoded."), 400
        quality = assess_frame(image)
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        filename = f"{sweep_id}_{frame_number:08d}_{uuid.uuid4().hex[:8]}.jpg"
        if not cv2.imwrite(str(EVIDENCE_DIR / filename), image):
            return jsonify(error="Could not save frame evidence."), 500
        frame_ref = f"/evidence/{filename}"
        if not quality["usable"]:
            return jsonify(
                say=" ".join(quality["issues"]),
                quality=quality,
                inventory_delta=[],
                frame_ref=frame_ref,
            )
        if not state.sweep.get("current_shelf"):
            return jsonify(
                say="Tell me the current shelf label before I log books, for example shelf A.",
                quality=quality,
                inventory_delta=[],
                frame_ref=frame_ref,
            )
        transcript = state.sweep["transcript"][-8:]
        prompt = (
            "You are a careful home-library claim capture assistant. Respond only as JSON "
            'with exactly {"say":string,"items":[...],"shelf":string|null,"corrections":[...]}. '
            "Observe only visible evidence. Do not guess titles, prices, dimensions, or identity. "
            "For books, include bbox_norm [x1,y1,x2,y2], readable spine text only when clearly "
            "legible, with category 'book', legible boolean, and confidence from 0 to 1. "
            "For non-books include category, "
            "visible description, material, brand_model only if legible, legible, confidence, "
            "and bbox_norm [x1,y1,x2,y2]. Dimensions are not to be guessed. Ask a short question "
            "for art or portraits. Keep say brief. Prior transcript: "
            + json.dumps(transcript, ensure_ascii=False)
        )
        try:
            agent = flask_app.config.get("GEMINI_CLIENT") or GeminiClient()
            result = agent.generate_json(
                prompt,
                sweep_id=sweep_id,
                stage="live_frame",
                image_bytes=image_bytes,
            )
        except (GeminiRequestError, ValueError) as error:
            return jsonify(error=str(error), quality=quality, frame_ref=frame_ref), 503
        if not isinstance(result, dict) or not isinstance(result.get("items"), list):
            return jsonify(error="Gemini returned an invalid frame response."), 502
        say = result.get("say")
        if not isinstance(say, str):
            return jsonify(error="Gemini response is missing spoken feedback."), 502
        delta = []
        scale_matrix = None
        detected_corners = detect_a4_corners(image)
        if detected_corners is not None:
            try:
                scale_matrix = create_calibration_matrix(detected_corners)
            except ValueError:
                scale_matrix = None
        for observed in result["items"]:
            if not isinstance(observed, dict):
                continue
            category = observed.get("category")
            confidence = observed.get("confidence")
            if category == "book":
                legible = observed.get("legible") is True
                title = observed.get("text") if legible and isinstance(observed.get("text"), str) else ""
                raw_bbox = observed.get("bbox_norm")
                if not isinstance(raw_bbox, list) or len(raw_bbox) != 4:
                    continue
                try:
                    bbox_norm = tuple(float(value) for value in raw_bbox)
                except (TypeError, ValueError):
                    continue
                if (
                    not np.isfinite(bbox_norm).all()
                    or any(value < 0 or value > 1 for value in bbox_norm)
                    or bbox_norm[2] <= bbox_norm[0]
                    or bbox_norm[3] <= bbox_norm[1]
                ):
                    continue
                visible_text = (
                    title
                    if isinstance(confidence, (int, float))
                    and not isinstance(confidence, bool)
                    and confidence >= 0.8
                    else ""
                )
                if duplicate_spine(
                    state.sweep["books"],
                    shelf=state.sweep["current_shelf"],
                    bbox_norm=bbox_norm,
                    text=visible_text,
                ):
                    continue
                book_id = f"book-{len(state.sweep['books']) + 1:04d}"
                book = {
                    "id": book_id,
                    "frame_ref": frame_ref,
                    "shelf": state.sweep.get("current_shelf") or "",
                    "status": "unidentified",
                    "title": "",
                    "author": "",
                    "spine_text": visible_text,
                    "bbox_norm": list(bbox_norm),
                    "id_confidence": 0,
                    "replacement_cost": {},
                    "used_value": {},
                }
                state.sweep["books"].append(book)
                delta.append({
                    "id": book_id,
                    "category": "book",
                    "spine_text": book["spine_text"],
                    "status": book["status"],
                })
            elif isinstance(category, str) and category.strip():
                item_id = f"item-{len(state.sweep['items']) + 1:04d}"
                item = normalize_item_observations(
                    [observed],
                    image.shape,
                    frame_ref=frame_ref,
                    calibration_matrix=scale_matrix,
                )[0]
                item["id"] = item_id
                state.sweep["items"].append(item)
                delta.append({"id": item_id, "category": item["category"], "status": item["status"]})
        state.sweep["transcript"].append({"role": "agent", "text": say})
        return jsonify(
            say=say,
            quality=quality,
            inventory_delta=delta,
            frame_ref=frame_ref,
        )

    @flask_app.post("/api/sweep/<sweep_id>/utterance")
    def process_utterance(sweep_id: str):
        state = client_state()
        if not state.sweep or state.sweep["id"] != sweep_id:
            return jsonify(error="Sweep is not active or does not match this session."), 404
        payload = request.get_json(silent=True)
        utterance = payload.get("text") if isinstance(payload, dict) else None
        if not isinstance(utterance, str) or not utterance.strip() or len(utterance) > 1000:
            return jsonify(error="Provide a spoken correction up to 1000 characters."), 400
        prompt = (
            "Parse the user's instruction into one JSON object with exactly action, value, "
            "and target_id. Allowed actions: set_shelf (value is shelf label), skip_shelf "
            "(value empty), mark_appraisal (target_id optional), mark_print (target_id optional), "
            "unknown (value and target_id empty). Never return prices or totals. User said: "
            + json.dumps(utterance)
        )
        try:
            agent = flask_app.config.get("GEMINI_CLIENT") or GeminiClient()
            parsed = agent.generate_json(prompt, sweep_id=sweep_id, stage="utterance")
        except (GeminiRequestError, ValueError) as error:
            return jsonify(error=str(error)), 503
        if not isinstance(parsed, dict) or parsed.get("action") not in {
            "set_shelf", "skip_shelf", "mark_appraisal", "mark_print", "unknown"
        }:
            return jsonify(error="Gemini returned an invalid correction action."), 502
        action = parsed["action"]
        value = parsed.get("value", "")
        target_id = parsed.get("target_id")
        if action == "set_shelf":
            if not isinstance(value, str) or not value.strip() or len(value) > 100:
                return jsonify(error="Shelf correction must contain a short label."), 400
            state.sweep["current_shelf"] = value.strip()
            state.sweep["skipped_shelves"] = [
                shelf for shelf in state.sweep["skipped_shelves"] if shelf != value.strip()
            ]
        elif action == "skip_shelf":
            shelf = state.sweep.get("current_shelf")
            if not shelf:
                return jsonify(error="Set the current shelf before skipping it."), 400
            state.sweep["skipped_shelves"].append(shelf)
        elif action in {"mark_appraisal", "mark_print"}:
            records = state.sweep["books"] + state.sweep["items"]
            candidates = (
                state.sweep["items"]
                if action == "mark_print"
                else records
            )
            target = (
                next((record for record in candidates if record["id"] == target_id), None)
                if target_id
                else (candidates[-1] if candidates else None)
            )
            if target is None:
                return jsonify(error="There is no observed item to correct."), 400
            if action == "mark_appraisal":
                target["status"] = "needs_appraisal"
            else:
                if target.get("category", "").casefold() not in {"art", "portrait"}:
                    return jsonify(error="Only observed art or portrait items can be marked as prints."), 400
                target["art_type"] = "print"
        state.sweep["transcript"].append({"role": "user", "text": utterance.strip()})
        correction = {"action": action, "value": value if action == "set_shelf" else "", "target_id": target_id}
        state.sweep["corrections"].append(correction)
        return jsonify(correction=correction, current_shelf=state.sweep["current_shelf"])

    @flask_app.get("/evidence/<path:filename>")
    def evidence_file(filename: str):
        if Path(filename).name != filename or not filename.endswith(".jpg"):
            abort(404)
        return send_from_directory(EVIDENCE_DIR, filename)

    @flask_app.post("/api/vision/frame")
    def process_saved_frame():
        state = client_state()
        if not state.sweep:
            return jsonify(error="Start a sweep first."), 400
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Provide a saved frame reference and shelf label."), 400
        frame_ref = valid_frame_ref(state.sweep, payload.get("frame_ref"))
        if not frame_ref:
            return jsonify(error="Frame reference is not saved for this sweep."), 400
        shelf = str(payload.get("shelf") or "").strip()[:100]
        if not shelf:
            return jsonify(error="Provide a shelf label to deduplicate this frame safely."), 400
        frame_path = EVIDENCE_DIR / frame_ref.removeprefix("/evidence/")
        image = cv2.imread(str(frame_path))
        if image is None:
            return jsonify(error="Saved evidence frame could not be decoded."), 500

        corners = detect_a4_corners(image)
        scale_method = "OpenCV A4 quadrilateral" if corners else ""
        if corners is None and isinstance(payload.get("a4_corners"), list):
            corners = payload["a4_corners"]
            scale_method = "Manual A4 corner selection"
        matrix = None
        if corners is not None:
            try:
                matrix = create_calibration_matrix(corners)
            except ValueError as error:
                return jsonify(error=str(error)), 400

        boxes = detect_spine_boxes(image)
        spine_reads = read_spines(
            image,
            boxes,
            client=flask_app.config.get("GEMINI_CLIENT") or GeminiClient(),
            sweep_id=state.sweep["id"],
            fallback=read_spine_text,
        )
        added = []
        duplicates = 0
        for box_index, box in enumerate(boxes):
            x, y, width, height = box
            bbox = [x, y, x + width, y + height]
            frame_height, frame_width = image.shape[:2]
            bbox_norm = [
                x / frame_width,
                y / frame_height,
                (x + width) / frame_width,
                (y + height) / frame_height,
            ]
            text = spine_reads[box_index]
            duplicate = duplicate_spine(
                state.sweep["books"],
                shelf=shelf,
                bbox_norm=tuple(bbox_norm),
                text=text.get("text", ""),
            )
            if duplicate:
                duplicates += 1
                continue
            spine_height, spine_thickness = measure_spine(box, matrix)
            position = len(
                [book for book in state.sweep["books"] if book.get("shelf") == shelf]
            ) + 1
            issues = []
            if matrix is None:
                issues.append("No A4 scale found; dimensions are unknown.")
            if text.get("error"):
                issues.append(text["error"])
            book = {
                "id": f"book-{len(state.sweep['books']) + 1:04d}",
                "shelf": shelf,
                "position": position,
                "frame_ref": frame_ref,
                "status": "unidentified",
                "title": "",
                "author": "",
                "edition": "",
                "isbn": "",
                "spine_text": text.get("text", ""),
                "spine_height_cm": spine_height,
                "spine_thickness_cm": spine_thickness,
                "bbox_px": bbox,
                "bbox_norm": bbox_norm,
                "frame_width": frame_width,
                "frame_height": frame_height,
                "id_confidence": 0,
                "vision_issues": issues,
                "replacement_cost": {"amount": None, "source": "", "url": "", "retrieved_at": "", "converted": False},
                "used_value": {"amount": None, "source": "", "url": "", "retrieved_at": "", "condition_assumed": ""},
            }
            state.sweep["books"].append(book)
            added.append(book)
        return jsonify(
            detected=len(boxes),
            added=len(added),
            duplicates_skipped=duplicates,
            scale_method=scale_method,
            books=added,
        )

    @flask_app.post("/api/calibrate")
    def calibrate():
        payload = request.get_json(silent=True)
        corners = payload.get("corners") if isinstance(payload, dict) else None
        if not isinstance(corners, list):
            return jsonify(error="Provide the four A4 corner coordinates."), 400
        try:
            matrix = create_calibration_matrix(corners)
        except ValueError as error:
            return jsonify(error=str(error)), 400

        state = client_state()
        state.matrix = matrix
        return jsonify(calibrated=True)

    @flask_app.post("/api/measure")
    def measure():
        state = client_state()
        if state.matrix is None:
            return jsonify(error="Calibrate the A4 sheet before measuring."), 400

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Provide the selected spine rectangle."), 400
        box = payload.get("box")
        frame = payload.get("frame", 0)
        if not isinstance(frame, int) or frame < 0:
            return jsonify(error="Frame must be a non-negative integer."), 400
        if not isinstance(box, list) or len(box) != 4:
            return jsonify(error="The selection must contain four coordinates."), 400

        try:
            width_cm, height_cm = measure_rectangle(box, state.matrix)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        shelf = str(payload.get("shelf") or "").strip()[:100]
        raw_width, raw_height = payload.get("frame_width"), payload.get("frame_height")
        frame_width = frame_height = None
        bbox_norm = None
        if raw_width is not None or raw_height is not None:
            if (
                isinstance(raw_width, bool)
                or isinstance(raw_height, bool)
                or raw_width is None
                or raw_height is None
            ):
                return jsonify(error="Provide both positive frame dimensions."), 400
            try:
                frame_width, frame_height = float(raw_width), float(raw_height)
            except (TypeError, ValueError):
                return jsonify(error="Frame dimensions must be numeric."), 400
            if not np.isfinite([frame_width, frame_height]).all() or min(frame_width, frame_height) <= 0:
                return jsonify(error="Frame dimensions must be finite and positive."), 400
            bbox_norm = [
                box[0] / frame_width,
                box[1] / frame_height,
                box[2] / frame_width,
                box[3] / frame_height,
            ]

        item = Measurement(
            len(state.measurements) + 1,
            frame,
            width_cm,
            height_cm,
            tuple(float(value) for value in box),
        )
        state.measurements.append(item)
        if state.sweep is not None:
            state.sweep["books"].append(
                {
                    "id": f"book-{item.number:04d}",
                    "shelf": shelf,
                    "position": len(
                        [book for book in state.sweep["books"] if book.get("shelf") == shelf]
                    ) + 1,
                    "frame_ref": valid_frame_ref(state.sweep, payload.get("frame_ref"))
                    if state.sweep else "",
                    "status": "unidentified",
                    "title": "",
                    "author": "",
                    "edition": "",
                    "isbn": "",
                    "spine_height_cm": height_cm,
                    "spine_thickness_cm": width_cm,
                    "bbox_px": list(item.box),
                    "bbox_norm": bbox_norm,
                    "frame_width": frame_width,
                    "frame_height": frame_height,
                    "id_confidence": 0,
                    "replacement_cost": {
                        "amount": None, "source": "", "url": "", "retrieved_at": "", "converted": False,
                    },
                    "used_value": {
                        "amount": None, "source": "", "url": "", "retrieved_at": "", "condition_assumed": "",
                    },
                }
            )
        return jsonify(
            number=item.number,
            frame=item.frame,
            width_cm=item.width_cm,
            height_cm=item.height_cm,
            box=item.box,
        )

    @flask_app.patch("/api/books/<book_id>")
    def update_book(book_id: str):
        state = client_state()
        if not state.sweep:
            return jsonify(error="Start a sweep first."), 400
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Provide book details."), 400
        book = next((entry for entry in state.sweep["books"] if entry["id"] == book_id), None)
        if book is None:
            return jsonify(error="Book not found."), 404
        for field_name in ("shelf", "title", "author", "edition", "isbn"):
            if field_name in payload:
                book[field_name] = str(payload[field_name]).strip()[:300]
        for field_name in ("rare", "signed", "antiquarian"):
            if field_name in payload:
                book[field_name] = payload[field_name] is True
        if state.sweep:
            book["frame_ref"] = valid_frame_ref(
                state.sweep, payload.get("frame_ref", book.get("frame_ref"))
            )
        if payload.get("needs_appraisal") is True or any(
            book.get(field_name) for field_name in ("rare", "signed", "antiquarian")
        ):
            book["status"] = "needs_appraisal"
        elif payload.get("identified") is True and book.get("title"):
            book["status"] = "identified"
            book["id_confidence"] = 1.0
        elif not book.get("title"):
            book["status"] = "unidentified"
            book["id_confidence"] = 0
        return jsonify(book=book)

    @flask_app.post("/api/books/<book_id>/identify")
    def identify_book(book_id: str):
        state = client_state()
        if not state.sweep:
            return jsonify(error="Start a sweep first."), 400
        book = next((entry for entry in state.sweep["books"] if entry["id"] == book_id), None)
        if book is None:
            return jsonify(error="Book not found."), 404
        spine_text = str(book.get("spine_text") or "").strip()
        if not spine_text:
            return jsonify(identity=None, reason="No legible spine text to search.")
        try:
            identity = CatalogResolver().identify(spine_text)
        except URLError as error:
            return jsonify(error=f"Book catalogue request failed: {error.reason}"), 502
        if identity is None:
            return jsonify(identity=None, reason="No catalogue match met the confidence threshold.")
        book.update(
            {
                "title": identity.title,
                "author": identity.author,
                "edition": identity.edition,
                "isbn": identity.isbn,
                "publisher": identity.publisher,
                "id_confidence": identity.confidence,
                "identity_source": identity.source,
                "identity_url": identity.url,
                "status": "identified",
            }
        )
        return jsonify(identity=book)

    @flask_app.post("/api/books/<book_id>/price/new")
    def price_new_book(book_id: str):
        state = client_state()
        if not state.sweep:
            return jsonify(error="Start a sweep first."), 400
        book = next((entry for entry in state.sweep["books"] if entry["id"] == book_id), None)
        if book is None:
            return jsonify(error="Book not found."), 404
        if book.get("status") == "needs_appraisal":
            return jsonify(quote=None, reason="Human appraisal is required."), 200
        if not book.get("isbn"):
            return jsonify(quote=None, reason="A verified ISBN is required for catalogue pricing."), 200
        try:
            threshold = configured_threshold(os.getenv("APPRAISAL_THRESHOLD_AMOUNT"))
        except ValueError as error:
            return jsonify(error=str(error)), 503
        service = PricingService()
        try:
            quote = service.quote_new_book(
                book["isbn"], state.sweep["country"], state.sweep["currency"]
            )
        except URLError as error:
            return jsonify(error=f"Google Books pricing request failed: {error.reason}"), 502
        if quote is None:
            return jsonify(quote=None, reason="No sourced replacement quote was found."), 200
        book["replacement_cost"] = quote.model_dump(mode="json")
        if requires_appraisal(
            rare=book.get("rare", False),
            signed=book.get("signed", False),
            antiquarian=book.get("antiquarian", False),
            amount=quote.amount,
            threshold=threshold,
        ):
            book["status"] = "needs_appraisal"
        return jsonify(quote=book["replacement_cost"], status=book["status"])

    @flask_app.post("/api/books/<book_id>/price/used")
    def price_used_book(book_id: str):
        state = client_state()
        if not state.sweep:
            return jsonify(error="Start a sweep first."), 400
        book = next((entry for entry in state.sweep["books"] if entry["id"] == book_id), None)
        if book is None:
            return jsonify(error="Book not found."), 404
        if book.get("status") == "needs_appraisal":
            return jsonify(quote=None, reason="Human appraisal is required."), 200
        if not book.get("isbn"):
            return jsonify(quote=None, reason="A verified ISBN is required for marketplace pricing."), 200
        payload = request.get_json(silent=True) or {}
        condition = str(payload.get("condition_assumed") or "").strip()
        if not condition:
            return jsonify(error="Provide the used-book condition to assume."), 400
        try:
            threshold = configured_threshold(os.getenv("APPRAISAL_THRESHOLD_AMOUNT"))
        except ValueError as error:
            return jsonify(error=str(error)), 503
        service = PricingService()
        try:
            quote = service.quote_used_book(
                book["isbn"], state.sweep["country"], state.sweep["currency"], condition
            )
        except RuntimeError as error:
            return jsonify(error=str(error)), 503
        except URLError as error:
            return jsonify(error=f"Marketplace pricing request failed: {error.reason}"), 502
        if quote is None:
            return jsonify(quote=None, reason="No sourced used listing was found."), 200
        book["used_value"] = quote.model_dump(mode="json")
        if requires_appraisal(
            rare=book.get("rare", False),
            signed=book.get("signed", False),
            antiquarian=book.get("antiquarian", False),
            amount=quote.amount,
            threshold=threshold,
        ):
            book["status"] = "needs_appraisal"
        return jsonify(quote=book["used_value"], status=book["status"])

    @flask_app.post("/api/books/<book_id>/valuation")
    def update_book_valuation(book_id: str):
        state = client_state()
        if not state.sweep:
            return jsonify(error="Start a sweep first."), 400
        book = next((entry for entry in state.sweep["books"] if entry["id"] == book_id), None)
        if book is None:
            return jsonify(error="Book not found."), 404
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Provide sourced price details."), 400

        def validate_price(name: str, amount_key: str) -> tuple[dict | None, str | None]:
            price = payload.get(name)
            if not isinstance(price, dict):
                return None, f"Provide {name} details."
            try:
                amount = float(price.get(amount_key))
            except (TypeError, ValueError):
                return None, f"{name} amount must be numeric."
            source = str(price.get("source") or "").strip()[:200]
            url = str(price.get("url") or "").strip()[:1000]
            retrieved_at = str(price.get("retrieved_at") or "").strip()[:80]
            if (
                not np.isfinite(amount) or amount <= 0 or not source
                or not url.startswith(("https://", "http://")) or not retrieved_at
            ):
                return None, f"{name} requires a positive amount, source, URL and retrieval date."
            record = {
                "amount": amount,
                "source": source,
                "url": url,
                "retrieved_at": retrieved_at,
            }
            if name == "replacement_cost":
                record["converted"] = bool(price.get("converted", False))
            else:
                record["condition_assumed"] = str(price.get("condition_assumed") or "")[:120]
            return record, None

        replacement, error = validate_price("replacement_cost", "amount")
        if error:
            return jsonify(error=error), 400
        used, error = validate_price("used_value", "amount")
        if error:
            return jsonify(error=error), 400
        book["replacement_cost"] = replacement
        book["used_value"] = used
        return jsonify(book=book)

    @flask_app.post("/api/items")
    def add_item():
        state = client_state()
        if not state.sweep:
            return jsonify(error="Start a sweep first."), 400
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Provide item details."), 400
        category = str(payload.get("category") or "").strip()[:80]
        description = str(payload.get("description") or "").strip()[:500]
        if not category or not description:
            return jsonify(error="Category and description are required."), 400

        dims = payload.get("dimensions_cm") or {}
        if not isinstance(dims, dict):
            return jsonify(error="Dimensions must be an object."), 400
        try:
            dimensions = {
                key: (
                    float(dims[key])
                    if dims.get(key) not in (None, "")
                    else None
                )
                for key in ("w", "h", "d")
            }
        except (TypeError, ValueError):
            return jsonify(error="Item dimensions must be numeric."), 400
        numeric_dimensions = [value for value in dimensions.values() if value is not None]
        if (
            not np.isfinite(numeric_dimensions).all()
            or any(value < 0 for value in numeric_dimensions)
        ):
            return jsonify(error="Item dimensions must be finite and non-negative."), 400

        price = payload.get("replacement_cost") or {}
        if not isinstance(price, dict):
            return jsonify(error="Replacement cost must be an object."), 400
        source = str(price.get("source") or "").strip()[:200]
        url = str(price.get("url") or "").strip()[:1000]
        retrieved_at = str(price.get("retrieved_at") or "").strip()[:80]
        status_value = str(payload.get("status") or "range")
        is_art = category.lower() in {"art", "portrait", "painting", "framed art"}
        art_is_print = payload.get("art_is_print") is True
        if is_art and not art_is_print:
            status_value = "needs_appraisal"
        if status_value not in {"priced", "range", "needs_appraisal"}:
            return jsonify(error="Unsupported item status."), 400
        if status_value == "needs_appraisal":
            low = high = None
        else:
            try:
                low = float(price.get("low"))
                high = float(price.get("high"))
            except (TypeError, ValueError):
                low = high = None
            if (
                low is None
                or high is None
                or not np.isfinite([low, high]).all()
                or low <= 0
                or high < low
                or not source
                or not url.startswith(("https://", "http://"))
                or not retrieved_at
            ):
                low = high = None
                status_value = "needs_appraisal"
                source = ""
                url = ""
                retrieved_at = ""

        record = {
            "id": f"item-{len(state.sweep['items']) + 1:04d}",
            "category": category,
            "description": description,
            "brand_model": str(payload.get("brand_model") or "").strip()[:200],
            "frame_ref": valid_frame_ref(state.sweep, payload.get("frame_ref")),
            "dimensions_cm": dimensions,
            "status": status_value,
            "replacement_cost": {
                "low": low,
                "high": high,
                "source": source,
                "url": url,
                "retrieved_at": retrieved_at,
            },
            "confidence": 0,
        }
        state.sweep["items"].append(record)
        return jsonify(item=record), 201

    @flask_app.post("/api/items/<item_id>/price")
    def price_item(item_id: str):
        state = client_state()
        if not state.sweep:
            return jsonify(error="Start a sweep first."), 400
        item = next((entry for entry in state.sweep["items"] if entry["id"] == item_id), None)
        if item is None:
            return jsonify(error="Item not found."), 404
        if item.get("status") == "needs_appraisal":
            return jsonify(quote=None, reason="Human appraisal is required."), 200
        try:
            threshold = configured_threshold(os.getenv("APPRAISAL_THRESHOLD_AMOUNT"))
        except ValueError as error:
            return jsonify(error=str(error)), 503
        query = " ".join(
            part for part in (
                item.get("category", ""),
                item.get("description", ""),
                item.get("brand_model", ""),
            ) if part
        )
        try:
            quote = PricingService().quote_item_range(
                query, state.sweep["country"], state.sweep["currency"]
            )
        except RuntimeError as error:
            return jsonify(error=str(error)), 503
        except URLError as error:
            return jsonify(error=f"Marketplace pricing request failed: {error.reason}"), 502
        if quote is None:
            return jsonify(quote=None, reason="No sourced replacement range was found."), 200
        item["replacement_cost"] = quote.model_dump(mode="json")
        if requires_appraisal(amount=quote.high, threshold=threshold):
            item["status"] = "needs_appraisal"
        else:
            item["status"] = "range"
        return jsonify(quote=item["replacement_cost"], status=item["status"])

    @flask_app.post("/api/clear")
    def clear_measurements():
        state = client_state()
        state.measurements.clear()
        if state.sweep:
            state.sweep["books"].clear()
        return jsonify(measurements=[])

    @flask_app.post("/api/reset")
    def reset():
        state = client_state()
        state.matrix = None
        return jsonify(calibrated=False)

    @flask_app.get("/api/claim-packet")
    def claim_packet_json():
        state = client_state()
        if not state.sweep:
            return jsonify(error="No active sweep to export."), 404
        packet = packet_for_state(state)
        response = make_response(json.dumps(packet, indent=2, ensure_ascii=False))
        response.headers["Content-Type"] = "application/json; charset=utf-8"
        response.headers["Content-Disposition"] = 'attachment; filename="claim_packet.json"'
        return response

    @flask_app.post("/end")
    @flask_app.post("/api/sweep/finish")
    def finish_sweep():
        state = client_state()
        if not state.sweep:
            return jsonify(error="No active sweep to finish."), 404
        if state.sweep.get("duration_s") is None:
            state.sweep["duration_s"] = max(
                0, time.monotonic() - state.sweep.pop("started_monotonic")
            )
            state.sweep["finished_at"] = datetime.now(timezone.utc).isoformat()
        state.sweep["packet_generated_at"] = datetime.now(timezone.utc).isoformat()
        packet = packet_for_state(state)
        sweep_dir = CLAIM_DIR / state.sweep["id"]
        sweep_dir.mkdir(parents=True, exist_ok=True)
        packet_path = sweep_dir / "claim_packet.json"
        report_path = sweep_dir / "report.html"
        try:
            packet_path.write_text(
                json.dumps(packet, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            report_path.write_text(report_html(packet), encoding="utf-8")
        except OSError as error:
            return jsonify(error=f"Could not save claim packet: {error}"), 500
        return jsonify(
            packet_url="/api/claim-packet",
            report_url="/api/report",
            review_items=len(packet["review_queue"]),
        )

    @flask_app.get("/api/report")
    def claim_report():
        state = client_state()
        if not state.sweep:
            return jsonify(error="No active sweep to export."), 404
        return make_response(report_html(packet_for_state(state)))

    @flask_app.get("/api/export")
    def export_csv():
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["spine", "frame", "width_cm", "height_cm"])
        for item in client_state().measurements:
            writer.writerow(
                [
                    item.number,
                    item.frame,
                    f"{item.width_cm:.2f}",
                    f"{item.height_cm:.2f}",
                ]
            )
        return send_file(
            io.BytesIO(output.getvalue().encode("utf-8")),
            mimetype="text/csv",
            as_attachment=True,
            download_name="book_measurements.csv",
        )

    return flask_app


app = create_app()


if __name__ == "__main__":
    app.run(
        host=os.environ.get("FLASK_HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "5000")),
        debug=False,
    )
