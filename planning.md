# Provenance Guard — Planning & Specification

> The spec I wrote **before** implementation. It is the contract every module
> implements and the source material I fed to AI tools when generating code.

---

## 1. Architecture Narrative

A single piece of text travels through the system like this:

1. A creator submits text to **`POST /submit`** with their `creator_id`. The
   request first passes the **rate limiter** (10/min, 100/day per IP).
2. The text enters the **detection pipeline**, which runs two *independent*
   signals:
   - **Signal 1 — LLM classifier (Groq):** reads the text holistically and
     returns a probability that it is AI-generated, plus a one-line rationale.
   - **Signal 2 — Stylometric heuristics:** computes measurable structural
     properties (sentence-length burstiness, lexical diversity, casualness,
     AI cliché phrases) and returns its own AI-likelihood.
3. The **confidence scorer** combines the two into one `ai_probability`
   (weighted 0.65 LLM / 0.35 stylometry), then maps it — through *asymmetric*
   thresholds that protect human writers — to an `attribution`
   (`likely_ai` / `likely_human` / `uncertain`) and a `confidence` value.
4. The **label generator** turns that verdict into one of three plain-language
   **transparency labels** shown to readers.
5. Every decision is written to the **audit log** (SQLite): content id, both
   signal scores, combined confidence, signals used, and status.
6. The structured response (content_id, attribution, confidence, label, signals)
   returns to the caller.

If a creator disputes a verdict they call **`POST /appeal`** with the
`content_id` and their reasoning. The system flips the content's status to
`under_review`, appends an `appeal_filed` entry to the audit log **alongside the
original decision**, and returns a confirmation. A human reviewer reads the
queue via **`GET /log`**.

---

## 2. Architecture

### Submission flow

```
                         ┌──────────────────────────────────────────────┐
                         │                Provenance Guard               │
 creator                 │                                              │
   │  raw text + creator_id                                              │
   ▼                     │                                              │
POST /submit ──▶ [Rate Limiter 10/min;100/day]                          │
                         │   │ (429 if exceeded)                        │
                         │   ▼ raw text                                 │
                         │  ┌─────────────────── Detection Pipeline ──┐ │
                         │  │  Signal 1: Groq LLM ──▶ llm_score 0–1   │ │
                         │  │  Signal 2: Stylometry ─▶ stylo_score 0–1│ │
                         │  └───────────┬──────────────────┬──────────┘ │
                         │              │ llm_score         │ stylo_score│
                         │              ▼                   ▼            │
                         │        [Confidence Scorer: 0.65·LLM+0.35·Sty]│
                         │              │ ai_probability + confidence    │
                         │              ▼                                │
                         │        [Label Generator] ─ label text ─┐      │
                         │              │                          │      │
                         │              ▼ decision record          │      │
                         │        [Audit Log (SQLite)]             │      │
                         │              │                          │      │
                         │              ▼                          ▼      │
                         │        [content table]        JSON response    │
                         └──────────────────────────────────────┼───────┘
                                                                 ▼
                                          { content_id, attribution, confidence,
                                            ai_probability, label, signals }
```

### Appeal flow

```
 creator
   │  content_id + creator_reasoning
   ▼
POST /appeal ──▶ [lookup content by id] ──(404 if missing)
                       │ found
                       ▼
                 [update status: classified ──▶ under_review]
                       │
                       ▼
                 [Audit Log: append 'appeal_filed' + original_decision]
                       │
                       ▼
            { content_id, status:"under_review", appeal_reasoning,
              original_decision, message }

reviewer ──▶ GET /log ──▶ classified entries + appeal entries (the review queue)
```

**Narrative:** In the submission flow, raw text fans out to two independent
signals whose scores are fused by the confidence scorer into one calibrated
`ai_probability`; that drives both the transparency label and an immutable audit
entry before the response returns. In the appeal flow, a creator's `content_id`
is looked up, the content's status flips to `under_review`, and the appeal is
logged beside the original decision so a human reviewer sees both sides in one
place.

---

## 3. The Five Required Questions

