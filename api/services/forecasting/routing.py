"""Asset routing: map an event → affected market indicators with deterministic weights.

The router is a *first-class, auditable artifact* — its mapping quality bounds every
downstream forecasting metric (plan §2). No LLM is involved: the weight for each
(event, symbol) pair is a deterministic product

    weight = sign(sentiment) × sign(symbol_affinity)
             × |symbol_affinity| × sub_category_affinity × country_risk
             × |asymmetric_sentiment| × intensity

``asymmetric_sentiment`` carries the *direction* of the news (and **amplifies
negative** sentiment — negative news has larger, harder-to-predict impact), but the
final per-symbol direction also depends on the **sign of symbol_affinity**: a symbol
that moves WITH the news (risk asset, e.g. SPY: bad news → down) has positive
affinity, while one that moves AGAINST it (the VIX fear gauge, gold and other safe
havens, supply-shock commodities on conflict) has negative affinity, so the same
negative event pushes equities down but gold/oil/VIX up. |symbol_affinity| is the
strength of the move.

Two entry points:
  * ``route_event_to_symbols(...)``      → list[str]  (symbols only; used internally
    by ``route_event_to_weighted_symbols`` below)
  * ``route_event_to_weighted_symbols(...)`` → list[{'symbol', 'weight'}]  (preferred
    for callers that need per-symbol weights)
"""

import re


def _location_tokens(location: str) -> set[str]:
    return set(re.findall(r'[a-z]+', (location or '').lower()))


def _location_matches(key: str, loc_lower: str, tokens: set[str]) -> bool:
    """Word-boundary match for a location/region key against pre-lowered text and
    its token set. Multi-word keys (``'saudi arabia'``, ``'north korea'``) use
    phrase containment; single-word keys must match a whole token — raw substring
    containment let short keys like ``'us'``/``'uk'`` match inside unrelated words
    (``'us'`` inside ``aUStralia``/``rUSsia``/``belarUS``/``maurItIUS``), silently
    misrouting/mis-weighting events for those countries. Found via the real
    location_name vocabulary of 21,007 synced prod events."""
    return key in loc_lower if ' ' in key else key in tokens


# ── Indicator panel ───────────────────────────────────────────────────────────
# The forecasting target panel is DB-driven (MarketSymbol.is_forecast). Read the
# live panel via get_panel_symbols(); rules intersect their emitted symbols with it
# so the router never emits a non-panel symbol. The empty-table/unreachable fallback
# is services.market_symbols._FALLBACK_PANEL (the single source of truth for the
# seeded default, currently CL=F/GC=F/SPY/EURUSD=X — BTC-USD is is_forecast=False).
def get_panel_symbols() -> list[str]:
    """Live forecasting panel (MarketSymbol.is_forecast). Delegates to
    services.market_symbols.get_panel_symbols (which owns the empty-table fallback)."""
    from services.market_symbols import get_panel_symbols as _gp
    return _gp()

