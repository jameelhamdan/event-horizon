"""Sampling + classify/refine logic for ``manage.py eval_pipeline_live``.

Split out of the command module so ``Command`` stays a thin CLI shell (argument
parsing + wiring) over this — a small pipeline in its own right: discover or
fetch a sample of real articles, hydrate their bodies, classify them with the
on-prem annotator, run low-confidence ones through the refine judge, and shape
the result into one report dict. See the command's module docstring for the
full behavioral description (data sources, auth, output format).
"""

import random
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone as dt_tz
from pathlib import Path

from django.core.management.base import CommandError

Log = Callable[[str], None]
_NULL_LOG: Log = lambda _msg: None  # noqa: E731

# One sampled-article report row's full key set, with defaults for an
# unhydrated/empty cell — both sampling paths' unhydrated rows and
# classify_and_refine's annotated rows populate only the subset that differs
# from this shape, via row().
_ROW_DEFAULTS = dict(
    source=None, year=None, month=None, url=None, via=None, title=None,
    body_chars=0, content_lead='', category=None, sub_category=None,
    country=None, city=None, located=False, stage='unhydrated', confidence=0.0,
    intensity=None, summary=None, error=None, refined_by=None,
    prod_category=None, prod_sub_category=None, prod_location=None,
)


def row(**overrides) -> dict:
    """A report row built from ``_ROW_DEFAULTS`` with only the differing fields
    set — avoids hand-repeating the full ~20-key dict shape at every call site."""
    r = dict(_ROW_DEFAULTS)
    r.update(overrides)
    return r


# ── source/window helpers ───────────────────────────────────────────────────

def load_sources(only_codes: list[str] | None):
    """Same source set services.tasks.backfill_history_task dispatches against:
    the synthetic Wikipedia Current Events source (the PRIMARY discovery path
    — is_enabled=False since it's backfill-only, so it must be added
    explicitly) prepended to every enabled RSS source. Built in memory from
    the fixture JSON instead of a Mongo query — everything else downstream
    (strategy dispatch, hydration) is the real production code path."""
    import json

    import core.models as m
    from services.data.wikipedia import WIKIPEDIA_SOURCE_CODE

    fixtures_dir = Path(m.__file__).resolve().parent / 'fixtures'
    rows = []
    for name in ('initial_rss_sources.json', 'additional_sources.json'):
        rows += json.loads((fixtures_dir / name).read_text())

    sources = []
    seen = set()
    if not only_codes or WIKIPEDIA_SOURCE_CODE in only_codes:
        sources.append(m.Source(
            code=WIKIPEDIA_SOURCE_CODE, type=m.SourceType.WEBSITE,
            name='Wikipedia Current Events',
            url='https://en.wikipedia.org/wiki/Portal:Current_events',
            author_slug='wikipedia', is_enabled=False, weight=1.5,
        ))
        seen.add(WIKIPEDIA_SOURCE_CODE)

    for r in rows:
        f = r['fields']
        if f['type'] != m.SourceType.RSS or not f.get('is_enabled', True):
            continue
        if f['code'] in seen:
            continue
        if only_codes and f['code'] not in only_codes:
            continue
        seen.add(f['code'])
        sources.append(m.Source(
            code=f['code'], type=f['type'], name=f['name'], url=f['url'],
            sitemap_url=f.get('sitemap_url', ''), author_slug=f.get('author_slug', ''),
            headers=f.get('headers') or {}, weight=f.get('weight', 1.0),
            is_enabled=True,
        ))
    return sources


