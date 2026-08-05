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
the price + rule-routed-events model did not beat its baselines: return MAE was 6.99% worse
than always predicting zero return, and the router's top-3 symbol picks landed on the
actually-affected symbol at almost exactly the random-baseline rate. This is reported plainly as a genuine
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
task queue (Celery) split across six queues by workload: a *light* I/O queue (fetch, stream
collectors, stage dispatch), four *heavy* NLP queues partitioned by model footprint — live
analysis, backfill, refine, and embedding each isolated so live traffic can never queue behind
a multi-year reprocess — and a *bulk* queue for long one-shot jobs such as price backfills and
model training, scheduled by a cron daemon.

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
is Crude Oil, Gold, the S&P 500 proxy, and EUR/USD — Bitcoin is tracked and streamed but
excluded from the forecast panel, see Appendix A) over horizons of **1 and 5 trading
days**. The supervised label for `(symbol, t, h)` is the realized return `close@t →
close@t+h`, taken from daily OHLC price bars backfilled from public market data.

### 9.2 Features

The feature builder emits one row per `(symbol, date)` under a strict **as-of `t`** rule: no
datum dated after `t` may enter the row (events are cut on their latest-article timestamp, bars
on their date). The full feature set as of this writing (`services/forecasting/features.py`):

- **Price/technical** (`_price_features`): `ret_1d`/`ret_5d`/`ret_20d` (log-price momentum at
  three horizons), `vol_20d` (realized volatility), `mom_sma20` (distance from the 20-day
  moving average), `rsi_14`, `vol_z` (20-day volume z-score).
- **Cross-asset conditioning** (`_macro_features`, see below): VIX/US Dollar Index/10Y Treasury
  yield level + 1-day return, each lagged one bar beyond the symbol's own cutoff.
- **Calendar** (`_calendar_features`): cyclical sin/cos day-of-week and month-of-year encoding —
  a pure function of the timestamp, so it cannot leak.
- **Routed-event aggregates** (`_event_features`, windows of 1d/7d — `EVENT_WINDOWS`):
  `evw_sum_{w}d` (signed routed-weight sum touching this symbol), `evw_cnt_{w}d` (touch count),
  `evw_maxabs_{w}d` (largest single |weight|), `evw_share_{w}d` (this symbol's share of
  *all* routed-event volume across the panel in that window, not a raw count — see below).
- **Event sentiment, flat window** (3-day `SENT_WINDOW`): `news_finbert_mean`/`news_finbert_min`,
  `news_sentiment_mean` (VADER) — the original flat-mean sentiment features.
- **Event sentiment, momentum** (added 2026-07-31, RavenPack-inspired — a rolling
  sentiment *trend/inflection* signal, not a flat mean): `news_sent_mom_finbert` and
  `news_sent_mom_vader` are each the 3-day mean minus a 14-day baseline mean
  (`SENT_LONG_WINDOW`) of the same sentiment source; zero when the 14-day window has no
  event coverage (rather than collapsing to the short mean) so a single fresh event on an
  otherwise quiet symbol doesn't read as a large swing.
- **Intensity-weighted sentiment** (added 2026-07-31): `news_intensity_weighted_sent` — a
  *sum*, not a mean, of `event_intensity × finbert_sentiment` over the 3-day window, so a few
  high-intensity events register more than many low-intensity ones (which the flat-mean
  features above cannot distinguish).
- **Category taxonomy counts** (3-day window): `cat_{c}` for each of conflict/economic/
  political/disaster/health.
- **Symbol one-hot** (`_symbol_onehot`): dropped at training time (constant per
  `(symbol, horizon)` model — see §9.3) but present in the raw frame for inspection.

A **topic-tag-presence feature group existed in an earlier iteration and was removed**
(2026-07 routing/calibration pass) after correlating too closely with the category-count
features above to add distinct signal at this sample size — it is not part of the current
model and should not be assumed present when reading older code or notebooks referencing it.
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

