# News Event-Fused Market Forecasting: A Real-Time Pipeline for Geolocated News Event Extraction and Financial Indicator Prediction

**Repository:** https://github.com/jameelhamdan/event-horizon

---

## Abstract

Financial markets respond continuously to a stream of unstructured, multi-lingual,
geographically dispersed news. This thesis presents the design, implementation, and honest
evaluation of an end-to-end system that ingests real-time news from heterogeneous sources,
extracts and **geolocates** discrete events using a hybrid pipeline of specialised local models
and a large-language-model (LLM), links those events to a configurable panel of market
indicators, and produces calibrated **directional and magnitude forecasts** over short horizons
(1 and 5 trading days).

The central methodological commitment is **leakage-free supervised learning**: the
event→indicator association — produced by a deterministic rule router —
is treated strictly as an *input feature* — a hypothesis — while the supervised label is the
*realized* price return between two observed price nodes. A walk-forward backtest with three
ablation arms (naïve persistence, price-only, price + rule-routed events) quantifies whether
news events add predictive value over price history alone. Run against the production corpus,
the price + rule-routed-events model did not beat its baselines: return MAE was 10.9% worse
than always predicting zero return, and the router's top-3 symbol picks landed on the
actually-affected symbol below the random-baseline rate. This is reported plainly as a genuine
negative result, consistent with the near-random-walk behaviour of liquid daily markets — the
contribution is the leakage-disciplined methodology and reproducible ablation framework, not a
trading edge. Alongside the forecasting layer, the system delivers a live geospatial event map,
automatic topic discovery, and a daily generated news briefing, demonstrating that a single
ingestion-and-understanding pipeline can serve both situational-awareness and
quantitative-forecasting use cases.

A secondary engineering contribution is a **provider-agnostic LLM orchestration layer** with
per-task routing, automatic fallback across self-hosted and hosted providers, and a daily
discovery service that probes and caches currently-available free models — addressing the
operational reality that hosted LLM availability and rate limits fluctuate continuously. A
related engineering principle is a deliberately **narrow LLM scope**: sentiment, translation,
topic tagging, event routing, and the high-volume backfill classification path (category by
zero-shot NLI, geo by NER, severity by rules) all run on small specialised local models, and the
LLM is reserved for low-volume live-traffic analysis and free-form prose (topic enrichment,
newsletter) — reducing both cost and latency without a perceptible quality regression, on
commodity CPU-only hardware.

---

## Table of Contents

1. Introduction
2. Background and Related Work
3. System Overview
4. Data Ingestion
5. The Natural-Language Understanding Pipeline
6. Event Aggregation and Geolocation
7. Topic Discovery and Tagging
8. Event-to-Indicator Routing
9. The Forecasting Model
10. LLM Orchestration
11. System Engineering and Deployment
12. Evaluation
13. Discussion and Limitations
14. Conclusion and Future Work
- References
- Appendix A — Indicator Panel
- Appendix B — Reproduction Commands

---

## 1. Introduction

### 1.1 Motivation

News precedes, accompanies, and explains market movement, yet the link between the two is
buried in unstructured text spread across thousands of sources in many languages. Two distinct
audiences want to traverse that link in opposite directions: analysts and the public want a
**situational picture** ("what is happening, where"), while quantitative practitioners want a
**predictive picture** ("what will move, and which way"). This thesis argues that both can be
served by one pipeline whose intermediate representation — a stream of typed, geolocated,
topic-tagged **events** — is useful in its own right and is also a natural feature source for
forecasting.

### 1.2 Problem statement

Given a continuous feed of news items, the system must (i) extract discrete events with a
category, location, sentiment, and topical tags; (ii) associate each event with the market
indicators it plausibly affects and in which direction; and (iii) forecast, in a strictly
leakage-free manner, the short-horizon direction and magnitude of those indicators. The
forecasting claim must be evaluated honestly against baselines, acknowledging that public news
is lagged and largely priced-in.

### 1.3 Contributions

1. An **end-to-end real-time pipeline** from multi-source ingestion to geolocated event
   extraction, served as a live map and an event API.
