"""A sync touches only what it owns: the merge, the lock, and -- as its own NAMED step -- the renders.

2026-11-30 (a consumer integrator): a ``forge sync`` relock modified ``.claude`` files as a side effect.
The dependency door's after-sync work (``automode write``, ...) rewrote tracked files, and the relock swept every
path the door touched into its commit; the renders rode along under one unnamed ``committed uv.lock with what it
renders`` line. Now a path the DOOR wrote beyond the lock and ``pyproject.toml`` is put back, and the render step
prints the files it rewrote by name.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _branch_repos import advance, clone_pair, commit
from _forge_fake import git_out, run_git

from dev_lab.dev import forgesync
from dev_lab.dev.lanepolicy import Policy

POLICY = Policy(integration='integrate/main')


def _child(tmp_path: Path) -> Path:
    _, work = clone_pair(tmp_path)
    advance(work, 'integrate/main', 'i.txt', 'i\n')
    run_git(work, 'checkout', '-q', '-B', 'feat/mine', 'origin/main')
    commit(work, 'uv.lock', 'dev-lab @ old\n')
    (work / '.claude').mkdir()
    commit(work, '.claude/automode.json', '{"old": 1}\n')
    forgesync.sync(work, POLICY)
    return work


def _door(root: Path) -> tuple[str, ...]:
    (root / 'uv.lock').write_text('dev-lab @ new\n', encoding='utf-8')
    (root / '.claude' / 'automode.json').write_text('{"side effect": 1}\n', encoding='utf-8')
    return ('dev-lab',)


def test_a_file_the_door_wrote_beyond_the_lock_is_put_back_never_committed(tmp_path: Path) -> None:
    """PLANTED CONTROL: the lock the door moved IS committed."""
    work = _child(tmp_path)
    assert forgesync.relock(work, door=_door, render=lambda _root: (), data=lambda _root: ()) == ('dev-lab',)
    assert git_out(work, 'show', '--name-only', '--format=', 'HEAD').splitlines() == ['uv.lock']
    assert git_out(work, 'status', '--porcelain') == '', 'the side effect is restored, the tree clean'
    assert (work / '.claude' / 'automode.json').read_text(encoding='utf-8') == '{"old": 1}\n'


def test_the_render_step_is_named_with_every_file_it_rewrote(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = _child(tmp_path)

    def render(root: Path) -> tuple[str, ...]:
        (root / '.claude' / 'rules.md').write_text('new\n', encoding='utf-8')
        return ('famfiles: rendered',)

    forgesync.relock(work, door=_door, render=render, data=lambda _root: ())
    shown = capsys.readouterr()
    said = shown.out + shown.err
    assert '[sync] render step' in said
    assert '.claude/rules.md' in said
    assert '.claude/automode.json' not in git_out(work, 'show', '--name-only', '--format=', 'HEAD')