# Topic slug -> affected symbols, matched by SUBSTRING against the real slug, not
# equality. Event.topic_slugs are dynamically discovered per-event descriptive names
# (e.g. 'iran-us-conflict', 'chinaunited-states-trade-war', 'russo-ukrainian-war') —
# never the short fixed codes a dict-equality lookup would need ('iran',
# 'us-china-trade', 'russia-ukraine'). An exact-match version of this table matched
# 0 of 20,185 sampled prod events despite 27% of them carrying a real topic_slugs
# value; every keyword below was chosen by inspecting the actual slug vocabulary.
TOPIC_KEYWORD_TO_SYMBOLS: list[tuple[str, list[str]]] = [
    ('ukrain',      ['NG=F', 'ZW=F', 'CL=F', 'GC=F', '^VIX']),
    ('russ',        ['NG=F', 'ZW=F', 'CL=F', 'GC=F', '^VIX']),  # russia/russian/russo
    ('israel',      ['CL=F', 'GC=F', '^VIX']),
    ('gaza',        ['CL=F', 'GC=F', '^VIX']),
    ('hezbollah',   ['CL=F', 'GC=F', '^VIX']),
    ('iran',        ['CL=F', 'GC=F', '^VIX']),
    ('opec',        ['CL=F']),
    ('fed-rate',    ['^TNX', 'SPY', 'GC=F', 'DX-Y.NYB', 'EURUSD=X']),
    ('federal-reserve', ['^TNX', 'SPY', 'GC=F', 'DX-Y.NYB', 'EURUSD=X']),
    ('interest-rate', ['^TNX', 'SPY', 'GC=F', 'DX-Y.NYB', 'EURUSD=X']),
    ('trade-war',   ['SPY', 'DX-Y.NYB', '^VIX', 'EURUSD=X']),
    ('tariff',      ['SPY', 'DX-Y.NYB', '^VIX', 'EURUSD=X']),
    ('inflation',   ['GC=F', '^TNX', 'DX-Y.NYB', 'EURUSD=X']),
    ('crypto',      ['BTC-USD', 'ETH-USD']),
    ('bitcoin',     ['BTC-USD']),
    ('china',       ['CL=F', 'SPY']),
]

# (category, region_keyword, symbols) — evaluated top-down, region='' matches all.
# VIX/SPY rules added (plan §2 — currently absent from the default set).
CATEGORY_REGION_RULES: list[tuple[str, str, list[str]]] = [
    ('conflict',  'middle east', ['CL=F', 'GC=F', '^VIX']),
    ('conflict',  'russia',      ['NG=F', 'GC=F', '^VIX']),
    ('conflict',  'ukraine',     ['NG=F', 'ZW=F', '^VIX']),
    ('conflict',  'iran',        ['CL=F', 'GC=F', '^VIX']),
    ('conflict',  'israel',      ['CL=F', 'GC=F', '^VIX']),
    ('conflict',  '',            ['GC=F', '^VIX', 'CL=F']),
    ('disaster',  'gulf',        ['CL=F']),
    ('disaster',  '',            ['GC=F']),
    # EURUSD=X added alongside DX-Y.NYB (2026-07-26, forecasting-improvement plan) —
    # it's the only panel symbol (services/market_symbols.py) that had zero routing
    # rules anywhere, so every training row for it had constant-zero event features.
    # Routed as the inverse of DX-Y.NYB (weaker dollar -> higher EUR/USD) via
    # SYMBOL_AFFINITY below, not given its own weight here.
    ('economic',  '',            ['SPY', 'GC=F', '^TNX', 'DX-Y.NYB', 'EURUSD=X']),
    ('political', 'us',          ['SPY', 'DX-Y.NYB', '^VIX', 'EURUSD=X']),
    ('political', '',            ['GC=F', 'SPY', '^VIX', 'EURUSD=X']),
    ('health',    '',            ['^VIX', 'SPY']),
]

# (category, sub_category, symbols) — checked BEFORE CATEGORY_REGION_RULES, and
# suppresses the generic '' region fallback for that category if matched (see
# route_event_to_symbols). Added because 'economic' has exactly one rule (region='')
# that therefore fires identically for EVERY economic event regardless of what the
# story is actually about (monetary policy vs. an energy-supply story vs. a jobs
# report), and 'political' similarly collapses to the same 2-3 symbols for any
# non-US political event — this mechanically caps routing Precision@k near a fixed
# base rate no matter how good the weight formula gets, since the SET of nominated
# symbols never varies within a category. Only covers categories/sub-categories
# where the current blanket default is genuinely uninformative; anything not listed
# here falls through to the unchanged region/default behavior.
CATEGORY_SUBCAT_RULES: list[tuple[str, str, list[str]]] = [
    ('economic', 'energy',          ['CL=F', 'GC=F']),
    ('economic', 'monetary-policy', ['SPY', 'GC=F', 'EURUSD=X']),
    ('economic', 'monetary_policy', ['SPY', 'GC=F', 'EURUSD=X']),
    ('economic', 'inflation',       ['GC=F', 'EURUSD=X']),
    ('economic', 'trade',           ['SPY', 'EURUSD=X']),
    ('economic', 'tariffs',         ['SPY', 'EURUSD=X']),
    ('economic', 'trade/tariffs',   ['SPY', 'EURUSD=X']),
    ('economic', 'markets',         ['SPY']),
    ('economic', 'sanctions',       ['EURUSD=X', 'GC=F']),
    ('economic', 'sanction',        ['EURUSD=X', 'GC=F']),
    ('political', 'election',           ['SPY', 'EURUSD=X']),
    ('political', 'coup',               ['GC=F']),
    ('political', 'leadership-change',  ['GC=F', 'EURUSD=X']),
    ('political', 'leadership_change',  ['GC=F', 'EURUSD=X']),
    ('political', 'diplomacy',          ['EURUSD=X']),
]

