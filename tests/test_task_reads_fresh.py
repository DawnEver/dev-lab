"""A LEDGER READER ANSWERS FROM A FRESH LEDGER (v1, 2026-12-04: a clone behind origin answered D505 "not found").

Every reader that answers from the ledger -- ``task rulings``, ``decide``'s numbering, ``ratify``, the
``User-Ruling`` trailer guard and the SessionStart rulings digest -- first fetches the clone's origin through the
netverb door and fast-forwards a clean clone (:func:`dev_lab.dev.taskpublish.refresh`). One that cannot be made
fresh says how far behind it is (or why it is unverified) with the door, and never answers "not found" from it.

The origin is a LOCAL bare repository: no test reaches the network. The planted controls: an origin made
unreachable, a clone diverged from origin, and a clone with a tracked change.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import _frozen_since, task, taskmodules, taskpublish
from dev_lab.dev._frozen_rows import Citation, citation_problems
from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev.frozen import Freeze

_GIT = shutil.which('git') or 'git'
_SLUG = 'v1-migration'
_ROWS = '- 2026-12-01 D1: (user) deploy-fleet skips Cirrus\n'
_LANDED = '- 2026-12-04 D2: (user, 2026-12-04, session s) NO goal file -- user words: "no goal file"\n'


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, '-C', str(root), *args], check=True, capture_output=True, text=True, encoding='utf-8'
    ).stdout.strip()


@pytest.fixture
def clone(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The machine ledger clone, in sync with a bare origin, holding task ``v1-migration`` with D1."""
    for key, value in {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't',
                       'GIT_COMMITTER_EMAIL': 't@x'}.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(taskpublish, '_sleep', lambda _s: None)
    monkeypatch.setattr(taskpublish, '_spawn', taskpublish.drain)  # the background publisher, run inline
    origin = tmp_path / 'origin.git'
    subprocess.run([_GIT, 'init', '-q', '--bare', str(origin)], check=True, capture_output=True)
    root = plant_ledger()
    _git(root, 'remote', 'add', 'origin', str(origin))
    open_task(root, _SLUG)
    (root / _SLUG / 'JOURNAL.md').write_text(_ROWS, encoding='utf-8')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-q', '-m', 'seed')
    _git(root, 'push', '-q', '-u', 'origin', 'HEAD')
    return root


def _land_upstream(clone: Path, tmp_path: Path, text: str = _LANDED) -> None:
    """Another seat's clone appends *text* to the journal and pushes it to origin."""
    other = tmp_path / 'other'
    _git(tmp_path, 'clone', '-q', _git(clone, 'remote', 'get-url', 'origin'), str(other))
    with (other / _SLUG / 'JOURNAL.md').open('a', encoding='utf-8', newline='\n') as out:
        out.write(text)
    _git(other, 'commit', '-q', '-am', 'landed elsewhere')
    _git(other, 'push', '-q', 'origin', 'HEAD')


def _unreachable(clone: Path) -> None:
    _git(clone, 'remote', 'set-url', 'origin', str(clone.parent / 'gone.git'))


def test_a_clean_clone_behind_origin_is_fast_forwarded(clone: Path, tmp_path: Path) -> None:
    _land_upstream(clone, tmp_path)
    assert taskpublish.refresh(clone) is None
    assert _git(clone, 'rev-parse', 'HEAD') == _git(clone, 'rev-parse', '@{u}')


def test_a_clone_without_origin_is_silent() -> None:
    assert taskpublish.refresh(plant_ledger()) is None


def test_an_unreachable_origin_is_named_unverified_with_the_door(clone: Path) -> None:
    _unreachable(clone)
    said = taskpublish.refresh(clone)
    assert said is not None
    assert 'unverified' in said
    assert taskpublish.door(clone) in said


def test_a_diverged_or_dirty_clone_names_how_far_behind_and_stays(clone: Path, tmp_path: Path) -> None:
    _land_upstream(clone, tmp_path)
    (clone / _SLUG / 'TASK.md').write_text('---\nauthority: a1\nstatus: open\nx: y\n---\n', encoding='utf-8')
    head = _git(clone, 'rev-parse', 'HEAD')
    said = taskpublish.refresh(clone)
    assert said is not None
    assert '1 commit behind' in said
    assert taskpublish.door(clone) in said
    assert _git(clone, 'rev-parse', 'HEAD') == head, 'a dirty clone is never moved'
    _git(clone, 'commit', '-q', '-am', 'local only')
    said = taskpublish.refresh(clone)
    assert said is not None
    assert '1 commit behind' in said
    assert 'fast-forward' in said