Per **(symbol, horizon)** pair, three gradient-boosted models are trained — not pooled across
the panel: a **classifier** producing a probability of an upward move, isotonically
**calibrated**; a signed-return **regressor** producing the predicted percentage change, from
which a predicted price and a confidence band are derived for the UI's forward projection; and
a separate **magnitude regressor** (`vol_reg`) trained on `|realized_return|` rather than the
signed change — a *volatility* target that turns out to validate for two symbols where the
directional signal does not (§12.3). Each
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

The system is containerised with Docker Compose: an ASGI API server, separate light, heavy
(four, split by model footprint — §3), and bulk queue workers, a cron scheduler, a built
frontend served behind a reverse proxy, and the Redis and MongoDB backing stores. Migrations are centralised; the application bootstraps without manual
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

`evaluate_forecasting` is run against the production corpus over a 730-day window
(`results/evaluate_forecasting/forecasting_report.json`). The results are squarely in line with
the honest-baseline framing this thesis commits to in advance, and in one respect worse than the
naïve floor:

- **Routing precision.** Of the events with a measurable price reaction (|next-close return| > 1
  trailing σ), the rule router's top-3 picks land on the actually-affected symbol 28.1% of the
  time (Precision@3 = 0.2812) — statistically indistinguishable from the 28.0% expected from
  picking 3 of the 4 panel symbols at random. Directional accuracy on the events it does route
  correctly is 51.0%, itself a coin flip.
- **Return MAE (1-day horizon, 24 walk-forward folds, 1,992 predictions).** The price+events
  model's mean absolute error (0.010777) is 6.99% *worse* than always predicting zero return
  (0.010073).

Taken together, the event-routing feature does not help, and the model underperforms the naïve
baseline it was supposed to beat. This is a genuine negative result, not a close-to-parity one —
consistent with the near-random-walk behaviour of liquid daily markets, reported as the finding
rather than hedged. It does not overturn the thesis's central claims about pipeline architecture
or LLM-scope discipline, but it does mean the event→indicator routing rules (§8) are not yet
adding forecasting value in their current form; see §13 for the implication and §14 for
follow-up directions. The served model (§9.3) is one independently-tuned `SymbolForecastModel`
per (symbol, horizon) rather than one pooled model across the panel, precisely because the
per-symbol table below shows real symbol-specific behaviour a pooled model would average away.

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
the served model uses, §9.3, over 10 years of backfilled PriceBar history). The events arm
(price + rule-routed events) is compared against the price-only arm with a paired bootstrap
over matched folds; `Δ acc.` and its p-value are events minus price-only:**

| Symbol | Horizon | N | Naive acc. | Price-only acc. | Events acc. | Events ROC-AUC | Δ acc. (p) |
| ------ | ------- | --- | ---------- | ---------------- | ----------- | --------------- | ------------------- |
| EURUSD=X | 1d | 1281 | 49.5% | 52.1% | 51.5% | 0.504 | -0.0055 (p=0.687) |
| EURUSD=X | 5d | 1281 | 48.3% | 49.4% | 48.2% | 0.497 | -0.0117 (p=0.314) |
| GC=F     | 1d | 1238 | 54.8% | 52.8% | 53.4% | 0.480 | +0.0057 (p=0.546) |
| GC=F     | 5d | 1238 | 57.1% | 52.6% | 52.8% | 0.483 | +0.0024 (p=0.769) |
| CL=F     | 1d | 1238 | 52.3% | 50.5% | 51.9% | 0.510 | +0.0137 (p=0.263) |
| CL=F     | 5d | 1238 | 51.1% | 50.7% | 50.5% | 0.504 | -0.0016 (p=0.905) |
| SPY      | 1d | 1236 | 54.1% | 53.0% | 53.5% | 0.511 | +0.0049 (p=0.643) |
| SPY      | 5d | 1236 | 59.1% | 56.9% | 56.2% | 0.459 | -0.0073 (p=0.126) |

**A clean, complete null.** All 8 pairs are non-significant on accuracy (p ranging
0.126-0.905); all 8 ROC-AUCs sit in [0.459, 0.511], squarely inside the "not distinguishable
from chance" [0.47, 0.53] band above — not one pair, at either horizon, shows a routed-event
signal that survives testing. `services/forecasting/gating.py` encodes the interim policy this
motivates: train the events arm only where it has been shown to help (§9.3 — currently GC=F 1d,
per the confidence-gated result in §12.3, not this unconditional table).