2. An **event-fused forecasting layer** that cleanly separates the event→indicator *feature*
   (produced by a deterministic rule router) from the realized-return *label*, trained per
   horizon with calibrated LightGBM models and validated by a leakage-checked walk-forward
   backtest with three ablation arms.
3. A **provider-agnostic LLM orchestration layer** with per-role routing, cross-provider
   fallback, and daily dynamic discovery of available free models — paired with a deliberately
   **narrow LLM scope**: sentiment, translation, topic tagging, event routing, and the
   high-volume backfill classification path run on specialised local models, leaving the LLM
   responsible only for low-volume live-traffic analysis and free-form prose.
4. An **honest empirical study** reporting near-baseline predictive performance, framed as a
   research-grade signal rather than alpha.

### 1.4 Scope

The system is explicitly *not* a trading system. It predicts direction and volatility of a
small indicator panel as a supervised-learning exercise; no order execution, position sizing,
or transaction-cost modelling is performed.

---

## 2. Background and Related Work

The work sits at the intersection of three research areas:

- **Event extraction and enrichment** from news, traditionally addressed with a mix of
  sequence-labelling and classification models. This work runs category/sub-category
  classification, event severity rating, and geo naming on purpose-built local models (zero-shot
  NLI, prototype embeddings, NER, rules) for the high-volume backfill path, reserving the LLM for
  low-volume live traffic — a case study in matching model capacity to task complexity rather
  than defaulting to the largest available model for every sub-task.
- **Geoparsing**, the resolution of place mentions to coordinates, here handled by pretrained NER
  over a gazetteer (with demonym/country fallbacks) on the on-prem path, or the LLM's
  named-location output on the live path — both with gazetteer-assisted coordinate resolution.
- **News-driven financial prediction**, a long literature relating textual sentiment and event
  signals to asset returns, with the persistent finding that public-news signals are weak,
  lagged, and partially priced-in. This motivates the thesis's baseline-first evaluation stance.

The system's novelty is integrative rather than algorithmic: it operationalises these strands
in a single, deployable, multilingual pipeline whose event representation is shared between a
geospatial product and a leakage-disciplined forecasting study.

---

## 3. System Overview

The system is a two-tier application: a Python backend (Django 6 + Django REST Framework) with a
document store (MongoDB) and an in-memory broker (Redis), and a single-page React 19 / Vite
frontend rendering a Leaflet map and a markets dashboard. Asynchronous work is executed by a
task queue (Celery) split across a *light* queue (fast I/O), a *heavy* queue (NLP/LLM), and a
*bulk* queue (long one-shot jobs such as price backfills and model training), scheduled by a
cron daemon.

```
Sources ──▶ Ingestion ──▶ NLP understanding ──▶ Event aggregation ──▶ Topic tagging
                                                       │
                                                       ├──▶ Event→indicator routing ──▶ Forecasting
                                                       └──▶ Live map / API / daily briefing
```

The pipeline is fully automated through scheduled tasks; each stage records its status on the
record it processes, allowing partial reprocessing and health monitoring.

---

## 4. Data Ingestion

News is collected from RSS/Atom feeds via a feed parser.
Ingested items are normalised into a common article record,
filtered by a minimum word count, and deduplicated by a Jaccard similarity on titles within a
rolling window to suppress near-duplicate syndicated copies. Article identifiers are stored as
string UUIDs. Ingestion runs on the light queue at a short cadence; downstream NLP is dispatched
in a fan-out pattern so a slow stage never blocks collection.

---

## 5. The Natural-Language Understanding Pipeline

Each article is enriched by a hybrid pipeline that deliberately splits language understanding
across several specialised local models and — for live traffic only — a single LLM call, each
matched to the complexity of its sub-task. Classification runs on **two disjoint paths** chosen
by recency, so identical output fields are produced either way:

