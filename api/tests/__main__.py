"""Run every dependency-light self-test in this package in one command.

    python -m tests                  # everything offline (what CI runs)
    python -m tests --list           # just show what would run
    python -m tests tests_scoring    # one or more modules by name
    python -m tests --network        # also run the live-API modules
    python -m tests --timeout 60     # per-module timeout, seconds (default 900)

Each module is executed as its own ``python -m tests.<name>`` subprocess rather
than imported into this process. These tests patch module-level settings,
Django managers, and env vars without always restoring them — running them in
one interpreter makes results order-dependent. A subprocess per module is the
same thing the modules are already documented to support, and keeps them
isolated for free.

Discovery is automatic: any ``tests_*.py`` added to this directory is picked up
with no edit here, so this can't drift out of sync the way a hand-kept list in
CLAUDE.md did.
"""

import os
import re
import subprocess
import sys
import time
from pathlib import Path

# Modules that make real network calls with real credentials — excluded unless
# --network is passed, so the default run stays offline and deterministic.
NETWORK_MODULES = {'tests_llm_providers'}

# Per-module wall-clock cap. Generous — tests_forecast does a real LightGBM
# train/predict roundtrip and the model-backed modules may cold-download
# weights on a fresh machine. Exists so a hung test fails the run instead of
# blocking CI until the job-level timeout.
DEFAULT_TIMEOUT = 900

_SUMMARY_RE = re.compile(r'^(\d+) passed / (\d+) failed$', re.M)


def discover() -> list[str]:
    return sorted(p.stem for p in Path(__file__).parent.glob('tests_*.py'))


def run_module(name: str, timeout: int) -> tuple[int, int, float]:
    """Run one test module as a subprocess. Returns (passed, failed, seconds).

    A module that times out, or crashes before reaching its own summary line
    (import error, missing optional dep), is counted as one failure so it can
    never be silently skipped."""
    env = dict(os.environ)
    # tests_forecast needs this to import; harmless for the rest, all of which
    # call _runner.bootstrap_django() themselves.
    env.setdefault('DJANGO_SETTINGS_MODULE', 'settings.base')

    started = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.run(
            [sys.executable, '-m', f'tests.{name}'],
            cwd=Path(__file__).parent.parent,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        stdout, stderr, returncode = proc.stdout, proc.stderr, proc.returncode
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or '')
        stderr = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or '')
        returncode = -1
    elapsed = time.monotonic() - started

    match = None if timed_out else _SUMMARY_RE.search(stdout)
    if match:
        passed, failed = int(match.group(1)), int(match.group(2))
    else:
        passed, failed = 0, 1

    status = 'ok' if returncode == 0 and match else 'FAIL'
    note = f'  TIMEOUT after {timeout}s' if timed_out else ''
    print(f'{status:>4}  {name:<34} {passed:>3} passed  {failed:>3} failed  {elapsed:5.1f}s{note}')

    if status == 'FAIL':
        sys.stdout.write(stdout)
        sys.stderr.write(stderr)

    return passed, failed, elapsed


def main(argv: list[str]) -> int:
    timeout = DEFAULT_TIMEOUT
    if '--timeout' in argv:
        idx = argv.index('--timeout')
        timeout = int(argv[idx + 1])
        argv = argv[:idx] + argv[idx + 2:]

    args = [a for a in argv if not a.startswith('--')]
    flags = {a for a in argv if a.startswith('--')}

    modules = discover()
    if args:
        unknown = [a for a in args if a not in modules]
        if unknown:
            print(f'unknown module(s): {", ".join(unknown)}', file=sys.stderr)
            print(f'available: {", ".join(modules)}', file=sys.stderr)
            return 2
        modules = args
    elif '--network' not in flags:
        modules = [m for m in modules if m not in NETWORK_MODULES]

    if '--list' in flags:
        print('\n'.join(modules))
        return 0

    print(f'Running {len(modules)} test module(s)\n')
    total_passed = total_failed = 0
    failed_modules = []
    started = time.monotonic()

    for name in modules:
        passed, failed, _ = run_module(name, timeout)
        total_passed += passed
        total_failed += failed
        if failed:
            failed_modules.append(name)

    elapsed = time.monotonic() - started
    print(f'\n{total_passed} passed / {total_failed} failed '
          f'across {len(modules)} module(s) in {elapsed:.1f}s')
    if failed_modules:
        print(f'failing module(s): {", ".join(failed_modules)}')
    return 1 if total_failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