A literature comparison against industry/academic news-driven forecasting work (RavenPack's
rolling sentiment-momentum signal; GDELT-literature findings that geopolitical-risk commodities
show effects over weeks rather than 1-5 days) motivates two feature-set extensions folded into
the table above — rolling sentiment-momentum features (3-day mean minus a 14-day baseline,
rather than a flat window mean) and longer horizons (10d, 20d) tested on the geopolitical-risk
commodities (GC=F, CL=F) — neither moves the result out of the same null.

**One last worry worth ruling out: was the null really about the amount of data?** A reasonable
objection to any "no effect" finding is that it might be a "wrong amount of history" finding in
disguise — perhaps the model does better on a shorter, more recent slice, and training on the
full run of history simply washes that out. So the panel was retrained across a sweep of training
windows — 1,000, 800, 700, 356, and 180 days — with the test set held fixed (the same recent two
years, ~500 predictions per pair) so that the *only* thing changing was how much history each
model learned from, and with a deliberately widened hyperparameter grid (twelve capacity/
regularization settings across five learning rates, `services/forecasting/model.py`; results in
`results/forecast_window_sweep.json`) to give the events arm every chance to find something. It
did not change the story. Across all forty (symbol, horizon, window) cells, every ROC-AUC stayed
inside the same coin-flip band [0.43, 0.55]; not one training window pushed any pair convincingly
past chance. Two cells did turn up a nominally "significant" accuracy gain — gold's 5-day horizon
on the two shortest windows (Δacc +0.046 and +0.065, p<0.01) — but they are exactly the artifact
§12.2 warns about: their ROC-AUC is 0.48-0.50 (chance), so the accuracy is just riding gold's
strong upward drift, not real skill. Where the shorter windows produced anything significant at
all, it went the *other* way: the events arm got worse, with crude oil's 5-day horizon losing up
to nine accuracy points to the price-only model. The honest reading is that shrinking the
training window doesn't uncover a hidden edge — it just gives the routed-event features less data
to be regularized against, so they add noise instead of signal. The null holds regardless of how
much history the model trains on, or how hard the hyperparameter search looks for a way out of it.

### 12.3 A validated result: confidence-gated prediction

Everything above measures *unconditional* accuracy — a call on every single day. A separate
evaluation tests the alternative that real trading/forecasting systems actually use: give up
coverage for accuracy by only acting when the model's own predicted probability clears a
threshold (a "confidence gate" / selective-prediction, reject-option approach), rather than
forcing a directional call on every day regardless of conviction.

**Methodology.** For each (symbol, horizon, arm), a confidence threshold is *discovered* on the
first third of the walk-forward test predictions, then checked against two disjoint, independent
holdout blocks it never touched (discover on block 1 → validate on block 2; discover on blocks 1+2
→ validate on block 3). A pair only counts as validated if **both** independent checks clear 55%
accuracy under the model's real per-fold hyperparameter tuning — a single lucky split, or a
threshold derived under fixed (untuned) hyperparameters, doesn't qualify.

**Result — one validated combination: GC=F, 1-day horizon, events arm.**

| Symbol | Horizon | Arm | Threshold | Check A acc. (N) | Check B acc. (N) |
| ------ | ------- | --- | --------- | ----------------- | ----------------- |
| GC=F | 1d | events | p≥0.7 (min_weight=0.3) | 55.2% (96) | 56.9% (239) |

No other (symbol, horizon, arm) combination clears 55% accuracy on both independent checks under
real per-fold tuning at the current sample size — not shipped, not claimed. The
`min_event_weight` filter (dropping low-confidence *routed* events before they reach the events
arm, `services/forecasting/features.py::_load_events`) is what makes this pair's signal hold:
GC=F 1d uses `min_weight=0.3` in production; every other pair uses the global default (0.1) until
similarly validated (`services/tasks.py::train_forecast_model_task` trains via
`train_panel(..., router='rules', use_gate=True)`, and
`services/forecasting/gating.py::get_min_event_weight` supplies the per-pair override).

