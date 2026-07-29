"""Data sources for training the forecast model locally, from real data — part
of the forecasting service (:mod:`services.forecasting`) alongside
``features.py``/``model.py``/``backtest.py``, since the whole point of this
module is feeding those unmodified. Driven by ``manage.py sync_forecast_data``.

Three interchangeable adapters, one common interface (``ForecastDataSource``):

  - ``ApiForecastDataSource``  — the public API (no auth, no DB exposure — the
    default/recommended source when you don't already have secure DB access).
  - ``MongoForecastDataSource`` — a raw pymongo read (independent of Django's own
    connection) against any Mongo you already have secure access to (a tunnel/VPN
    you control, a colleague's dev instance, etc.) — NOT for opening a database to
    the internet just for this; see .claude/skills/train-forecast-local.
  - ``CsvForecastDataSource``  — a previously exported snapshot (see
    ``export_to_csv`` below), for offline/repeatable runs with zero network calls.

None of these touch the local database — they only *fetch* raw records.
``ForecastDataLoader`` (bottom of this file) is what actually loads a source's
data into your local Mongo, so the real, unmodified
``services/forecasting/features.py`` can read them exactly like production
does. Used by ``manage.py sync_forecast_data``.
"""

import csv
import json
import logging
import time
from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone as dt_tz
from pathlib import Path

logger = logging.getLogger(__name__)

DATE_FIELDS = {'started_at', 'latest_article_at', 'date'}  # Event x2, PriceBar x1
EVENTS_PAGE_LIMIT = 500  # hard cap in api/api/views/events.py::EventListView
EVENT_FIELDS = [
    'category', 'sub_categories', 'location_name', 'latitude', 'longitude',
    'started_at', 'latest_article_at', 'article_count', 'avg_sentiment',
    'avg_finbert_sentiment', 'avg_intensity', 'affected_indicators', 'topic_slugs',
]
BAR_FIELDS = ['symbol', 'stream_key', 'name', 'interval', 'open', 'high', 'low', 'close', 'volume', 'date']
SYMBOL_FIELDS = [
    'symbol', 'name', 'stream_key', 'provider', 'group',
    'is_active', 'is_forecast', 'is_popular', 'rank', 'display_order',
]


class ForecastDataSource(ABC):
    """Common interface every adapter implements. Pure fetch — no DB writes."""

    @abstractmethod
    def fetch_panel_symbols(self) -> list[dict]:
        """Rows shaped like ``MarketSymbolSerializer`` (SYMBOL_FIELDS). May be
        empty — ``load_into_local_db`` falls back to services.market_symbols'
        hardcoded default panel either way, same as production does."""

    @abstractmethod
    def fetch_price_bars(self, symbols: list[str]) -> list[dict]:
        """Rows shaped like ``PriceBarSerializer`` (BAR_FIELDS)."""

    @abstractmethod
    def fetch_events(self, start: datetime, end: datetime) -> list[dict]:
        """Rows carrying at least EVENT_FIELDS, for the [start, end] window."""


# ── API ──────────────────────────────────────────────────────────────────────