def month_starts(start_year: int, end_year: int, months_per_year: int):
    """Skips months that haven't started yet (no articles can exist for them)
    and clamps the current in-progress month's end to now, instead of
    sampling a day that hasn't happened — a real gap when end_year is the
    current year."""
    now = datetime.now(dt_tz.utc)
    out = []
    step = max(1, 12 // months_per_year)
    for year in range(start_year, end_year + 1):
        for month in range(1, 13, step)[:months_per_year]:
            start = datetime(year, month, 1, tzinfo=dt_tz.utc)
            if start >= now:
                continue
            end = datetime(year + 1, 1, 1, tzinfo=dt_tz.utc) if month == 12 else datetime(year, month + 1, 1, tzinfo=dt_tz.utc)
            out.append((start, min(end, now)))
    return out


def day_window(month_start: datetime, month_end: datetime, rng: random.Random):
    """A random calendar day within [month_start, month_end)."""
    span_days = max(1, (month_end - month_start).days)
    day_start = month_start + timedelta(days=rng.randrange(span_days))
    return day_start, day_start + timedelta(days=1)


def via_for_source(source_code: str) -> str:
    from services.data.wayback import supports_wayback
    from services.data.wikipedia import WIKIPEDIA_SOURCE_CODE
    if source_code == WIKIPEDIA_SOURCE_CODE:
        return 'wikipedia'
    return 'wayback' if supports_wayback(source_code) else 'rss-sitemap'


# ── prod-API sampling path ──────────────────────────────────────────────────

def sample_from_prod_api(
    *, api_base_url: str, year: int, month: int, day: int | None,
    source_codes: list[str] | None, limit: int | None, rehydrate: bool,
    delay_seconds: float, log: Log = _NULL_LOG,
):
    """Sample already-ingested articles from the deployed staff-only endpoint
    (GET /api/internal/articles/historical/, see api/views/articles.py) instead
    of re-discovering them from RSS/Wayback/Wikipedia. Returns (docs, meta,
    unhydrated_rows, empty_cells) in the same shape the discovery loop feeds the
    shared classify/report block.

    Auth: HTTP Basic with ARTICLE_API_ADMIN_EMAIL / ARTICLE_API_ADMIN_PASSWORD,
    which live in the gitignored .env.claude at the repo root — export them
    before running (`set -a && . ./.env.claude && set +a`). The account must be
    staff (IsAdminUser); a 403 means it isn't.

    Each returned article carries prod's own stored labels under
    fields['_prod_labels'] so the report can show prod's classification (the
    "before") next to the freshly-computed one. By default the article's stored
    content is reused as-is (no fetching — the whole point of using live data);
    with rehydrate=True each source_url is re-fetched through the current
    services/data/bodies.py extractor (trafilatura) + Wayback fallback, so a
    body/extraction change can be A/B'd against prod's stored content.
    """
    import os

    import requests

    import core.models as m
    from services.data.bodies import fetch_page_with_wayback_fallback

    email = os.environ.get('ARTICLE_API_ADMIN_EMAIL')
    password = os.environ.get('ARTICLE_API_ADMIN_PASSWORD')
    if not (email and password):
        raise CommandError(
            '--from-prod-api needs ARTICLE_API_ADMIN_EMAIL / ARTICLE_API_ADMIN_PASSWORD '
            '(from .env.claude) exported in the environment.'
        )

    url = api_base_url.rstrip('/') + '/api/internal/articles/historical/'
    params = {'year': year, 'month': month, 'limit': limit or 200}
    if day:
        params['day'] = day
    if source_codes:
        params['source'] = source_codes  # requests encodes a list as repeated params
    resp = requests.get(url, params=params, auth=(email, password), timeout=30)
    if resp.status_code == 403:
        raise CommandError(f'403 from {url} — the account is authenticated but not staff (IsAdminUser).')
    resp.raise_for_status()
    articles = resp.json().get('results', [])
    log(f'prod API {url} year={year} month={month}: {len(articles)} article(s)')

    docs, meta, unhydrated_rows, empty_cells = [], [], [], 0
    for a in articles:
        source_code = a.get('source_code') or 'prod'
        published = a.get('published_on') or ''
        try:
            month_start = datetime.fromisoformat(str(published).replace('Z', '+00:00'))
        except ValueError:
            month_start = datetime(year, month, 1, tzinfo=dt_tz.utc)
        prod_labels = {
            'category': a.get('category'), 'sub_category': a.get('sub_category'),
            'location': a.get('location'), 'stage': a.get('stage'), 'refined_by': a.get('refined_by'),
        }
        fields = {'source_url': a.get('source_url'), '_prod_labels': prod_labels}

        title = a.get('title')
        content = a.get('content')
        if rehydrate:
            if delay_seconds > 0:
                time.sleep(delay_seconds)
            page_title, body = fetch_page_with_wayback_fallback(
                a.get('source_url'), source_code, around=month_start,
            )
            if body:
                title, content = (page_title or title), body

        if not content:
            unhydrated_rows.append(row(
                source=source_code, year=month_start.year, month=month_start.month,
                url=a.get('source_url'), via='prod-api', title=title, error='no content',
                prod_category=prod_labels['category'], prod_sub_category=prod_labels['sub_category'],
                prod_location=prod_labels['location'],
            ))
            empty_cells += 1
            continue

        docs.append(m.ArticleDocument(
            id=str(len(docs)), title=title or '', content=content,
            source_code=source_code, published_on='',
        ))
        meta.append((source_code, month_start, fields, 'prod-api'))
    return docs, meta, unhydrated_rows, empty_cells


# ── discovery sampling path ─────────────────────────────────────────────────

def sample_from_discovery(
    *, start_year: int, end_year: int, months_per_year: int,
    source_codes: list[str] | None, seed: int, limit: int | None,
    hydrate_limit: int | None, delay_seconds: float, wiki_delay_seconds: float,
    log: Log = _NULL_LOG,
):
    """Discover + hydrate one real article per (source, sampled day-in-month)
    cell through the exact production strategy-dispatch/hydration code path.
    Returns (sources, cells, docs, meta, rows, empty_cells)."""
    from services.data.bodies import is_junk_page_title
    from services.data.historical import HistoricalBackfillService, _PendingSave
    from services.data.wayback import supports_wayback
    from services.data.wikipedia import WIKIPEDIA_SOURCE_CODE
    import core.models as m

    rng = random.Random(seed)

    sources = load_sources(source_codes)
    if not sources:
        raise CommandError('No matching sources.')

    months = month_starts(start_year, end_year, months_per_year)
    log(f'{len(sources)} source(s) x {len(months)} month(s) = {len(sources) * len(months)} cell(s)')
    log(f"  wikipedia strategy: {WIKIPEDIA_SOURCE_CODE in [s.code for s in sources]}")
    log(f"  wayback-frontpage strategy: {sorted(s.code for s in sources if supports_wayback(s.code))}")

    service = HistoricalBackfillService(sources, top_n=1, fetch_body=False)

    cells = [(source, month_start, month_end) for source in sources for month_start, month_end in months]
    rng.shuffle(cells)
    if limit:
        cells = cells[:limit]
        log(f'  --limit {limit}: sampling {len(cells)} shuffled cell(s) instead of the full grid')

    rows = []
    empty_cells = 0
    docs = []
    meta = []

    for source, month_start, month_end in cells:
        strategy = service._strategies[source.code]
        delay = wiki_delay_seconds if source.code == WIKIPEDIA_SOURCE_CODE else delay_seconds
        if delay > 0:
            time.sleep(delay)
        day_start, day_end = day_window(month_start, month_end, rng)
        try:
            candidates = strategy.fetch_day(day_start, day_end)
        except Exception as exc:  # noqa: BLE001 — a broken source shouldn't abort the whole sample
            log(f'  {source.code} {month_start:%Y-%m}: discovery failed ({exc})')
            empty_cells += 1
            continue
        if not candidates:
            log(f'  {source.code} {month_start:%Y-%m}: no candidates')
            empty_cells += 1
            continue

        entry = dict(rng.choice(candidates))
        pending = _PendingSave(source.code, source.type, entry)
        service._hydrate_bodies([pending], around=day_start, deadline=None)
        title = pending.fields.get('title')
        content = pending.fields.get('content')
        via = via_for_source(source.code)
        if not content or is_junk_page_title(title):
            rows.append(row(
                source=source.code, year=month_start.year, month=month_start.month,
                url=pending.fields.get('source_url'), via=via, title=title,
                error='body fetch failed (live + wayback)',
            ))
            empty_cells += 1
            log(f'  {source.code} {month_start:%Y-%m}: sampled but unhydrated ({pending.fields.get("source_url")})')
            continue

        log(f'  {source.code} {month_start:%Y-%m}: {pending.fields.get("source_url")}')
        docs.append(m.ArticleDocument(
            id=str(len(docs)), title=title or entry.get('title') or '', content=content,
            source_code=source.code, published_on='',
        ))
        meta.append((source.code, month_start, pending.fields, via))
        if hydrate_limit and len(docs) >= hydrate_limit:
            log(f'  --hydrate-limit {hydrate_limit}: reached, stopping early')
            break

    return sources, cells, docs, meta, rows, empty_cells


# ── shared classify + refine tail ───────────────────────────────────────────

def classify_and_refine(
    docs, meta, *, no_refine: bool, refine_provider: str | None, log: Log = _NULL_LOG,
) -> list[dict]:
    """Annotate every hydrated doc, then run the low-confidence ones through
    the SAME refine-stage judge production uses. ``meta`` rows may carry
    prod's stored labels under fields['_prod_labels'] (prod-API path) —
    surfaced as prod_* columns so the report shows prod's classification next
    to the freshly-computed one; absent (None) for the discovery path."""
    from services.processing.annotator import ESCALATE_BELOW, NLPAnnotator
    from services.processing.geocode import geocode as geocode_place
    from services.processing.refiner import LLMRefiner

    if not docs:
        return []

    features = NLPAnnotator().annotate_batch(docs, lite_flags=True)
    annotated_rows = []
    for doc, f, (source_code, month_start, fields, via) in zip(docs, features, meta):
        stage = (
            'fetched' if f.llm_error is not None
            else 'annotated' if f.confidence >= ESCALATE_BELOW
            else 'refine'
        )
        prod = fields.get('_prod_labels') or {}
        annotated_rows.append(row(
            doc=doc,
            source=source_code, year=month_start.year, month=month_start.month,
            url=fields.get('source_url'), via=via, title=doc.title,
            body_chars=len(doc.content or ''),
            content_lead=' '.join((doc.content or '').split())[:300],
            category=f.category, sub_category=f.sub_category,
            country=(f.llm_data or {}).get('country'), city=(f.llm_data or {}).get('city'),
            located=f.latitude is not None, stage=stage, confidence=f.confidence,
            intensity=f.event_intensity, summary=(f.translations.get('en') or {}).get('summary'),
            error=f.llm_error,
            prod_category=prod.get('category'), prod_sub_category=prod.get('sub_category'),
            prod_location=prod.get('location'),
        ))

    # Refine stage — a bare majority of historical/backfill volume lands here
    # (confidence < ESCALATE_BELOW). Article.stage='annotated' is NOT the
    # pipeline's final answer for these; skipping this step (no_refine=True)
    # reports the pre-judge draft, not what actually ships.
    if not no_refine:
        to_refine = [r for r in annotated_rows if r['stage'] == 'refine']
        if to_refine:
            refiner = LLMRefiner(provider=refine_provider)
            items = [(r['doc'].title, r['doc'].content) for r in to_refine]
            log(f"  refining {len(to_refine)} low-confidence cell(s) via provider={refiner.provider!r}")
            verdicts = refiner.judge(items)
            for r, verdict in zip(to_refine, verdicts):
                if verdict is None:
                    continue  # judge unavailable/failed — stays at stage='refine', same as production
                r['category'] = verdict['category']
                r['sub_category'] = verdict['sub_category']
                city, country = verdict.get('city'), verdict.get('country')
                if city or country:
                    lat, _lon = geocode_place(city, country)
                    if lat is not None:
                        r['city'], r['country'], r['located'] = city, country, True
                if verdict.get('intensity') is not None:
                    r['intensity'] = verdict['intensity']
                r['stage'] = 'refined'
                r['refined_by'] = verdict['provider']

    for r in annotated_rows:
        r.pop('doc')
    return annotated_rows


def build_report(
    *, mode: str, start_year: int, end_year: int, months_per_year: int,
    sources, cells, rows: list[dict], empty_cells: int,
) -> dict:
    """Shape the final report dict — sorted rows + the summary counters every
    caller of this module reports."""
    rows = sorted(rows, key=lambda r: (r['source'], r['year'] or 0, r['month'] or 0))
    return {
        'generated_at': datetime.now(dt_tz.utc).isoformat(),
        'mode': mode,
        'start_year': start_year, 'end_year': end_year, 'months_per_year': months_per_year,
        'sources': [s.code for s in sources],
        'cells_total': len(cells), 'cells_empty': empty_cells,
        'sampled': len(rows), 'hydrated': sum(1 for r in rows if r.get('body_chars')),
        'articles': rows,
    }