- **Category, sub-category, geolocation (country/city), and event intensity (severity/
  newsworthiness)** are produced by whichever path an article falls into. The overwhelming
  majority of throughput — all historical/backfill volume, plus any live article not reached in
  time — is classified **entirely on-prem, with no LLM call**: top-level category by zero-shot
  natural-language-inference *entailment* (an ensemble of purpose-built zero-shot classifiers
  asking "what is this story *about*", rather than topical word-overlap), corrected by post-hoc
  evidence gates; sub-category by nearest prototype cosine *within* the chosen category (so a sub
  prototype can never drag in the wrong parent); geolocation by pretrained NER over a gazetteer
  with demonym and country-name fallbacks; and intensity by lexical severity rules. A confidence
  threshold escalates only genuinely ambiguous rows to a second-opinion refine judge. This path
  is cheap, deterministic, and unconstrained by external rate limits, which is what makes a
  multi-year backfill of the corpus feasible. Only **live traffic** — a low-volume trickle that
  comfortably fits free-tier limits and where marginal quality is worth most — is instead sent
  through a single batched LLM analysis call producing the same fields plus an abstractive
  English summary; code-fence stripping and robust JSON parsing are applied to every response,
  and the batch is idempotent under provider failure (each item independently falls back to a
  neutral default).
- **General sentiment** is scored locally by a lexicon-based (VADER) analyser: sentiment
  polarity does not require the reasoning capacity of an LLM, and a rule-based scorer is
  deterministic, auditable, and effectively free to run at scale.
- **Arabic translation** is generated by a dedicated local sequence-to-sequence translation
  model (MarianMT) from the English title/summary (extractive on the on-prem path, abstractive
  on the live LLM path), rather than asking an LLM to produce both languages directly —
  translation is itself a narrow, well-studied task better served by a model trained
  specifically for it than by prompting a general-purpose LLM.
- **Financial sentiment** is scored by a dedicated **FinBERT** model and retained as a separate
  numeric feature for forecasting, because a calibrated finance-domain sentiment score is more
  reliable than either the LLM or the general VADER score for this quantitative feature.
- **Importance scoring** (1–10) gates the pipeline: low-scoring articles are skipped before the
  expensive analysis stage and pruned after a grace period, conserving compute and LLM quota.

This division reflects a deliberate cost/quality trade-off. Classification, geo naming, and
severity rating — once thought to need an LLM — are met on the high-volume path by purpose-built
local models (zero-shot NLI, prototype embeddings, NER, rules) that match the task's shape
without a network call, while narrow sub-tasks (general sentiment, translation, financial
sentiment) have always run locally. The LLM is now reserved for the two places open-ended
generation genuinely pays off: the live-traffic analysis call and free-form prose (topic
enrichment, the daily newsletter). The practical effect is that the pipeline's highest-frequency
classification calls no longer depend on external provider rate limits at all — the precondition
for backfilling and continuously re-classifying a multi-year corpus — with category accuracy on a
labelled benchmark rising from the single generic-NLI baseline to the ensembled on-prem judge.

---

## 6. Event Aggregation and Geolocation

Processed articles are aggregated into **events** by bucketing on `(city, country, category,
day)` and then semantically sub-clustering within each bucket using sentence-transformer
embeddings and a similarity threshold, so that distinct stories in the same place and category
on the same day are not conflated. An event is upserted on the key `(location_name, category,
day)` and carries aggregate sentiment, member article identifiers, and the timestamp of its
most recent article — the latter being the strict temporal cut used downstream to prevent
leakage. Geolocated events are the unit rendered on the map and consumed by the forecasting
feature builder.

---

## 7. Topic Discovery and Tagging

A topic layer gives events a higher-level, curated semantics. Candidate topics are sourced from
the Wikipedia *Current events* portal subpages over a lookback window, deduplicated, merged, and
enriched by an LLM (free-form description and keyword expansion — a generative task retained on
the LLM). New topics are also periodically auto-discovered from the event stream by an LLM pass
over recent untagged event clusters.

