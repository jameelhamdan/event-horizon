"""Dependency-light self-tests for services/stages.py — the pipeline stage
registry and its dispatch/execute machinery.

No database or Redis required — registry shape checks are pure, and dispatch
behavior is exercised with monkeypatched selection/claim/enqueue functions.

Run standalone:
    DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_stages
"""

from unittest.mock import patch

from tests._runner import bootstrap_django, run

_DJANGO_READY = bootstrap_django()


# ── Registry shape ─────────────────────────────────────────────────────────────

def test_registry_names_match_keys():
    from services.stages import REGISTRY
    for name, stage in REGISTRY.items():
        assert stage.name == name


def test_registry_pipeline_order():
    """Registry order IS pipeline order — upstream stages first."""
    from services.stages import REGISTRY
    names = list(REGISTRY)
    assert names == ['fetch', 'analyze', 'annotate', 'refine', 'aggregate', 'tag', 'route']


def test_registry_queues_valid():
    from services.stages import REGISTRY
    valid = {'default', 'heavy-live', 'heavy-backfill', 'heavy-refine', 'heavy-embed', 'bulk'}
    for stage in REGISTRY.values():
        assert stage.queue in valid, stage.name


def test_registry_positive_chunking():
    from services.stages import REGISTRY
    for stage in REGISTRY.values():
        assert stage.chunk_size >= 1, stage.name
        assert stage.limit >= 1, stage.name
        assert stage.every_minutes >= 1, stage.name


def test_singleton_stages_have_no_pending_ids():
    from services.stages import REGISTRY
    agg = REGISTRY['aggregate']
    assert agg.singleton
    assert agg.pending_ids is None
    for name in ('fetch', 'analyze', 'annotate', 'refine', 'tag', 'route'):
        assert not REGISTRY[name].singleton, name


def test_analyze_chunk_matches_llm_batch_size():
    """One analyze chunk should map to one batched LLM analysis call."""
    from services.processing.analyzer import ArticleAnalyzer
    from services.stages import REGISTRY
    assert REGISTRY['analyze'].chunk_size == ArticleAnalyzer.ANALYZE_BATCH_SIZE


def test_analyze_only_gated_by_live_llm_flag():
    """Unlike annotate (always on) and refine (only gated when its provider
    is an LLM), analyze is a pure LLM consumer — it must always defer to the
    dashboard's live-LLM master switch."""
    from services.stages import REGISTRY, _live_llm_enabled
    assert REGISTRY['analyze'].enabled is _live_llm_enabled


def test_annotate_chunk_is_bounded():
    """Annotate chunks stay small — per-article local models, bounded job time."""
    from services.stages import REGISTRY
    assert 1 <= REGISTRY['annotate'].chunk_size <= 32


def test_refine_chunk_is_bounded():
    """Refine chunks stay small — the provider re-chunks internally."""
    from services.stages import REGISTRY
    assert 1 <= REGISTRY['refine'].chunk_size <= 32


def test_claim_stages_also_release():
    """A stage that claims records must be able to release them on failure."""
    from services.stages import REGISTRY
    for stage in REGISTRY.values():
        if stage.claim is not None:
            assert stage.release is not None, stage.name


# ── Dispatch behavior (mocked I/O) ────────────────────────────────────────────

def _patched_stage(stage, **overrides):
    """Return a copy of a Stage with fields replaced (frozen dataclass)."""
    import dataclasses
    return dataclasses.replace(stage, **overrides)


def test_dispatch_chunks_and_counts_jobs():
    from services import stages as S

    calls = []
    fake = _patched_stage(
        S.REGISTRY['tag'],
        pending_ids=lambda limit: list(range(25))[:limit],
        enabled=lambda: True,
    )
    with patch.dict(S.REGISTRY, {'tag': fake}), \
         patch.object(S, '_is_due', return_value=True), \
         patch.object(S, '_mark_dispatched'), \
         patch.object(S, '_enqueue_chunk', side_effect=lambda st, ch: calls.append((st.name, ch))):
        jobs = S.dispatch_stage('tag')
    assert jobs == 3  # 25 ids / chunk_size 10 → 3 chunks
    assert [len(c) for _, c in calls] == [10, 10, 5]


