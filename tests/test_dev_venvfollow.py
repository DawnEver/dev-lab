"""VENV-FOLLOWS-THE-LOCK (user ruling 2026-11-04): a checkout's venv is re-bootstrapped when its lock moved.

A session venv ran an older kit than its own ``uv.lock``: only a served checkout's host tick ever compared the two
(:func:`dev_lab.dev.hostrefresh.sync_venv`). That one hash-and-stamp check now has one home, called by the host tick,
the ``SessionStart`` hook and the ``post-checkout`` git hook alike.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from _venv_fake import linked_env
from lab_commons.census import Process

from dev_lab.dev import venvfollow, venvpointer
from dev_lab.dev.githooks.table import ADVISORY, base_rows, merge
from dev_lab.dev.venvpath import VENV_LAYOUTS


def _checkout(tmp_path: Path) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    (root / 'pyproject.toml').write_text('[project]\nname = "r"\n', encoding='utf-8')
    (root / 'uv.lock').write_text('rev = "1"\n', encoding='utf-8')
    python = venvfollow.venv_python(root)
    python.parent.mkdir(parents=True)
    python.write_text('', encoding='utf-8')
    return root


class _Boot:
    def __init__(self, code: int = 0) -> None:
        self.code, self.ran = code, []

    def __call__(self, root: Path) -> int:
        self.ran.append(root)
        return self.code


def test_a_moved_lock_rebootstraps_once_and_an_unchanged_one_costs_one_hash(tmp_path: Path, monkeypatch) -> None:
    root, boot = _checkout(tmp_path), _Boot()
    assert venvfollow.follow(root, bootstrap=boot, busy=lambda _r: '') == venvfollow.BOOTSTRAPPED
    hashed: list[Path] = []
    real = venvfollow.env_key
    monkeypatch.setattr(venvfollow, 'env_key', lambda c: hashed.append(c) or real(c))
    assert venvfollow.follow(root, bootstrap=boot, busy=lambda _r: 'never asked') == venvfollow.CURRENT
    assert len(boot.ran) == 1
    assert hashed == [root], 'an unchanged lock costs one hash and asks nothing else'
    (root / 'uv.lock').write_text('rev = "2"\n', encoding='utf-8')
    assert venvfollow.follow(root, bootstrap=boot, busy=lambda _r: '') == venvfollow.BOOTSTRAPPED
    assert len(boot.ran) == 2


def test_a_live_run_skips_the_rebootstrap_and_a_failed_one_is_retried(tmp_path: Path) -> None:
    """PLANTED CONTROL: the same moved lock with no live run is bootstrapped."""
    root = _checkout(tmp_path)
    boot = _Boot()
    said = venvfollow.follow(root, bootstrap=boot, busy=lambda _r: 'pid 7 deck run')
    assert said.startswith(venvfollow.SKIPPED)
    assert 'pid 7' in said
    assert boot.ran == []
    assert venvfollow.follow(root, bootstrap=_Boot(1), busy=lambda _r: '') == venvfollow.FAILED
    assert venvfollow.stale(root) is not None, 'a failed bootstrap writes no stamp, so the next one retries'


def test_the_busy_reading_names_a_run_in_the_tree_but_not_one_only_using_its_venv(tmp_path: Path) -> None:
    """dev-lab #632: the bootstrap builds beside the venv, so a process executing from it is no obstacle."""
    root = _checkout(tmp_path)
    (root / '.git').mkdir()
    (root / 'app.py').write_text('', encoding='utf-8')  # the run's module is IN the tree: it reads it
    python = str(venvfollow.venv_python(root))
    run = Process(4242, 1, python, f'{python} -m app run', 600.0, str(root))
    assert '4242' in venvfollow.busy(root, census=lambda: (run,))
    elsewhere = Process(4343, 1, python, f'{python} -m app run', 600.0, str(tmp_path / 'elsewhere'))
    assert venvfollow.busy(root, census=lambda: (elsewhere,)) == ''
    assert venvfollow.busy(root, census=lambda: ()) == ''


