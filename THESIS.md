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

**Independent replication, separate environment (2026-07-30, same day).** As a robustness
check independent of the primary dev/prod database above, the same 3-arm backtest was
re-run against a **freshly provisioned, separate local Mongo instance**, populated *only*
via the public read API (`manage.py sync_forecast_data --source api`, never the internal
pipeline or a copy of the production database) for the June 2023–present window, with a
full re-sync of routed events (37,961 events — 81% more than an earlier, smaller local
sync of the same environment). This intentionally trades sample size for provenance
independence: at the default 2-year backtest window the June-2023-onward price history
caps `n` at 426-445 per pair — smaller than the 1235-1281 table above, so this result does
**not** supersede it — but the two use disjoint infrastructure (separate database,
separate data-fetch path, same day) end to end.

| Symbol | Horizon | N | Naive acc. | Price-only acc. | Events acc. | Δ acc. (p) |
| ------ | ------- | --- | ---------- | ---------------- | ----------- | ---------- |
| EURUSD=X | 1d | 445 | 53.3% | 52.8% | 53.7% | +0.009 (p=0.767) |
| EURUSD=X | 5d | 445 | 47.9% | 48.1% | 49.9% | +0.018 (p=0.531) |
| GC=F     | 1d | 432 | 56.3% | 53.9% | 55.8% | +0.019 (p=0.357) |
| GC=F     | 5d | 432 | 59.7% | 57.4% | 59.3% | +0.019 (p=0.156) |
| CL=F     | 1d | 432 | 52.3% | 50.5% | 52.1% | +0.016 (p=0.572) |
| CL=F     | 5d | 432 | 46.3% | 47.0% | 48.4% | +0.014 (p=0.573) |
| SPY      | 1d | 426 | 56.1% | 54.9% | 55.2% | +0.002 (p=0.944) |
| SPY      | 5d | 426 | 60.3% | 60.3% | 58.9% | -0.014 (p=0.174) |

**Same conclusion, independently sourced.** All 8 deltas remain non-significant (p range
0.156-0.944); the sign pattern is consistent with noise around zero rather than a
consistent edge (7 of 8 deltas positive but small, one negative, none surviving a
bootstrap test). Combined with the properly-powered result above, the null is not an
artifact of one particular database, one particular event-sync path, or a stale local
copy — resyncing substantially more event data (81% more routed events) into an
independently-provisioned environment reproduced the same finding rather than
overturning it. Per-model benchmark/provenance metadata (hyperparameters, held-out
validation accuracy/ROC-AUC/MAE, training timestamp, library versions) is now persisted
as a JSON sidecar next to every trained `.joblib` artifact
(`services/forecasting/model.py::SymbolForecastModel._write_metadata`), so any future
replication can be checked against exactly what a given artifact was trained on and how
it scored, without re-running a full backtest.

**Second retrain, wider sync request, same environment shape (2026-07-31).** As a further
check, the panel was retrained and re-backtested from scratch via the same provenance-independent
path — `manage.py sync_forecast_data --source api`, again into a fresh, separate local Mongo,
never a copy of production — this time requesting the full Jan 2023–present window (1,307 days)
rather than June 2023–present. `train_and_backtest_forecast` (2-year walk-forward, `step_days=30`)
now prints paired-bootstrap p-values directly per pair, rather than needing a separate script:

| Symbol | Horizon | N | Naive acc. | Price-only acc. | Events acc. | Δ acc. (p) |
| ------ | ------- | --- | ---------- | ---------------- | ----------- | ---------- |
| EURUSD=X | 1d | 445 | 53.3% | 52.8% | 51.5% | -0.0135 (p=0.672) |
| EURUSD=X | 5d | 445 | 47.9% | 48.1% | 47.0% | -0.0112 (p=0.709) |
| GC=F     | 1d | 432 | 56.3% | 53.9% | 55.8% | +0.0185 (p=0.362) |
| GC=F     | 5d | 432 | 59.7% | 57.4% | 59.3% | +0.0185 (p=0.224) |
| CL=F     | 1d | 432 | 52.3% | 50.5% | 48.6% | -0.0185 (p=0.537) |
| CL=F     | 5d | 432 | 46.3% | 47.0% | 45.6% | -0.0139 (p=0.509) |
| SPY      | 1d | 426 | 56.1% | 54.9% | 56.3% | +0.0141 (p=0.432) |
| SPY      | 5d | 426 | 60.3% | 60.3% | 59.4% | -0.0094 (p=0.264) |

