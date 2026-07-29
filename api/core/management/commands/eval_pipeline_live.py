"""
Management command: eval_pipeline_live

Live-fetch NLP pipeline accuracy eval — no Mongo, no Docker required.

Samples one real historical article per (RSS source, month) across a year
range, discovers + hydrates it through the SAME strategy dispatch and body
hydration the real backfill pipeline uses (HistoricalBackfillService's
Wayback-frontpage / RSS-sitemap strategy selection, services/data/bodies.py
extraction — real live HTTP fetches, real articles), classifies it with the
on-prem NLPAnnotator, then runs any low-confidence result through the SAME
refine-stage judge production uses (services.processing.refiner.LLMRefiner,
default provider settings.REFINE_PROVIDER) before reporting — annotate's raw
first pass is a draft, not what Article.stage ends up as for most
historical/backfill volume, so skipping refine (--no-refine) understates
accuracy. Writes a report for manual (Claude-as-judge) review against a 90%
accuracy target — see .claude/skills/pipeline-eval-live for the judging
rubric.

Only DB-free part is the source list: this command builds unsaved
core.models.Source instances straight from the fixture JSON
(core/fixtures/*_sources.json) instead of querying Mongo, so it runs with
nothing but outbound HTTP access. Everything downstream (strategy dispatch,
hydration, annotation) is the exact production code path, unsaved — nothing
is written anywhere.

The sampling/classify/report pipeline itself lives in services.eval.pipeline_live
— this command is just argument parsing + wiring, so it can't drift from what
that module's own tests (if any) exercise.

Usage:
    python manage.py eval_pipeline_live
    python manage.py eval_pipeline_live --start-year 2023 --end-year 2024 --months 3
    python manage.py eval_pipeline_live --source bbc-world --source brookings
"""

from datetime import datetime, timezone as dt_tz

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Live-fetch NLP pipeline accuracy eval against real historical articles — no Mongo/Docker required.'

    def add_arguments(self, parser):
        parser.add_argument('--start-year', type=int, default=2020)
        parser.add_argument('--end-year', type=int, default=2026)
        parser.add_argument('--months', type=int, default=12, help='months per year to sample, evenly spaced')
        parser.add_argument('--source', action='append', help='restrict to this source code (repeatable)')
        parser.add_argument('--seed', type=int, default=0)
        parser.add_argument('--delay-seconds', type=float, default=0.5, help='pause between discovery calls (per-publisher sitemap/Wayback hosts)')
        parser.add_argument('--wiki-delay-seconds', type=float, default=5.0, help='pause between Wikipedia API calls — its month-page endpoint 429s fast under a tight loop (unlike production, which spreads day-dispatches over the crontab schedule)')
        parser.add_argument('--limit', type=int, help='stop after this many (source, month) cells have been attempted — cells are shuffled first so a capped run still spans many sources, not just however many months the first source in the list happens to have')
        parser.add_argument('--hydrate-limit', type=int, help='stop as soon as this many cells have been successfully hydrated (unlike --limit, empty/failed cells do not count against this) — for a fast, bounded sample of usable articles')
        parser.add_argument('--refine-provider', help='override settings.REFINE_PROVIDER (zeroshot/ollama/cloud/off) for the second-opinion judge pass — lets you A/B providers against the same sample')
        parser.add_argument('--no-refine', action='store_true', help="report annotate's raw first-pass output only, skip the refine judge (old behavior — annotate alone is NOT what Article.stage ends up as in production for low-confidence rows)")
        parser.add_argument('--from-prod-api', action='store_true', help='sample already-ingested articles from the deployed staff-only endpoint (auth via .env.claude) instead of re-discovering from sources — needs --year/--month')
        parser.add_argument('--api-base-url', default='https://eventhorizonai.dev', help='base URL of the deployed API for --from-prod-api')
        parser.add_argument('--year', type=int, help='year for --from-prod-api')
        parser.add_argument('--month', type=int, help='month (1-12) for --from-prod-api')
        parser.add_argument('--day', type=int, help='optional day for --from-prod-api (narrows to one calendar day)')
        parser.add_argument('--rehydrate', action='store_true', help="with --from-prod-api, re-fetch each article URL through the current bodies.py extractor + Wayback fallback instead of reusing prod's stored content — to A/B an extraction change against prod")

    def handle(self, *args, **options):
        from services.eval.pipeline_live import (
            build_report, classify_and_refine, sample_from_discovery, sample_from_prod_api,
        )

        log = self.stdout.write

        if options['from_prod_api']:
            if not (options['year'] and options['month']):
                raise CommandError('--from-prod-api requires --year and --month.')
            docs, meta, rows, empty_cells = sample_from_prod_api(
                api_base_url=options['api_base_url'], year=options['year'], month=options['month'],
                day=options['day'], source_codes=options['source'], limit=options['limit'],
                rehydrate=options['rehydrate'], delay_seconds=options['delay_seconds'], log=log,
            )
            sources, cells, mode = [], [], 'prod-api'
        else:
            sources, cells, docs, meta, rows, empty_cells = sample_from_discovery(
                start_year=options['start_year'], end_year=options['end_year'],
                months_per_year=options['months'], source_codes=options['source'],
                seed=options['seed'], limit=options['limit'], hydrate_limit=options['hydrate_limit'],
                delay_seconds=options['delay_seconds'], wiki_delay_seconds=options['wiki_delay_seconds'], log=log,
            )
            mode = 'discovery'

        rows = rows + classify_and_refine(
            docs, meta, no_refine=options['no_refine'], refine_provider=options['refine_provider'], log=log,
        )
        report = build_report(
            mode=mode, start_year=options['start_year'], end_year=options['end_year'],
            months_per_year=options['months'], sources=sources, cells=cells,
            rows=rows, empty_cells=empty_cells,
        )

        from services.utils import write_report
        out_path = write_report(
            'eval_pipeline_live', f'pipeline_eval_{datetime.now(dt_tz.utc):%Y%m%dT%H%M%SZ}.json', report,
        )

        for r in report['articles']:
            place = ', '.join(filter(None, [r.get('city'), r.get('country')])) or '?'
            cat = '/'.join(filter(None, [r.get('category'), r.get('sub_category')])) or '(no body)'
            prod_cat = '/'.join(filter(None, [r.get('prod_category'), r.get('prod_sub_category')]))
            drift = '' if not prod_cat or prod_cat == cat else f'  (prod: {prod_cat})'
            ym = f'{r["year"]}-{r["month"]:02d}' if r.get('year') else '?'
            log(f'{ym}  {r["source"]:<16} {cat:<28} {place:<24} {(r.get("title") or "")[:52]}{drift}')

        log(f'\n{report["sampled"]} article(s) sampled ({empty_cells} empty/unhydrated), '
            f'{report["hydrated"]}/{report["sampled"]} hydrated -> {out_path}')