def test_the_session_start_hook_detaches_only_when_stale(tmp_path: Path, monkeypatch) -> None:
    root, started = _checkout(tmp_path), []
    monkeypatch.setattr(venvfollow, 'detach_argv', lambda r, args: started.append((r, args)))
    monkeypatch.setattr(venvfollow, 'toplevel', lambda cwd: cwd)
    payload = io.StringIO(json.dumps({'hook_event_name': 'SessionStart', 'cwd': str(root)}))
    assert venvfollow.main(['--session-start'], stdin=payload) == 0
    assert len(started) == 1
    assert started[0][1][:2] == ['-m', 'dev_lab.dev.venvfollow']
    venvfollow.stamp(root, venvfollow.env_key(root))
    payload = io.StringIO(json.dumps({'hook_event_name': 'SessionStart', 'cwd': str(root)}))
    assert venvfollow.main(['--session-start'], stdin=payload) == 0
    assert len(started) == 1, 'PLANTED CONTROL: a current venv detaches nothing'


def test_the_session_start_names_a_published_environment_that_lost_its_interpreter(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Measured 2026-12-04: ``.venv`` linked to an environment without ``python.exe``, and nothing said so.

    PLANTED CONTROL: whole, the session start says nothing of it.
    """
    root = tmp_path / 'repo'
    root.mkdir()
    env = linked_env(root, 'x')
    monkeypatch.setattr(venvfollow, 'detach_argv', lambda _r, _args: True)
    monkeypatch.setattr(venvfollow, 'toplevel', lambda cwd: cwd)
    monkeypatch.setattr(venvfollow, 'behind_notice', lambda _r: None)

    def start() -> str:
        payload = io.StringIO(json.dumps({'hook_event_name': 'SessionStart', 'cwd': str(root)}))
        assert venvfollow.main(['--session-start'], stdin=payload) == 0
        return capsys.readouterr().out

    assert 'holds no interpreter' not in start()
    env.joinpath(*VENV_LAYOUTS[os.name][1:]).unlink()
    said = start()
    assert 'holds no interpreter' in said, said
    assert f'-m dev_lab.dev.dep --bootstrap {root}' in said


def test_a_checkout_runs_the_follow_as_its_one_advisory_git_hook() -> None:
    """post-checkout is the one event a new worktree fires. PLANTED CONTROL: no other stage carries the row."""
    table = merge(base_rows(), {})
    follow = [(stage, hook) for stage, hooks in table.items() for hook in hooks if hook.id == 'venv-follows-lock']
    assert [stage for stage, _ in follow] == ['post-checkout']
    assert 'post-checkout' in ADVISORY
    assert 'dev_lab.dev.venvfollow' in follow[0][1].run


def test_the_follow_moves_the_checkout_then_the_venv_then_the_hooks_unprompted(tmp_path: Path, monkeypatch) -> None:
    """User ruling 2026-11-12: a checkout, its venv and its hooks follow integration with no person asked."""
    root, done = _checkout(tmp_path), []
    monkeypatch.setattr(venvfollow.checkoutfollow, 'advance', lambda _r: done.append('checkout') or 'moved')
    monkeypatch.setattr(venvfollow, 'follow', lambda _r: done.append('venv') or venvfollow.CURRENT)
    monkeypatch.setattr(venvfollow.hook_install, 'rewire', lambda _r: done.append('hooks') or '')
    assert venvfollow.main(['--root', str(root)]) == 0
    assert done == ['checkout', 'venv', 'hooks'], 'the checkout moves first: the venv follows the moved lock'


def test_a_second_follow_of_one_checkout_waits_for_none_and_runs_nothing(tmp_path: Path, monkeypatch) -> None:
    """One follow per checkout: a second one runs nothing and says why.

    Measured 2026-11-17: four session starts detached four follows of one worktree, whose bootstraps published over
    and reclaimed each other until the venv pointer named a deleted env. PLANTED CONTROL: once the lock is free, the
    follow runs.
    """
    root, done = _checkout(tmp_path), []
    monkeypatch.setattr(venvfollow.checkoutfollow, 'advance', lambda _r: done.append('checkout') or '')
    monkeypatch.setattr(venvfollow, 'follow', lambda _r: done.append('venv') or venvfollow.CURRENT)
    monkeypatch.setattr(venvfollow.hook_install, 'rewire', lambda _r: '')
    lock = venvfollow.follow_lock(root)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(f'{os.getpid()}\n', encoding='utf-8')
    out = io.StringIO()
    monkeypatch.setattr(sys, 'stdout', out)
    assert venvfollow.main(['--root', str(root)]) == 0
    assert done == []
    assert 'another follow of this checkout is running (pid ' in out.getvalue()
    lock.unlink()
    assert venvfollow.main(['--root', str(root)]) == 0
    assert done == ['checkout', 'venv']
    assert not lock.exists(), 'the follow lets go of its lock'


def test_the_background_follow_detaches_for_a_behind_checkout_or_unwired_hooks(tmp_path: Path, monkeypatch) -> None:
    root, started = _checkout(tmp_path), []
    venvfollow.stamp(root, venvfollow.env_key(root))
    monkeypatch.setattr(venvfollow, 'detach_argv', lambda _r, args: started.append(args))
    for behind, unwired in ((True, False), (False, True), (False, False)):
        monkeypatch.setattr(venvfollow.checkoutfollow, 'behind', lambda _r, b=behind: b)
        monkeypatch.setattr(venvfollow.hook_install, 'unwired', lambda _r, u=unwired: u)
        venvfollow.main(['--root', str(root), '--background'])
    assert len(started) == 2, 'PLANTED CONTROL: a current venv, checkout and hooks detach nothing'


def test_a_branch_switch_starts_no_rebuild_but_a_new_worktree_gets_its_venv(tmp_path: Path, monkeypatch) -> None:
    """A branch switch to another lock starts no rebuild; a checkout with no venv does.

    A switch between branches whose locks differ detached a bootstrap on EVERY switch, and its live run refused
    the next merge of a stack being re-synced. ``--checkout`` (post-checkout) creates only a MISSING venv; a stale
    one is followed by the session start, the host tick or the sync door. PLANTED CONTROL: a new worktree does.
    """
    root, started = _checkout(tmp_path), []
    venvfollow.stamp(root, venvfollow.env_key(root))
    monkeypatch.setattr(venvfollow, 'detach_argv', lambda _r, args: started.append(args))
    monkeypatch.setattr(venvfollow.checkoutfollow, 'behind', lambda _r: True)
    monkeypatch.setattr(venvfollow.hook_install, 'unwired', lambda _r: True)
    (root / 'uv.lock').write_text('rev = "other branch"\n', encoding='utf-8')
    assert venvfollow.stale(root) is not None
    assert venvfollow.main(['--root', str(root), '--checkout']) == 0
    assert started == [], 'a branch switch detaches nothing, however stale or behind'
    venvfollow.venv_python(root).unlink()
    assert venvfollow.main(['--root', str(root), '--checkout']) == 0
    assert len(started) == 1, 'PLANTED CONTROL: a checkout with no venv (a new worktree) creates it'


def test_a_worktree_added_as_scratch_detaches_no_follow(tmp_path: Path, monkeypatch) -> None:
    """A relock's own scratch tree (``git -c lab.venvFollow=false worktree add``) is bootstrapped by the relock.

    2026-12-09: the post-checkout follow detached a ``dep --bootstrap`` of the relock's fresh tree, whose build lock
    then refused the relock's own door (4/4 relocks). PLANTED CONTROL: without the key the same tree detaches one.
    """
    root, started = _checkout(tmp_path), []
    subprocess.run([shutil.which('git') or 'git', 'init', '-q', str(root)], check=True)
    venvfollow.venv_python(root).unlink()
    monkeypatch.setattr(venvfollow.nativelane, 'adopt', lambda _r: '')
    monkeypatch.setattr(venvfollow, 'detach_argv', lambda _r, args: started.append(args))
    monkeypatch.setenv('GIT_CONFIG_PARAMETERS', f"'{venvfollow.nativelane.SCRATCH_KEY}'='false'")
    assert venvfollow.main(['--root', str(root), '--checkout']) == 0
    assert started == [], 'a scratch tree declared at its add detaches nothing'
    monkeypatch.delenv('GIT_CONFIG_PARAMETERS')
    assert venvfollow.main(['--root', str(root), '--checkout']) == 0
    assert len(started) == 1, 'PLANTED CONTROL: the undeclared new worktree is followed'


def test_a_new_worktree_adopts_its_creation_time_native_opt_out_before_the_follow_detaches(
    tmp_path: Path, monkeypatch
) -> None:
    """Consumer #1816: the opt-out is kept BEFORE the detached bootstrap starts, never after it."""
    root, done = _checkout(tmp_path), []
    venvfollow.venv_python(root).unlink()
    monkeypatch.setattr(venvfollow.nativelane, 'adopt', lambda _r: done.append('adopt') or '')
    monkeypatch.setattr(venvfollow, 'detach_argv', lambda _r, _args: done.append('detach'))
    assert venvfollow.main(['--root', str(root), '--checkout']) == 0
    assert done == ['adopt', 'detach']


def test_the_post_checkout_row_runs_the_checkout_mode() -> None:
    table = merge(base_rows(), {})
    row = next(hook for hook in table['post-checkout'] if hook.id == 'venv-follows-lock')
    assert '--checkout' in row.run
    assert '--background' not in row.run


def _published(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A checkout whose ``.venv`` links to ``.venvs/x``, beside an older ``.venvs/old``: (root, older, current)."""
    root = tmp_path / 'main'
    root.mkdir()
    (root / 'pyproject.toml').write_text('[project]\nname = "r"\n', encoding='utf-8')
    pythons = []
    for env in (root / venvpointer.HOME / 'old', root / venvpointer.HOME / 'x'):
        python = env.joinpath(*VENV_LAYOUTS[os.name][1:])
        python.parent.mkdir(parents=True)
        python.write_text('', encoding='utf-8')
        pythons.append(python)
    linked_env(root, 'x')
    return root, pythons[0], pythons[1]


def test_the_bootstrap_runs_from_the_current_environment(tmp_path: Path, monkeypatch) -> None:
    root, older, current = _published(tmp_path)
    ran: list[list[str]] = []
    monkeypatch.setattr(venvfollow._door, 'run', lambda argv, **_: ran.append(argv) or SimpleNamespace(returncode=0))
    monkeypatch.setattr(sys, 'executable', str(older))
    assert venvfollow.follow(root, busy=lambda _r: '') == venvfollow.BOOTSTRAPPED
    assert Path(ran[-1][0]).resolve() == current.resolve()
    assert ran[-1][1:4] == ['-m', 'dev_lab.dev.dep', '--bootstrap']
    link = root / venvpointer.POINTER
    link.unlink() if link.is_symlink() else link.rmdir()
    (root / 'uv.lock').write_text('rev = "2"\n', encoding='utf-8')
    venvfollow.follow(root, busy=lambda _r: '')
    assert ran[-1][0] == str(older), 'PLANTED CONTROL: no .venv: the launcher stays'


def test_the_retired_pointer_file_makes_the_follow_due_and_is_migrated_once(tmp_path: Path, monkeypatch) -> None:
    root, _older, current = _published(tmp_path)
    venvfollow.stamp(root, venvfollow.env_key(root))
    monkeypatch.setattr(venvfollow.checkoutfollow, 'behind', lambda _r: False)
    monkeypatch.setattr(venvfollow.hook_install, 'unwired', lambda _r: False)
    monkeypatch.setattr(venvfollow.checkoutfollow, 'advance', lambda _r: '')
    monkeypatch.setattr(venvfollow.hook_install, 'rewire', lambda _r: '')
    assert not venvfollow.due(root), 'PLANTED CONTROL: linked, current, nothing due'
    (root / venvpointer.RETIRED_POINTER).write_text('x\n', encoding='utf-8')
    assert venvfollow.due(root), 'a retired pointer file is due for its migration'
    monkeypatch.setattr(venvfollow, 'processes', list)
    venvfollow.main(['--root', str(root)])
    assert not (root / venvpointer.RETIRED_POINTER).exists(), 'migrated once'
    assert venvpointer.named(root) == current.parents[1].resolve()
    assert not venvfollow.due(root)


def test_a_follow_that_cannot_leave_the_hooks_job_says_so(tmp_path: Path, monkeypatch) -> None:
    """#1002: the hook's follow died with git and said nothing. PLANTED CONTROL: one that outlives it is silent."""
    root = _checkout(tmp_path)
    out = io.StringIO()
    monkeypatch.setattr(sys, 'stdout', out)
    for outlives in (False, True):
        monkeypatch.setattr(venvfollow, 'detach_argv', lambda _r, _a, o=outlives: o)
        assert venvfollow.main(['--root', str(root), '--background']) == 0
    said = out.getvalue()
    assert said.count(venvfollow.DIES_WITH_THE_HOOK) == 1, said
    assert f'--root {root}' in said


def test_a_host_with_no_fitting_python_is_refused_before_any_bootstrap_starts(tmp_path: Path) -> None:
    """A host with no interpreter fitting the repo is refused before anything starts, naming the install door.

    A consumer (#1): a 3.13 host met a repo needing 3.14; the follow named the wall, still started a bootstrap that
    died and left ``.venvs/build.lock`` behind.
    """
    root = _checkout(tmp_path)
    (root / 'pyproject.toml').write_text('[project]\nname = "r"\nrequires-python = ">=9.0"\n', encoding='utf-8')
    boot = _Boot()
    said = venvfollow.follow(root, bootstrap=boot, busy=lambda _r: '')
    assert said.startswith(venvfollow.NO_PYTHON)
    assert 'python install ">=9.0"' in said
    assert boot.ran == []
    assert not (root / '.venvs' / 'build.lock').exists()


def test_a_bootstrap_that_outruns_its_wall_fails_with_one_line_naming_the_step(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """The post-checkout follow never waits on a bootstrap forever, nor ends silently when it stops one."""

    def slow(argv: list[str], **kwargs: object) -> object:
        assert kwargs['timeout'] == venvfollow.BOOTSTRAP_TIMEOUT_S
        raise subprocess.TimeoutExpired(argv, venvfollow.BOOTSTRAP_TIMEOUT_S)

    monkeypatch.setattr(venvfollow._door, 'run', slow)
    assert venvfollow._bootstrap(tmp_path) == 1
    said = capsys.readouterr().err
    assert f'outran its {venvfollow.BOOTSTRAP_TIMEOUT_S}s wall' in said
    assert 'Door:' in said


def test_a_follow_leaves_the_native_while_the_box_works_for_another_and_builds_it_later(
    tmp_path: Path, monkeypatch
) -> None:
    """2027-01-02: a follow nobody asked for compiled a whole native; a seat's own, at its last crate, waited."""
    root, _older, _current = _published(tmp_path)
    monkeypatch.setattr(venvfollow.buildidentity, 'declared', lambda _r: {'r_native': 'x'})
    monkeypatch.setattr(venvfollow.nativelane, 'asks_native', lambda _r, natives: bool(natives))
    ran: list[list[str]] = []
    monkeypatch.setattr(venvfollow._door, 'run', lambda argv, **_: ran.append(argv) or SimpleNamespace(returncode=0))
    claims = [SimpleNamespace(mem_bytes=5 << 30, what='cargo build', pid=7)]
    monkeypatch.setattr(venvfollow.native_deferred, '__kwdefaults__', {'claims': lambda: claims})
    assert venvfollow.follow(root, busy=lambda _r: '') == venvfollow.BOOTSTRAPPED
    assert ran[-1][-1] == '--no-native'
    monkeypatch.setattr(venvfollow.checkoutfollow, 'primary', lambda _r: True)
    assert venvfollow.follow(root, busy=lambda _r: '') == venvfollow.CURRENT, 'the box is still at work'
    claims[0].mem_bytes = 1 << 30
    assert venvfollow.native_due(root)
    assert venvfollow.follow(root, busy=lambda _r: '') == venvfollow.BOOTSTRAPPED
    assert ran[-1][-1] == str(root), 'PLANTED CONTROL: a light claim beside it holds no build back'
    monkeypatch.setattr(venvfollow.checkoutfollow, 'primary', lambda _r: False)
    assert not venvfollow.native_due(root), 'a lane stays as its seat made it'
