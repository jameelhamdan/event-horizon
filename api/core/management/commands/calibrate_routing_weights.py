"""
Management command: calibrate_routing_weights

Fit services/forecasting/routing.py's SYMBOL_AFFINITY constants (currently
hand-guessed, e.g. ('conflict', 'CL=F'): -0.9) against realized returns instead —
see services/forecasting/routing_calibration.py for the regression this runs.

Only uses events strictly before --calib-end, so a backtest evaluating origins after
that date isn't judging weights fit on data from inside its own test window. Read-only
against Event/PriceBar; writes only the calibrated-weights JSON artifact (loaded lazily
by routing.py — see .claude/skills/train-forecast-local for the surrounding workflow).

Usage:
    python manage.py calibrate_routing_weights --calib-end 2025-06-01

    # Recalibrate the 5-day-horizon affinity instead of the 1-day default:
    python manage.py calibrate_routing_weights --calib-end 2025-06-01 --horizon 5

After this, re-route existing events so their stored Event.affected_indicators picks up
the new weights (services.routing.route_events) before re-training/backtesting.
"""

from datetime import datetime, timezone as dt_tz

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Fit routing.py SYMBOL_AFFINITY constants against realized returns from events before --calib-end.'

    def add_arguments(self, parser):
        parser.add_argument('--calib-end', required=True,
                            help='ISO date (YYYY-MM-DD) — only events strictly before this are used. '
                                 'Must be <= any backtest start date this feeds, or the comparison leaks.')
        parser.add_argument('--horizon', type=int, default=1,
                            help='Forward-return horizon in trading days to fit against (default 1)')
        parser.add_argument('--min-days', type=int, default=10,
                            help='Minimum distinct trading days with a touching event for a '
                                 '(category, symbol) pair to even attempt a fit — below this, pure '
                                 'noise, the hardcoded constant is kept untouched (default 10). Pairs '
                                 'above this floor are NOT fully overridden — see --help on shrinkage '
                                 'in routing_calibration.py\'s module docstring.')

    def handle(self, *args, **options):
        from services.forecasting.routing_calibration import calibrate_symbol_affinity, write_calibrated_weights

        try:
            calib_end = datetime.strptime(options['calib_end'], '%Y-%m-%d').replace(tzinfo=dt_tz.utc)
        except ValueError as exc:
            raise CommandError(f"--calib-end must be YYYY-MM-DD: {exc}") from exc

        self.stdout.write(f"Calibrating symbol_affinity from events before {calib_end.date()} (horizon={options['horizon']}d) ...")
        calibrated, diagnostics = calibrate_symbol_affinity(
            calib_end, horizon=options['horizon'], min_days=options['min_days'],
        )

        cols = (
            ('category', 10), ('symbol', 10), ('n_days', 8), ('n_events', 9), ('stability', 10),
            ('shrink', 8), ('old_affinity', 13), ('new_affinity', 13), ('note', 30),
        )
        self.stdout.write(''.join(f'{name.upper():<{width}}' for name, width in cols))
        for row in sorted(diagnostics, key=lambda r: (r['category'], r['symbol'])):
            self.stdout.write(''.join(
                f'{("" if row.get(name) is None else str(row.get(name))):<{width}}' for name, width in cols
            ))

        if not calibrated:
            self.stdout.write(self.style.WARNING('\nNo (category, symbol) pair had enough events to calibrate — nothing written.'))
            return

        path = write_calibrated_weights(calibrated, calib_end, options['horizon'], diagnostics)
        self.stdout.write(f'\nWrote {len(calibrated)} calibrated pair(s) -> {path}')
        self.stdout.write(
            'Re-route existing events (services.routing.route_events) so Event.affected_indicators '
            'picks up these weights before re-training/backtesting.'
        )