Event-to-topic **tagging**, by contrast, is the pipeline's highest-frequency event-level
operation and does not require open-ended generation — it is a semantic-similarity matching
problem — so it runs entirely on a local sentence-transformer embedding model (the same
multilingual model used for article clustering): each event and each topic's
name/description/keywords are embedded, and a topic is tagged when cosine similarity clears a
threshold. A cheap keyword-overlap matcher acts as a fallback should the embedding model be
unavailable. Topics
carry a score and flags distinguishing those currently in the news cycle from those shown in the
UI; the highest-signal topic tags (e.g. conflict, central-bank rates, inflation, energy cartels,
bilateral-trade tensions) later serve as the **most curated feature** for forecasting.

---

## 8. Event-to-Indicator Routing

Routing associates each event with a signed weight in [-1, 1] per indicator on the panel,
stored as `Event.affected_indicators`. **This is the thesis's most important conceptual
distinction: the routed weight is a feature (a hypothesis about influence), never the
supervised label.**

The router is a **deterministic rule router**: it computes the weight as a product of
sub-category affinity, symbol affinity, country risk, and an asymmetric sentiment term, and
intersects its output with the live panel so it can never emit an off-panel symbol. Being
fully deterministic, it is reproducible by construction, incurs no LLM cost or latency, and
keeps the routing feature free of non-determinism — an application of the thesis's
narrowed-LLM-scope principle (§10): routing is a bounded matching problem, not an open-ended
judgement task, so it does not warrant an LLM. (`services/forecasting/routing.py::
route_event_to_weighted_symbols`.)

**Calibration against realized returns, not hand-picked constants.** All three of the router's
tunable factors — `symbol_affinity`, `sub_category_affinity`, and `country_risk` — can be fit
from historical (event, forward-return) pairs instead of left as hand-guessed values, via a
one-variable OLS-through-origin regression against realized forward returns, blended toward the
hardcoded constant by an empirical-Bayes shrinkage weighted by sample size and bootstrap
sign-stability (`services/forecasting/routing_calibration.py::calibrate_symbol_affinity`/
`calibrate_sub_category_affinity`/`calibrate_country_risk`, run via
`manage.py calibrate_routing_weights --target {symbol,sub_category,country_risk,all}`). The
result only *overrides* a hardcoded value where there is enough same-day-aggregated evidence to
trust it (`MIN_DAYS_FLOOR`, `PRIOR_STRENGTH_DAYS` in the same module) — a fresh checkout with no
calibration artifact behaves identically to the hardcoded tables.

**Sub-category-based routing narrows the nominated symbol set** for categories whose only
region rule was previously a generic catch-all that fired identically for every event regardless
of content (`'economic'` and `'political'` each had exactly one `region=''`
`CATEGORY_REGION_RULES` entry) — `CATEGORY_SUBCAT_RULES` (same module) checks sub-category first
and, when matched, narrows the nomination (e.g. an `'economic'`/`'markets'` event routes to just
`SPY` instead of the previous blanket 3-symbol default) instead of always nominating the full
category default.

Both were added and measured 2026-07-30 (§12.2); neither produced a statistically significant
change in forecasting accuracy at a properly-powered sample size, though the calibration
infrastructure itself is real and reusable, and the narrower routing is kept for being more
defensible on its own terms even without a measured accuracy benefit.

---

## 9. The Forecasting Model

### 9.1 Targets and labels

The prediction panel is database-driven (indicators flagged for forecasting; the seeded default
is Oil, Gold, Bitcoin, the S&P 500 proxy, and EUR/USD) over horizons of **1 and 5 trading
days**. The supervised label for `(symbol, t, h)` is the realized return `close@t →
close@t+h`, taken from daily OHLC price bars backfilled from public market data.

### 9.2 Features

The feature builder emits one row per `(symbol, date)` under a strict **as-of `t`** rule: no
datum dated after `t` may enter the row (events are cut on their latest-article timestamp, bars
on their date). Features span price dynamics (multi-horizon log returns, realized volatility,
momentum, RSI, volume z-score), routed-event aggregates (decayed signed-weight sums, touch
counts), event sentiment, category taxonomy one-hots, and high-signal topic-tag presence.
(`services/forecasting/features.py::build_training_frame`/`_price_features`/`_event_features`.)

