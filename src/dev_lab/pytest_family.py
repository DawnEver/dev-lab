"""The ``pytest11`` entry point that runs dev-lab's always-on family rows in every repo installing it.

It also puts every test temp dir in a swept system-temp entry (:mod:`dev_lab.dev.testtemp`), and writes a root's
declared IR before collection imports it (:func:`pytest_load_initial_conftests`).

A SHIM OUTSIDE ``dev_lab.dev`` ON PURPOSE, and it imports nothing from dev_lab at load. pytest
loads a ``pytest11`` plugin BEFORE pytest-cov starts measuring, so a module imported at plugin load
has its module-level lines executed unmeasured. The rows live in
:mod:`dev_lab.dev.famtests.alwayson`, and importing it at load pulls ``dev_lab.dev``'s package
``__init__`` with 30-odd modules behind it, every one of them then reading as under-covered in
dev-lab's own runs. So this module defers the import to the collection hook, after measuring starts.
"""

from __future__ import annotations

import importlib
import tomllib
from collections.abc import Generator
from typing import Final

import pytest


#: NO-LOCAL-HEAVY's verdict on THIS host, read at plugin load: before any conftest relocates the machine file for
#: its tests, so the host judged is the one the session started on (:func:`dev_lab.dev.heavyguard.mark_heavy_tests`).
#: lab_commons, not dev_lab, so nothing measured is imported unmeasured.
def _heavy_host() -> str | None:
    try:
        return importlib.import_module('lab_commons.box.heavy').refusal('a test marked heavy_compute')
    except (ValueError, TypeError, OSError) as unreadable:
        return f'NO-LOCAL-HEAVY: the machine file is unreadable ({unreadable}), so no heavy test runs here'


_HEAVY_HOST: Final = _heavy_host()

__all__ = [
    'pytest_collection_modifyitems',
    'pytest_configure',
    'pytest_fixture_setup',
    'pytest_load_initial_conftests',
    'pytest_runtest_call',
    'pytest_runtest_makereport',
    'pytest_runtest_teardown',
    'pytest_sessionfinish',
]

#: The base temp entry this session made, which :func:`pytest_sessionfinish` reclaims.
_MADE: pytest.StashKey[object] = pytest.StashKey()
#: Whether a phase of the test failed, so its ``tmp_path`` is evidence.
_FAILED: pytest.StashKey[bool] = pytest.StashKey()


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config: pytest.Config) -> None:
    """Write the root's declared IR before any conftest imports its package (:func:`dev_lab.dev.irschema.generated`).

    The generated modules are git-ignored, so a fresh tree -- a worktree, a serve host's run tree -- has none, and
    its collection died on ``No module named '<pkg>.generated'`` (2026-12-17). Only a root declaring
    ``[tool.dev_lab.ir_schema]`` imports anything of dev_lab here; a malformed one stops pytest naming its door.
    """
    root = early_config.rootpath
    try:
        manifest = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    except OSError, tomllib.TOMLDecodeError:
        return
    declared = 'ir_schema' in manifest.get('tool', {}).get('dev_lab', {})
    if declared and (why := importlib.import_module('dev_lab.dev.irschema').generated(root)):
        raise pytest.UsageError(why)


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    """Put pytest's base temp in a swept system-temp entry (:func:`dev_lab.dev.testtemp.configure`) first."""
    config.stash[_MADE] = importlib.import_module('dev_lab.dev.testtemp').configure(config)
    config.addinivalue_line('markers', 'needs(*names): what the test needs (dev_lab.dev.needs); missing FAILS')


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Reclaim the base temp entry this session made (:func:`dev_lab.dev.testtemp.release`)."""
    config = session.config
    importlib.import_module('dev_lab.dev.testtemp').release(
        config.stash.get(_MADE, None),
        passed=exitstatus in {pytest.ExitCode.OK, pytest.ExitCode.NO_TESTS_COLLECTED},
        policy=str(config.getini('tmp_path_retention_policy')),
    )


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Remember that *item* failed, in whichever phase."""
    report = yield
    item.stash[_FAILED] = item.stash.get(_FAILED, False) or report.failed
    return report


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item: pytest.Item) -> Generator[None, object, object]:
    """Reclaim the ``tmp_path`` of a test that did not fail once its fixtures are down: a red run keeps its reds'.

    pytest keeps every test's directory of a failed run (``tmp_path_retention_policy`` is ``all`` unless a repo says
    otherwise): one red of thousands left 0.6 to 1.2 GB, and four such runs a day filled a shared host (2026-12-27).
    """
    made = item.funcargs.get('tmp_path') if isinstance(item, pytest.Function) else None
    result = yield
    if made is not None and not item.stash.get(_FAILED, False):
        importlib.import_module('dev_lab.dev.testtemp').reclaim(made)
    return result


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(fixturedef: pytest.FixtureDef[object]) -> Generator[None, object, object]:
    """Make every ``pytester`` sandbox its own pytest root (:func:`dev_lab.dev.testtemp.bound_sandbox`)."""
    value = yield
    if fixturedef.argname == 'pytester':
        importlib.import_module('dev_lab.dev.testtemp').bound_sandbox(value)
    return value


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(session: pytest.Session, config: pytest.Config, items: list[pytest.Item]) -> None:
    """Refuse unregistered needs and cost markers, plan by the ledger, xfail heavy tests here, append always-on rows."""
    importlib.import_module('dev_lab.dev.needs').refuse_unregistered(items, root=config.rootpath)
    cost = importlib.import_module('dev_lab.dev.testcost')
    cost.refuse_cost_markers(items)
    cost.schedule(config, items, budget=cost.read_budget())
    importlib.import_module('dev_lab.dev.heavyguard').mark_heavy_tests(items, why=_HEAVY_HOST)
    importlib.import_module('dev_lab.dev.famtests.alwayson').append_rows(session, config, items)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_call(item: pytest.Item) -> None:
    """A need of *item* missing on this host is named (:func:`dev_lab.dev.needs.judge`): failed when produced.

    In the CALL phase, so a produced run's outcome is ``failed`` -- a red of the test, not a setup error of its
    fixtures; a measure's is a named skip, NOT RUNNABLE HERE.
    """
    module = importlib.import_module('dev_lab.dev.needs')
    if module.declared(item, root=item.config.rootpath):
        host = module.Host.this()
        producing = bool(host.environ.get(importlib.import_module('dev_lab.dev.producer').PRODUCING_VAR))
        module.judge(item, root=item.config.rootpath, host=host, producing=producing)
