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
    _write(work / '.gitignore', b'.claude/\n.venv/\noutput/\n')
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
    log = run(planted, batch=1, occupied=_free)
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


def test_a_spent_budget_still_logs_every_tree_as_deferred(planted: Path) -> None:
    home = planted / '.claude' / 'worktrees'
    log = run(planted, occupied=_free, budget_s=0)
    assert log is not None
    lines = log.read_text(encoding='utf-8').splitlines()
    assert sum(line.startswith('deferred') and 'time budget' in line for line in lines) >= 4, lines
    assert any(line.startswith('budget') for line in lines), 'the log says the run stopped on its budget'
    assert (home / 'crlf').is_dir(), 'a deferred tree is never removed'


def _origin_offline(monkeypatch: pytest.MonkeyPatch, gates: dict[str, str] | None) -> None:
    monkeypatch.setattr(reclaimrun, '_origin', lambda *_a: None)
    monkeypatch.setattr(reclaimrun.boardroll, 'tick', lambda _root: ())
    monkeypatch.setattr(reclaimrun, 'gates_or_none', lambda _root, _say: gates)


def test_a_tree_at_a_sha_an_open_pr_holds_is_spared(planted: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """v1 #705 c188472: a review worktree or a LAND's head is a named gate, kept with its cause."""
    home = planted / '.claude' / 'worktrees'
    held = _git(home / 'crlf', 'rev-parse', 'HEAD').strip()
    _origin_offline(monkeypatch, {held[:10]: 'PR #7 holds a LAND at ' + held[:10]})
    log = run(planted, occupied=_free, origin=True)
    assert log is not None
    text = log.read_text(encoding='utf-8')
    assert (home / 'crlf').is_dir()
    assert (home / 'generated').is_dir(), 'both trees sit at the same held sha'
    assert 'a named gate: PR #7 holds a LAND at' in text, text


def test_an_unread_forge_removes_no_tree(planted: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = planted / '.claude' / 'worktrees'
    _origin_offline(monkeypatch, None)
    assert run(planted, occupied=_free, origin=True) is not None
    assert (home / 'crlf').is_dir()
    assert (home / 'generated').is_dir()


def test_session_start_says_each_reclaimed_tree_and_its_cause_once(
    planted: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v1 #705 c188472: what a run reclaimed is said at the next session start, never silently, and only once."""
    monkeypatch.setattr(reclaimrun, 'detach', lambda _root, **_: None)
    assert run(planted, occupied=_free) is not None
    said: list[str] = []
    monkeypatch.setattr(reclaimrun, 'emit', said.append)
    payload = json.dumps({'cwd': str(planted)})
    assert main(['--session-start'], stdin=io.StringIO(payload)) == 0
    for gone in ('crlf', 'generated'):
        assert any(
            line.startswith('[reclaim] worktree reclaimed:') and gone in line and 'landed on a holder' in line
            for line in said
        ), said
    said.clear()
    assert main(['--session-start'], stdin=io.StringIO(payload)) == 0
    assert said == [], 'each reclaim is said once'


def test_the_session_start_report_also_says_what_the_machine_reclaim_took(tmp_path: Path) -> None:
    """The machine pass writes ``reclaim-machine/``; an environment it took was never reported (2026-12-16)."""
    logs = tmp_path / 'output' / 'logs' / '26' / '12' / '16' / 'reclaim-machine'
    logs.mkdir(parents=True)
    env = tmp_path / '.claude' / 'worktrees' / 'donor' / '.venvs' / 'k-20261216T000000Z'
    (logs / '004522-1.log').write_text(f'reclaimed {env}  (moved aside; its removal follows)\n', encoding='utf-8')
    said = reclaimrun.unreported(tmp_path)
    assert any(str(env) in line and 'environment reclaimed' in line for line in said), said
    assert reclaimrun.unreported(tmp_path) == ()


def test_a_retired_board_left_unlocked_is_said_at_every_session_start(tmp_path: Path) -> None:
    """2026-12-17: the board's lock failed into a reclaim log nobody read; each tick's refusal is said once, by name."""
    logs = tmp_path / 'output' / 'logs' / '26' / '12' / '17' / 'reclaim'
    logs.mkdir(parents=True)
    (logs / '090000-1.log').write_text('NOT LOCKED #705: HTTP 404\nlocked   #706\n', encoding='utf-8')
    said = reclaimrun.unreported(tmp_path)
    assert len(said) == 1, 'CONTROL: a lock that held is not news'
    assert said[0].startswith('[reclaim] retired board NOT LOCKED: #705: HTTP 404'), said
    assert 'python -m dev_lab.dev.boardroll --apply' in said[0]


def test_session_start_names_the_live_board_the_tick_found(planted: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reclaimrun, 'detach', lambda _root, **_: None)
    said: list[str] = []
    monkeypatch.setattr(reclaimrun, 'emit', said.append)
    payload = json.dumps({'cwd': str(planted)})
    assert main(['--session-start'], stdin=io.StringIO(payload)) == 0
    assert not any(line.startswith('[board]') for line in said), 'PLANTED CONTROL: no board known, no line'
    (planted / 'output' / 'logs').mkdir(parents=True, exist_ok=True)
    (planted / 'output' / 'logs' / 'board.live').write_text('707\n', encoding='utf-8')
    assert main(['--session-start'], stdin=io.StringIO(payload)) == 0
    door = '[board] the board is #707 -- post with: forge issue comment board'
    assert any(line.startswith(door) for line in said), said