**Cross-asset conditioning features** (VIX level, US Dollar Index level/1d-return, 10Y Treasury
yield level/1d-return — `MACRO_SYMBOLS`/`_macro_features`, same module) give every panel symbol's
model regime context from instruments it wasn't previously fed at all (e.g. gold's model
previously never saw the dollar index). These are **deliberately lagged one bar beyond every
other feature's `t`-cutoff convention** (`t-1`, not `t`): a same-day version was tried first and
produced a ROC-AUC of 0.657 on EUR/USD's price-only arm — a magnitude this thesis's own §12.2
benchmark treats as a leakage red flag, not a discovery — which collapsed to 0.480 (chance,
identical to no macro features at all) under the extra lag. The likely mechanism: the US Dollar
Index is mechanically derived from EUR/USD itself, and different data-vendor tickers aren't
guaranteed an identical daily-bar cutoff, so a same-day cross-symbol join carries a look-ahead
risk a same-symbol join doesn't have. **Event-count features are also normalized to a share of
same-window routed-event volume** (`evw_share_{w}d`), not left as a raw count, since a raw count
means something different on a quiet news day than a busy one. Both additions, plus a cyclical
day-of-week/month-of-year calendar encoding (`_calendar_features` — a pure function of the
timestamp, so it cannot leak), were measured 2026-07-30 and found not to change the honest
result at a properly-powered sample size (§12.2).

### 9.3 Model

Per **(symbol, horizon)** pair, two gradient-boosted models are trained — not pooled across
the panel: a **classifier** producing a probability of an upward move, isotonically
**calibrated**, and a **regressor** producing the predicted percentage change, from which a
predicted price and a confidence band are derived for the UI's forward projection. Each
symbol's hyperparameters (tree depth/leaves, sample constraints, L1/L2 regularization, and
the boosting-round count) are selected independently against that symbol's own chronological
holdout, via a small grid combined with early stopping, rather than one fixed configuration
applied everywhere. This followed directly from evidence, not intuition: a walk-forward
backtest scoped one symbol at a time showed materially different behavior per symbol (§12.2),
and a feature-importance check on the earlier pooled model showed it leaning on event
features that didn't generalize — consistent with one shared, unregularized configuration
overfitting on the symbols where the signal is weaker. Artifacts are persisted per
(symbol, horizon) and loaded lazily. (`services/forecasting/model.py::SymbolForecastModel`.)

### 9.4 Honest framing

Because public news is lagged and largely priced-in, the forecasting layer is positioned as a
research-grade signal. Leakage — not model capacity — is identified as the principal threat, and
is mitigated by the as-of discipline and an automated self-check in the backtest.

---

## 10. LLM Orchestration

LLM access is mediated by a provider-agnostic layer exposing a uniform chat interface over
hosted OpenAI-compatible providers (Groq, Cerebras, OpenRouter) and a self-hosted fallback
(Ollama, three model tiers). Each *role* (e.g. article analysis, importance scoring, topic
enrichment/discovery, event routing, newsletter generation) maps to an ordered fallback chain in
configuration, leading with the free-tier hosted providers and falling back to the local Ollama
tier only as a last resort; unconfigured providers are skipped silently, and a failure on one
provider transparently advances to the next. Per-provider timeouts are tuned to the provider's
latency profile (notably a short, model-size-scaled timeout for the slow CPU-bound local models
so they fail fast as a last resort).

Entity extraction, general sentiment, translation, event-to-topic tagging, and
event-to-indicator routing run on local non-LLM models (§5, §7, §8) and never touch this
layer. The LLM-routed roles are the ones with genuinely open-ended or generative output:
article category/sub-category/geo/intensity classification, article importance rating, topic
description/keyword enrichment and discovery, and the daily newsletter.

Because hosted free-tier model availability and rate limits fluctuate continuously, a daily
**discovery service** queries the provider's model catalogue, filters to free text models, probes
the top candidates with a minimal request — rejecting those that are rate-limited or that leak
reasoning tokens instead of answering — and caches the working set in Redis for the routing layer
to consume, with a static configured list as the fallback.

---