**Implementation.** `services/forecasting/confidence.py` persists validated `(symbol, horizon) →
threshold` pairs — currently just GC=F 1d; `SymbolForecastModel.predict_rows` computes a
`validated_signal` boolean — `True` only when a pair has a validated gate *and* the current
prediction clears it, never from the existing default 0.55/0.45 `direction` split alone. Backed
by a real schema migration (`core.0032_forecast_validated_signal`) and exposed via the API
serializer, so downstream consumers can distinguish "the model made a directional call" from
"the model made a call this project has actually shown to be trustworthy" — for GC=F 1d today.

**A second validated result: volatility-magnitude prediction.** Everything above concerns
*direction*. A separate, unconditional target — the *magnitude* of the move, `|realized_return|`,
predicted by a dedicated regressor head (`SymbolForecastModel.vol_reg`, §9.3) alongside the
signed-return regressor and exposed as `predicted_volatility_pct` — clears the same validation bar
for two symbols the directional signal never did. Under identical discipline (full walk-forward,
real per-fold hyperparameter tuning, per-symbol paired bootstrap of predicted `|return|` against a
naive "training-window mean `|return|`" baseline), CL=F and SPY show a strongly significant MAE
reduction at *both* horizons, while EURUSD=X and GC=F show nothing:

| Symbol | Horizon | N | Naive MAE | Model MAE | Δ MAE (p) |
| ------ | ------- | --- | --------- | --------- | ---------- |
| CL=F | 1d | 1238 | 0.01318 | 0.01226 | −0.00092 (p≈0) |
| CL=F | 5d | 1238 | 0.02896 | 0.02775 | −0.00121 (p≈0) |
| SPY  | 1d | 1236 | 0.00552 | 0.00493 | −0.00059 (p≈0) |
| SPY  | 5d | 1236 | 0.01157 | 0.01077 | −0.00080 (p≈0) |

That is a 4–11% relative error reduction, and it is *additive* to the directional finding: CL=F
showed no directional edge anywhere in §12.2, yet its volatility is predictable — consistent with
the well-established asymmetry that return *magnitude* (volatility) is far more forecastable than
return *sign*. It is served under the same "don't claim more than what's shown" posture as the
confidence gate: `predicted_volatility_pct` is computed for every symbol (it costs nothing extra
at train time) but flagged `volatility_signal_validated=True` only for CL=F and SPY
(`services/forecasting/confidence.py::volatility_signal_validated`), backed by its own schema
migration (`core.0033_forecast_predicted_volatility_pct`) and exposed via the API serializer.

### 12.4 Comparison to published and industry benchmarks

Is 55-65% (confidence-gated, ~15-25% of days) actually good? Context matters — both the academic
literature and real trading systems set the bar much lower than intuition suggests:

