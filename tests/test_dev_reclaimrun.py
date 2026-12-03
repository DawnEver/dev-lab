"""Reclaim runs in the workflow: safe (a real edit is kept, its outputs go home first) and never blocking.

Planted on a real repository, both sides of every line the 2026-10-27 ruling drew: a tree with a real edit is
KEPT and listed in the run's log; one differing only in CR/LF, and one changing only a DECLARED generated path,
are reclaimed with their branches; a tree's ``output/logs`` lands in the main checkout before the tree goes; a
tree whose index moved within the hour is a live session and kept; a held lock makes a second run a no-op; and
the session-start hook acts only from a main checkout.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from dev_lab.dev import reclaimrun
from dev_lab.dev.agent_wiring import WIRING
from dev_lab.dev.backgroundrun import RECLAIM_LOCK as LOCK_NAME
from dev_lab.dev.backgroundrun import held, main_checkout
from dev_lab.dev.famtests.visibility import plant_checkout
from dev_lab.dev.githooks.table import ADVISORY, base_rows, merge
from dev_lab.dev.reclaim import blockers, orphan_reason, repository_at
from dev_lab.dev.reclaimrun import main, run

_GIT = shutil.which('git') or 'git'
_BRANCHSET = "\n[tool.dev_lab.branchset]\ntrunk = 'main'\nsessions = []\n"
_GENERATED = "\n[tool.dev_lab.worktrees]\ngenerated = ['uv.lock']\n"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, *args], cwd=cwd, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60
    ).stdout


def _free(_: Path) -> bool:
    return False


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _quiet(tree: Path) -> None:
    """Age *tree*'s HEAD and reflog past the live-session window."""
    heads = _git(tree, 'rev-parse', '--path-format=absolute', '--git-path', 'HEAD', '--git-path', 'logs/HEAD')
    old = time.time() - 2 * 3600
    for head in heads.splitlines():
        os.utime(head, (old, old))


def _planted(tmp_path: Path) -> Path:
    work = plant_checkout(tmp_path, trunk='main').work
    _git(work, 'config', 'core.autocrlf', 'false')
    _write(work / '.gitignore', b'.claude/\n.venv/\n.venvs/\noutput/\n')
    _write(work / 'text.txt', b'a\nb\n')
    _write(work / 'uv.lock', b'v1\n')
    with (work / 'pyproject.toml').open('a', encoding='utf-8') as handle:
        handle.write(_BRANCHSET + _GENERATED)
    _git(work, 'add', '.gitignore', 'text.txt', 'uv.lock', 'pyproject.toml')
    _git(work, 'commit', '-q', '-m', 'plant')
    _git(work, 'push', '-q', 'origin', 'main')
    home = work / '.claude' / 'worktrees'
    for name in ('edited', 'crlf', 'generated', 'live'):
        _git(work, 'worktree', 'add', '-q', '-b', name, str(home / name), 'origin/main')
    _write(home / 'edited' / 'text.txt', b'a\nREAL EDIT\n')
    _write(home / 'crlf' / 'text.txt', b'a\r\nb\r\n')
    _write(home / 'generated' / 'uv.lock', b'v2\n')
    for name in ('edited', 'crlf', 'generated'):
        _quiet(home / name)
    return work


@pytest.fixture
def planted(tmp_path: Path) -> Path:
    return _planted(tmp_path)


def test_only_real_tracked_edits_block(planted: Path) -> None:
    home = planted / '.claude' / 'worktrees'
    assert blockers(home / 'edited') == ('text.txt',)
    assert blockers(home / 'crlf') == (), 'a CR/LF-only difference is not work'
    assert blockers(home / 'generated', ('uv.lock',)) == (), 'a declared generated path is not work'
    assert blockers(home / 'generated') == ('uv.lock',), 'undeclared, the same change IS work'


def test_a_run_reclaims_the_landed_keeps_the_edited_and_logs_both(planted: Path) -> None:
    home = planted / '.claude' / 'worktrees'
    log = run(planted, occupied=_free)
    assert log is not None
    assert log.parent.name == 'reclaim'
    assert log.parent.parent.parent.parent.parent == planted / 'output' / 'logs'
    text = log.read_text(encoding='utf-8')
    for gone in ('crlf', 'generated'):
        assert not (home / gone).exists(), gone
        assert f'deleted  local   {gone}' in text, text
    for kept, why in (('edited', 'tracked changes'), ('live', 'live session: its HEAD moved')):
        assert (home / kept).is_dir(), kept
        assert any(line.startswith('kept') and kept in line and why in line for line in text.splitlines()), text
    assert (home / 'edited' / 'text.txt').read_bytes() == b'a\nREAL EDIT\n', 'a real edit is never touched'
    assert set(_git(planted, 'branch', '--format=%(refname:short)').split()) == {'main', 'edited', 'live'}