## 11. System Engineering and Deployment

The system is containerised with Docker Compose: an ASGI API server, separate light, heavy, and bulk
queue workers, a cron scheduler, a built frontend served behind a reverse proxy, and the Redis
and MongoDB backing stores. Migrations are centralised; the application bootstraps without manual
configuration. Live updates (price ticks, aviation notices, earthquakes) reach the frontend over
a Server-Sent Events endpoint backed by Redis pub/sub. All user-facing strings are
internationalised (English and Arabic).

---

## 12. Evaluation

### 12.1 Methodology

Forecasting is evaluated by a **walk-forward (rolling-origin) backtest**
(`services/forecasting/backtest.py::run_backtest`, folds built by
`services/forecasting/walkforward.py`): at each origin `t` the model is retrained on data up to
`t` and asked to predict `t+h`, never peeking past `t`. Three **ablation arms** isolate the
contribution of news events:

1. naïve persistence,
2. price-only,
3. price + rule-routed events.

Reported metrics are directional accuracy, macro-F1, ROC-AUC, and the Brier score with a
reliability (calibration) curve. A built-in assertion verifies that every feature row's maximum
event/bar date does not exceed its as-of date, guaranteeing the absence of look-ahead leakage.

### 12.2 Results

`evaluate_forecasting` was run against the production corpus over a 365-day window
(`results/evaluate_forecasting/forecasting_report.json`, generated 2026-07-22). The results are
squarely in line with the honest-baseline framing this thesis commits to in advance, and in one
respect worse than the naïve floor:

- **Routing precision.** Of 55 events with a measurable price reaction (|next-close return| > 1
  trailing σ), the rule router's top-3 picks landed on the actually-affected symbol only 3.4% of
  the time (Precision@3 = 0.034), *below* the 11.1% expected from picking 3 of 9 panel symbols
  at random. On the subset the router did get right, directional accuracy was 0.6 — but `n=55`
  is too small to treat that number as more than suggestive.
- **Return MAE (1-day horizon, 12 walk-forward folds, 2,353 predictions).** The price+events
  model's mean absolute error (0.01967) is 10.9% *worse* than always predicting zero return
  (0.01774).

Taken together, on this run the event-routing feature did not help, and the model underperformed
the naïve baseline it was supposed to beat. This is a genuine negative result, not a
close-to-parity one — consistent with the near-random-walk behaviour of liquid daily markets,
but stronger than the "marginal edge" this thesis anticipated. It does not overturn the thesis's
central claims about pipeline architecture or LLM-scope discipline, but it does mean the
event→indicator routing rules (§8) are not yet adding forecasting value in their current form;
see §13 for the implication and §14 for follow-up directions (routing-rule revision, per-symbol
rather than pooled models, more training data as the backfill corpus grows).

**Update.** The served model (§9.3) has since moved from one pooled model per horizon to one
model per (symbol, horizon), each with independently tuned hyperparameters — the "per-symbol
rather than pooled" follow-up above is implemented. This was prompted by a per-symbol
walk-forward backtest that surfaced real symbol-level differences a pooled model was averaging
away (at the 5-day horizon SPY and EUR/USD showed a genuine accuracy/ROC-AUC lift from the
event signal; Crude Oil was actively hurt by it), and by a feature-importance check showing the
old pooled model leaning on event features (34-40% of split importance) that didn't generalize
— consistent with overfitting under one shared, unregularized configuration. The numbers above
predate that change and were produced by `evaluate_forecasting`'s own (still pooled-comparison)
walk-forward methodology; re-running the full evaluation per symbol, not just the production
model, is the natural next step before revising the headline numbers themselves.

**What's a reasonable expectation here?** Public-news-only directional forecasting of liquid daily
instruments is bounded by market efficiency: published results in this space typically land at
51-55% directional accuracy and ROC-AUC 0.52-0.56 — a real but thin edge, not a strong signal —
with anything above that treated as a red flag for leakage rather than a discovery. ROC-AUC is the
metric to trust over raw accuracy here, since accuracy on a directional-persistence baseline is
easily inflated by a trending window (see below) without the baseline being genuinely predictive.
At the sample sizes available so far (n≈250-500 predictions per symbol/horizon), a single-SE band
around chance is roughly ±0.03 AUC, so anything inside [0.47, 0.53] is not yet distinguishable from
a coin flip.