# fallback if no rules match
CATEGORY_DEFAULTS: dict[str, list[str]] = {
    'conflict':  ['GC=F', 'CL=F', '^VIX'],
    'economic':  ['SPY', 'GC=F', '^TNX', 'EURUSD=X'],
    'political': ['GC=F', 'SPY', 'EURUSD=X'],
    'disaster':  ['GC=F'],
    'health':    ['^VIX', 'SPY'],
    'general':   [],
    # legacy flat categories — still routed for backward compatibility with old data
    'protest':   ['GC=F'],
    'crime':     [],
}

# ── Sub-category affinity (plan two-level taxonomy) ───────────────────────────
# Multiplier in [0, 1] capturing how market-moving a sub-category is. Sub-categories
# absent here default to 0.6.
SUB_CATEGORY_AFFINITY: dict[str, float] = {
    # conflict
    'war': 1.0, 'airstrike': 0.9, 'strike': 0.9, 'insurgency': 0.6,
    'terrorism': 0.8, 'border-clash': 0.7, 'border_clash': 0.7,
    'ground_offensive': 0.9, 'naval': 0.8, 'siege': 0.7, 'casualties': 0.7,
    'ceasefire': 0.8,
    # disaster
    'earthquake': 0.7, 'flood': 0.5, 'storm': 0.6, 'wildfire': 0.5,
    'industrial-accident': 0.7, 'industrial_accident': 0.7, 'explosion': 0.7,
    'epidemic': 0.6,
    # economic
    'monetary-policy': 1.0, 'monetary_policy': 1.0, 'energy': 0.9,
    'trade': 0.8, 'tariffs': 0.8, 'trade/tariffs': 0.8, 'labor': 0.6,
    'markets': 0.9, 'sanctions': 0.8, 'sanction': 0.8, 'inflation': 0.9,
    'fiscal': 0.7, 'supply_chain': 0.7,
    # political
    'election': 0.7, 'legislation': 0.6, 'diplomacy': 0.6,
    'leadership-change': 0.8, 'leadership_change': 0.8, 'coup': 0.9,
    'protest-policy': 0.5,
    # health
    'outbreak': 0.7, 'pandemic': 0.9, 'healthcare-system': 0.4,
}