def test_rulings_reads_a_ruling_that_landed_only_on_origin(clone: Path, tmp_path: Path) -> None:
    _land_upstream(clone, tmp_path)
    assert 'D2' in task.rulings(_SLUG, ['goal'])


def test_rulings_never_answers_not_found_from_an_unverified_ledger(clone: Path, tmp_path: Path) -> None:
    _land_upstream(clone, tmp_path)
    _unreachable(clone)
    with pytest.raises(TaskRefused, match='unverified') as refused:
        task.rulings(_SLUG, ['goal'])
    assert taskpublish.door(clone) in str(refused.value)
    said: list[str] = []
    assert 'D1' in task.rulings(_SLUG, ['Cirrus'], say=said.append)
    assert any('unverified' in s for s in said), 'a found ruling still names the stale ledger'


def test_decide_numbers_from_origin_and_refuses_on_a_stale_ledger(clone: Path, tmp_path: Path) -> None:
    _land_upstream(clone, tmp_path)
    assert task.decide(_SLUG, 'Cirrus stays declared', date='2026-12-04').startswith('- 2026-12-04 D3: ')
    (tmp_path / 'again').mkdir()
    _land_upstream(clone, tmp_path / 'again', '- 2026-12-04 D4: elsewhere\n')
    _unreachable(clone)
    with pytest.raises(TaskRefused, match=r'decide refused.*unverified'):
        task.decide(_SLUG, 'another', date='2026-12-04')


def test_ratify_of_a_row_missing_from_a_stale_ledger_names_the_staleness(clone: Path) -> None:
    _unreachable(clone)
    with pytest.raises(TaskRefused, match=r'(?s)holds 0 rows minting D9.*unverified'):
        task.ratify(_SLUG, 9, reason='no goal file', session='s')


def test_the_trailer_guard_names_a_stale_ledger_instead_of_not_found(clone: Path) -> None:
    def journal(_slug: str) -> str:
        return (clone / _SLUG / 'JOURNAL.md').read_text(encoding='utf-8')

    (problem,) = citation_problems([Citation(_SLUG, 2)], None, journal, stale='the tasks ledger is 3 commits behind')
    assert 'records no decision D2' in problem
    assert 'the tasks ledger is 3 commits behind' in problem
    (problem,) = citation_problems([Citation(_SLUG, 2)], None, journal)
    assert 'behind' not in problem


def test_the_trailer_guard_reads_a_ruling_that_landed_only_on_origin(clone: Path, tmp_path: Path) -> None:
    _land_upstream(clone, tmp_path)
    _git(clone, 'remote', 'remove', 'origin')  # no last-fetched upstream either: only a fetch can find D2
    _git(clone, 'remote', 'add', 'origin', str(tmp_path / 'origin.git'))
    work = tmp_path / 'work'
    (work / 'data').mkdir(parents=True)
    _git(tmp_path, 'init', '-q', str(work))
    (work / 'data' / 'speed.toml').write_text('[speed]  # RULED D1\nmax = 1\n', encoding='utf-8')
    _git(work, 'add', '-A')
    _git(work, 'commit', '-q', '-m', 'seed')
    (work / 'data' / 'speed.toml').write_text('[speed]  # RULED D1\nmax = 2\n', encoding='utf-8')
    _git(work, 'add', '-A')
    freeze = Freeze(frozen={}, rows=frozenset({'data'}))
    assert _frozen_since.row_problems(work, freeze, 'raise it') != [], 'the control: an uncited RULED change'
    assert _frozen_since.row_problems(work, freeze, f'raise it\n\nUser-Ruling: {_SLUG}/D2\n') == []


def test_the_session_start_digest_reads_a_fresh_ledger(
    clone: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _land_upstream(clone, tmp_path)
    work = tmp_path / 'work'
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setattr(taskmodules, 'rulings_digest', lambda _cwd: (clone / _SLUG / 'JOURNAL.md').read_text('utf-8'))
    assert taskmodules.main(['session-start']) == 0
    assert 'D2' in capsys.readouterr().out
    _unreachable(clone)
    assert taskmodules.main(['session-start']) == 0
    assert 'unverified' in capsys.readouterr().out
