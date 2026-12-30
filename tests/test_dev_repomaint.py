"""Repository maintenance: measured, bounded, never while a tree is mid-write, once per common dir a cadence.

Planted on a real repository with loose objects: the reading counts them; a reading under the thresholds is
silent; over them the session wall names the door; ``--apply`` packs the loose objects; a held ``index.lock``
of ANY worktree keeps the run off; a fresh stamp makes the tick a no-op until the cadence passes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

from lab_commons.census import Process

from dev_lab.dev import repomaint, sessioncheck

_GIT = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@t', *args],
        check=True, capture_output=True, text=True, encoding='utf-8',
    ).stdout.strip()  # fmt: skip


def _repo(tmp_path: Path, commits: int = 3) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'config', 'gc.auto', '0')
    for n in range(commits):
        (root / f'f{n}.txt').write_text(f'{n}\n', encoding='utf-8')
        _git(root, 'add', '.')
        _git(root, 'commit', '-q', '-m', f'c{n}')
    return root


def _measured(root: Path) -> repomaint.Reading:
    reading = repomaint.measure(root)
    assert reading is not None, 'a git repository is measured'
    return reading


def test_the_reading_counts_loose_objects_in_the_common_dir(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    tree = tmp_path / 'lane'
    _git(root, 'worktree', 'add', '-q', '-b', 'lane', str(tree))
    reading = repomaint.measure(tree)
    assert reading is not None
    assert reading.loose >= 9  # three commits, three trees, three blobs
    assert reading.packs == 0
    assert reading.common == _measured(root).common


def test_under_the_thresholds_nothing_is_said(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    assert repomaint.wall(root) is None
    assert repomaint.tick(root) == ()


def test_over_the_thresholds_the_session_wall_names_the_door(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    said = repomaint.wall(root, max_loose=1) or ''
    assert 'loose objects' in said
    assert '-m dev_lab.dev.repomaint --repo' in said
    assert '--apply' in said


def test_the_session_check_carries_the_maintenance_wall(tmp_path: Path, monkeypatch) -> None:
    root = _repo(tmp_path)
    (root / 'pyproject.toml').write_text('[tool.dev_lab.integrator]\nintegration = "main"\n', encoding='utf-8')
    _git(root, 'add', 'pyproject.toml')
    _git(root, 'commit', '-q', '-m', 'declare')
    _git(root, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    _git(root, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')
    monkeypatch.setattr(repomaint, 'MAX_LOOSE', 1)
    assert any('dev_lab.dev.repomaint' in line for line in sessioncheck.lines(root))


def test_apply_packs_the_loose_objects_and_stamps_the_common_dir(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    lines = repomaint.maintain(root)
    after = repomaint.measure(root)
    assert after is not None
    assert after.loose == 0, lines
    assert after.packs >= 1
    assert (after.common / repomaint.STAMP).is_file()
    assert lines[-1].startswith('after')


def test_a_held_index_lock_keeps_the_run_off(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    tree = tmp_path / 'lane'
    _git(root, 'worktree', 'add', '-q', '-b', 'lane', str(tree))
    lock = root / '.git' / 'worktrees' / 'lane' / 'index.lock'
    lock.write_text('', encoding='utf-8')
    lines = repomaint.maintain(root)
    assert any(line.startswith('kept') and 'index.lock' in line for line in lines)
    assert _measured(root).loose > 0
    assert not (root / '.git' / repomaint.STAMP).exists()


def test_the_tick_runs_once_per_cadence(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    first = repomaint.tick(root, max_loose=1)
    assert first, 'over the threshold and never stamped: the tick runs'
    (root / 'extra.txt').write_text('x\n', encoding='utf-8')
    _git(root, 'add', '.')
    _git(root, 'commit', '-q', '-m', 'more')
    assert repomaint.tick(root, max_loose=1) == ()  # stamped just now
    stamp = root / '.git' / repomaint.STAMP
    old = time.time() - repomaint.CADENCE_S - 60
    os.utime(stamp, (old, old))
    assert repomaint.tick(root, max_loose=1)


def test_the_cli_measures_without_apply(tmp_path: Path, capsys) -> None:
    root = _repo(tmp_path)
    assert repomaint.main(['--repo', str(root)]) == 0
    out = capsys.readouterr().out
    assert 'loose' in out
    assert _measured(root).loose > 0


def test_a_fresh_maintenance_lock_keeps_the_run_off_named(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    lock = root / '.git' / 'objects' / 'maintenance.lock'
    lock.write_text('', encoding='utf-8')
    lines = repomaint.maintain(root, census=list)
    assert any(line.startswith('kept') and 'objects/maintenance.lock held since' in line for line in lines), lines
    assert lock.exists()
    assert repomaint.main(['--repo', str(root), '--apply']) == 1


def test_a_stale_maintenance_lock_no_git_holds_is_cleared_and_the_run_proceeds(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    lock = root / '.git' / 'objects' / 'maintenance.lock'
    lock.write_text('', encoding='utf-8')
    old = time.time() - repomaint._RUN_S - 60
    os.utime(lock, (old, old))
    lines = repomaint.maintain(root, census=list)
    assert any(line.startswith('cleared') and 'maintenance.lock' in line for line in lines), lines
    assert _measured(root).loose == 0


def test_only_a_git_process_older_than_the_maintenance_lock_can_hold_it(tmp_path: Path) -> None:
    """2026-12-30: some git always runs in a busy checkout, so a dead lock kept two stores unpacked for a week."""
    root = _repo(tmp_path)
    lock = root / '.git' / 'objects' / 'maintenance.lock'
    lock.write_text('', encoding='utf-8')
    old = time.time() - 2 * repomaint._RUN_S
    os.utime(lock, (old, old))
    holder, passer = (Process(5, 1, 'git', 'git status', age, str(root)) for age in (3.0 * repomaint._RUN_S, 9.0))
    assert repomaint.maintain(root, census=lambda: (passer, holder))[0].startswith('kept')
    assert lock.exists()
    assert repomaint.maintain(root, census=lambda: (passer,))[0].startswith('cleared')


def test_a_run_that_changes_nothing_while_due_fails_loud(tmp_path: Path, monkeypatch) -> None:
    root = _repo(tmp_path)

    real = repomaint._door.run

    def _skips(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if 'maintenance' in argv:  # git's own silent skip on a held objects/maintenance.lock: exit 0, nothing done
            return subprocess.CompletedProcess(argv, 0, '', '')
        return real(argv, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(repomaint._door, 'run', _skips)
    lines = repomaint.maintain(root, max_loose=1, census=list)
    assert any(line.startswith('FAILED') and 'changed nothing' in line for line in lines), lines


def test_the_ledger_clone_is_maintained_though_no_session_opens_in_it(tmp_path: Path, monkeypatch) -> None:
    root = _repo(tmp_path)
    monkeypatch.setattr(repomaint, 'MAX_LOOSE', 1)
    monkeypatch.setattr(repomaint, 'ledger', lambda: root)
    assert repomaint.ledger_tick(), 'over the threshold and never stamped: it runs'
    assert _measured(root).loose == 0

    def none() -> Path:
        msg = 'no clone'
        raise repomaint.LedgerUnresolvedError(msg)

    monkeypatch.setattr(repomaint, 'ledger', none)
    assert repomaint.ledger_tick() == ()
