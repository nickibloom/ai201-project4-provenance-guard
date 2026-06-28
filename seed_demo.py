"""
Reproducible demo seeder. Resets the database, runs three submissions through the
real detection pipeline, files one appeal, and prints the resulting audit log.

This produces the canonical evidence committed in sample_data/audit_log_sample.json.

Usage:  python seed_demo.py
(Runs offline; if GROQ_API_KEY is set, the LLM signal participates too.)
"""

from __future__ import annotations

import datetime
import json
import os
import uuid

from dotenv import load_dotenv

from provenance import llm_signal, scoring, store, stylometry

load_dotenv()


SAMPLES = [
    ("poet-alice",
     "Artificial intelligence represents a transformative paradigm shift in modern "
     "society. It is important to note that while the benefits of AI are numerous, "
     "it is equally essential to consider the ethical implications. Furthermore, "
     "stakeholders across various sectors must collaborate to ensure responsible "
     "deployment of these powerful technologies."),
    ("blogger-bob",
     "ok so i finally tried that new ramen place downtown and honestly? "
     "underwhelming. the broth was fine but they put WAY too much sodium in it and "
     "i was thirsty for like three hours after. my friend got the spicy version and "
     "said it was better. probably won't go back unless someone drags me there"),
    ("econ-carol",
     "The relationship between monetary policy and asset price inflation has been "
     "extensively studied in the literature. Central banks face a fundamental "
     "tension between their mandate for price stability and the unintended "
     "consequences of prolonged low interest rates on equity and real estate "
     "valuations."),
]


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


def classify_and_store(creator_id, text):
    llm = llm_signal.classify(text)
    stylo = stylometry.analyze(text)
    result = scoring.score(llm, stylo)
    cid = str(uuid.uuid4())
    ts = _now()
    store.save_content({
        "content_id": cid, "creator_id": creator_id, "text": text,
        "attribution": result["attribution"], "confidence": result["confidence"],
        "ai_probability": result["ai_probability"],
        "llm_score": result["signals"]["llm"]["score"],
        "stylo_score": result["signals"]["stylometry"]["score"],
        "status": "classified", "created_at": ts,
    })
    store.add_audit_entry(cid, "classified", ts, {
        "content_id": cid, "creator_id": creator_id, "timestamp": ts,
        "attribution": result["attribution"], "confidence": result["confidence"],
        "ai_probability": result["ai_probability"],
        "llm_score": result["signals"]["llm"]["score"],
        "stylo_score": result["signals"]["stylometry"]["score"],
        "signals_used": ["groq_llm", "stylometry"],
        "combine_mode": result["combine_mode"],
        "label_variant": result["label"]["variant"], "status": "classified",
    }, creator_id)
    print(f"{creator_id:12s} {result['attribution']:14s} "
          f"conf={result['confidence']:.3f} ai_prob={result['ai_probability']:.3f}")
    return cid


def file_appeal(content_id, reasoning):
    original = store.get_content(content_id)
    ts = _now()
    store.update_status(content_id, "under_review")
    store.add_audit_entry(content_id, "appeal_filed", ts, {
        "content_id": content_id, "creator_id": original["creator_id"],
        "timestamp": ts, "event": "appeal_filed", "appeal_reasoning": reasoning,
        "status": "under_review",
        "original_decision": {
            "attribution": original["attribution"], "confidence": original["confidence"],
            "ai_probability": original["ai_probability"],
            "llm_score": original["llm_score"], "stylo_score": original["stylo_score"],
            "classified_at": original["created_at"],
        },
    }, original["creator_id"])
    print(f"appeal filed on {content_id} -> under_review")


def main():
    db = store.DB_PATH
    if os.path.exists(db):
        os.remove(db)
    store.init_db()

    ids = [classify_and_store(c, t) for c, t in SAMPLES]
    file_appeal(ids[2], "I wrote this myself from personal experience. I am a "
                        "non-native English speaker and my academic writing may "
                        "appear more formal and uniform than typical conversational text.")

    log = {"entries": store.get_log(20)}
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "sample_data", "audit_log_sample.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(log, f, indent=2)
    print(f"\nWrote {len(log['entries'])} audit entries to {out}")


if __name__ == "__main__":
    main()