# ── Symbol affinity per top-level category ────────────────────────────────────
# SIGNED. The sign encodes DIRECTION relative to the news sentiment; the magnitude
# encodes STRENGTH.
#   positive → "risk asset", moves WITH sentiment (bad news → the symbol falls):
#              equities (SPY), yields/dollar on economic news, crypto.
#   negative → moves AGAINST sentiment (bad news → the symbol rises): the ^VIX fear
#              gauge (inverse in every category), gold and other safe havens, and
#              supply-shock commodities (oil/gas/wheat) on conflict/disaster where
#              the *threat itself* lifts the price.
# So a single negative conflict event correctly pushes SPY down but GC=F/CL=F/^VIX
# up — see route_event_to_weighted_symbols. Tuned to the well-documented crisis
# co-movements (geopolitical risk-off: equities↓, gold↑, oil↑, VIX↑).
SYMBOL_AFFINITY: dict[tuple[str, str], float] = {
    # conflict — havens & supply-shock commodities RISE on (negative) conflict news
    ('conflict', 'GC=F'): -0.8, ('conflict', 'CL=F'): -0.9, ('conflict', 'NG=F'): -0.8,
    ('conflict', 'ZW=F'): -0.7, ('conflict', '^VIX'): -0.9, ('conflict', 'SPY'): 0.6,
    # economic — risk assets move WITH sentiment; VIX inverse; gold a mild haven
    ('economic', 'SPY'): 0.9, ('economic', 'GC=F'): -0.4, ('economic', '^TNX'): 0.9,
    ('economic', 'DX-Y.NYB'): 0.8, ('economic', '^VIX'): -0.6,
    # EURUSD=X inverse of DX-Y.NYB in the same category (weaker dollar -> higher
    # EUR/USD), damped since the relationship is indirect rather than definitional.
    ('economic', 'EURUSD=X'): -0.7,
    # political — gold & VIX inverse (haven / fear); equities & dollar with sentiment
    ('political', 'GC=F'): -0.6, ('political', 'SPY'): 0.7, ('political', '^VIX'): -0.7,
    ('political', 'DX-Y.NYB'): 0.6, ('political', 'EURUSD=X'): -0.5,
    # disaster — commodity supply disruption & haven bid lift these
    ('disaster', 'GC=F'): -0.5, ('disaster', 'CL=F'): -0.5,
    # health — VIX inverse (fear), equities with sentiment
    ('health', '^VIX'): -0.6, ('health', 'SPY'): 0.5,
}
# Unknown (category, symbol) pairs default to a risk-asset that moves WITH sentiment.
_DEFAULT_SYMBOL_AFFINITY = 0.6

# ── Calibrated affinity overrides ─────────────────────────────────────────────
# services/forecasting/routing_calibration.py fits SYMBOL_AFFINITY-shaped values
# from realized returns and writes them here; this only *overrides* pairs it has
# evidence for, so a fresh checkout with no calibration artifact behaves exactly
# like the hardcoded SYMBOL_AFFINITY table above (fail-open, same idiom as
# services/market_symbols.py's DB-value-with-hardcoded-fallback accessors).
_calibrated_affinity_cache: dict[tuple[str, str], float] | None = None


def clear_calibrated_affinity_cache() -> None:
    global _calibrated_affinity_cache
    _calibrated_affinity_cache = None


def _load_calibrated_affinity() -> dict[tuple[str, str], float]:
    global _calibrated_affinity_cache
    if _calibrated_affinity_cache is not None:
        return _calibrated_affinity_cache
    try:
        import json
        import os

        from django.conf import settings

        path = os.path.join(settings.FORECAST_MODEL_DIR, 'routing_weights.json')
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
        _calibrated_affinity_cache = {
            (row['category'], row['symbol']): row['affinity'] for row in data.get('weights', [])
        }
    except Exception:  # noqa: BLE001 — no artifact yet, or unreadable: fall back cleanly
        _calibrated_affinity_cache = {}
    return _calibrated_affinity_cache


# Same fail-open idiom as _load_calibrated_affinity above, extended to the two
# other hand-guessed factors in the weight formula (routing_calibration.py fits
# all three the same way — one-variable OLS + empirical-Bayes shrinkage — see
# calibrate_sub_category_affinity/calibrate_country_risk there).
_calibrated_subcat_cache: dict[str, float] | None = None
_calibrated_country_risk_cache: dict[str, float] | None = None


def clear_calibrated_subcat_cache() -> None:
    global _calibrated_subcat_cache
    _calibrated_subcat_cache = None


def clear_calibrated_country_risk_cache() -> None:
    global _calibrated_country_risk_cache
    _calibrated_country_risk_cache = None


