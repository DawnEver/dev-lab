"""Two clones of one ledger racing: a ``B<n>``, ``D<n>``, ``O<n>`` minted on both is never published twice.

The origin is a LOCAL bare repository. The machine's clone mints while another clone pushes the same number first;
the publish renumbers the local, unpublished id, rewrites its references in one commit and says so. The planted
control: a clone that sees origin's mint before numbering takes the next free number and says nothing.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import taskbacklog, taskpublish
from dev_lab.dev._task_io import commit

_GIT = shutil.which('git') or 'git'
_SLUG = 'field'


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, '-C', str(root), *args], check=True, capture_output=True, text=True, encoding='utf-8'
    ).stdout.strip()


@pytest.fixture
def clones(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path]:
    for key, value in {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't',
                       'GIT_COMMITTER_EMAIL': 't@x'}.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(taskpublish, '_sleep', lambda _s: None)
    origin = tmp_path / 'origin.git'
    subprocess.run([_GIT, 'init', '-q', '--bare', str(origin)], check=True, capture_output=True)
    mine = plant_ledger()
    _git(mine, 'remote', 'add', 'origin', str(origin))
    (mine / '.gitattributes').write_text('JOURNAL.md merge=union\n', encoding='utf-8')
    open_task(mine, _SLUG)
    (mine / _SLUG / 'JOURNAL.md').write_text('- 2026-12-01 opened: the task\n', encoding='utf-8')
    commit(mine, 'seed', '.gitattributes', _SLUG)
    other = tmp_path / 'other'
    subprocess.run([_GIT, 'clone', '-q', str(origin), str(other)], check=True, capture_output=True)
    return mine, other


def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """The local mint lands before origin moves: it numbers from its own copy and is not yet published."""
    monkeypatch.setattr(taskpublish, 'refresh', lambda _root: None)
    monkeypatch.setattr(taskpublish, 'publish', lambda _root: None)


def _append(root: Path, path: str, line: str) -> None:
    with (root / path).open('a', encoding='utf-8', newline='\n') as out:
        out.write(line + '\n')


def test_a_backlog_item_minted_on_both_clones_is_renumbered_locally_with_its_references(
    clones: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mine, other = clones
    with monkeypatch.context() as m:
        _offline(m)
        assert taskbacklog.add(mine, _SLUG, 'mine', source='#1', estimate='1d').id == 'B1'
        _append(mine, f'{_SLUG}/JOURNAL.md', '- 2026-12-02 progress: B1 queued for the solver')
        commit(mine, 'journal', f'{_SLUG}/JOURNAL.md')
    assert taskbacklog.add(other, _SLUG, 'theirs', source='#2', estimate='2d').id == 'B1'
    capsys.readouterr()
    assert taskpublish.publish(mine) is None
    said = capsys.readouterr().err
    assert 'B1 renumbered to B2: origin took B1 concurrently' in said
    origin = Path(_git(mine, 'remote', 'get-url', 'origin'))
    queue = _git(origin, 'show', f'HEAD:{_SLUG}/BACKLOG.md').splitlines()
    assert queue == ['- B1 open 2d #2 -- theirs', '- B2 open 1d #1 -- mine'], 'both items kept, none merged'
    assert '- 2026-12-02 progress: B2 queued for the solver' in _git(origin, 'show', f'HEAD:{_SLUG}/JOURNAL.md')


def test_a_journal_item_and_decision_minted_on_both_clones_are_renumbered_locally(
    clones: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mine, other = clones
    journal = f'{_SLUG}/JOURNAL.md'
    with monkeypatch.context() as m:
        _offline(m)
        _append(mine, journal, '- 2026-12-02 O1 open: mine')
        _append(mine, journal, '- 2026-12-02 D1: mine, per O1')
        commit(mine, 'mine', journal)
    _append(other, journal, '- 2026-12-02 O1 open: theirs')
    _append(other, journal, '- 2026-12-02 D1: theirs')
    commit(other, 'theirs', journal)
    capsys.readouterr()
    assert taskpublish.publish(mine) is None
    said = capsys.readouterr().err
    assert 'O1 renumbered to O2: origin took O1 concurrently' in said
    assert 'D1 renumbered to D2: origin took D1 concurrently' in said
    origin = Path(_git(mine, 'remote', 'get-url', 'origin'))
    lines = _git(origin, 'show', f'HEAD:{journal}').splitlines()
    assert {'- 2026-12-02 O1 open: theirs', '- 2026-12-02 D1: theirs', '- 2026-12-02 O2 open: mine',
            '- 2026-12-02 D2: mine, per O2'} <= set(lines)  # fmt: skip


def test_a_clone_that_sees_origin_first_numbers_next_free_and_renumbers_nothing(
    clones: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    mine, other = clones
    taskbacklog.add(other, _SLUG, 'theirs', source='#2', estimate='2d')
    capsys.readouterr()
    assert taskbacklog.add(mine, _SLUG, 'mine', source='#1', estimate='1d').id == 'B2'
    assert 'renumbered' not in capsys.readouterr().err
