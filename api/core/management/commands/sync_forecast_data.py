"""
Management command: sync_forecast_data

Populate your local Mongo with real forecast-training data (PriceBar + Event,
optionally MarketSymbol), from one of three sources — see
services/forecasting/data_sources.py for the adapters and .claude/skills/train-forecast-local
for the full walkthrough.

After this, `manage.py train_forecast` / `evaluate_forecasting` run completely
unmodified against your local DB, exactly as they do in production.

Usage:
    # Recommended default — no DB exposure, just the public API.
    python manage.py sync_forecast_data --source api --base-url https://eventhorizonai.dev/api

    # Cache that pull to CSV for reuse without hitting the network again:
    python manage.py sync_forecast_data --source api --base-url https://eventhorizonai.dev/api --export-csv ./forecast_snapshot

    # Reuse a snapshot — zero network calls, fully reproducible:
    python manage.py sync_forecast_data --source csv --csv-dir ./forecast_snapshot

    # A Mongo you already reach securely (VPN/tunnel you control) — never open a
    # database to the public internet just for this:
    python manage.py sync_forecast_data --source mongo --mongo-uri "mongodb://readonly:***@host:27017/radar-live?authSource=admin"
"""

from datetime import datetime, timedelta, timezone as dt_tz

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Sync real forecast-training data (PriceBar + Event) into the local DB from the public API, a Mongo you already reach securely, or a CSV snapshot.'

    DEFAULT_PANEL = ['CL=F', 'GC=F', 'SPY', 'EURUSD=X']  # matches services/market_symbols.py's fallback

    def add_arguments(self, parser):
        parser.add_argument('--source', choices=['api', 'mongo', 'csv'], required=True)
        parser.add_argument('--base-url', help='API source: e.g. https://eventhorizonai.dev/api')
        parser.add_argument('--workers', type=int, default=6, help='API source: concurrent request cap (default 6)')
        parser.add_argument('--mongo-uri', help='Mongo source: full connection string')
        parser.add_argument('--mongo-db', help='Mongo source: database name (default: from the URI)')
        parser.add_argument('--csv-dir', help='CSV source: directory from a prior --export-csv run')
        from django.conf import settings
        default_days = settings.FORECAST_TRAIN_WINDOW_DAYS + 90
        parser.add_argument('--days', type=int, default=default_days,
                            help=f'Event/training window in days back from now (default {default_days} — '
                                 'FORECAST_TRAIN_WINDOW_DAYS + buffer). Ignored for --source csv '
                                 '(a snapshot is already scoped at export time).')
        parser.add_argument('--symbols', nargs='*', default=self.DEFAULT_PANEL,
                            help=f'Panel symbols to sync price bars for if the source has no '
                                 f'live panel to fetch (default: {self.DEFAULT_PANEL})')
        parser.add_argument('--export-csv', metavar='DIR',
                            help='Also write everything fetched to this directory as CSV '
                                 '(for later --source csv reuse) instead of only loading it locally.')

    def _build_source(self, options):
        from services.forecasting.data_sources import (
            ApiForecastDataSource, CsvForecastDataSource, MongoForecastDataSource,
        )
        if options['source'] == 'api':
            if not options['base_url']:
                raise CommandError('--source api requires --base-url (e.g. https://eventhorizonai.dev/api)')
            return ApiForecastDataSource(options['base_url'], max_workers=options['workers'])
        if options['source'] == 'mongo':
            if not options['mongo_uri']:
                raise CommandError('--source mongo requires --mongo-uri')
            return MongoForecastDataSource(options['mongo_uri'], db_name=options['mongo_db'])
        if options['source'] == 'csv':
            if not options['csv_dir']:
                raise CommandError('--source csv requires --csv-dir')
            return CsvForecastDataSource(options['csv_dir'])
        raise CommandError(f"Unknown --source {options['source']!r}")

    def handle(self, *args, **options):
        from services.forecasting.data_sources import ForecastDataLoader

        end = datetime.now(dt_tz.utc)
        start = end - timedelta(days=options['days'])
        symbols = options['symbols']

        loader = ForecastDataLoader(self._build_source(options))

        if options['export_csv']:
            self.stdout.write(f"Exporting a snapshot to {options['export_csv']} ...")
            loader.export_to_csv(symbols, start, end, options['export_csv'])
            self.stdout.write('Export done. Loading into the local DB from the same source ...')

        self.stdout.write(f"Loading into the local DB (source={options['source']}) ...")
        stats = loader.load_into_local_db(symbols, start, end)

        self.stdout.write(
            f"\n{stats['panel_symbols']} panel symbol(s), {stats['price_bars']} price bar(s), "
            f"{stats['events']} event(s) loaded in {stats['elapsed_s']}s "
            f"({start.date()} to {end.date()})."
        )
        if stats['price_bars'] == 0:
            self.stdout.write(self.style.WARNING('zero price bars — train_forecast will report "run backfill_prices first".'))
        if stats['events'] == 0:
            self.stdout.write(self.style.WARNING('zero events — training will proceed on price-only features (no news signal).'))
