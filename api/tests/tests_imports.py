"""Every `from <our module> import <name>` in the codebase resolves, including the
ones inside functions: those only run with their task, so a renamed helper
otherwise stays unnoticed until the task fails in production. No database or network.

Run standalone:
    DJANGO_SETTINGS_MODULE=settings.base python -m tests.tests_imports
"""

import ast
import importlib
from pathlib import Path

from tests._runner import bootstrap_django, run

_DJANGO_READY = bootstrap_django()

_ROOT = Path(__file__).resolve().parent.parent
_OURS = {p.name for p in _ROOT.iterdir() if p.is_dir() and not p.name.startswith('.') and any(p.glob('*.py'))}


def _imports():
    """Yields (where, module, name) for each import from one of our own packages."""
    for package in sorted(_OURS):
        for path in (_ROOT / package).rglob('*.py'):
            parents = path.relative_to(_ROOT).parts[:-1]
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if not isinstance(node, ast.ImportFrom):
                    continue
                module = node.module or ''
                if node.level:
                    module = '.'.join([*parents[:len(parents) - node.level + 1], *filter(None, [module])])
                if module.split('.')[0] in _OURS:
                    for alias in node.names:
                        yield f'{path.relative_to(_ROOT)}:{node.lineno}', module, alias.name


def _resolves(module, name):
    try:
        if name == '*' or hasattr(importlib.import_module(module), name):
            return True
        importlib.import_module(f'{module}.{name}')
        return True
    except ImportError:
        return False


def test_all_imports_resolve():
    found = list(_imports())
    assert len(found) > 500, 'the scan found suspiciously few imports'
    broken = [f'{where} {module}.{name}' for where, module, name in found if not _resolves(module, name)]
    assert not broken, broken


_TESTS = [test_all_imports_resolve]


if __name__ == '__main__':
    run(_TESTS)