def _load_calibrated_weights_file() -> dict:
    import json
    import os

    from django.conf import settings

    path = os.path.join(settings.FORECAST_MODEL_DIR, 'routing_weights.json')
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def _load_calibrated_subcat() -> dict[str, float]:
    global _calibrated_subcat_cache
    if _calibrated_subcat_cache is not None:
        return _calibrated_subcat_cache
    try:
        data = _load_calibrated_weights_file()
        _calibrated_subcat_cache = {
            row['sub_category']: row['affinity'] for row in data.get('sub_category_weights', [])
        }
    except Exception:  # noqa: BLE001 — no artifact yet, or unreadable: fall back cleanly
        _calibrated_subcat_cache = {}
    return _calibrated_subcat_cache


def _load_calibrated_country_risk() -> dict[str, float]:
    global _calibrated_country_risk_cache
    if _calibrated_country_risk_cache is not None:
        return _calibrated_country_risk_cache
    try:
        data = _load_calibrated_weights_file()
        _calibrated_country_risk_cache = {
            row['country']: row['risk'] for row in data.get('country_risk_weights', [])
        }
    except Exception:  # noqa: BLE001 — no artifact yet, or unreadable: fall back cleanly
        _calibrated_country_risk_cache = {}
    return _calibrated_country_risk_cache


# ── Country risk weight ───────────────────────────────────────────────────────
# "Important" / systemically-relevant countries amplify market impact.
#
# Coverage check against 21,007 real synced prod events (2026-07): 52.8% of
# location_name values fell to the 0.5 default, including major economies (France,
# Canada, Italy, Brazil, South Korea) and panel-relevant oil/conflict states (Iraq,
# Syria, Yemen, Nigeria) that clearly deserve differentiation from a generic location.
# Expanded below with G20 economies and states directly relevant to the CL=F/GC=F
# panel (major oil/gas producers, active conflict zones near shipping chokepoints).
COUNTRY_RISK: dict[str, float] = {
    'united states': 1.0, 'usa': 1.0, 'us': 1.0,
    'china': 0.95, 'russia': 0.9, 'ukraine': 0.85, 'iran': 0.85,
    'israel': 0.8, 'saudi arabia': 0.8, 'european union': 0.85,
    'germany': 0.75, 'united kingdom': 0.7, 'uk': 0.7, 'japan': 0.75,
    'india': 0.7, 'taiwan': 0.8, 'north korea': 0.7,
    # G20 economies not previously covered
    'france': 0.8, 'canada': 0.7, 'italy': 0.65, 'south korea': 0.7,
    'brazil': 0.6, 'mexico': 0.6, 'turkey': 0.6, 'indonesia': 0.55,
    'australia': 0.65, 'south africa': 0.55, 'argentina': 0.5,
    # major oil/gas producers relevant to the CL=F/GC=F panel
    'iraq': 0.7, 'nigeria': 0.6, 'venezuela': 0.55, 'qatar': 0.6, 'malaysia': 0.55,
    # active conflict zones / shipping chokepoints (conflict/disaster category signal)
    'syria': 0.65, 'yemen': 0.6, 'lebanon': 0.6, 'gaza': 0.65, 'palestine': 0.65,
    'sudan': 0.55, 'poland': 0.55, 'egypt': 0.6,
    # financial/shipping hubs
    'singapore': 0.55, 'hong kong': 0.6,
}
_DEFAULT_COUNTRY_RISK = 0.5


def _matched_country_key(location: str) -> str | None:
    """Which COUNTRY_RISK key ``_country_risk`` would pick for ``location``, or
    None if only the default applies — used both by ``_country_risk`` (to check
    the calibrated override for that specific key) and by
    ``routing_calibration.calibrate_country_risk`` (to group events by the same
    key the served router actually resolves to, not a re-derived location string)."""
    loc = (location or '').lower()
    tokens = _location_tokens(location)
    best_key, best_risk = None, _DEFAULT_COUNTRY_RISK
    for country, risk in COUNTRY_RISK.items():
        if _location_matches(country, loc, tokens) and risk > best_risk:
            best_key, best_risk = country, risk
    return best_key