**N is identical to the 2026-07-30 replication run above (445/432/432/426) despite the wider sync
request.** This is expected, not a defect: the public API's price-bar endpoint returns each
symbol's full available OHLC history regardless of the `--days` window requested — all four
panel symbols' history already starts 2021-06-24/25/28, before either sync's requested start —
and the walk-forward backtest's 2-year window is clipped against that same price-history floor
either way. Widening the *event* sync window doesn't widen the *price* window a walk-forward
origin can draw from; only a wider price backfill (`backfill_prices --years N`, the same fix that
resolved the earlier 1160-day-training-window clipping incident above) would grow `N` further.

All 8 deltas remain non-significant (p range 0.224-0.709), and the per-arm ROC-AUC figures in the
underlying JSON reports (`capstone/results/backtest_*_20260731.json`) sit within or below the
[0.47, 0.53] chance band for every pair. Same conclusion as the 2026-07-30 replication and the
properly-powered 5-year table above, now from a second independently-retrained run with directly
reported significance rather than a manually-run bootstrap script. Full write-up:
`capstone/results/2026-07-31-retrain.md`.

**Testing the "easy wins" from comparable-project research (2026-07-31, same day).**
A literature comparison against industry/academic news-driven forecasting work
(RavenPack's rolling sentiment-momentum signal, GDELT-literature findings that
geopolitical-risk commodities show effects over weeks rather than 1-5 days)
suggested three concrete, low-effort changes worth testing against this project's
own null result before concluding further tuning isn't worthwhile: (1) a **rolling
sentiment-momentum feature** — `news_sent_mom_finbert`/`news_sent_mom_vader` (3-day
mean minus a 14-day baseline mean, not a flat window mean) and
`news_intensity_weighted_sent` (an intensity-weighted sentiment *sum*, distinguishing
a few high-intensity events from many low-intensity ones) — added to
`services/forecasting/features.py`, purely additive to the existing event features,
no new database fields; (2) a **much deeper price backfill** (`yfinance` was missing
from the local venv, silently yielding 0 new bars on first attempt — once installed,
`backfill_prices --years 10 --full` pushed the usable backtest window back to
2018-03-30 from 2024-10-26, roughly **tripling `N`**); (3) **longer horizons (10d,
20d) on the geopolitical-risk commodities** (GC=F, CL=F).

Testing (2) also surfaced a genuine CLI bug: `train_and_backtest_forecast`'s
`--horizon` flag correctly scoped model *training* but was never forwarded to
`run_backtest()` for the *backtest* half of the same command — so requesting
`--horizon 10 --horizon 20` silently backtested at the default `[1, 5]` instead,
confirmed when the first long-horizon run's log printed `h1d`/`h5d` lines
numerically identical to the primary run's GC=F row. Fixed by threading `horizons`
through `Command.backtest()`/`handle()`
(`api/core/management/commands/train_and_backtest_forecast.py`) — a real,
previously-silent correctness bug for anyone who'd used `--horizon` before this fix.

*Primary rerun, same h1/h5 horizons, new features + tripled N:*

| Symbol | Horizon | N | Naive acc. | Price-only acc. | Events acc. | Δ acc. (p) |
| ------ | ------- | --- | ---------- | ---------------- | ----------- | ---------- |
| EURUSD=X | 1d | 1281 | 49.2% | 51.3% | 49.7% | -0.0156 (p=0.242) |
| EURUSD=X | 5d | 1281 | 50.2% | 47.9% | 48.8% | +0.0086 (p=0.417) |
| GC=F     | 1d | 1238 | 54.8% | 53.9% | 53.9% | +0.0000 (p=0.997) |
| GC=F     | 5d | 1238 | 57.1% | 52.9% | 54.5% | +0.0162 (p=0.068) |
| CL=F     | 1d | 1238 | 52.3% | 51.2% | 51.1% | -0.0016 (p=0.889) |
| CL=F     | 5d | 1238 | 51.4% | 51.7% | 51.4% | -0.0032 (p=0.749) |
| SPY      | 1d | 1236 | 54.1% | 54.1% | 53.1% | -0.0105 (p=0.217) |
| SPY      | 5d | 1236 | 59.1% | 56.9% | 57.0% | +0.0016 (p=0.812) |

