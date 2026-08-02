"""Plain-English driver summaries for forecasts — the one place in the product
that explains a market signal in a sentence instead of only a number.

Two-step, same split as the rest of the pipeline: ranking the driving events is
plain math (mirrors ui/src/lib/pressure.ts's decay-weighted contribution score,
so the UI's own "why moving" numbers and this rationale agree); only turning
that ranked list into a sentence touches the LLM, and only once per symbol per
forecast generation cycle (low volume — LLM_ROUTES['topics'] is the right
shape of route for this, same as topic enrichment).
"""

import logging
import math
from datetime import datetime, timedelta, timezone as dt_timezone

logger = logging.getLogger(__name__)

DECAY_DAYS = 3.0  # matches ui/src/lib/pressure.ts's DECAY_DAYS


def top_events_for_symbol(
    symbol: str, as_of: datetime, window_days: int = 7, top_n: int = 3,
) -> list[dict]:
    """Recent events routed to *symbol*, ranked by decayed |weight| (newest and
    strongest first). Pure query + ranking, no LLM — safe to call and test on
    its own."""
    from core.models import Event

    start = as_of - timedelta(days=window_days)
    rows = Event.objects.filter(
        latest_article_at__gte=start, latest_article_at__lte=as_of,
    ).values('title', 'location_name', 'category', 'latest_article_at', 'affected_indicators')

    scored = []
    for row in rows:
        weight = 0.0
        for ind in (row['affected_indicators'] or []):
            if ind.get('symbol') == symbol:
                try:
                    weight = float(ind.get('weight') or 0.0)
                except (TypeError, ValueError):
                    weight = 0.0
                break
        if weight == 0.0:
            continue
        latest = row['latest_article_at']
        if latest.tzinfo is None:
            latest = latest.replace(tzinfo=dt_timezone.utc)
        age_days = max(0.0, (as_of - latest).total_seconds() / 86400)
        decayed = weight * math.exp(-age_days / DECAY_DAYS)
        scored.append({
            'title': row['title'],
            'location_name': row['location_name'],
            'category': row['category'],
            'weight': weight,
            'decayed': decayed,
        })

    scored.sort(key=lambda e: abs(e['decayed']), reverse=True)
    return scored[:top_n]


def top_movers_today(as_of: datetime, top_n: int = 5) -> list[dict]:
    """Across today's already-generated 1-day forecasts, the symbols with the
    largest predicted move, each carrying the rationale sentence already
    written for it — no new LLM calls, this only reads what run_forecast_task
    produced earlier the same day."""
    from core.models import Forecast

    start = as_of - timedelta(days=1)
    rows = (
        Forecast.objects
        .filter(horizon_days=1, generated_at__gte=start, generated_at__lte=as_of)
        .order_by('symbol', '-generated_at')
    )

    latest_by_symbol: dict[str, Forecast] = {}
    for row in rows:
        if row.symbol not in latest_by_symbol:
            latest_by_symbol[row.symbol] = row

    movers = []
    for symbol, row in latest_by_symbol.items():
        top_events = top_events_for_symbol(symbol, as_of, top_n=3)
        rationale = row.rationale or _fallback_sentence(row.direction, top_events)
        movers.append({
            'symbol': symbol,
            'predicted_change_pct': row.predicted_change_pct,
            'direction': row.direction,
            'rationale': rationale,
            'top_events': top_events,
        })

    movers.sort(key=lambda m: abs(m['predicted_change_pct']), reverse=True)
    return movers[:top_n]


def _fallback_sentence(direction: str, top_events: list[dict]) -> str:
    if not top_events:
        return 'No clearly linked news event in the past week — this forecast is driven by price history alone.'
    lead = top_events[0]
    where = f' in {lead["location_name"]}' if lead.get('location_name') else ''
    verb = 'pushing up' if lead['weight'] >= 0 else 'weighing on'
    return f'Largely driven by "{lead["title"]}"{where}, currently {verb} the {direction} case.'


def generate_rationale(
    symbol: str, direction: str, predicted_change_pct: float, top_events: list[dict],
) -> str:
    """One or two plain-English sentences citing the top driving events, framed
    as a hypothesis, not certainty. Falls back to a templated sentence built
    directly from the top event on any LLM failure — this must never block or
    blank out the forecast it's attached to."""
    if not top_events:
        return _fallback_sentence(direction, top_events)

    from services.llm import get_llm_service, strip_code_fences, LLMError

    events_text = '\n'.join(
        f'- {e["title"]}'
        + (f' ({e["location_name"]})' if e.get('location_name') else '')
        + f' — routed weight {e["weight"]:+.2f}'
        for e in top_events[:2]
    )
    prompt = (
        f'Symbol: {symbol}. Model forecast: {direction}, {predicted_change_pct:+.2f}%.\n'
        f'Top routed news events (past week, decay-weighted):\n{events_text}\n\n'
        'Write exactly 1-2 sentences in plain English explaining what is likely driving this '
        'forecast, naming the event(s) above. Frame it as a hypothesis ("likely driven by...", '
        'not "this will happen"). No preamble, no markdown, just the sentence(s).'
    )

    try:
        llm = get_llm_service('topics')
        raw = llm.chat([
            {'role': 'system', 'content': 'Financial explainer for a general audience. Plain English, concise, no jargon.'},
            {'role': 'user', 'content': prompt},
        ])
        text = strip_code_fences(raw).strip().strip('"')
        if not text:
            raise LLMError('empty rationale response')
        return text
    except Exception as exc:  # noqa: BLE001 — never let a rationale failure block the forecast
        logger.warning('[forecast] rationale generation failed for %s: %s', symbol, exc)
        return _fallback_sentence(direction, top_events)