def _country_risk(location: str) -> float:
    """Highest matching country's risk weight, or the default if none matches —
    see ``_location_matches`` for the word-boundary matching this relies on.
    Calibrated overrides (see _matched_country_key) win over the hardcoded
    COUNTRY_RISK constant for that key, same fail-open idiom as symbol_affinity."""
    key = _matched_country_key(location)
    if key is None:
        return _DEFAULT_COUNTRY_RISK
    calibrated = _load_calibrated_country_risk()
    return calibrated.get(key, COUNTRY_RISK[key])


# Categories that are risk-off by nature. A *positive* sentiment reading on a
# conflict/disaster story is usually the sentiment model misreading escalation
# or aid/deal/production vocabulary as good news (measured live: "discusses
# weapons production" +0.62, "conflict beyond borders if Trump delivers threats"
# +0.22), not a genuine de-escalation. Damping the positive tail makes that
# likely-wrong risk-ON read a *smaller* bet without flipping direction — a real
# ceasefire still points the right way (havens down), just with less magnitude —
# while negative readings pass through unchanged (a war/disaster IS risk-off).
# Mirrors asymmetric_sentiment's own "amplify negative, floor positive" stance.
_RISK_OFF_CATEGORIES = frozenset({'conflict', 'disaster'})
_RISK_OFF_POSITIVE_DAMP = 0.5


def _category_adjusted_sentiment(category: str, sentiment: float | None) -> float | None:
    """Damp a positive sentiment on an inherently risk-off category; leave
    negatives and other categories untouched. See _RISK_OFF_CATEGORIES."""
    if sentiment is not None and sentiment > 0 and category in _RISK_OFF_CATEGORIES:
        return sentiment * _RISK_OFF_POSITIVE_DAMP
    return sentiment


def select_route_sentiment(avg_finbert: float | None, avg_sentiment: float | None) -> float | None:
    """Pick the sentiment that feeds routing: financial (FinBERT) if present, else
    general (VADER). Single source of truth so every routing call site agrees.

    Uses ``is not None`` — a genuine neutral 0.0 FinBERT reading must NOT fall
    through to the general sentiment (``avg_finbert or avg_sentiment`` would).
    """
    return avg_finbert if avg_finbert is not None else avg_sentiment


def asymmetric_sentiment(sentiment: float | None) -> float:
    """Signed sentiment multiplier with negative amplification.

    Returns a value in roughly [-1.5, 1.0]. Magnitude is what feeds the weight;
    the sign is preserved so downstream consumers know directionality. Negative
    sentiment is amplified by 1.5× (negative news has outsized market impact).
    A missing/neutral sentiment maps to a small positive baseline (0.5) so events
    are never zeroed out purely for lacking a sentiment score.
    """
    if sentiment is None:
        return 0.5
    if sentiment < 0:
        return max(-1.5, sentiment * 1.5)
    return max(0.3, sentiment)


