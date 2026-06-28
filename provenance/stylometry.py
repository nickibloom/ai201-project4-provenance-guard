"""
Detection Signal 2: Stylometric heuristics (pure Python, no external libraries).

This signal measures *structural / statistical* properties of the text rather than
its meaning. The core intuition: human writing is "bursty" and irregular, while
much AI-generated prose is unusually smooth and uniform. None of these metrics is
decisive on its own, so we combine several sub-metrics into a single probability.

Output: a dict with `score` in [0, 1], where 1.0 means "looks strongly AI-like"
and 0.0 means "looks strongly human-like", plus the raw metrics for transparency.

Blind spots (documented in planning.md / README): very short texts have unstable
statistics; a carefully edited human essay can look as uniform as AI; casual AI
output prompted to "write like a tired person" can fake human burstiness.
"""

from __future__ import annotations

import re
import statistics
from typing import Dict, List


# Casual / informal markers that strongly indicate a human, conversational voice.
_CONTRACTION_RE = re.compile(r"\b\w+'(t|s|re|ve|ll|d|m)\b", re.IGNORECASE)
_CASUAL_WORDS = {
    "honestly", "literally", "basically", "anyway", "ok", "okay", "yeah", "yep",
    "nope", "lol", "tbh", "kinda", "sorta", "gonna", "wanna", "stuff", "thing",
    "guess", "dunno", "whatever", "ugh", "meh", "huh",
}
# Phrases that AI assistants over-use; their presence nudges toward AI.
_AI_TELLS = (
    "it is important to note",
    "it's important to note",
    "it is worth noting",
    "furthermore",
    "moreover",
    "in conclusion",
    "delve into",
    "navigate the complexities",
    "in today's fast-paced",
    "plays a crucial role",
    "plays a vital role",
    "a testament to",
    "in the realm of",
    "paradigm shift",
)


def _split_sentences(text: str) -> List[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [p for p in parts if p.strip()]


def _tokenize_words(text: str) -> List[str]:
    return re.findall(r"[a-zA-Z']+", text.lower())


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def analyze(text: str) -> Dict:
    """Compute stylometric metrics and a combined AI-likelihood score in [0, 1]."""
    text = (text or "").strip()
    words = _tokenize_words(text)
    sentences = _split_sentences(text)

    n_words = len(words)
    n_sentences = max(len(sentences), 1)

    # --- Metric 1: Burstiness (sentence-length variation) ---------------------
    # Humans mix short and long sentences; AI prose tends to be uniform. We use
    # the coefficient of variation (std / mean) of sentence word-counts.
    sent_lengths = [len(_tokenize_words(s)) for s in sentences] or [n_words]
    mean_len = statistics.mean(sent_lengths) if sent_lengths else 0.0
    if len(sent_lengths) >= 2 and mean_len > 0:
        cv = statistics.pstdev(sent_lengths) / mean_len
    else:
        cv = 0.5  # not enough sentences to judge; assume neutral burstiness
    # Human CV is commonly >= 0.6; very uniform AI text is ~0.2-0.4.
    burst_ai = _clamp(1.0 - (cv / 0.65))

    # --- Metric 2: Lexical diversity (type-token ratio) -----------------------
    # Measured over the text. AI text in the mid-length range often repeats
    # connective vocabulary, lowering diversity slightly; extremely high TTR on
    # longer text is more human. We map low diversity (on non-trivial length)
    # toward AI.
    unique = len(set(words))
    ttr = unique / n_words if n_words else 0.0
    if n_words < 40:
        # Short texts trivially have high TTR; don't read much into it.
        ttr_ai = 0.5
    else:
        # ttr ~0.45 -> AI-leaning, ttr ~0.75 -> human-leaning.
        ttr_ai = _clamp((0.72 - ttr) / 0.30)

    # --- Metric 3: Casualness / register --------------------------------------
    # Contractions, informal words, lowercase standalone "i", repeated/expressive
    # punctuation (!!, ...) all signal an off-the-cuff human voice.
    contractions = len(_CONTRACTION_RE.findall(text))
    casual_hits = sum(1 for w in words if w in _CASUAL_WORDS)
    lowercase_i = len(re.findall(r"(?<![A-Za-z])i(?![A-Za-z'])", text))  # bare " i "
    expressive_punct = len(re.findall(r"!{1,}|\.{3,}|\?{2,}", text))
    casual_signal = contractions + casual_hits + lowercase_i + expressive_punct
    # Normalise by length (per 100 words). More casual markers -> more human.
    casual_per_100 = (casual_signal / n_words * 100) if n_words else 0.0
    casual_ai = _clamp(1.0 - (casual_per_100 / 6.0))  # ~6 markers/100w => human

    # --- Metric 4: AI cliché phrases ------------------------------------------
    lowered = text.lower()
    tell_hits = sum(1 for t in _AI_TELLS if t in lowered)
    tell_ai = _clamp(tell_hits / 3.0)  # 3+ tells => strongly AI-leaning

    # --- Combine sub-metrics into one stylometric score -----------------------
    weights = {
        "burstiness": 0.40,
        "lexical_diversity": 0.20,
        "casualness": 0.25,
        "ai_phrases": 0.15,
    }
    score = (
        weights["burstiness"] * burst_ai
        + weights["lexical_diversity"] * ttr_ai
        + weights["casualness"] * casual_ai
        + weights["ai_phrases"] * tell_ai
    )

    # Confidence in this signal: short texts are inherently unreliable.
    reliability = _clamp(n_words / 80.0, 0.25, 1.0)

    return {
        "score": round(_clamp(score), 4),
        "reliability": round(reliability, 3),
        "metrics": {
            "word_count": n_words,
            "sentence_count": len(sentences),
            "sentence_length_cv": round(cv, 3),
            "type_token_ratio": round(ttr, 3),
            "casual_markers_per_100w": round(casual_per_100, 2),
            "ai_phrase_hits": tell_hits,
        },
        "sub_scores": {
            "burstiness_ai": round(burst_ai, 3),
            "lexical_diversity_ai": round(ttr_ai, 3),
            "casualness_ai": round(casual_ai, 3),
            "ai_phrases_ai": round(tell_ai, 3),
        },
    }


if __name__ == "__main__":  # quick manual check
    samples = {
        "ai_like": (
            "Artificial intelligence represents a transformative paradigm shift in "
            "modern society. It is important to note that while the benefits of AI "
            "are numerous, it is equally essential to consider the ethical "
            "implications. Furthermore, stakeholders across various sectors must "
            "collaborate to ensure responsible deployment."
        ),
        "human_like": (
            "ok so i finally tried that new ramen place downtown and honestly? "
            "underwhelming. the broth was fine but they put WAY too much sodium in "
            "it and i was thirsty for like three hours after. probably won't go back."
        ),
    }
    for name, txt in samples.items():
        r = analyze(txt)
        print(name, "->", r["score"], r["metrics"])