**Per-symbol results, significance-tested and properly-powered (5-year walk-forward,
`step_days=30`, per-fold-tuned `SymbolForecastModel` — the same hyperparameter-selection logic
the served model uses, §9.3). The events arm (price + rule-routed events) is compared against
the price-only arm with a paired bootstrap over matched folds; `Δ acc.`/`Δ AUC` and their
p-values are events minus price-only. Run 2026-07-30 against 10 years of backfilled PriceBar
history (`manage.py backfill_prices --years 10 --full`,
`results/forecast_backtest/20260730T12{49,51,54,57}*.json`) — see the note below the table on
why this supersedes an earlier n≈432-509 version of this same table from earlier the same day:**

| Symbol | Horizon | N | Events acc. | Events ROC-AUC | Δ acc. (p) | Δ ROC-AUC (p) |
| ------ | ------- | --- | ----------- | --------------- | ------------------- | ------------------- |
| EURUSD=X | 1d | 1281 | 50.0% | 0.493 | +0.004 (p=0.715) | -0.001 (p=0.998) |
| EURUSD=X | 5d | 1281 | 49.6% | 0.502 | +0.001 (p=0.964) | +0.017 (p=0.172) |
| GC=F     | 1d | 1237 | 54.4% | 0.494 | +0.012 (p=0.184) | -0.012 (p=0.328) |
| GC=F     | 5d | 1237 | 53.7% | 0.454 | -0.007 (p=0.368) | -0.001 (p=0.944) |
| CL=F     | 1d | 1237 | 51.3% | 0.511 | -0.009 (p=0.415) | -0.008 (p=0.495) |
| CL=F     | 5d | 1237 | 49.4% | 0.526 | -0.014 (p=0.198) | -0.007 (p=0.338) |
| SPY      | 1d | 1235 | 52.6% | 0.517 | -0.003 (p=0.724) | +0.028 (p=0.038) |
| SPY      | 5d | 1235 | 56.8% | 0.466 | -0.005 (p=0.089) | +0.003 (p=0.706) |

**This table supersedes an earlier version of itself from earlier the same day (2026-07-30),
run at n≈432-509 per pair, which found one significant positive delta (CL=F 1d) and two
significant negative deltas (EURUSD=X 5d, GC=F 5d).** That version's small sample turned out to
be an artifact, not a data limit: `FORECAST_TRAIN_WINDOW_DAYS` had been widened to 1160 days
(~June 2023) earlier the same session for more per-fold training history, which — on price
history that only went back to 2021-06-25 at the time — silently capped every backtest's *test*
span to the same ~1.75 years regardless of the `--years` requested (`run_backtest`'s own
clipping: `start = earliest_price_date + train_window_days + 60`). Requesting more years without
more raw history just re-clipped to the same `n`. Backfilling real OHLC history back to
2016-08-01 (`CL=F`; comparable for the others) removed the ceiling and let `n` grow to
1235-1281 — roughly 2.7x the earlier sample.

**Result at proper sample size: a clean, complete null.** All 8 pairs are non-significant on
accuracy (p ranging 0.089-0.964); all 8 ROC-AUCs sit in [0.454, 0.526], squarely inside or below
the "not distinguishable from chance" [0.47, 0.53] band above, and no pair exceeds even the
lower edge of the [0.52, 0.56] credible-edge range with significance. The one nominally
significant cell (SPY 1d ROC-AUC delta, p=0.038) is not read as a real effect: with 8 pairs × 2
metrics = 16 comparisons run, roughly 0.8 false positives are expected from chance alone at
α=0.05, and one hit at that rate is exactly consistent with noise, not a discovery — it is not
corroborated by SPY 1d's own accuracy delta (p=0.724) or by SPY 5d. Both the previously
significant CL=F 1d (positive) and EURUSD=X 5d / GC=F 5d (negative) deltas from the underpowered
run evaporated entirely at proper `n` — consistent with those having been small-sample noise
from the start, not a real effect that "got fixed." This is the strongest, most rigorously
tested version of the headline Precision@3/MAE negative result above: every variant attempted
this session (routing-confidence filtering, cross-asset/calendar/event-normalization features,
extended empirical-Bayes calibration of `sub_category_affinity`/`country_risk`, narrower
sub-category-based routing) was retested here and none survives a properly-powered sample. See
`services/forecasting/gating.py` for the per-(symbol, horizon) evidence-gate this evidence
motivates (train only where the events arm has been shown to help — currently no pair qualifies
under this table; §14).

