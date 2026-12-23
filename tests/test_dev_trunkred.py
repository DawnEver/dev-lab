"""TRUNK RED IS FILED AS WORK (dev_lab.dev.trunkred; user ruling integrator D178, item 1)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, cast

from _task_ledger import open_task

from dev_lab.dev import taskbacklog, taskledger, trunkred
from dev_lab.dev.trunkred import Red, file_reds, owner_of, raise_site

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

SHA = 'a' * 40
GREEN = 'b' * 40
_NO_FORGE = cast('Client', None)  # every forge read is planted


def _write(ledger: Path, slug: str, queue: list[taskbacklog.Item]) -> None:
    path = ledger / slug / taskbacklog.FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(one.line + '\n' for one in queue), encoding='utf-8')


def _add(ledger: Path, slug: str, title: str, *, source: str, estimate: str) -> taskbacklog.Item:
    """``taskbacklog.add`` without the ledger's git."""
    queue = taskbacklog.items(ledger, slug)
    item = taskbacklog.Item(f'B{len(queue) + 1}', 'open', float(estimate.removesuffix('d')), source, title)
    _write(ledger, slug, [*queue, item])
    return item


def _done(ledger: Path, slug: str, item_id: str) -> taskbacklog.Item:
    """``taskbacklog.done`` without the ledger's git."""
    queue = taskbacklog.items(ledger, slug)
    found = next(one for one in queue if one.id == item_id)
    item = taskbacklog.Item(found.id, 'done', found.days, found.source, found.title)
    _write(ledger, slug, [item if one.id == item_id else one for one in queue])
    return item


def _ledger(tmp_path: Path) -> tuple[Path, Path]:
    ledger, root = tmp_path / 'ledger', tmp_path / 'repo'
    open_task(ledger, 'models', extra='modules: ["src/pkg/models"]\nseat: SEAT-M\n')
    open_task(ledger, 'checks', extra='modules: ["tests/architecture"]\n')
    open_task(ledger, 'integrator')
    (root / 'src' / 'pkg' / 'models').mkdir(parents=True)
    return ledger, root


def _rows(ledger: Path, slug: str) -> list[taskbacklog.Item]:
    return taskbacklog.items(ledger, slug)


def test_the_raise_site_is_the_first_path_line_the_reason_names() -> None:
    assert raise_site('E   AssertionError\nsrc\\pkg\\models\\a.py:12: in f') == 'src/pkg/models/a.py:12'
    assert raise_site('no location') == 'unknown'


def test_each_failing_test_maps_to_the_task_owning_it(tmp_path: Path) -> None:
    """PLANTED CONTROL: a mirrored unit test, a test its own module covers, a named path, and an unowned one."""
    ledger, root = _ledger(tmp_path)
    assert owner_of(ledger, root, Red('tests/unit/models/test_a.py::test_x')) == 'models'
    assert owner_of(ledger, root, Red('tests/architecture/test_rule.py::test_r')) == 'checks'
    assert owner_of(ledger, root, Red('tests/test_lint.py::test_l', 'src/pkg/models/b.py violates it')) == 'models'
    assert owner_of(ledger, root, Red('tests/test_other.py::test_o', 'x.py:3')) == 'integrator'


def test_a_red_is_filed_once_per_raise_site_and_closed_when_green(tmp_path: Path) -> None:
    """PLANTED CONTROL: two sites of one test are two rows; a second tick files nothing; green closes both."""
    ledger, root = _ledger(tmp_path)
    test = 'tests/unit/models/test_a.py::test_x'
    reds = [Red(test, 'src/pkg/models/a.py:12: boom'), Red(test, 'src/pkg/models/a.py:40: bang')]
    said = file_reds(ledger, root, SHA, reds, add=_add, done=_done)
    assert len(said) == 2
    first = _rows(ledger, 'models')
    assert [one.state for one in first] == ['open', 'open']
    assert first[0].title.startswith(f'[trunk-red {reds[0].key}] {test} raised at src/pkg/models/a.py:12')
    assert first[0].source == f'trunk@{SHA[:12]}'
    assert file_reds(ledger, root, SHA, reds, add=_add, done=_done) == []
    assert len(_rows(ledger, 'models')) == 2
    closed = file_reds(ledger, root, GREEN, [], add=_add, done=_done)
    assert len(closed) == 2
    assert [one.state for one in _rows(ledger, 'models')] == ['done', 'done']


def test_a_red_still_failing_stays_open_while_another_turns_green(tmp_path: Path) -> None:
    ledger, root = _ledger(tmp_path)
    keep, heal = Red('tests/unit/models/test_a.py::test_x', 'a.py:1'), Red('tests/other.py::test_y', 'b.py:2')
    file_reds(ledger, root, SHA, [keep, heal], add=_add, done=_done)
    file_reds(ledger, root, GREEN, [keep], add=_add, done=_done)
    assert [one.state for one in _rows(ledger, 'models')] == ['open']
    assert [one.state for one in _rows(ledger, 'integrator')] == ['done']


def test_an_unreachable_ledger_is_said_never_raised(tmp_path: Path, monkeypatch) -> None:
    """PLANTED CONTROL: the tick on a red tip with no ledger says why and returns."""

    def unresolved() -> Path:
        raise taskledger.LedgerUnresolvedError

    monkeypatch.setattr(trunkred, 'git_out', lambda *_a: SHA)
    monkeypatch.setattr(trunkred, 'reds_at', lambda _c, _s: [Red('tests/t.py::t', 'x.py:1')])
    monkeypatch.setattr(trunkred.taskledger, 'ledger', unresolved)
    (line,) = trunkred.tick(tmp_path, _NO_FORGE, 'integrate/main')
    assert 'could not be filed' in line


def test_an_unjudged_tip_files_nothing(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(trunkred, 'git_out', lambda *_a: SHA)
    monkeypatch.setattr(trunkred, 'reds_at', lambda _c, _s: None)
    assert trunkred.tick(tmp_path, _NO_FORGE, 'integrate/main') == []