*GC=F/CL=F at 10d/20d horizons:*

| Symbol | Horizon | N | Naive acc. | Price-only acc. | Events acc. | Δ acc. (p) |
| ------ | ------- | --- | ---------- | ---------------- | ----------- | ---------- |
| GC=F | 10d | 1237 | 55.9% | 54.2% | 52.6% | -0.0154 (p=0.184) |
| GC=F | 20d | 1237 | 60.6% | 61.0% | 61.5% | +0.0049 (p=0.345) |
| CL=F | 10d | 1237 | 50.1% | 55.4% | 55.4% | +0.0000 (p=0.987) |
| CL=F | 20d | 1237 | 51.1% | 52.7% | 50.4% | **-0.0226 (p=0.015)** |

**None of the three "easy wins" moved the honest result.** N nearly tripled across
every pair yet the null held — GC=F 5d is the closest to significant of all 12 pairs
tested this session (p=0.068) but still non-significant, and consistent in direction
with the smaller-N runs above rather than a new finding. The one nominally
significant cell across all 12 pairs — **CL=F 20d, p=0.015** — is a *negative*
result (events arm performs worse than price-only, not better), and does not survive
correction: with 12 independent pair-tests run this session, ~0.6 false positives
are expected from chance alone at α=0.05, and a Bonferroni-corrected threshold for 12
comparisons (α≈0.0042) does not clear this p-value. This is the same statistical
shape already documented above for the primary 5-year table's one nominally
significant cell (SPY 1d ROC-AUC) — a rate of ~1-in-N spurious hits fully consistent
with running N independent significance tests, not a discovery. Full write-up,
including the venv/backfill/CLI-bug details: `capstone/results/2026-07-31-easy-wins.md`.

*(Per-fold breakdown and the reliability curve are available in the JSON report; a condensed
table belongs here for the final manuscript.)*

**Fourth replication, full wipe + fresh production resync (2026-08-01/08-02).** As the
strongest provenance check yet, the local `Event`/`PriceBar` collections were wiped
entirely (not just re-synced on top of existing data) and rebuilt from scratch via
`https://eventhorizonai.dev/api` (44,419 events, Oct 2022-Aug 2026) plus a full 10-year
price/macro backfill. The training-window grid above (4 symbols × 2 horizons × 7 window
definitions) was rerun in full: 39 of 40 combos non-significant; the one nominal hit
(EURUSD=X 5d, last-180-day window, Δacc=+0.034, p=0.007) does not survive Bonferroni
correction for 40 comparisons (threshold ≈0.00125).

The 2-year walk-forward backtest was also rerun on the freshly-retrained models:

| Symbol | Horizon | N | Naive acc. | Price-only acc. | Events acc. | Δ acc. (p) |
| ------ | ------- | --- | ---------- | ---------------- | ----------- | ---------- |
| EURUSD=X | 1d | 510 | 54.3% | 52.2% | 50.4% | -0.0176 (p=0.428) |
| EURUSD=X | 5d | 510 | 47.5% | 50.2% | 43.5% | **-0.0667 (p=0.006)** |
| GC=F     | 1d | 495 | 57.4% | 54.1% | 55.0% | +0.0081 (p=0.657) |
| GC=F     | 5d | 495 | 62.2% | 59.2% | 57.4% | -0.0182 (p=0.087) |
| CL=F     | 1d | 495 | 51.9% | 51.5% | 50.7% | -0.0081 (p=0.796) |
| CL=F     | 5d | 495 | 47.3% | 47.3% | 49.5% | +0.0222 (p=0.244) |
| SPY      | 1d | 493 | 56.6% | 52.3% | 55.0% | +0.0264 (p=0.157) |
| SPY      | 5d | 493 | 60.7% | 58.4% | 61.1% | **+0.0264 (p=0.029)** |