def route_event_to_weighted_symbols(
    category: str,
    location: str,
    topic_slugs: list[str],
    sub_categories: list[str] | None = None,
    sentiment: float | None = None,
    intensity: float | None = None,
) -> list[dict]:
    """Return ``[{'symbol': str, 'weight': float}]`` for the affected indicators.

    ``weight`` is the deterministic product described in the module docstring,
    signed by ``asymmetric_sentiment``. Magnitude is clamped to [0, 1] after the
    sentiment sign is applied; the sign is retained. ``intensity`` (the event's
    0–1 severity, e.g. Event.avg_intensity) scales magnitude so a major event
    outweighs a routine one on the same symbol — a neutral event (intensity None)
    is unchanged.
    """
    sub_categories = sub_categories or []
    symbols = route_event_to_symbols(category, location, topic_slugs, sub_categories)
    if not symbols:
        return []
    # Best sub-category affinity among those present on the event (else neutral 0.6).
    # Calibrated override (see _load_calibrated_subcat) wins over the hardcoded
    # SUB_CATEGORY_AFFINITY constant for that sub-category, same idiom as symbol_affinity.
    calibrated_subcat = _load_calibrated_subcat()
    sub_affinity = max(
        (calibrated_subcat.get(sc, SUB_CATEGORY_AFFINITY.get(sc, 0.6)) for sc in sub_categories),
        default=0.6,
    )
    crisk = _country_risk(location)
    sent = asymmetric_sentiment(_category_adjusted_sentiment(category, sentiment))
    sentiment_sign = 1.0 if sent >= 0 else -1.0
    sent_mag = min(abs(sent), 1.0)
    # Severity scaler in [0.6, 1.0]: full weight for a severe event, damped for a
    # routine one; None (unknown) leaves weight unchanged so behavior is stable.
    intensity_factor = 1.0 if intensity is None else 0.6 + 0.4 * max(0.0, min(intensity, 1.0))

    weighted: list[dict] = []
    for sym in symbols:
        calibrated = _load_calibrated_affinity()
        affinity = calibrated.get((category, sym), SYMBOL_AFFINITY.get((category, sym), _DEFAULT_SYMBOL_AFFINITY))
        # Direction is the sentiment sign times the symbol's polarity: a safe
        # haven / fear gauge (negative affinity) inverts, so a negative event
        # lifts it while equities fall. Magnitude uses |affinity|.
        polarity = 1.0 if affinity >= 0 else -1.0
        magnitude = sub_affinity * abs(affinity) * crisk * max(sent_mag, 0.1) * intensity_factor
        magnitude = min(magnitude, 1.0)
        weighted.append({'symbol': sym, 'weight': round(sentiment_sign * polarity * magnitude, 4)})
    return weighted


def route_event_to_symbols(
    category: str,
    location: str,
    topic_slugs: list[str],
    sub_categories: list[str] | None = None,
) -> list[str]:
    """Return a deduplicated list of symbols this event likely affects.

    Emitted symbols are intersected with the live forecasting panel
    (``get_panel_symbols()``) so the router never emits a non-panel symbol.

    ``sub_categories`` (optional, backward-compatible — existing callers that
    don't pass it get the unchanged region/default behavior) checks
    CATEGORY_SUBCAT_RULES first; a match there SUPPRESSES the generic ``''``-region
    CATEGORY_REGION_RULES entry for this category (but not specific-region entries,
    which still apply additively) — see CATEGORY_SUBCAT_RULES' module comment for
    why: without this, 'economic'/'political' nominate the same fixed symbol set
    for every event regardless of what it's actually about.
    """
    symbols: list[str] = []

    for slug in topic_slugs:
        slug_lower = (slug or '').lower()
        for keyword, syms in TOPIC_KEYWORD_TO_SYMBOLS:
            if keyword in slug_lower:
                symbols.extend(syms)

    subcat_matched = False
    for sc in (sub_categories or []):
        for cat, subcat, syms in CATEGORY_SUBCAT_RULES:
            if cat == category and subcat == sc:
                symbols.extend(syms)
                subcat_matched = True

    loc_lower = (location or '').lower()
    loc_tokens = _location_tokens(location)
    for cat, region, syms in CATEGORY_REGION_RULES:
        if cat != category:
            continue
        if not region:
            if subcat_matched:
                continue  # generic catch-all suppressed — a more specific sub-category rule already fired
            symbols.extend(syms)
        elif _location_matches(region, loc_lower, loc_tokens):
            symbols.extend(syms)

    if not symbols:
        symbols.extend(CATEGORY_DEFAULTS.get(category, []))

    panel = set(get_panel_symbols())
    seen: set[str] = set()
    result: list[str] = []
    for s in symbols:
        if s in panel and s not in seen:
            seen.add(s)
            result.append(s)
    return result