def test_a_batch_bounds_the_removals_and_defers_the_rest(planted: Path) -> None:
    log = run(planted, batch=1, budget_s=None, occupied=_free)
    assert log is not None
    lines = log.read_text(encoding='utf-8').splitlines()
    assert sum(line.startswith('removed') for line in lines) == 1
    assert sum(line.startswith('deferred') for line in lines) == 1


def test_a_held_lock_makes_the_second_run_a_no_op(planted: Path) -> None:
    home = planted / '.claude' / 'worktrees'
    with held(planted) as first:
        assert first
        assert run(planted, occupied=_free) is None
    assert (home / 'crlf').is_dir(), 'the blocked run touched nothing'
    assert not (planted / '.git' / LOCK_NAME).exists(), 'the lock is released'


def test_a_stale_lock_is_taken_over(planted: Path) -> None:
    lock = planted / '.git' / LOCK_NAME
    lock.write_text('1\n', encoding='utf-8')
    old = time.time() - 7 * 3600
    os.utime(lock, (old, old))
    assert run(planted, occupied=_free) is not None


def test_session_start_detaches_from_a_main_checkout_only(planted: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[Path] = []
    monkeypatch.setattr(reclaimrun, 'detach', lambda root, **_: started.append(root))
    linked = planted / '.claude' / 'worktrees' / 'live'
    assert main_checkout(linked) is None
    assert main_checkout(planted) == planted.resolve()
    for cwd in (linked, planted):
        assert main(['--session-start'], stdin=io.StringIO(json.dumps({'cwd': str(cwd)}))) == 0
    assert started == [planted.resolve()], 'a linked tree is somebody lease: no run'


def test_the_kit_wires_the_reclaim_at_session_start() -> None:
    wired = [(w.events, w.argv, w.once) for w in WIRING if w.module == 'dev_lab.dev.reclaimrun']
    assert wired == [(('SessionStart',), ('--session-start',), True)]


def test_background_from_any_tree_detaches_one_run_of_its_main_checkout(
    planted: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A git hook fires in whichever tree pushed or merged; the run it detaches is the main checkout's."""
    started: list[Path] = []
    monkeypatch.setattr(reclaimrun, 'detach', lambda root, **_: started.append(root))
    for cwd in (planted / '.claude' / 'worktrees' / 'live', planted):
        assert main(['--background', '--root', str(cwd)]) == 0
    assert started == [planted.resolve(), planted.resolve()]
    outside = tmp_path / 'not-a-repo'
    outside.mkdir()
    assert main(['--background', '--root', str(outside)]) == 0
    assert len(started) == 2, 'CONTROL: outside git nothing is detached'


def test_a_merge_detaches_the_reclaim_at_one_advisory_stage() -> None:
    """ONE git trigger beside SessionStart: a tree is reclaimable once its branch LANDS, which a merge takes in.

    PLANTED CONTROL: no other stage carries the row -- a push lands nothing and a checkout frees no tree.
    """
    table = merge(base_rows(), {})
    rows = [(stage, hook) for stage, hooks in table.items() for hook in hooks if hook.id == 'reclaim']
    assert [stage for stage, _ in rows] == ['post-merge']
    [(stage, hook)] = rows
    assert stage in ADVISORY, 'the merge is done; the row never judges it'
    assert hook.run == ('python', '-m', 'dev_lab.dev.reclaimrun', '--background')
    assert hook.always_run


def test_a_detach_that_cannot_start_never_fails_the_hook(planted: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(_root: Path, **_: object) -> None:
        raise OSError(13, 'spawn refused')

    monkeypatch.setattr(reclaimrun, 'detach', refused)
    assert main(['--background', '--root', str(planted)]) == 0


def test_a_main_checkout_or_any_repository_is_never_a_lease_to_delete(tmp_path: Path) -> None:
    """PLANTED (incident 2026-10-27): the main checkout, a directory holding it, and a nested repository are refused."""
    main = tmp_path / 'repo'
    (main / '.git').mkdir(parents=True)
    nested = main / '.claude' / 'worktrees' / 'clone'
    (nested / '.git').mkdir(parents=True)
    linked = main / '.claude' / 'worktrees' / 'lane'
    linked.mkdir(parents=True)
    (linked / '.git').write_text('gitdir: ../../../.git/worktrees/lane\n', encoding='utf-8')
    assert 'main checkout' in repository_at(main, main)
    assert 'main checkout' in repository_at(main, tmp_path)
    assert 'is a repository' in repository_at(main, nested)
    assert repository_at(main, linked) == '', 'CONTROL: an ordinary linked worktree may be reclaimed'


def test_a_severed_worktree_is_kept_and_an_ordinary_orphan_goes(tmp_path: Path) -> None:
    """PLANTED (incident 2026-10-27): a former worktree whose repository record is gone keeps its files."""
    severed = tmp_path / 'severed'
    severed.mkdir()
    (severed / '.git').write_text('gitdir: C:/gone/.git/worktrees/severed', encoding='utf-8')
    (severed / 'edit.py').write_text('only copy', encoding='utf-8')
    plain = tmp_path / 'plain'
    plain.mkdir()
    assert 'severed' in orphan_reason(severed, lambda _p: False)
    assert orphan_reason(plain, lambda _p: False) == '', 'CONTROL: an ordinary orphan directory may go'


def _committed(tree: Path, name: str) -> None:
    _write(tree / f'{name}.txt', name.encode())
    _git(tree, 'add', f'{name}.txt')
    _git(tree, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', name)


def test_a_pushed_clean_tree_is_reclaimed_and_an_unpushed_or_dirty_one_kept(planted: Path) -> None:
    """User 2026-12-03: a clean, quiet tree whose commits origin holds is regenerable; unpushed or dirty work stays."""
    home = planted / '.claude' / 'worktrees'
    for name in ('pushed', 'unpushed', 'dirty'):
        _git(planted, 'worktree', 'add', '-q', '-b', name, str(home / name), 'origin/main')
        _committed(home / name, name)
    _git(home / 'pushed', 'push', '-q', 'origin', 'pushed')
    _git(home / 'dirty', 'push', '-q', 'origin', 'dirty')
    _write(home / 'dirty' / 'text.txt', b'a\nUNCOMMITTED\n')
    for name in ('pushed', 'unpushed', 'dirty'):
        _quiet(home / name)
    log = run(planted, occupied=_free)
    assert log is not None
    text = log.read_text(encoding='utf-8')
    assert not (home / 'pushed').exists(), text
    assert (home / 'unpushed' / 'unpushed.txt').is_file(), 'CONTROL: an unpushed commit is never touched'
    assert (home / 'dirty' / 'text.txt').read_bytes() == b'a\nUNCOMMITTED\n', 'CONTROL: a dirty tree is kept'


def test_a_live_process_keeps_a_pushed_clean_tree(planted: Path) -> None:
    home = planted / '.claude' / 'worktrees'
    _git(planted, 'worktree', 'add', '-q', '-b', 'held', str(home / 'held'), 'origin/main')
    _quiet(home / 'held')
    assert run(planted, occupied=lambda path: path.name == 'held') is not None
    assert (home / 'held').is_dir()


def test_a_removed_tree_takes_its_own_cargo_target_and_environments(planted: Path) -> None:
    tree = planted / '.claude' / 'worktrees' / 'crlf'
    _write(tree / 'output' / 'cache' / 'cargo' / 'debug' / 'lib.rlib', b'x')
    _write(tree / '.venvs' / 'gen-1' / 'pyvenv.cfg', b'x')
    assert run(planted, occupied=_free) is not None
    assert not tree.exists(), 'the whole tree, its target dir and .venvs generations went in one lossless removal'


def test_the_run_is_bounded_by_time_not_count(planted: Path) -> None:
    assert reclaimrun.BATCH == 0, 'no count bound: the backlog drains'
    log = run(planted, budget_s=0.0, occupied=_free)
    assert log is not None
    lines = log.read_text(encoding='utf-8').splitlines()
    assert not any(line.startswith('removed') for line in lines)
    assert sum('time budget' in line for line in lines) == 2, lines


def test_every_stop_detaches_the_reclaim_of_the_sessions_repository(
    planted: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dev_lab.dev import machinehooks  # noqa: PLC0415

    started: list[Path] = []
    monkeypatch.setattr(reclaimrun, 'detach', lambda root, **_: started.append(root))
    machinehooks.run('Stop', {'cwd': str(planted / '.claude' / 'worktrees' / 'live')}, out=io.StringIO())
    assert started == [planted.resolve()]