Two nominal hits, in opposite directions: **EURUSD=X 5d (p=0.006)** — events *hurt*
this pair, a clean negative finding — and **SPY 5d (p=0.029)** — events modestly help,
the one candidate for a real positive edge here. With 8 comparisons, the Bonferroni
threshold is 0.00625: EURUSD=X 5d sits right at that boundary, SPY 5d does not clear
it. GC=F h1 — the only pair currently enabled in the production events gate
(`services/forecasting/gating.py::events_enabled`, `events_gate.json`) — shows a small
non-significant positive delta here (+0.008, p=0.657), consistent with but not further
reinforcing that gate's existing decision. Same conclusion as every prior replication,
now on the dataset with the strongest provenance guarantee yet (full wipe + fresh
resync, not an incremental sync or previously-cached local data). Full write-up:
`capstone/results/2026-08-02-fresh-resync-reconfirmation.md`.

### 12.3 A validated result: confidence-gated prediction

Everything above measures *unconditional* accuracy — a call on every single day. A follow-up
session (2026-07-31/08-01) tested the alternative that real trading/forecasting systems actually
use: give up coverage for accuracy by only acting when the model's own predicted probability
clears a threshold (a "confidence gate" / selective-prediction, reject-option approach), rather
than forcing a directional call on every day regardless of conviction.

**Methodology.** For each (symbol, horizon, arm), a confidence threshold was *discovered* on the
first third of the walk-forward test predictions, then checked against two disjoint, independent
holdout blocks it never touched (discover on block 1 → validate on block 2; discover on blocks 1+2
→ validate on block 3). A pair only counts as validated if **both** independent checks clear 55%
accuracy — a single lucky split doesn't qualify (an earlier SPY 1-day finding validated on one
70/30 split but failed this stricter two-block re-check, confirming the extra rigor matters).

**Result — 5 of 16 (symbol, horizon, arm) combinations validated**, all "predict up" (no "down"
rule ever validated — consistent with riding each instrument's drift rather than a symmetric
directional edge):

| Symbol | Horizon | Arm | Threshold | Check A acc. (N) | Check B acc. (N) |
| ------ | ------- | --- | --------- | ----------------- | ----------------- |
| GC=F | 1d | events | p≥0.7 | 55.2% (154) | 55.0% (189) |
| GC=F | 5d | price-only | p≥0.7 | 57.6% (177) | 56.8% (250) |
| GC=F | 5d | events | p≥0.7 | 58.0% (181) | 60.5% (268) |
| SPY | 5d | price-only | p≥0.55-0.7 | 61.5% (265) | 61.5% (304) |
| SPY | 5d | events | p≥0.55 | 62.8% (296) | 60.0% (340) |

EURUSD=X and CL=F showed no validated combination at any horizon or arm. Re-confirmed on a
freshly re-synced, deduplicated dataset a day later: 4 of the 5 held steady or improved; GC=F
1d-events specifically thinned from 60.7%/55.8% to 55.2%/55.0% — still passing, but now the
weakest of the five and the first candidate to drop if a future check dips below 55%.

**Retraction, 2026-08-01: GC=F 5d and SPY 5d demoted, not shipped.** The `min_event_weight`
re-validation below was rerun with the model's *real* per-fold hyperparameter tuning (rather
than the fixed-parameter shortcut every check above used, for speed) as a further robustness
pass. Doing so exposed that the discover/validate methodology itself becomes unstable for
**GC=F 5d and SPY 5d specifically** — the "discover" block collapses to 3-34 samples (vs.
124-296 with fixed hyperparameters), too small to trust in either direction. This means the two
entries' thresholds in the table above were derived under fixed hyperparameters and have never
been shown to reflect what the actually-tuned, actually-served model's probability distribution
looks like. **Only GC=F 1d survived this stricter check** (`min_weight=0.3` confirmed under real
tuning: 55.2%/96 and 56.9%/239 across the two checks) and is the sole entry left in the live
`api/forecast_models/confidence_gates.json` artifact as of 2026-08-01 — GC=F 5d and SPY 5d were
removed from it pending a full re-derivation from scratch (not just re-validation of the old
fixed-parameter thresholds), a still-open Phase 3 item. **The table above is retained as a
historical record of the original (weaker) methodology, not a current claim** — treat "5 of 16
validated" as superseded by "1 of 16 confirmed, 2 of 16 pending re-derivation, 13 of 16 no
signal" going forward. Full write-up: `capstone/results/2026-08-01-improvement-plan.md`.

