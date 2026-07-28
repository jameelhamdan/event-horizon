# Concepts reference — "Why Did That Just Move?"

Backup knowledge for the presentation in this folder. The deck's own Notes tab has a
tight, per-slide Q&A; this is the fuller reference behind it — pull from here if a
question goes deeper than what's on a slide. Organized by topic, not by slide.

---

## 1. The core idea, in three framings

- **One sentence:** the system reads news continuously, figures out what each story
  is about and where, and links it to the market it plausibly affects — then tries
  to forecast tomorrow's move from that link.
- **The honest framing:** the link (event → market) is a *hypothesis*, never treated
  as ground truth. The forecasting layer keeps this distinction strict on purpose —
  the routed weight is an input *feature*; the supervised *label* is always the
  realized price return, observed after the fact. This separation is what makes the
  evaluation trustworthy rather than circular.
- **The product framing:** one pipeline serves two different audiences from the same
  underlying event stream — a live map for situational awareness ("what's
  happening, where") and a forecasting study for the market question ("what will
  move, and which way").

## 2. Glossary — plain language first, then the precise version

| Term | Plain-language answer | Precise version |
|---|---|---|
| Event | A cluster of articles about the same real-world happening | Articles bucketed by (city, country, category, day) then semantically sub-clustered by sentence-embedding similarity, so two unrelated stories in the same place/day aren't conflated |
| Routing | Which market(s) an event is linked to, and how strongly | A deterministic weighted-rules function of category/sub-category affinity, symbol affinity, country risk, and an asymmetric sentiment term, intersected with the live symbol panel |
| Forecast | A guess at tomorrow's price direction and rough size of move | A calibrated LightGBM classifier (direction probability) + regressor (% change) per horizon (1d/5d), trained on price + routed-event features |
| Leakage | Accidentally letting the model "see the future" during training | A feature row for date *t* may contain no datum dated after *t* — events cut on latest-article timestamp, price bars on their date. Checked by an automated assertion in the backtest |
| Walk-forward backtest | Testing the model the way it'll actually be used, not with hindsight | At each origin *t*, retrain on data up to *t*, predict *t+h*, never peek past *t*. Repeated across rolling origins (12 folds here) |
| Ablation arms | Isolating whether the news signal actually helps | Three arms compared: naïve persistence, price-only, price+routed-events — the last one is only "interesting" if it beats the first two |
| Precision@k | How often the top-k routed markets include the one that actually moved | Of events with a measurable price reaction, the fraction where the true mover appears in the router's top-3 picks |
| MAE (mean absolute error) | On average, how far off the price prediction was | Mean of \|predicted % change − realized % change\| across all test predictions |
| Zero-return baseline | The simplest possible prediction: "nothing changes" | Predicting 0% return every time — a real, non-trivial floor to beat on liquid daily markets, since most single-day moves are small |
| Category / sub-category | What kind of story it is (e.g. Economic → Energy) | Zero-shot NLI entailment classification (bulk path) or LLM classification (live path) into a fixed taxonomy, with sub-category assigned by nearest-prototype cosine similarity within the chosen category |
| Geocoding | Figuring out *where* a story happened | NER (named entity recognition) over the article text, resolved against a gazetteer with demonym/country-name fallbacks (bulk path), or LLM-named + geocoded (live path) |
| Sentiment | Whether the story reads positive or negative | A lexicon-based scorer (VADER) for general tone; a separate finance-tuned model (FinBERT) for financial sentiment specifically |
| Refine stage | A second opinion on uncertain classifications | Low-confidence bulk-path rows are re-judged by a second, heavier model ensemble (or an LLM judge, configurable) before being marked final |
| Topic tagging | Grouping events into an ongoing storyline (e.g. "2026 rate-cut cycle") | Semantic similarity matching between an event and a curated topic's name/description/keywords, via the same embedding model used for clustering |

## 3. Why local models instead of "just use an LLM for everything"

This is the single most common technical question, worth having crisp:

- **Cost and rate limits.** The bulk/historical classification path processes a huge
  volume of articles. Running every one through a cloud LLM would be slow, costly,
  and rate-limited by the provider.
- **Fit the tool to the task.** Category classification, geocoding, and sentiment
  are narrow, well-scoped problems — a small specialized model (zero-shot NLI, NER,
  a lexicon scorer, a translation model) does them accurately and instantly on
  commodity hardware, with no network call.
- **Where the LLM *is* used, and why:** live traffic only (low volume, fits
  comfortably in free-tier rate limits, and the marginal quality gain is worth it),
  plus genuinely open-ended generation — topic description/keyword enrichment and
  the daily newsletter. Anywhere the task is "produce free-form prose," the LLM
  earns its keep; anywhere it's "classify into a fixed scheme," a small local model
  does the same job for free.
- **Provider-agnostic orchestration.** LLM calls route through a fallback chain
  across multiple hosted free-tier providers plus a self-hosted last resort, with a
  daily discovery service that probes which free models are currently actually
  available (hosted free-tier availability fluctuates constantly).

## 4. The pipeline, end to end (for a fully technical question)

```
fetch → { analyze (live) | annotate (bulk) → refine } → aggregate → tag → route
```

- **fetch** — pulls new articles from RSS/Wikipedia/other sources, deduplicated.
- **analyze** — live-traffic-only path (articles fetched within the last few hours):
  one batched cloud-LLM call classifies category/sub-category/geo/intensity and
  writes an English summary.
- **annotate** — everything else (historical/backfill volume, or anything analyze
  didn't reach in time): the same output fields, produced entirely on-prem by local
  models. This is the high-volume path.
- **refine** — a second-opinion judge over annotate's low-confidence output only;
  live articles never reach this stage.
- **aggregate** — clusters annotated/refined articles into Events (the map's actual
  unit), triggered incrementally as articles finish processing rather than waiting
  on a fixed timer.
- **tag** — matches events to curated topics by embedding similarity.
- **route** — the deterministic rules step described above, producing
  `Event.affected_indicators`.

Two background workers execute the entire thing: a dispatcher that fires whichever
stage is due and has pending work, and a fan-out worker that actually runs a chunk.
Work is split across several queues sized to their model footprint, so a slow
historical backfill can never delay live traffic.

## 5. The market panel and why it looks the way it does

- Default forecast panel: **Crude Oil, Gold, S&P 500 (proxy), EUR/USD** — four
  liquid, macro-sensitive instruments, configurable without a code change.
- **Bitcoin was deliberately removed** from the forecast target set (it's still
  tracked/displayed elsewhere, just not forecast): crypto's volatility isn't driven
  by news the way the rest of the panel is, and its inclusion was diluting the
  event-routing signal for everything else.
- Forecasting horizons: **1 and 5 trading days**. The label is always the realized
  return between two observed price nodes — never the routed weight itself.

## 6. The honest results, with full context (back this up if pressed)

Measured against the production data, over a 365-day window:

- **Routing precision@3: 3.4%**, against an **11.1% random baseline** (picking 3 of
  9 panel symbols at random) — on 55 events with a measurable price reaction
  (defined as \|next-close return\| exceeding 1 trailing standard deviation).
  Directional accuracy *on the events it did route correctly* was 60%, but n=55 is
  too small to lean on that number alone.
- **1-day return MAE: 0.0197**, against a **0.0177 zero-return baseline** — the
  model is about **11% worse** than simply predicting "nothing changes," across 12
  walk-forward folds and 2,353 individual predictions.
- **What this means:** on this measurement, the current routing rules are not yet
  adding forecasting value, and the pooled model does not beat the naive floor.
  This is reported as a finding, not hedged — it's consistent with the
  near-random-walk behavior expected of liquid daily markets, and the honest
  baseline-first framing this project committed to before ever running the
  evaluation.
- **What it doesn't mean:** it doesn't invalidate the map/explanation product
  (slide 4's kind of story), which doesn't depend on the forecast being accurate —
  only on the event→market *link* being a reasonable hypothesis, which is a much
  lower bar than *predicting the future*.
- **Where the fix would start:** re-tuning the routing rules against measured
  performance (this exact scorecard) instead of hand-picked heuristics, and growing
  the evaluation sample past 55 events as the backfill corpus grows.

## 7. Likely off-script questions and how to field them

- **"Isn't this just sentiment analysis?"** No — sentiment is one small input among
  several (category, sub-category, country, symbol affinity). The router is a
  weighted combination, not a sentiment-only signal.
- **"Could this be gamed / manipulated with fake news?"** Source credibility is
  weighted (a source's track record adjusts its influence over time), and a single
  article rarely moves an event's classification on its own — but this is a fair
  limitation to name honestly if raised, not something to claim is solved.
- **"Real-time — how real-time?"** Live articles are processed within hours of
  publication (the "analyze" path); the map itself updates continuously as events
  are aggregated, not on a fixed daily batch.
- **"What languages does it cover?"** Multi-source, multi-language ingestion, with
  a local translation model (not the LLM) producing Arabic summaries alongside
  English — translation is treated as its own narrow task, same "small specialized
  model" philosophy as classification.
- **"Who is this for?"** Two audiences from one pipeline: people who want
  situational awareness (what's happening, where, right now) and people asking the
  market question (what will move, and which way) — the deck leads with the second
  because that's the framing requested for this talk, but the product serves both.

## 8. Numbers worth having memorized

- Forecast horizons: **1 and 5 trading days**
- Default panel: **4 symbols** (Crude Oil, Gold, S&P 500 proxy, EUR/USD)
- Evaluation window: **365 days**
- Routing precision@3: **3.4%** vs **11.1%** random baseline
- Direction accuracy on correctly-routed hits: **60%** (n=55 — say this caveat
  every time, it's the number most likely to get quoted out of context)
- 1-day MAE: **0.0197** vs **0.0177** zero-baseline (**~11% worse**)
- Backtest: **12 walk-forward folds**, **2,353 predictions**, **3 ablation arms**