def test_dispatch_skips_when_not_due():
    from services import stages as S
    fake = _patched_stage(S.REGISTRY['tag'], pending_ids=lambda limit: [1, 2, 3])
    with patch.dict(S.REGISTRY, {'tag': fake}), \
         patch.object(S, '_is_due', return_value=False), \
         patch.object(S, '_enqueue_chunk') as enq:
        assert S.dispatch_stage('tag') == 0
    enq.assert_not_called()


def test_dispatch_force_overrides_cadence_but_not_enabled():
    from services import stages as S
    fake = _patched_stage(S.REGISTRY['tag'], pending_ids=lambda limit: [1], enabled=lambda: False)
    with patch.dict(S.REGISTRY, {'tag': fake}), \
         patch.object(S, '_is_due', return_value=False), \
         patch.object(S, '_enqueue_chunk') as enq:
        assert S.dispatch_stage('tag', force=True) == 0
    enq.assert_not_called()


def test_dispatch_no_pending_no_jobs():
    from services import stages as S
    fake = _patched_stage(S.REGISTRY['tag'], pending_ids=lambda limit: [])
    with patch.dict(S.REGISTRY, {'tag': fake}), \
         patch.object(S, '_is_due', return_value=True), \
         patch.object(S, '_mark_dispatched') as mark, \
         patch.object(S, '_enqueue_chunk') as enq:
        assert S.dispatch_stage('tag') == 0
    enq.assert_not_called()
    # No work → no dispatch recorded, so the next tick re-checks immediately.
    mark.assert_not_called()


def test_dispatch_releases_unclaimed_on_enqueue_failure():
    from services import stages as S

    claimed, released = [], []
    fake = _patched_stage(
        S.REGISTRY['annotate'],
        pending_ids=lambda limit: [1, 2, 3, 4],
        claim=lambda ids: claimed.extend(ids),
        release=lambda ids: released.extend(ids),
        chunk_size=2,
        enabled=lambda: True,
    )

    boom = [False]

    def enqueue_then_fail(stage, chunk):
        if boom[0]:
            raise RuntimeError('broker down')
        boom[0] = True  # first chunk fine, second raises

    with patch.dict(S.REGISTRY, {'annotate': fake}), \
         patch.object(S, '_is_due', return_value=True), \
         patch.object(S, '_mark_dispatched'), \
         patch.object(S, '_enqueue_chunk', side_effect=enqueue_then_fail):
        try:
            S.dispatch_stage('annotate')
            assert False, 'expected RuntimeError'
        except RuntimeError:
            pass
    assert claimed == [1, 2, 3, 4]
    # Chunk [1, 2] was enqueued; [3, 4] never made it → released.
    assert released == [3, 4]


def test_singleton_dispatch_enqueues_once():
    from services import stages as S
    calls = []
    with patch.object(S, '_is_due', return_value=True), \
         patch.object(S, '_mark_dispatched'), \
         patch.object(S, '_enqueue_chunk', side_effect=lambda st, ch: calls.append((st.name, ch))):
        jobs = S.dispatch_stage('aggregate')
    assert jobs == 1
    assert calls == [('aggregate', None)]


def test_run_chunk_routes_to_handler():
    from services import stages as S
    fake = _patched_stage(S.REGISTRY['tag'], handler=lambda ids: len(ids))
    with patch.dict(S.REGISTRY, {'tag': fake}):
        assert S.run_chunk('tag', [1, 2, 3]) == 3


def test_run_chunk_drops_ids_already_finished():
    from services import stages as S
    seen = []
    fake = _patched_stage(
        S.REGISTRY['refine'],
        handler=lambda ids: seen.append(ids) or len(ids),
        still_pending=lambda ids: [i for i in ids if i > 1],
    )
    with patch.dict(S.REGISTRY, {'refine': fake}):
        assert S.run_chunk('refine', [1, 2, 3]) == 2
        assert S.run_chunk('refine', [1]) == 0          # nothing left → handler not called
        assert S.run_chunk('refine', [1, 2], force=True) == 2  # admin re-run keeps finished rows
    assert seen == [[2, 3], [1, 2]]


