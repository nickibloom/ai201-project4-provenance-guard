"""
Tests for the scoring pipeline. These run WITHOUT a Groq key — they exercise the
stylometric signal and the combination/label logic directly, which is exactly how
we verified that confidence varies meaningfully and that all three label variants
are reachable.

Run:  python -m pytest tests/ -v     (or)     python tests/test_scoring.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from provenance import scoring, stylometry  # noqa: E402


CLEARLY_AI = (
    "Artificial intelligence represents a transformative paradigm shift in modern "
    "society. It is important to note that while the benefits of AI are numerous, "
    "it is equally essential to consider the ethical implications. Furthermore, "
    "stakeholders across various sectors must collaborate to ensure responsible "
    "deployment of these powerful technologies."
)

CLEARLY_HUMAN = (
    "ok so i finally tried that new ramen place downtown and honestly? "
    "underwhelming. the broth was fine but they put WAY too much sodium in it and "
    "i was thirsty for like three hours after. my friend got the spicy version and "
    "said it was better. probably won't go back unless someone drags me there"
)

FORMAL_HUMAN = (
    "The relationship between monetary policy and asset price inflation has been "
    "extensively studied in the literature. Central banks face a fundamental "
    "tension between their mandate for price stability and the unintended "
    "consequences of prolonged low interest rates on equity and real estate "
    "valuations."
)

EDITED_AI = (
    "I've been thinking a lot about remote work lately. There are genuine "
    "tradeoffs — flexibility and no commute on one side, isolation and blurred "
    "work-life boundaries on the other. Studies show productivity varies widely by "
    "individual and role type."
)


def _run(text):
    """Score a text using stylometry only (no LLM) — deterministic & offline."""
    stylo = stylometry.analyze(text)
    llm = {"score": None, "available": False, "rationale": "test-offline"}
    return scoring.score(llm, stylo)


def test_ai_scores_higher_than_human():
    ai = _run(CLEARLY_AI)["ai_probability"]
    human = _run(CLEARLY_HUMAN)["ai_probability"]
    assert ai > human, f"expected AI ({ai}) > human ({human})"


def test_confidence_varies():
    scores = {name: _run(t)["ai_probability"]
              for name, t in [("ai", CLEARLY_AI), ("human", CLEARLY_HUMAN),
                              ("formal", FORMAL_HUMAN), ("edited", EDITED_AI)]}
    spread = max(scores.values()) - min(scores.values())
    assert spread > 0.15, f"scores too flat: {scores}"


def test_all_three_label_variants_reachable():
    variants = set()
    for prob in [0.05, 0.20, 0.50, 0.60, 0.78, 0.95]:
        v = scoring.attribute(prob)
        label = scoring.make_label(v["attribution"], v["confidence"])
        variants.add(label["variant"])
    assert variants == {"high_confidence_ai", "high_confidence_human", "uncertain"}, variants


def test_asymmetry_protects_humans():
    # A borderline-high probability (0.6) must NOT be called AI — protective bias.
    assert scoring.attribute(0.60)["attribution"] == "uncertain"
    # Need >= 0.70 to be called AI.
    assert scoring.attribute(0.72)["attribution"] == "likely_ai"


def test_uncertain_has_low_confidence():
    v = scoring.attribute(0.55)
    assert v["attribution"] == "uncertain"
    assert v["confidence"] < scoring.HIGH_CONFIDENCE


if __name__ == "__main__":
    for name, text in [("CLEARLY_AI", CLEARLY_AI), ("CLEARLY_HUMAN", CLEARLY_HUMAN),
                       ("FORMAL_HUMAN", FORMAL_HUMAN), ("EDITED_AI", EDITED_AI)]:
        r = _run(text)
        print(f"{name:14s} ai_prob={r['ai_probability']:.3f} "
              f"-> {r['attribution']:14s} conf={r['confidence']:.3f} "
              f"[{r['label']['variant']}]")
    # Run the assertions too.
    test_ai_scores_higher_than_human()
    test_confidence_varies()
    test_all_three_label_variants_reachable()
    test_asymmetry_protects_humans()
    test_uncertain_has_low_confidence()
    print("\nAll tests passed.")