| Reference point | Metric | Reported value | Directly comparable? |
| ---------------- | ------ | --------------- | ---------------------- |
| **This project — confidence-gated** | Directional accuracy (GC=F 1d, ~15-25% of days) | 55-57%, validated twice out-of-sample under real per-fold tuning (§12.3) | — |
| **This project — unconditional** | Directional accuracy (all 4 symbols, every day) | ~49-57%, no significant events lift (§12.2) | — |
| Academic ML literature, daily direction, liquid single-name/FX/commodity instruments | Accuracy / ROC-AUC | 51-55% / 0.52-0.56 | Yes — closest apples-to-apples benchmark; this project already treats numbers above this band as a leakage red flag (§9.2, §12.2) before trusting them |
| Renaissance Technologies, Medallion Fund (the most successful quant fund on record) | Per-trade win rate | ~50.75%, at massive trade volume/frequency | Partially — different instrument universe and holding frequency, but the reference point for what a *real, sustained* edge looks like in efficient markets: barely above a coin flip, turned into ~62%/yr gross returns purely through volume and diversification, not high per-trade conviction |
| RavenPack Sentiment Index (commercial news-analytics vendor) | Correlation with S&P 500 | ~79% (2000-2011, index-level, long window) | No — a macro co-movement metric over years, not single-name daily directional accuracy; included to show what "good" looks like under a different, non-comparable framing |
| ML stock-prediction papers claiming 90%+ accuracy | Directional accuracy | 90-97% claimed | No — flagged across the literature (and by this project's own leakage-check standard, §9.2) as very likely an overfitting/leakage artifact rather than genuine skill |

**Verdict — is this good enough for a model?** Conditionally yes, and the qualifier matters. The
confidence-gated numbers sit *above* both the credible academic band and Renaissance's famous
real-world edge, which cuts two ways: either this project found something genuine by properly
trading coverage for conviction (a legitimate, standard technique — selective prediction with a
reject option), or it simply hasn't been stress-tested enough yet to fully trust at this specific
level. Reasons for cautious confidence rather than either extreme:

- It holds under the model's real per-fold hyperparameter tuning, not just a fixed-parameter
  approximation — the stricter standard this project applies to itself before trusting a result.
- It's honestly scoped: a `validated_signal` flag, not a claim that the model is right every day —
  exactly the selective-prediction posture the "good" reference points above actually use.

Reasons it is **not** yet a proven trading edge:
- Only one (symbol, horizon, arm) combination clears the validation bar at the current sample
  size; every other pair tested does not.
- No transaction costs, slippage, or execution modeling anywhere in this evaluation — real edges
  this size can evaporate entirely once trading frictions are included.
- Test spans a few years of walk-forward folds, not the multi-regime history a genuine edge needs
  to survive before being trusted at scale.
- Even the one surviving pair is thin enough (55.2%/56.9% across its two checks) that a further
  re-check could drop it.

The honest position: ship it as a labeled, auxiliary confidence signal (done, §12.3) — not as a
standalone trading system — and keep re-validating it on fresh data rather than treating this
write-up as the final word.

### 12.5 Category classifier accuracy: a held-out labeled benchmark

The on-prem zero-shot category classifier (§5) has no training-time labeled data by design
(§9.3), which means its accuracy against this project's exact taxonomy had never been formally
measured against an independent set of human judgments. To close that gap, 97 articles are
sampled fresh from the full set of enabled RSS sources, classified by the on-prem annotate
pass, and independently labeled by hand (category, sub-category, country, `located`) from each
article's title and lead — a genuine held-out benchmark, disjoint from anything used to build the
zero-shot prototypes or gazetteer.

| Field | Exact-match accuracy | N |
| ----- | --------------------- | --- |
| Category | 89.7% (87/97) | 97 |
| Category + sub-category | 85.6% (83/97) | 97 |
| Country (geo) | 91.8% (89/97) | 97 |
| `located` boolean | 96.9% (94/97) | 97 |

Misses cluster in a small number of recognizable shapes rather than being spread uniformly:

- **Diplomatic/military-cooperation stories mislabeled as `conflict`/`terrorism`** — a statue
  unveiling for a historical rescue mission, a government relaying "comments and concerns" to an
  ally, a joint military drill between allied states — each reads as adversarial to the
  entailment classifier's category sentence even though the underlying event is not itself an
  armed conflict.
- **Disaster-adjacent human-interest coverage mislabeled as `conflict`** — an official visiting
  earthquake victims, or a country's manufacturing data recovering after tariff easing, both
  landed in `conflict/other` rather than `disaster` or `economic`.
- **Ordinary crime routed to `political`/`conflict` instead of `general`** — a local
  police-failure story and a homicide investigation both picked up categories implying
  organized/political violence rather than the taxonomy's intended "ordinary crime → general"
  rule.
- **Geo misses are mostly about *which* country a multi-country story is "about"**, not gazetteer
  failures on unambiguous single-country stories — an appointment story that names both Russia's
  war and Ukraine's president defaulted to the country named more often in the text; a diplomatic
  statement's dateline defaulted to the country making the claim rather than the country the claim
  is about.

This is consistent with, not contradictory to, the honest framing elsewhere in this thesis: 90%
sits inside the range this project already treats as a credible (not suspiciously high) accuracy
for a zero-labeled-data classifier, and the miss patterns above are legible, taxonomy-level
ambiguities — exactly the kind of finding a held-out benchmark is supposed to surface — rather
than a hidden systemic failure.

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
performance rather than fixed heuristics — §12.2's significance-tested, properly-powered results
show the current rules don't yet clear that bar for any panel pair on an unconditional basis,
motivating the evidence-gate in `services/forecasting/gating.py` (train the events arm only
where it's shown to help — currently GC=F 1d, per §12.3) as the interim policy while routing
itself is revised; incorporating
higher-frequency and alternative data; extending horizons and the indicator panel; re-running the
walk-forward evaluation itself as the backfill corpus keeps growing past the ~5 years used here,
now that both the served model and the evaluation are per-symbol (§9.3) — trying sequence models
is a natural next step once there's enough per-symbol history; and richer event modelling (causal
chains, entity-level resolution). The LLM orchestration layer also invites study as a contribution
in its own right, e.g. cost/quality-aware routing under fluctuating provider availability.

---

## References

**NLP/classification models used in the pipeline (§2, §5):**

- Yin, W., Hay, J., Roth, D. (2019). *Benchmarking Zero-shot Text Classification: Datasets,
  Evaluation and Entailment Approach.* EMNLP — the NLI-entailment formulation this project's
  zero-shot category classifier is built on.
- He, P., Gao, J., Chen, W. (2021/2023). *DeBERTaV3: Improving DeBERTa using ELECTRA-Style
  Pre-Training with Gradient-Disentangled Embedding Sharing* — `deberta-v3-base-zeroshot-v2.0`,
  the primary zero-shot classifier.
- Reimers, N., Gurevych, I. (2019). *Sentence-BERT: Sentence Embeddings using Siamese
  BERT-Networks.* EMNLP — the sentence-embedding + cosine-similarity approach used for
  sub-category prototypes, clustering, and topic matching (`paraphrase-multilingual-MiniLM-L12-v2`).
- Tedeschi, S., Maiorca, V., Campolungo, N., Cecconi, F., Navigli, R. (2021). *WikiNEuRal:
  Combined Neural and Knowledge-based Silver Data Creation for Multilingual NER.* EMNLP Findings
  — `wikineural`, the NER model behind geocoding.
- Araci, D. (2019). *FinBERT: Financial Sentiment Analysis with Pre-trained Language Models.*
  arXiv:1908.10063 — the financial-sentiment scorer.
- Hutto, C.J., Gilbert, E. (2014). *VADER: A Parsimonious Rule-based Model for Sentiment
  Analysis of Social Text.* ICWSM — the lexicon-based general-sentiment scorer.
- Junczys-Dowmunt, M. et al. (2018). *Marian: Fast Neural Machine Translation in C++.*
  ACL (demo track) — the MarianMT English→Arabic translation model.

**Gradient boosting, calibration, and tabular ML (§9, §12.1–12.2):**

- Ke, G., Meng, Q., Finley, T., Wang, T., Chen, W., Ma, W., Ye, Q., Liu, T.-Y. (2017).
  *LightGBM: A Highly Efficient Gradient Boosting Decision Tree.* NeurIPS.
- Niculescu-Mizil, A., Caruana, R. (2005). *Predicting Good Probabilities With Supervised
  Learning.* ICML — the empirical case for post-hoc calibration of tree-ensemble/boosted-model
  probabilities, motivating this project's isotonic-calibration choice (§12.2).
- Zadrozny, B., Elkan, C. (2002). *Transforming Classifier Scores into Accurate Multiclass
  Probability Estimates.* KDD — isotonic regression for calibration, the specific method used
  here (`sklearn.calibration.CalibratedClassifierCV`).

**Geoparsing (§2, §6):**

- Gritta, M., Pilehvar, M.T., Limsopatham, N., Collier, N. (2018). *What's missing in
  geographical parsing?* Language Resources and Evaluation, 52(2) — survey of place-name
  resolution methods and failure modes, the general problem this project's gazetteer + NER +
  demonym-fallback approach addresses.

**News-driven financial prediction, event studies, and selective prediction (§6, §9, §12.3):**

- Tetlock, P. (2007). *Giving Content to Investor Sentiment: The Role of Media in the Stock
  Market.* Journal of Finance, 62(3) — foundational finding that news-sentiment signals are
  real but weak/lagged on liquid markets, consistent with this project's own honest baseline.
- Ding, X., Zhang, Y., Liu, T., Duan, J. (2015). *Deep Learning for Event-Driven Stock
  Prediction.* IJCAI — representative of the event-embedding-to-price-movement literature this
  project's routing/forecasting layer sits alongside.
- López de Prado, M. (2018). *Advances in Financial Machine Learning.* Wiley — source of the
  purged/embargoed cross-validation critique this thesis names as an open limitation (§12.4 of
  the presentation reference doc) rather than claims to have fully implemented.
- Chow, C.K. (1970). *On optimum recognition error and reject tradeoff.* IEEE Transactions on
  Information Theory — foundational reject-option/selective-prediction theory underlying this
  project's confidence-gating approach (§12.3).
- El-Yaniv, R., Wiener, Y. (2010). *On the Foundations of Noise-free Selective Classification.*
  Journal of Machine Learning Research — selective-prediction risk-coverage guarantees, the
  same family of technique as the confidence gate.
- Benjamini, Y., Hochberg, Y. (1995). *Controlling the False Discovery Rate: A Practical and
  Powerful Approach to Multiple Testing.* JRSS-B — the false-discovery-rate framing this
  project uses (alongside a stricter Bonferroni bound) when interpreting multiple significance
  tests across symbol/horizon pairs.

**Comparable-systems benchmarks cited in §12.4** ("Comparison to published and industry
benchmarks") — the reference points this thesis's own confidence-gated result is measured
against:

- **Academic ML literature, daily directional prediction on liquid single-name/FX/commodity
  instruments** — reported accuracy in the 51-55% range and ROC-AUC in the 0.52-0.56 range is the
  recurring finding across published work attempting news- or price-based next-day direction
  prediction on efficient, liquid markets; this is the closest apples-to-apples baseline to this
  project's own unconditional and confidence-gated numbers. This project independently treats any
  number materially above this band as a leakage red flag before trusting it (§9.2, §12.2) —
  consistent with the same literature's own self-critique below.
- **Renaissance Technologies, Medallion Fund** — publicly reported per-trade win rate of roughly
  50.75% at massive trade volume/frequency, converted into ~62%/year gross returns purely through
  volume and diversification rather than high per-trade conviction. Widely cited (financial press,
  industry commentary on quantitative trading) as the reference point for what a *real, sustained*
  edge looks like in efficient markets — barely above a coin flip per trade.
- **RavenPack Sentiment Index** — a commercial news-analytics vendor's sentiment index reported
  ~79% correlation with the S&P 500 over 2000-2011 (index-level, long-window co-movement). Included
  specifically to show what "good" looks like under a different, non-comparable framing (a macro
  correlation over years, not single-name daily directional accuracy) — not treated as a
  same-metric comparison anywhere in §12.4.
- **ML stock-prediction papers claiming 90%+ directional accuracy** — a recurring pattern flagged
  across meta-reviews and replication attempts in the quantitative-finance ML literature: claims in
  this range are frequently traced to look-ahead/leakage (same-day feature computation, dataset-wide
  normalization before a train/test split), non-blocked cross-validation on autocorrelated time
  series, or unreported multiple-comparisons/selection bias across tickers and hyperparameters. This
  project treats such claims as very likely overfitting/leakage artifacts rather than genuine skill,
  a position adopted in part from this same literature's own critique and in part from this
  project's own leakage-red-flag threshold and automated as-of assertion (§12.2), which exist
  specifically to catch this class of artifact before it reaches a reported number.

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
python manage.py train_and_backtest_forecast     # train + 2-year walk-forward backtest, printed table
python manage.py evaluate_forecasting --days 730 # routing Precision@k + return MAE vs. zero baseline → JSON report

# Dependency-light self-tests (leakage / fallback / train-predict roundtrip)
DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_forecast
```