def test_refine_rechecks_pending():
    """refine has no claim, so without this check duplicates are judged twice."""
    from services.stages import REGISTRY
    assert REGISTRY['refine'].claim is None
    assert REGISTRY['refine'].still_pending is not None


def test_is_backfill_reads_extra_data_marker():
    """The analyze/annotate split hinges entirely on this: backfill-tagged
    articles never reach 'analyze' regardless of how recently they were
    created (see _analyze_ids / _annotate_ids)."""
    from services.stages import _is_backfill

    class _Art:
        def __init__(self, extra_data):
            self.extra_data = extra_data

    assert _is_backfill(_Art({'backfill_day': '2024-01-01'})) is True
    assert _is_backfill(_Art({})) is False
    assert _is_backfill(_Art(None)) is False  # pre-migration rows: extra_data can be falsy


def test_tag_pending_narrows_at_db_and_keeps_python_safety_net():
    """The tag stage excludes embed-tagged events at the DB (cheap count +
    selection), then keeps the _needs_tagging/keyword check only as a
    legacy-list safety net over the already-narrowed set."""
    from services import stages as S

    class _Ev:
        def __init__(self, pk, topics, source):
            self.pk, self.topics, self.topics_source = pk, topics, source

    # What survives exclude(topics_source='embed'): untagged (empty dict),
    # keyword-fallback, and legacy list-format events.
    rows = [
        _Ev(1, {}, ''),               # untagged → _needs_tagging True
        _Ev(2, {'x': 1}, 'keyword'),  # keyword-fallback → kept via OR
        _Ev(3, ['legacy'], ''),       # legacy list → _needs_tagging True
    ]

    class _QS:
        def __init__(self):
            self.exclude_kwargs = None
        def filter(self, **kw):
            return self
        def exclude(self, **kw):
            self.exclude_kwargs = kw
            return self
        def only(self, *a):
            return self
        def count(self):
            return len(rows)
        def __iter__(self):
            return iter(rows)

    qs = _QS()

    class _Mgr:
        def filter(self, **kw):
            return qs

    class _Event:
        objects = _Mgr()

    with patch('core.models.Event', _Event):
        ids = S._tag_pending_ids(None)
        count = S._tag_pending_count()

    assert qs.exclude_kwargs == {'topics_source': 'embed'}
    assert ids == [1, 2, 3]
    assert count == 3


def test_run_due_stages_isolates_stage_failures():
    """One stage blowing up must not stop later stages from dispatching."""
    from services import stages as S

    def dispatch(name, force=False):
        if name == 'refine':
            raise RuntimeError('kaboom')
        return 1 if name in ('fetch', 'tag') else 0

    with patch.object(S, 'dispatch_stage', side_effect=dispatch):
        results = S.run_due_stages()
    assert results['refine'] == -1    # failure is visible, not swallowed silently
    assert results['fetch'] == 1
    assert results['tag'] == 1
    assert 'annotate' not in results  # 0 jobs → omitted


TESTS = [
    test_registry_names_match_keys,
    test_registry_pipeline_order,
    test_registry_queues_valid,
    test_registry_positive_chunking,
    test_singleton_stages_have_no_pending_ids,
    test_analyze_chunk_matches_llm_batch_size,
    test_analyze_only_gated_by_live_llm_flag,
    test_is_backfill_reads_extra_data_marker,
    test_annotate_chunk_is_bounded,
    test_refine_chunk_is_bounded,
    test_claim_stages_also_release,
    test_dispatch_chunks_and_counts_jobs,
    test_dispatch_skips_when_not_due,
    test_dispatch_force_overrides_cadence_but_not_enabled,
    test_dispatch_no_pending_no_jobs,
    test_dispatch_releases_unclaimed_on_enqueue_failure,
    test_singleton_dispatch_enqueues_once,
    test_run_chunk_routes_to_handler,
    test_run_chunk_drops_ids_already_finished,
    test_refine_rechecks_pending,
    test_tag_pending_narrows_at_db_and_keeps_python_safety_net,
    test_run_due_stages_isolates_stage_failures,
]


if __name__ == '__main__':
    run(TESTS)