*(Per-fold breakdown and the reliability curve are available in the JSON report; a condensed
table belongs here for the final manuscript.)*

---

## 13. Discussion and Limitations

- **News is lagged and priced-in.** The predictive ceiling for public-news features on liquid
  instruments is low by construction; results should be read against the naïve baseline.
- **LLM non-determinism.** Where the LLM is still used (live-traffic category/geo/intensity
  classification, topic enrichment/discovery, newsletter generation), its output is
  non-deterministic; the deterministic rule router removes non-determinism from the routing
  feature entirely. The high-volume backfill classification path, entity extraction, sentiment,
  translation, topic tagging, and event routing never touch the LLM, confining this concern to
  the live-traffic trickle and free-form prose.
- **Coverage and source bias.** Source selection, language coverage, and feed latency bias which
  events are seen at all.
- **Geolocation ambiguity.** Place disambiguation is imperfect; mis-geolocated events introduce
  noise into both the map and the location-based features.
- **Free-tier operational constraints.** Hosted LLM quotas cap sustained throughput; the
  orchestration and discovery layers manage but do not eliminate this constraint.

---

## 14. Conclusion and Future Work

This thesis demonstrated that a single real-time pipeline can extract geolocated news events and
reuse them as features for leakage-free short-horizon market forecasting, serving both a
situational-awareness product and a quantitative study. The empirical contribution is a careful,
baseline-anchored negative result — the current event-routing rules did not improve on price-only
or naïve baselines — reported honestly rather than reframed as success.

Future work includes: revising or re-training the event→indicator routing rules against measured
performance rather than fixed heuristics; incorporating higher-frequency and alternative data;
extending horizons and the indicator panel; re-running the walk-forward evaluation itself per
symbol, now that the served model is per-symbol (§9.3) — trying sequence models is a natural
next step once there's enough per-symbol history; adding significance testing to the ablation
comparison (§12.2's per-symbol numbers, in particular, are on samples too small to trust
without one); and richer event modelling (causal chains,
entity-level resolution). The LLM orchestration layer also invites study as a contribution in its
own right, e.g. cost/quality-aware routing under fluctuating provider availability.

---

## References

*(To be completed in the final manuscript — FinBERT, sentence-transformer, gradient-boosted
trees, calibration, geoparsing, and news-driven prediction literature.)*

---

## Appendix A — Indicator Panel

The default forecast panel comprises four liquid, macro-sensitive instruments: Crude Oil, Gold,
an S&P 500 proxy, and EUR/USD. Bitcoin was dropped from the forecast target set (it remains
tracked and streamed elsewhere) because crypto volatility is not news-driven the way the rest of
the panel is, and its inclusion diluted the event-routing signal. The panel is
database-configurable; changing it triggers a retrain because feature columns are one-hot
encoded over the active panel.

## Appendix B — Reproduction Commands

```bash
# Forecasting layer
python manage.py backfill_prices --years 5       # seed daily OHLC bars
python manage.py route_events                    # associate events with indicators (deterministic rules)
python manage.py train_forecast                  # fit calibrated clf + reg per horizon
python manage.py run_forecast                    # write current forecasts
python manage.py evaluate_forecast               # walk-forward backtest → JSON report
python manage.py forecast_e2e --years 3 --backtest

# Dependency-light self-tests (leakage / fallback / train-predict roundtrip)
DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_forecast
```