### Q1 — Detection signals

| | Signal 1: LLM classifier (Groq) | Signal 2: Stylometric heuristics |
|---|---|---|
| **What it measures** | Holistic semantic & rhetorical coherence — does the reasoning read like a person thinking, or a model assembling a balanced answer? | Measurable structural statistics of the prose. |
| **Output** | Float `ai_probability` ∈ [0,1] + rationale string. | Float `score` ∈ [0,1] + a `reliability` weight + raw metrics. |
| **Why it differs human↔AI** | AI prose hedges, balances "on one hand/on the other," uses generic transitions, and resolves too tidily; humans inject lived, specific, uneven detail. | Human writing is **bursty** (high sentence-length variance) and casual (contractions, informal markers); AI prose is uniform and uses cliché connectives. |
| **Blind spot** | LLM detectors are themselves unreliable and can be confidently wrong on non-native English or lightly-edited AI. Costs an API call; can be down. | Short texts have unstable statistics; a polished human essay can look as uniform as AI; AI told to "write casually" can fake burstiness. |

**Why these two:** one is **semantic**, one is **structural** — genuinely
independent properties, so the combination is more informative than either alone.

**Combination:** `ai_probability = 0.65·llm_score + 0.35·stylo_score`. The LLM
carries more weight because it sees meaning; stylometry grounds and checks it. If
the LLM signal is unavailable (no key / API error), we fall back to stylometry
alone but **shrink the score toward 0.5** (scaled by the text's reliability) so a
lone heuristic can never produce a high-confidence verdict.

### Q2 — Uncertainty representation

- The combined `ai_probability` ∈ [0,1] is the probability the text is
  AI-generated. `confidence` is the system's confidence **in the stated
  verdict**, always reported in [0.5, 1.0] — how far from a coin-flip we are.
- **What 0.6 means:** an `ai_probability` of 0.6 falls inside the *uncertain*
  band — the system is saying "leaning AI but not enough to claim it." The label
  and the confidence number both communicate doubt; we never dress up a 0.6 as a
  verdict.
- **Calibration approach:** the LLM is prompted to be calibrated (reserve
  >0.85 / <0.15 for clear cases, use ~0.5 when unsure); stylometry sub-metrics
  are each clamped to [0,1] with documented anchor points; short-text
  unreliability shrinks the result toward 0.5.
- **Thresholds (asymmetric — see Q-asymmetry below):**

  | `ai_probability` | Attribution | Label variant |
  |---|---|---|
  | `≥ 0.70` | `likely_ai` | high-confidence AI |
  | `0.35 – 0.70` | `uncertain` | uncertain |
  | `≤ 0.35` | `likely_human` | high-confidence human |

  A verdict is additionally tagged `tier: high` only when `confidence ≥ 0.75`.

**Asymmetry (the false-positive problem):** on a writing platform, labeling a
human's work as AI is the worst outcome. So the bar to say "AI" (0.70) is
**higher** than the bar to say "human" (0.65 confidence ⇒ prob ≤ 0.35), and the
wide uncertain band (0.35–0.70) absorbs ambiguous cases instead of accusing a
creator. A misclassified human sees an *uncertain* label (not an AI accusation)
and a confidence number near 0.5, and can appeal in one call.

### Q3 — Transparency label design (exact text)

The `{pct}` placeholder is the confidence percentage at render time.

- **High-confidence AI:**
  > 🤖 Likely AI-Generated — Our automated analysis suggests this content was
  > probably created with significant AI assistance (confidence: {pct}%). This is
  > an automated estimate, not a certainty — AI detection is an unsolved problem
  > and we can be wrong. If you wrote this yourself, you can appeal and a human
  > will review it.

- **High-confidence human:**
  > ✍️ Likely Human-Written — Our automated analysis found no strong signs of AI
  > generation in this content (confidence: {pct}%). Automated checks are
  > imperfect, so treat this as helpful context rather than proof of authorship.

- **Uncertain:**
  > ❓ Uncertain Attribution — Our automated analysis could not confidently
  > determine whether this content was written by a human or generated by AI
  > (confidence in either verdict: {pct}%). Rather than guess, we're flagging the
  > origin as unverified. No conclusion should be drawn from this label alone.

### Q4 — Appeals workflow

- **Who:** the creator of a classified piece of content (identified by
  `content_id`; in production this would be gated by auth tying the caller to the
  `creator_id`).
- **What they provide:** `content_id` + `creator_reasoning` (free text).
- **What the system does:** looks up the content; updates status
  `classified → under_review`; appends an `appeal_filed` entry to the audit log
  that carries the appeal reasoning **and a copy of the original decision**;
  returns a confirmation.
- **What a reviewer sees** (via `GET /log`): the `appeal_filed` entry with the
  creator's reasoning next to the `original_decision` (attribution, confidence,
  both signal scores, timestamp) — everything needed to adjudicate in one view.

