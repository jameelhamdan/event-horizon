"""
Management command: goldset_eval

Hydrated gold-set accuracy harness — fast, deterministic fix→measure loop.

Hydrates a fixed set of real article URLs ONCE (via services.data.bodies, same
as production) and caches the body to results/goldset_eval/cache.json; re-runs
load the cache and re-run annotate+refine, so iterating on annotator/refiner/
taxonomy is a sub-minute loop with no re-fetching. Prints category accuracy vs
the hand-assigned gold label + every miss.

Usage:
    python manage.py goldset_eval
"""

import json

from django.core.management.base import BaseCommand

from ._goldset import GOLD


class Command(BaseCommand):
    help = 'Hydrated gold-set category accuracy harness — fast fix/measure loop for the annotator+refiner.'

    def _cache_path(self):
        from services.utils import results_dir
        return results_dir('goldset_eval') / 'cache.json'

    def hydrate(self):
        from services.data.bodies import fetch_page_with_wayback_fallback

        path = self._cache_path()
        cache = json.loads(path.read_text()) if path.exists() else {}
        changed = False
        for url, _ in GOLD:
            if url in cache:
                continue
            title, body = fetch_page_with_wayback_fallback(url)
            cache[url] = {'title': title or '', 'content': body or ''}
            changed = True
            self.stdout.write(f'  hydrated ({len(body or "")}c): {url[:70]}')
        if changed:
            path.write_text(json.dumps(cache))
        return cache

    def handle(self, *args, **options):
        from core.models import ArticleDocument
        from services.processing.annotator import ESCALATE_BELOW, NLPAnnotator
        from services.processing.refiner import LLMRefiner

        cache = self.hydrate()

        docs, gold, hydrated_urls = [], [], []
        for url, g in GOLD:
            c = cache.get(url, {})
            if not c.get('content'):
                continue
            docs.append(ArticleDocument(
                id=str(len(docs)), title=c['title'], content=c['content'],
                source_code='gold', published_on='',
            ))
            gold.append(g)
            hydrated_urls.append(url)

        features = NLPAnnotator().annotate_batch(docs, lite_flags=True)
        categories = [f.category for f in features]
        flagged = [i for i, f in enumerate(features) if f.llm_error is None and f.confidence < ESCALATE_BELOW]
        verdicts = LLMRefiner().judge([(docs[i].title, docs[i].content) for i in flagged])
        for i, verdict in zip(flagged, verdicts):
            if verdict:
                categories[i] = verdict['category']

        hits = 0
        misses = []
        for url, gold_label, category, doc in zip(hydrated_urls, gold, categories, docs):
            if category == gold_label:
                hits += 1
            else:
                misses.append((category, gold_label, doc.title[:50]))

        self.stdout.write(f'\nHydrated gold set: {hits}/{len(gold)} = {hits / len(gold):.0%} category-correct')
        for category, gold_label, title in misses:
            self.stdout.write(f'  MISS got={category:<10} gold={gold_label:<10} {title}')
