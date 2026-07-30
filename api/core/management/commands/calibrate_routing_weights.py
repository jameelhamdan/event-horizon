"""
Management command: calibrate_routing_weights

Fit services/forecasting/routing.py's hand-guessed weight-formula constants
against realized returns instead — see services/forecasting/routing_calibration.py
for the regressions this runs. Three independent targets, selected by --target:

  * symbol       — SYMBOL_AFFINITY, e.g. ('conflict', 'CL=F'): -0.9 (per category+symbol; default)
  * sub_category — SUB_CATEGORY_AFFINITY, e.g. 'war': 1.0 (one scalar per sub-category)
  * country_risk — COUNTRY_RISK, e.g. 'russia': 0.9 (one scalar per country)
  * all          — run all three in sequence

Only uses events strictly before --calib-end, so a backtest evaluating origins after
that date isn't judging weights fit on data from inside its own test window. Read-only
against Event/PriceBar; writes only the calibrated-weights JSON artifact (loaded lazily
by routing.py — see .claude/skills/train-forecast-local for the surrounding workflow).
Each target's write merges into the same routing_weights.json rather than clobbering
the others' sections, so running them in any order/subset is safe.

Usage:
    python manage.py calibrate_routing_weights --calib-end 2025-06-01
    python manage.py calibrate_routing_weights --calib-end 2025-06-01 --target all
    python manage.py calibrate_routing_weights --calib-end 2025-06-01 --target sub_category

    # Recalibrate the 5-day-horizon affinity instead of the 1-day default:
    python manage.py calibrate_routing_weights --calib-end 2025-06-01 --horizon 5

After this, re-route existing events so their stored Event.affected_indicators picks up
the new weights (services.routing.route_events) before re-training/backtesting.
"""

from datetime import datetime, timezone as dt_tz

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Fit routing.py weight-formula constants against realized returns from events before --calib-end.'

    def add_arguments(self, parser):
        parser.add_argument('--calib-end', required=True,
                            help='ISO date (YYYY-MM-DD) — only events strictly before this are used. '
                                 'Must be <= any backtest start date this feeds, or the comparison leaks.')
        parser.add_argument('--target', choices=['symbol', 'sub_category', 'country_risk', 'all'],
                            default='symbol', help='Which weight-formula factor to calibrate (default symbol).')
        parser.add_argument('--horizon', type=int, default=1,
                            help='Forward-return horizon in trading days to fit against (default 1)')
        parser.add_argument('--min-days', type=int, default=10,
                            help='Minimum distinct trading days with a touching event for a '
                                 'pair/key to even attempt a fit — below this, pure noise, the '
                                 'hardcoded constant is kept untouched (default 10). Above this floor, '
                                 'values are NOT fully overridden — see --help on shrinkage in '
                                 'routing_calibration.py\'s module docstring.')

    def _print_table(self, diagnostics, key_cols):
        cols = [*key_cols, ('n_days', 8), ('n_events', 9), ('shrink', 8), ('note', 30)]
        self.stdout.write(''.join(f'{name.upper():<{width}}' for name, width in cols))
        for row in sorted(diagnostics, key=lambda r: tuple(str(r.get(c[0], '')) for c in key_cols)):
            self.stdout.write(''.join(
                f'{("" if row.get(name) is None else str(row.get(name))):<{width}}' for name, width in cols
            ))

    def handle(self, *args, **options):
        from services.forecasting.routing_calibration import (
            calibrate_country_risk, calibrate_sub_category_affinity, calibrate_symbol_affinity,
            write_calibrated_country_risk_weights, write_calibrated_subcat_weights, write_calibrated_weights,
        )

        try:
            calib_end = datetime.strptime(options['calib_end'], '%Y-%m-%d').replace(tzinfo=dt_tz.utc)
        except ValueError as exc:
            raise CommandError(f"--calib-end must be YYYY-MM-DD: {exc}") from exc

        horizon, min_days = options['horizon'], options['min_days']
        targets = ['symbol', 'sub_category', 'country_risk'] if options['target'] == 'all' else [options['target']]

        for target in targets:
            self.stdout.write(f"\n=== Calibrating {target} from events before {calib_end.date()} (horizon={horizon}d) ===")
            if target == 'symbol':
                calibrated, diagnostics = calibrate_symbol_affinity(calib_end, horizon=horizon, min_days=min_days)
                self._print_table(diagnostics, [('category', 10), ('symbol', 10)])
                if not calibrated:
                    self.stdout.write(self.style.WARNING('No (category, symbol) pair had enough events — nothing written.'))
                    continue
                path = write_calibrated_weights(calibrated, calib_end, horizon, diagnostics)
                self.stdout.write(f'Wrote {len(calibrated)} calibrated (category, symbol) pair(s) -> {path}')
            elif target == 'sub_category':
                calibrated, diagnostics = calibrate_sub_category_affinity(calib_end, horizon=horizon, min_days=min_days)
                self._print_table(diagnostics, [('sub_category', 20)])
                if not calibrated:
                    self.stdout.write(self.style.WARNING('No sub_category had enough events — nothing written.'))
                    continue
                path = write_calibrated_subcat_weights(calibrated, calib_end, horizon, diagnostics)
                self.stdout.write(f'Wrote {len(calibrated)} calibrated sub_category value(s) -> {path}')
            else:  # country_risk
                calibrated, diagnostics = calibrate_country_risk(calib_end, horizon=horizon, min_days=min_days)
                self._print_table(diagnostics, [('country', 20)])
                if not calibrated:
                    self.stdout.write(self.style.WARNING('No country had enough events — nothing written.'))
                    continue
                path = write_calibrated_country_risk_weights(calibrated, calib_end, horizon, diagnostics)
                self.stdout.write(f'Wrote {len(calibrated)} calibrated country value(s) -> {path}')

        self.stdout.write(
            '\nRe-route existing events (services.routing.route_events) so Event.affected_indicators '
            'picks up these weights before re-training/backtesting.'
        )