### Q5 — Anticipated edge cases (specific)

1. **Formal / academic human writing** (e.g. an economics paragraph). Low
   sentence-length variance and zero casual markers make stylometry read it as
   AI-leaning. Mitigation: the LLM signal recognizes domain register, and the
   asymmetric thresholds dump it into *uncertain* rather than accusing it. (Our
   `econ-carol` sample lands at `ai_prob≈0.50 → uncertain`, exactly as intended.)
2. **Non-native English writers.** Simpler syntax and more uniform phrasing can
   look "clean." Same mitigation; this is the canonical appeal scenario and the
   reason a one-call appeal path exists.
3. **Very short submissions (< ~40 words).** Stylometric statistics are unstable;
   we down-weight via the `reliability` factor and shrink toward 0.5.
4. **Poems with heavy repetition / simple vocabulary.** Repetition tanks lexical
   diversity and burstiness, which our heuristics could misread as AI — a clear
   false-positive risk, surfaced honestly in README "Known Limitations."

---

## 4. API Surface (contract)

| Method & path | Accepts | Returns |
|---|---|---|
| `POST /submit` | `{text, creator_id}` | `{content_id, attribution, confidence, ai_probability, tier, label{variant,headline,body,display_text}, signals, status, timestamp}` |
| `POST /appeal` | `{content_id, creator_reasoning}` | `{content_id, status:"under_review", appeal_reasoning, original_decision, message}` |
| `GET /log?limit=N` | — | `{entries:[…structured audit rows…]}` |
| `GET /content/<id>` | — | current status + decision for one piece of content |
| `GET /health` | — | liveness + whether the LLM signal is configured |

---

## 5. AI Tool Plan

### M3 — submission endpoint + first signal
- **Spec provided:** §3 Q1 (detection signals) + the §2 submission diagram.
- **Asked for:** Flask skeleton with `POST /submit` stub + the LLM signal
  function returning `{score, rationale, available}`.
- **Verify:** call the signal directly on a few inputs; confirm the route returns
  `content_id`, attribution, placeholder confidence/label before wiring logic.

### M4 — second signal + confidence scoring
- **Spec provided:** §3 Q1 + Q2 (uncertainty/thresholds) + the diagram.
- **Asked for:** the stylometry function + the combine/threshold/label logic.
- **Verify:** confirm generated thresholds match Q2 exactly; run the 4 calibration
  inputs (clear AI, clear human, formal human, edited AI) and check the spread.

### M5 — production layer
- **Spec provided:** §3 Q3 (label variants) + Q4 (appeals) + the diagram.
- **Asked for:** label generator mapping confidence→text + `POST /appeal`.
- **Verify:** all three label variants reachable; an appeal flips status to
  `under_review` and logs beside the original decision; rate-limit returns 429.

---

## 6. Stretch Features (planned before building)

- **Ensemble / weighted voting (DONE):** two weighted signals with a documented
  0.65/0.35 fusion and a graceful stylometry-only fallback. (Extending to a 3rd
  signal — perplexity proxy — is the natural next step.)
- Not yet attempted: provenance certificate, analytics dashboard, multi-modal.
  Will update this section before starting any of them.
