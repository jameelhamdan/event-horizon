"""
Management command: train_and_backtest_forecast

Train every panel symbol's forecast model, then report a per-symbol walk-forward
backtest accuracy table — the flow used ad hoc throughout the per-symbol-model work
(see capstone/presentation/PRESENTATION.MD §13.5, THESIS.md §12.2), packaged so it doesn't
have to be reassembled by hand each time.

Training writes only to local disk (api/forecast_models/*.joblib); the backtest writes
only local JSON reports (results/forecast_backtest/) — neither touches the database.
Requires PriceBar/Event data already present locally — see the train-forecast-local
skill (.claude/skills/train-forecast-local) to sync real data first via sync_forecast_data.

Usage:
    python manage.py train_and_backtest_forecast

    # Scope to one symbol, skip training (report only, against already-trained models):
    python manage.py train_and_backtest_forecast --symbol SPY --skip-train

    # Wider backtest window / coarser folds:
    python manage.py train_and_backtest_forecast --years 3 --step-days 45
"""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = ('Train every panel symbol x horizon (SymbolForecastModel) and report a per-symbol '
            'walk-forward backtest accuracy table across all three ablation arms.')

    DEFAULT_YEARS = 2
    DEFAULT_STEP_DAYS = 30

    def add_arguments(self, parser):
        parser.add_argument('--symbol', action='append', dest='symbols',
                            help='Scope to one symbol (repeatable); default: full panel')
        parser.add_argument('--horizon', type=int, action='append', dest='horizons',
                            help='Scope to one horizon in days (repeatable); default: settings.FORECAST_HORIZONS_DAYS')
        parser.add_argument('--years', type=int, default=self.DEFAULT_YEARS,
                            help=f'Backtest window in years (default {self.DEFAULT_YEARS})')
        parser.add_argument('--step-days', type=int, default=self.DEFAULT_STEP_DAYS,
                            help=f'Walk-forward fold size in days (default {self.DEFAULT_STEP_DAYS})')
        parser.add_argument('--skip-train', action='store_true',
                            help='Skip training; only run the backtest report against already-trained models')

    @staticmethod
    def _resolve_symbols(options) -> list[str]:
        if options['symbols']:
            return options['symbols']
        from services.forecasting.routing import get_panel_symbols
        return list(get_panel_symbols())

    @staticmethod
    def _resolve_horizons(options) -> list[int]:
        if options['horizons']:
            return options['horizons']
        from django.conf import settings
        return list(settings.FORECAST_HORIZONS_DAYS)

    def train(self, symbols: list[str], horizons: list[int]) -> None:
        from services.forecasting.training import train_panel

        result = train_panel(symbols, horizons, router='rules')
        for symbol, horizon, reason in result['skipped']:
            self.stdout.write(f'  ! {symbol} h{horizon}: {reason}')
        self.stdout.write(f"Trained {result['trained']} model(s) (per symbol x horizon).\n")

    def backtest(self, symbols: list[str], horizons: list[int], years: int, step_days: int) -> list[dict]:
        from services.forecasting.backtest import run_backtest

        rows = []
        for symbol in symbols:
            report = run_backtest(symbols=[symbol], horizons=horizons, years=years, step_days=step_days)
            if 'error' in report:
                self.stdout.write(f'  ! {symbol}: {report["error"]}')
                continue
            for horizon_key, arms in report['results'].items():
                significance = arms.get('significance') or {}
                events_sig = (significance.get('events_vs_price_only') or {}).get('accuracy')
                for arm, metrics in arms.items():
                    if arm == 'significance':
                        continue
                    row = {
                        'symbol': symbol, 'horizon': horizon_key, 'arm': arm,
                        'n': metrics.get('n'), 'accuracy': metrics.get('accuracy'),
                        'roc_auc': metrics.get('roc_auc'), 'brier': metrics.get('brier'),
                        'delta_acc': None, 'p_value': None,
                    }
                    # The Δ/p only make sense on the row they're testing against
                    # price_only (events_vs_price_only), so attach them there.
                    if arm == 'price_plus_rule_events' and events_sig:
                        row['delta_acc'] = events_sig.get('delta')
                        row['p_value'] = events_sig.get('p_value')
                    rows.append(row)
        return rows

    def print_table(self, rows: list[dict]) -> None:
        cols = (
            ('symbol', 11), ('horizon', 8), ('arm', 24), ('n', 6), ('accuracy', 9),
            ('roc_auc', 9), ('brier', 8), ('delta_acc', 11), ('p_value', 9),
        )
        self.stdout.write(''.join(f'{name.upper():<{width}}' for name, width in cols))
        for r in rows:
            self.stdout.write(''.join(f'{("" if r[name] is None else str(r[name])):<{width}}' for name, width in cols))

    def handle(self, *args, **options):
        symbols = self._resolve_symbols(options)
        horizons = self._resolve_horizons(options)

        if not options['skip_train']:
            self.stdout.write(f'Training {len(symbols)} symbol(s) x {len(horizons)} horizon(s) ...')
            self.train(symbols, horizons)

        self.stdout.write(f"Running {options['years']}-year walk-forward backtest per symbol (step={options['step_days']}d) ...\n")
        rows = self.backtest(symbols, horizons, options['years'], options['step_days'])
        self.print_table(rows)
