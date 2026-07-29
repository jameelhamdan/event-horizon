from core.management.base import BaseTaskCommand


class Command(BaseTaskCommand):
    help = 'Train the LightGBM forecasting models (classifier + regressor) for all horizons'

    def add_arguments(self, parser):
        parser.add_argument('--background', action='store_true',
                            help='Enqueue as a background Celery task instead of running directly')
        parser.add_argument('--symbol', action='append', dest='symbols',
                            help='Train only this symbol (repeatable, e.g. --symbol CL=F --symbol GC=F) '
                                 'instead of retraining the whole panel.')

    def handle(self, *args, **kwargs):
        from services.tasks import train_forecast_model_task
        symbols = kwargs.get('symbols')

        if kwargs['background']:
            from services.queue import enqueue_bulk
            enqueue_bulk(train_forecast_model_task, symbols=symbols)
            self.stdout.write(self.style.SUCCESS('Enqueued train_forecast_model_task'))
            return

        trained = train_forecast_model_task(symbols=symbols)
        if trained:
            self.stdout.write(self.style.SUCCESS(f'Trained {trained} model(s) (per symbol x horizon)'))
        else:
            self.stdout.write(self.style.WARNING('No models trained — run backfill_prices first, or check FORECAST_ENABLED'))
