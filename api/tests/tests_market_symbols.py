"""Dependency-light self-tests for services/market_symbols.py's fallback path —
the accessors used by the price stream, OHLC backfill, event router, and
Markets API when the ``MarketSymbol`` table is empty or the DB is unreachable.

Forces the fallback path with a mock rather than relying on Mongo actually
being down, so this passes the same way whether or not a real DB is reachable.

Run standalone:
    DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_market_symbols
"""

from unittest.mock import patch

from tests._runner import bootstrap_django, run

bootstrap_django()


def _unreachable_db():
    return patch('core.models.MarketSymbol.objects.filter', side_effect=RuntimeError('no db in test'))


def test_get_panel_symbols_falls_back_without_db():
    from services.market_symbols import get_panel_symbols
    with _unreachable_db():
        assert get_panel_symbols() == ['CL=F', 'GC=F', 'SPY', 'EURUSD=X']


def test_get_panel_symbols_excludes_btc_usd():
    from services.market_symbols import get_panel_symbols
    with _unreachable_db():
        assert 'BTC-USD' not in get_panel_symbols()


def test_get_symbol_meta_falls_back_without_db():
    from services.market_symbols import get_symbol_meta
    with _unreachable_db():
        meta = get_symbol_meta()
    assert meta['GC=F'] == ('commodity', 'Gold')
    assert meta['BTC-USD'] == ('crypto', 'Bitcoin')


def test_get_coingecko_ids_falls_back_without_db():
    from services.market_symbols import get_coingecko_ids
    with _unreachable_db():
        ids = get_coingecko_ids()
    assert ids['BTC-USD'] == 'bitcoin'
    assert ids['ETH-USD'] == 'ethereum'


def test_get_yahoo_symbols_excludes_coingecko_symbols():
    from services.market_symbols import get_yahoo_symbols
    with _unreachable_db():
        symbols = get_yahoo_symbols()
    assert 'GC=F' in symbols
    assert 'BTC-USD' not in symbols


def test_get_backfill_symbols_includes_yahoo_and_coingecko():
    from services.market_symbols import get_backfill_symbols
    with _unreachable_db():
        symbols = get_backfill_symbols()
    assert 'GC=F' in symbols
    assert 'BTC-USD' in symbols


# ── Runner ────────────────────────────────────────────────────────────────────

_TESTS = [
    test_get_panel_symbols_falls_back_without_db,
    test_get_panel_symbols_excludes_btc_usd,
    test_get_symbol_meta_falls_back_without_db,
    test_get_coingecko_ids_falls_back_without_db,
    test_get_yahoo_symbols_excludes_coingecko_symbols,
    test_get_backfill_symbols_includes_yahoo_and_coingecko,
]


if __name__ == '__main__':
    run(_TESTS)