**The `min_event_weight` filter itself did generalize, for the one pair re-checked under real
tuning.** Filtering out low-confidence *routed* events (`min_event_weight` in
`services/forecasting/features.py::_load_events`) before they reach the events arm confirmed
higher numbers for GC=F 1d specifically (`min_weight=0.3`, above) with no degradation anywhere
else tested. This is now wired into production, not just a hypothesis: `services/tasks.py::
train_forecast_model_task` trains via `train_panel(..., router='rules', use_gate=True)`, and
`services/forecasting/gating.py::get_min_event_weight` supplies a per-pair override (currently
just GC=F 1d → 0.3, `forecast_models/min_event_weight_overrides.json`) on top of the global
default (0.1) — every other pair still uses the default until similarly validated.

**Implementation.** `services/forecasting/confidence.py` persists validated `(symbol, horizon) →
threshold` pairs — currently just GC=F 1d, per the retraction above; `SymbolForecastModel.
predict_rows` computes a `validated_signal` boolean — `True` only when a pair has a validated
gate *and* the current prediction clears it, never from the existing default 0.55/0.45
`direction` split alone. Backed by a real schema migration (`core.0032_forecast_validated_signal`)
and exposed via the API serializer, so downstream consumers can distinguish "the model made a
directional call" from "the model made a call this project has actually shown to be
trustworthy" — for GC=F 1d today, with GC=F 5d/SPY 5d pending re-derivation before they can make
the same claim again.

### 12.4 Comparison to published and industry benchmarks

Is 55-65% (confidence-gated, ~15-25% of days) actually good? Context matters — both the academic
literature and real trading systems set the bar much lower than intuition suggests:

| Reference point | Metric | Reported value | Directly comparable? |
| ---------------- | ------ | --------------- | ---------------------- |
| **This project — confidence-gated** | Directional accuracy (GC=F 1d, ~15-25% of days) | 55-57%, validated twice out-of-sample *and* under real per-fold tuning (GC=F 5d/SPY 5d retracted 2026-08-01, see §12.3 — pending re-derivation, not currently shipped) | — |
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

- It replicated on a second, independently re-synced dataset (§12.3), and the one combination
  that *did* weaken under stricter re-checking still passed — nothing collapsed the way the
  earlier same-day-macro-feature leak or the SPY single-split result did.
- It's honestly scoped: a `validated_signal` flag, not a claim that the model is right every day —
  exactly the selective-prediction posture the "good" reference points above actually use.

Reasons it is **not** yet a proven trading edge:
- Only one pair (GC=F 1d) has survived real per-fold tuning; the other four original candidates
  either were never re-checked under real tuning or were retracted once they were (§12.3).
- No transaction costs, slippage, or execution modeling anywhere in this evaluation — real edges
  this size can evaporate entirely once trading frictions are included.
- Test spans a few years of walk-forward folds, not the multi-regime history a genuine edge needs
  to survive before being trusted at scale.
- Even the one surviving pair is thin enough (55.2%/56.9% across its two checks) that a further
  re-check could drop it.

The honest position: ship it as a labeled, auxiliary confidence signal (done, §12.3) — not as a
standalone trading system — and keep re-validating it on fresh data rather than treating this
write-up as the final word.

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
(and their independent same-day replication on separately-sourced data) show the current rules
don't yet clear that bar for any panel pair, motivating the evidence-gate in
`services/forecasting/gating.py` (train the events arm only where it's shown to help — currently
no pair qualifies) as the interim policy while routing itself is revised; incorporating
higher-frequency and alternative data; extending horizons and the indicator panel; re-running the
walk-forward evaluation itself as the backfill corpus keeps growing past the ~5 years used here,
now that both the served model and the evaluation are per-symbol (§9.3) — trying sequence models
is a natural next step once there's enough per-symbol history; and richer event modelling (causal
chains, entity-level resolution). The LLM orchestration layer also invites study as a contribution
in its own right, e.g. cost/quality-aware routing under fluctuating provider availability.

---

## References

*(To be completed in the final manuscript — FinBERT, sentence-transformer, gradient-boosted
trees, calibration, geoparsing, and news-driven prediction literature.)*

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
  project's first-hand experience catching an equivalent leakage bug in its own pipeline (§12.2's
  same-day macro-feature leak, §12.3's SPY single-split artifact).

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