class ApiForecastDataSource(ForecastDataSource):
    """Pulls from the same public endpoints the frontend calls
    (``/api/symbols/``, ``/api/prices/<symbol>/bars/``, ``/api/events/``) — no
    auth, no database exposure. Recommended default: this is the only adapter
    that needs nothing more than network access to the deployed API.
    """

    def __init__(self, base_url: str, max_workers: int = 6, timeout: int = 30, retries: int = 3):
        self.base_url = base_url.rstrip('/')
        self.max_workers = max_workers
        self.timeout = timeout
        self.retries = retries
        self._session = None

    def _get_session(self):
        if self._session is None:
            import requests
            from requests.adapters import HTTPAdapter
            from urllib3.util import Retry

            session = requests.Session()
            retry = Retry(
                total=self.retries, backoff_factor=0.5,
                status_forcelist=[429, 500, 502, 503, 504], allowed_methods=['GET'],
            )
            session.mount('https://', HTTPAdapter(max_retries=retry))
            session.mount('http://', HTTPAdapter(max_retries=retry))
            self._session = session
        return self._session

    def _get(self, path: str, params: dict) -> dict:
        resp = self._get_session().get(f'{self.base_url}{path}', params=params, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def fetch_panel_symbols(self) -> list[dict]:
        try:
            data = self._get('/symbols/', {'forecast': 'true'})
        except Exception as exc:  # noqa: BLE001 — optional; loader falls back to the hardcoded panel
            logger.warning('[forecast-data] /symbols/ fetch failed (%s) — will use the hardcoded fallback panel', exc)
            return []
        return [{k: s.get(k) for k in SYMBOL_FIELDS} for s in data.get('results', [])]

    def fetch_price_bars(self, symbols: list[str]) -> list[dict]:
        from services.utils import map_concurrent

        def _one(symbol):
            data = self._get(f'/prices/{symbol}/bars/', {'interval': '1d', 'limit': 5000})
            return data.get('results', [])

        results = map_concurrent(symbols, _one, max_workers=self.max_workers, default=[])
        return [row for rows in results for row in rows]

    def fetch_events(self, start: datetime, end: datetime) -> list[dict]:
        from services.utils import map_concurrent

        windows = []
        cursor = start
        step = timedelta(days=7)
        while cursor < end:
            windows.append((cursor, min(cursor + step, end)))
            cursor += step

        results = map_concurrent(
            windows, lambda w: self._fetch_event_window(*w), max_workers=self.max_workers, default=[],
        )
        seen: dict[str, dict] = {}
        for rows in results:
            for e in rows:
                seen[e.get('id') or f'{e.get("title")}|{e.get("started_at")}'] = e
        return list(seen.values())

    def _fetch_event_window(self, start: datetime, end: datetime, depth: int = 0) -> list[dict]:
        """One /api/events/ call; if it looks truncated (hit EVENTS_PAGE_LIMIT),
        bisect the window and recurse instead of silently losing events."""
        data = self._get('/events/', {
            'start': start.isoformat(), 'end': end.isoformat(), 'limit': EVENTS_PAGE_LIMIT,
        })
        rows = data.get('results', [])
        if len(rows) < EVENTS_PAGE_LIMIT or depth >= 6 or (end - start) < timedelta(hours=6):
            return rows
        mid = start + (end - start) / 2
        return self._fetch_event_window(start, mid, depth + 1) + self._fetch_event_window(mid, end, depth + 1)


# ── Mongo (direct, independent of Django's own connection) ─────────────────

class MongoForecastDataSource(ForecastDataSource):
    """Raw pymongo read against a Mongo you already have secure access to. Does
    NOT reuse Django's configured connection — takes an explicit URI, so it's
    unambiguous which database is being read (never silently your own local one
    when you meant a remote one, or vice versa).

    This is for a Mongo you already reach securely (VPN, SSH tunnel you control,
    a teammate's dev box) — not a reason to open a production database to the
    public internet. Prefer ApiForecastDataSource if that's the alternative.
    """

    def __init__(self, uri: str, db_name: str | None = None):
        self.uri = uri
        self.db_name = db_name

    def _db(self):
        from pymongo import MongoClient
        client = MongoClient(self.uri, serverSelectionTimeoutMS=8000)
        return client.get_database(self.db_name) if self.db_name else client.get_default_database()

    def fetch_panel_symbols(self) -> list[dict]:
        db = self._db()
        rows = db['core_marketsymbol'].find(
            {'is_forecast': True, 'is_active': True}, projection={f: 1 for f in SYMBOL_FIELDS},
        )
        return [{k: r.get(k) for k in SYMBOL_FIELDS} for r in rows]

    def fetch_price_bars(self, symbols: list[str]) -> list[dict]:
        db = self._db()
        rows = db['core_pricebar'].find(
            {'symbol': {'$in': symbols}, 'interval': '1d'}, projection={f: 1 for f in BAR_FIELDS},
        )
        return [{k: r.get(k) for k in BAR_FIELDS} for r in rows]

    def fetch_events(self, start: datetime, end: datetime) -> list[dict]:
        db = self._db()
        rows = db['core_event'].find(
            {'latest_article_at': {'$gte': start, '$lte': end}},
            projection={f: 1 for f in EVENT_FIELDS},
        )
        return [{k: r.get(k) for k in EVENT_FIELDS} for r in rows]


# ── CSV (a previously exported snapshot) ────────────────────────────────────

_JSON_COLUMNS = {'sub_categories', 'affected_indicators', 'topic_slugs'}


class CsvForecastDataSource(ForecastDataSource):
    """Reads a snapshot written by ``export_to_csv`` — zero network calls, fully
    reproducible (same input every run), shareable without DB/API access."""

    def __init__(self, directory: str | Path):
        self.dir = Path(directory)

    def _read(self, filename: str) -> list[dict]:
        path = self.dir / filename
        if not path.exists():
            return []
        with path.open(newline='', encoding='utf-8') as f:
            rows = []
            for row in csv.DictReader(f):
                for col in _JSON_COLUMNS & row.keys():
                    row[col] = json.loads(row[col]) if row[col] else []
                rows.append(row)
            return rows

    def fetch_panel_symbols(self) -> list[dict]:
        return self._read('panel_symbols.csv')

    def fetch_price_bars(self, symbols: list[str]) -> list[dict]:
        rows = self._read('price_bars.csv')
        return [r for r in rows if r.get('symbol') in symbols] if symbols else rows

    def fetch_events(self, start: datetime, end: datetime) -> list[dict]:
        return self._read('events.csv')  # already scoped at export time


class ForecastDataLoader:
    """Adapter-agnostic consumer of a ForecastDataSource: loads its data into
    the local DB, and/or caches it to CSV for later reuse. One instance per
    sync run.
    """

    _EVENT_DEFAULTS = {
        'sub_categories': [], 'affected_indicators': [], 'topic_slugs': [],
        'article_count': 0, 'category': 'general', 'location_name': '',
    }

    def __init__(self, source: ForecastDataSource):
        self.source = source

    @staticmethod
    def _parse_dt(value):
        """Normalize a date value from any source (ISO string from API/CSV, a
        real datetime from pymongo's BSON decode, or None) to a tz-aware
        datetime — so what lands in the local DB is always a real datetime,
        never a string that Mongo would otherwise store verbatim."""
        if value is None or value == '':
            return None
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=dt_tz.utc)
        from django.utils.dateparse import parse_datetime
        dt = parse_datetime(str(value))
        if dt is None:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=dt_tz.utc)

    def load_into_local_db(self, symbols: list[str], start: datetime, end: datetime) -> dict:
        """Fetch via ``self.source`` and bulk_create into the local Mongo
        Django is currently configured for (api/.env's DATABASE_URL) — never
        the source Mongo/API's own database. Idempotent-ish: safe to re-run,
        but re-running accumulates duplicate rows (neither PriceBar nor Event
        are deduped by training-time reads) — start from a clean local DB for
        an exact re-sync.
        """
        from core.models import Event, MarketSymbol, PriceBar

        t0 = time.monotonic()

        panel_rows = self.source.fetch_panel_symbols()
        if panel_rows:
            # migrations seed a starter MarketSymbol panel, so a fresh local DB
            # already has rows this would otherwise collide with on `symbol`;
            # the mongo backend doesn't support bulk_create(ignore_conflicts=True).
            existing_symbols = set(MarketSymbol.objects.values_list('symbol', flat=True))
            new_rows = [r for r in panel_rows if r.get('symbol') not in existing_symbols]
            if new_rows:
                MarketSymbol.objects.bulk_create(
                    [MarketSymbol(**{k: r.get(k) for k in SYMBOL_FIELDS if r.get(k) is not None}) for r in new_rows],
                    batch_size=500,
                )
            panel_symbols = [r['symbol'] for r in panel_rows if r.get('symbol')]
        else:
            panel_symbols = symbols  # caller-supplied or the hardcoded fallback panel

        bar_rows = self.source.fetch_price_bars(panel_symbols)
        if bar_rows:
            PriceBar.objects.bulk_create(
                [PriceBar(**self._row_values(r, BAR_FIELDS)) for r in bar_rows], batch_size=500,
            )

        event_rows = self.source.fetch_events(start, end)
        for i in range(0, len(event_rows), 500):
            chunk = event_rows[i:i + 500]
            Event.objects.bulk_create(
                [Event(**self._row_values(r, EVENT_FIELDS)) for r in chunk], batch_size=500,
            )

        elapsed = time.monotonic() - t0
        return {
            'panel_symbols': len(panel_rows), 'price_bars': len(bar_rows), 'events': len(event_rows),
            'elapsed_s': round(elapsed, 1),
        }

    def export_to_csv(self, symbols: list[str], start: datetime, end: datetime, out_dir: str | Path) -> None:
        """Fetch once via ``self.source`` and cache it as CSV for later
        CsvForecastDataSource reuse — the "pull from the API once, iterate
        locally many times" workflow."""
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)

        self._write_csv(out / 'panel_symbols.csv', SYMBOL_FIELDS, self.source.fetch_panel_symbols())
        self._write_csv(out / 'price_bars.csv', BAR_FIELDS, self.source.fetch_price_bars(symbols))
        self._write_csv(out / 'events.csv', ['id', *EVENT_FIELDS], self.source.fetch_events(start, end))

    @classmethod
    def _write_csv(cls, path: Path, fields: list[str], rows: list[dict]) -> None:
        with path.open('w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
            writer.writeheader()
            for row in rows:
                out_row = dict(row)
                for col in _JSON_COLUMNS & out_row.keys():
                    out_row[col] = json.dumps(out_row[col] or [])
                for col in DATE_FIELDS & out_row.keys():
                    dt = cls._parse_dt(out_row[col])
                    out_row[col] = dt.isoformat() if dt else ''
                writer.writerow(out_row)
        logger.info('[forecast-data] wrote %d row(s) -> %s', len(rows), path)

    @classmethod
    def _row_values(cls, row: dict, fields: list[str]) -> dict:
        """Coerce a raw fetched row (from any adapter) into model-constructor
        kwargs: parse date fields, fall back to a sane default for
        known-required event fields instead of leaving them None."""
        out = {}
        for field in fields:
            value = row.get(field)
            if field in DATE_FIELDS:
                value = cls._parse_dt(value)
            elif value is None:
                value = cls._EVENT_DEFAULTS.get(field)
            out[field] = value
        return out
