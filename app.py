"""
Provenance Guard — Flask API.

Endpoints
  POST /submit   -> classify a piece of text; returns content_id, attribution,
                    confidence, the three-tier transparency label, and signals.
  POST /appeal   -> a creator contests a classification; sets status to
                    "under_review" and logs the appeal beside the original decision.
  GET  /log      -> recent structured audit-log entries (documentation/grading).
  GET  /content/<id> -> current status + decision for one piece of content.
  GET  /health   -> liveness + whether the LLM signal is configured.

Run:  python app.py   (listens on http://localhost:5000)
"""

from __future__ import annotations

import datetime
import uuid

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from provenance import llm_signal, scoring, store, stylometry

load_dotenv()

app = Flask(__name__)
store.init_db()

# --- Rate limiting ------------------------------------------------------------
# Limits and reasoning are documented in the README. Memory storage is fine for
# a single-process demo; production would use Redis.
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
)

SUBMIT_LIMIT = "10 per minute;100 per day"


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


def _bad_request(message: str):
    return jsonify({"error": message}), 400


# --- Routes -------------------------------------------------------------------
@app.route("/health", methods=["GET"])
def health():
    import os

    return jsonify(
        {
            "status": "ok",
            "llm_signal_configured": bool(os.environ.get("GROQ_API_KEY")),
            "time": _now_iso(),
        }
    )


@app.route("/submit", methods=["POST"])
@limiter.limit(SUBMIT_LIMIT)
def submit():
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    creator_id = (data.get("creator_id") or "").strip()

    if not text:
        return _bad_request("'text' is required and must be non-empty.")
    if not creator_id:
        return _bad_request("'creator_id' is required.")

    # --- Multi-signal detection pipeline ---
    llm_result = llm_signal.classify(text)            # Signal 1: semantic (Groq)
    stylo_result = stylometry.analyze(text)           # Signal 2: structural
    result = scoring.score(llm_result, stylo_result)  # combine -> verdict -> label

    content_id = str(uuid.uuid4())
    timestamp = _now_iso()

    record = {
        "content_id": content_id,
        "creator_id": creator_id,
        "text": text,
        "attribution": result["attribution"],
        "confidence": result["confidence"],
        "ai_probability": result["ai_probability"],
        "llm_score": result["signals"]["llm"]["score"],
        "stylo_score": result["signals"]["stylometry"]["score"],
        "status": "classified",
        "created_at": timestamp,
    }
    store.save_content(record)

    # --- Audit log entry (structured) ---
    audit_payload = {
        "content_id": content_id,
        "creator_id": creator_id,
        "timestamp": timestamp,
        "attribution": result["attribution"],
        "confidence": result["confidence"],
        "ai_probability": result["ai_probability"],
        "llm_score": result["signals"]["llm"]["score"],
        "stylo_score": result["signals"]["stylometry"]["score"],
        "signals_used": ["groq_llm", "stylometry"],
        "combine_mode": result["combine_mode"],
        "label_variant": result["label"]["variant"],
        "status": "classified",
    }
    store.add_audit_entry(content_id, "classified", timestamp, audit_payload, creator_id)

    return jsonify(
        {
            "content_id": content_id,
            "creator_id": creator_id,
            "attribution": result["attribution"],
            "confidence": result["confidence"],
            "ai_probability": result["ai_probability"],
            "tier": result["tier"],
            "label": result["label"],
            "signals": result["signals"],
            "status": "classified",
            "timestamp": timestamp,
        }
    )


@app.route("/appeal", methods=["POST"])
def appeal():
    data = request.get_json(silent=True) or {}
    content_id = (data.get("content_id") or "").strip()
    reasoning = (data.get("creator_reasoning") or "").strip()

    if not content_id:
        return _bad_request("'content_id' is required.")
    if not reasoning:
        return _bad_request("'creator_reasoning' is required.")

    original = store.get_content(content_id)
    if not original:
        return jsonify({"error": "content_id not found."}), 404

    timestamp = _now_iso()
    store.update_status(content_id, "under_review")

    appeal_payload = {
        "content_id": content_id,
        "creator_id": original["creator_id"],
        "timestamp": timestamp,
        "event": "appeal_filed",
        "appeal_reasoning": reasoning,
        "status": "under_review",
        # Original decision travels with the appeal so a reviewer sees both.
        "original_decision": {
            "attribution": original["attribution"],
            "confidence": original["confidence"],
            "ai_probability": original["ai_probability"],
            "llm_score": original["llm_score"],
            "stylo_score": original["stylo_score"],
            "classified_at": original["created_at"],
        },
    }
    store.add_audit_entry(
        content_id, "appeal_filed", timestamp, appeal_payload, original["creator_id"]
    )

    return jsonify(
        {
            "content_id": content_id,
            "status": "under_review",
            "message": (
                "Your appeal has been received and logged. This content is now "
                "marked 'under review' and will be examined by a human reviewer."
            ),
            "appeal_reasoning": reasoning,
            "original_decision": appeal_payload["original_decision"],
            "timestamp": timestamp,
        }
    )


@app.route("/content/<content_id>", methods=["GET"])
def get_content(content_id):
    record = store.get_content(content_id)
    if not record:
        return jsonify({"error": "content_id not found."}), 404
    record.pop("text", None)  # don't echo full text back in status checks
    return jsonify(record)


@app.route("/log", methods=["GET"])
def log():
    limit = request.args.get("limit", default=50, type=int)
    return jsonify({"entries": store.get_log(limit)})


@app.errorhandler(429)
def ratelimit_handler(e):
    return (
        jsonify(
            {
                "error": "rate_limit_exceeded",
                "message": f"Too many submissions. Limit: {SUBMIT_LIMIT}.",
                "detail": str(e.description),
            }
        ),
        429,
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
