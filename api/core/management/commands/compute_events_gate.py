"""
Management command: compute_events_gate

Decide, per (symbol, horizon), whether the served forecast model should train on
rule-routed event features at all — see services/forecasting/gating.py's module
docstring. Runs the per-symbol leak-free backtest comparison (one run_backtest call
per symbol, matching the actually-served per-symbol architecture — never the pooled
multi-symbol shortcut, which trains one shared classifier and doesn't reflect what's
deployed) and enables events only where they beat price-only on that comparison.

Read-only against Event/PriceBar; writes only the gate JSON artifact (loaded lazily
by gating.py, consumed by training.py::train_panel(use_gate=True)).

Usage:
    python manage.py compute_events_gate --calib-end 2025-06-01

After this, retrain the served panel with gating applied:
    python manage.py train_forecast --use-gate   # or via train_and_backtest_forecast
"""

from datetime import datetime, timezone as dt_tz

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Decide per (symbol, horizon) whether events beat price-only on the leak-free backtest, and gate the served model accordingly.'

    def add_arguments(self, parser):
        parser.add_argument('--calib-end', required=True,
                            help='ISO date (YYYY-MM-DD) — the gate decision is evaluated on the '
                                 'walk-forward window from this date to now (should match whatever '
                                 'routing calibration cutoff, if any, is in use).')
        parser.add_argument('--symbol', action='append', dest='symbols',
                            help='Scope to one symbol (repeatable); default: full panel')
        parser.add_argument('--horizon', type=int, action='append', dest='horizons',
                            help='Scope to one horizon (repeatable); default: settings.FORECAST_HORIZONS_DAYS')
        parser.add_argument('--step-days', type=int, default=21)

    def handle(self, *args, **options):
        from services.forecasting.gating import compute_events_gate, write_events_gate
        from services.forecasting.routing import get_panel_symbols

        try:
            calib_end = datetime.strptime(options['calib_end'], '%Y-%m-%d').replace(tzinfo=dt_tz.utc)
        except ValueError as exc:
            raise CommandError(f'--calib-end must be YYYY-MM-DD: {exc}') from exc

        symbols = options['symbols'] or list(get_panel_symbols())
        if options['horizons']:
            horizons = options['horizons']
        else:
            from django.conf import settings
            horizons = list(settings.FORECAST_HORIZONS_DAYS)

        now = datetime.now(dt_tz.utc)
        years = (now - calib_end).days / 365.0
        if years <= 0:
            raise CommandError('--calib-end must be in the past')

        self.stdout.write(f'Evaluating events-vs-price-only per (symbol, horizon) over {calib_end.date()} -> now ({years:.2f}y) ...')
        rows = compute_events_gate(symbols, horizons, years=years, step_days=options['step_days'])

        cols = ('symbol', 10), ('horizon', 8), ('enabled', 9), ('delta', 9), ('p_value', 9), ('price_only_accuracy', 21), ('events_accuracy', 17)
        self.stdout.write(''.join(f'{name.upper():<{width}}' for name, width in cols))
        for row in rows:
            self.stdout.write(''.join(f'{("" if row.get(name) is None else str(row.get(name))):<{width}}' for name, width in cols))

        path = write_events_gate(rows)
        n_enabled = sum(1 for r in rows if r['enabled'])
        self.stdout.write(f'\n{n_enabled}/{len(rows)} pair(s) enabled -> {path}')
