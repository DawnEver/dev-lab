"""An environment is published, never upgraded in place (dev-lab #632): an upgrade completes under a live holder."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
import venv
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from _venv_fake import built_env
from lab_commons.census import Process, processes

from dev_lab.dev import buildidentity, dep, diskusage, venvcurrent, venvpointer, venvprune
from dev_lab.dev.jsrun import node_path
from dev_lab.dev.servelock import held
from dev_lab.dev.venvpath import VENV_LAYOUTS

LAUNCHER = Path(dep.__file__).with_name('agent_launcher.cjs')
TAIL = VENV_LAYOUTS[os.name][1:]


def _project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / 'pyproject.toml').write_text(
        '[project]\nname="example"\nversion="0"\n[tool.dev_lab.dep]\nextras=[]\n[project.optional-dependencies]\ndev=[]\n',
        encoding='utf-8',
    )
    old = root / venvpointer.HOME / 'old'
    venv.EnvBuilder(with_pip=False).create(old)
    venvcurrent.publish(root, old)
    return old


def _uv(argv, **options: object) -> SimpleNamespace:
    """A fake uv: a ``sync`` builds a real venv where ``UV_PROJECT_ENVIRONMENT`` says, as uv does."""
    env = options.get('env') or {}
    if 'sync' in argv:
        venv.EnvBuilder(with_pip=False).create(env['UV_PROJECT_ENVIRONMENT'])
    return SimpleNamespace(returncode=0, stdout='', stderr='')


def _census() -> Callable[[], list]:
    """The real process table, every process old enough to count (a planted holder is seconds old)."""
    return lambda: [replace(one, age_s=3600.0) for one in processes()]


def _launch(root: Path) -> str:
    env = {**os.environ, 'CLAUDE_PROJECT_DIR': str(root)}
    done = subprocess.run(
        [str(node_path()), str(LAUNCHER), '-c', 'import sys; print(sys.prefix)'],
        capture_output=True, text=True, encoding='utf-8', env=env, cwd=root, check=False, timeout=60,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_an_upgrade_under_a_live_holder_completes_and_the_old_env_goes_only_after_the_holder(tmp_path) -> None:
    root = tmp_path / 'main'
    old = _project(root)
    assert Path(_launch(root)).resolve() == old.resolve(), 'PLANTED CONTROL: before the upgrade, the old env'
    holder = subprocess.Popen([str(old.joinpath(*TAIL)), '-c', 'import time; time.sleep(120)'])
    try:
        assert dep.main(['--bootstrap', str(root)], run=_uv, cwd=tmp_path, census=_census()) == 0
        new = venvpointer.current(root)
        assert new != old
        assert new.joinpath(*TAIL).is_file()
        assert Path(_launch(root)).resolve() == new.resolve(), 'the next launch takes the published env'
        assert holder.poll() is None, 'the holder runs on, undisturbed'
        assert old.is_dir(), 'PLANTED CONTROL: an env a holder runs from is never reclaimed'
        assert any('kept' in line for line in venvcurrent.reclaim(root, census=_census()))
        assert old.is_dir()
    finally:
        holder.kill()
        holder.wait(timeout=30)
    assert venvcurrent.reclaim(root, census=_census()) == (f'reclaimed {old}',)
    assert not old.exists()
    assert venvpointer.current(root) == new, 'the current env is never reclaimed'


def test_a_process_never_reclaims_the_environment_it_runs_in(tmp_path: Path, monkeypatch) -> None:
    """2026-12-22: a tick published its new kit, reclaimed its own, and its next child found no python.

    PLANTED CONTROL: run from anywhere else, the same superseded environment goes.
    """
    root = tmp_path / 'main'
    old = _project(root)
    venvcurrent.publish(root, built_env(root / venvpointer.HOME / 'new-20991231T000000Z'), census=list)
    with monkeypatch.context() as here:
        here.setattr(venvcurrent.sys, 'executable', str(old.joinpath(*TAIL)))
        (line,) = venvcurrent.reclaim(root, census=list)
        assert line.startswith(f'kept     {old}')
        assert 'this process runs from it' in line
        assert {row.env: row.keep for row in venvprune.plan(root, census=list)}[old] == 'held by this process'
    assert old.joinpath(*TAIL).is_file()
    assert venvcurrent.reclaim(root, census=list) == (f'reclaimed {old}',)


def test_an_env_being_built_is_not_reclaimed_and_a_failed_build_is_dropped(tmp_path) -> None:
    root = tmp_path / 'main'
    _project(root)
    building = venvcurrent.fresh(root)
    building.mkdir()
    assert venvcurrent.reclaim(root, census=list) == ()
    assert building.is_dir()
    venvcurrent.abandon(building)
    assert not building.exists()
    assert not building.with_name(building.name + venvcurrent.BUILDING).exists()


def test_the_last_environment_holding_the_native_stays_until_the_current_one_holds_it(tmp_path, monkeypatch) -> None:
    """2026-12-31: the build of the new native waited for memory, and the reclaim had taken the only working one."""
    root = tmp_path / 'main'
    live = _project(root)
    home = root / venvpointer.HOME
    for name in ('b-20261230T000000Z', 'a-20261231T000000Z', 'c-20261231T120000Z'):
        (home / name).mkdir()
    holding = {'b-20261230T000000Z': {'native': 'x'}, 'a-20261231T000000Z': {'native': 'y'}}
    monkeypatch.setattr(buildidentity, 'installed', lambda env: holding.get(env.name, {}))
    monkeypatch.setattr(buildidentity, 'declared', lambda _root: {'native': 'z'})
    lines = venvcurrent.reclaim(root, census=list)
    assert {env.name for env in home.iterdir() if env.is_dir()} == {live.name, 'a-20261231T000000Z'}
    assert any('holds the native' in line for line in lines)
    holding[live.name] = {'native': 'z'}
    venvcurrent.reclaim(root, census=list)
    assert {env.name for env in home.iterdir() if env.is_dir()} == {live.name}, 'PLANTED CONTROL: built, it goes'


def test_an_unpublished_checkout_reclaims_its_stale_builds_and_names_what_it_keeps(tmp_path) -> None:
    """A plain ``.venv`` is the live env, so other builds are stale; the current key's newest and a held one stay."""
    root = tmp_path / 'main'
    root.mkdir()
    (root / 'uv.lock').write_text('lock', encoding='utf-8')
    (root / venvpointer.POINTER).mkdir()
    key = venvcurrent.fresh(root).name.split('-', 1)[0]
    for marker in (root / venvpointer.HOME).glob('*' + venvcurrent.BUILDING):
        marker.unlink()
    home = root / venvpointer.HOME
    names = (f'{key}-20261101T000000Z', f'{key}-20261102T000000Z', 'otherkey0000-20261103T000000Z', 'held-1')
    for name in names:
        (home / name).mkdir()
    held_env = home / 'held-1'
    table = (Process(7, 0, str(held_env / 'Scripts' / 'python.exe'), 'python', 3600.0, str(tmp_path)),)
    lines = venvcurrent.reclaim(root, census=lambda: table)
    assert not (home / names[0]).exists()
    assert not (home / names[2]).exists()
    assert (home / names[1]).is_dir(), 'the newest build of the current env key is the one a publish takes'
    assert held_env.is_dir()
    assert (root / venvpointer.POINTER).is_dir(), 'the plain live env is never touched'
    text = '\n'.join(lines)
    assert f'kept     {home / names[1]}  (newest build of the current env key {key}' in text
    assert f'kept     {held_env}  (1 holder(s)' in text


def test_a_reader_sees_the_old_env_or_the_new_one_never_a_missing_pointer(tmp_path) -> None:
    """A reader sees the old env or the new one, never no ``.venv`` -- not even one raw lookup, without rereads.

    POSIX swaps the symlink atomically; Windows retargets the junction IN PLACE (one reparse-point write), since a
    removal and a rename left a gap in which a running process's lazy import found no file (``FileNotFoundError:
    .venv/Lib/site-packages/dev_lab/ops/forgerunner.py`` mid ``dep --sync``).
    """
    root = tmp_path / 'main'
    _project(root)
    names = ('a' * 40, 'b' * 40)
    for name in names:
        built_env(root / venvpointer.HOME / name)
    seen: set[str | None] = set()
    stop = threading.Event()

    def read() -> None:
        link = root / venvpointer.POINTER
        while not stop.is_set():
            if sys.platform == 'win32':  # one raw lookup: the in-place swap leaves no gap to reread over
                try:
                    seen.add(link.resolve(strict=True).name)
                except OSError:
                    seen.add(None)
            else:  # a lookup racing a rename may miss on APFS (CI run 44895307619): named() rereads it
                env = venvpointer.named(root)
                seen.add(env.name if env else None)

    reader = threading.Thread(target=read)
    reader.start()
    try:
        for n in range(300):
            venvcurrent.publish(root, root / venvpointer.HOME / names[n % 2])
    finally:
        stop.set()
        reader.join()
    allowed = {*names, 'old'}
    assert seen <= allowed, f'a partial or missing pointer was read: {seen - allowed}'
    assert set(names) <= seen, 'PLANTED CONTROL: the reader saw both publications'


def test_a_reader_rereads_a_pointer_missing_mid_swap_and_believes_a_lasting_miss(tmp_path, monkeypatch) -> None:
    """The macOS red (CI run 44895307619): a lookup racing the rename found no ``.venv``. Fault-injected here.

    The first lookups see the pointer gone, as a reader racing the swap did; the reader must still answer the env.
    """
    root = tmp_path / 'main'
    env = built_env(root / venvpointer.HOME / 'a')
    venvcurrent.publish(root, env, census=list)
    real = venvpointer.is_link
    misses = iter([False] * venvpointer.REREADS)
    monkeypatch.setattr(venvpointer, 'is_link', lambda p: next(misses, None) is None and real(p))
    assert venvpointer.named(root) == env.resolve(), 'a pointer missing mid-swap read as the env'
    monkeypatch.setattr(venvpointer, 'is_link', lambda _p: False)
    assert venvpointer.named(root) is None, 'PLANTED CONTROL: a miss that outlives the rereads is real'


def test_a_plain_venv_a_live_process_runs_from_moves_aside_on_publish_and_the_holder_lives(tmp_path) -> None:
    root = tmp_path / 'main'
    plain = root / venvpointer.POINTER
    venv.EnvBuilder(with_pip=False).create(plain)
    assert venvpointer.current(root) == plain.resolve(), 'never published: the plain .venv is current'
    new = built_env(root / venvpointer.HOME / 'new')
    sleeper = 'import sys, time; print("up", flush=True); time.sleep(60)'
    holder = subprocess.Popen(
        [str(plain.joinpath(*TAIL)), '-c', sleeper], stdout=subprocess.PIPE, text=True, encoding='utf-8'
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == 'up'
        assert venvcurrent.removal_holders(plain, census=processes), 'PLANTED CONTROL: the census sees the holder'
        assert venvcurrent.publish(root, new).endswith(str(new)), 'a held plain .venv never refuses the publish'
        assert venvpointer.named(root) == new.resolve(), '.venv now links to the published env'
        (legacy,) = (p for p in (root / venvpointer.HOME).iterdir() if p.name.startswith('legacy-'))
        assert holder.poll() is None, 'the holder keeps running from the moved-aside environment'
        (kept,) = venvcurrent.reclaim(root)
        assert kept.startswith('kept'), 'held, the moved-aside environment is not reclaimed'
        assert legacy.is_dir()
    finally:
        holder.kill()
        holder.wait()


def test_a_plain_venv_that_cannot_move_refuses_naming_the_cause(tmp_path, monkeypatch) -> None:
    root = tmp_path / 'main'
    venv.EnvBuilder(with_pip=False).create(root / venvpointer.POINTER)
    new = built_env(root / venvpointer.HOME / 'new')

    def denied(self: Path, _target: Path) -> None:
        raise PermissionError(13, 'Access is denied', str(self))

    monkeypatch.setattr(Path, 'replace', denied)
    with pytest.raises(venvcurrent.PublishRefused, match=r'could not move into .*Access is denied'):
        venvcurrent.publish(root, new, census=list)
    monkeypatch.undo()
    assert venvpointer.named(root) is None, 'PLANTED CONTROL: unmoved, nothing was published'


def test_an_environment_that_does_not_exist_is_refused_naming_the_rebuild(tmp_path) -> None:
    """A build reporting success with no environment is refused on every OS, before anything moves.

    Measured 2026-11-27: it was a bare FileNotFoundError on Windows (the junction) and a dangling symlink on POSIX.
    PLANTED CONTROL: the same environment, once it exists, publishes.
    """
    root = tmp_path / 'main'
    missing = root / venvpointer.HOME / 'never-built'
    with pytest.raises(venvcurrent.PublishRefused, match='left no environment there') as refused:
        venvcurrent.publish(root, missing, census=list)
    assert f'\n{sys.executable} -m dev_lab.dev.dep --bootstrap {root}' in str(refused.value), 'the door, own line'
    assert not (root / venvpointer.POINTER).exists(), 'nothing was linked'
    missing.mkdir(parents=True)
    with pytest.raises(venvcurrent.PublishRefused, match='holds no interpreter'):
        venvcurrent.publish(root, missing, census=list)  # measured 2026-12-01: an empty dir published, ticks 127
    assert not (root / venvpointer.POINTER).exists(), 'a directory without its interpreter is not published'
    venv.EnvBuilder(with_pip=False).create(missing)
    assert venvcurrent.publish(root, missing, census=list).endswith(str(missing))
    assert venvpointer.named(root) == missing.resolve()


def test_the_retired_pointer_file_is_migrated_once(tmp_path) -> None:
    root = tmp_path / 'main'
    env = built_env(root / venvpointer.HOME / 'named')
    (root / venvpointer.RETIRED_POINTER).write_text('named\n', encoding='utf-8')
    assert venvcurrent.pending_migration(root)
    assert 'migrated' in venvcurrent.migrate(root, census=list)
    assert venvpointer.named(root) == env.resolve(), '.venv links to the env the file named'
    assert not venvcurrent.pending_migration(root), 'the file is gone'
    assert venvcurrent.migrate(root, census=list) == '', 'PLANTED CONTROL: once'


def test_a_retired_pointer_naming_nothing_goes_and_leaves_venv_alone(tmp_path) -> None:
    root = tmp_path / 'main'
    (root / venvpointer.POINTER).mkdir(parents=True)
    (root / venvpointer.RETIRED_POINTER).write_text('gone\n', encoding='utf-8')
    venvcurrent.migrate(root, census=list)
    assert not venvcurrent.pending_migration(root)
    assert (root / venvpointer.POINTER).is_dir(), 'the plain .venv stays current'


_HOLD = """
import os, sys, time
from pathlib import Path
from dev_lab.dev import venvcurrent
with venvcurrent.exclusive_build(Path(sys.argv[1])):
    print(os.getpid(), flush=True)
    time.sleep(60)
"""


def _holder(root: Path) -> tuple[subprocess.Popen[str], int]:
    """A second process holding *root*'s build lock, and its pid (a Windows venv python is a launcher's child)."""
    child = subprocess.Popen(
        [sys.executable, '-c', _HOLD, str(root)], stdout=subprocess.PIPE, text=True, encoding='utf-8'
    )
    assert child.stdout is not None
    return child, int(child.stdout.readline())


def _release(child: subprocess.Popen[str], pid: int, root: Path) -> None:
    """Kill the holder and wait until the kernel lets go of its lock.

    On Windows ``child`` is the venv launcher and ``pid`` its python child: ``child.wait()`` returns when the launcher
    exits, before the terminated child's handles close, so the lock can still read held for a moment.
    """
    os.kill(pid, signal.SIGTERM)  # the holder itself dies; its launcher follows
    child.kill()
    child.wait()
    deadline = time.monotonic() + 10.0
    while True:
        try:
            with venvcurrent.exclusive_build(root):
                return
        except venvcurrent.BuildBusy:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def test_a_second_bootstrap_on_one_worktree_is_refused_naming_the_first(tmp_path, capsys) -> None:
    root = tmp_path / 'wt'
    old = _project(root)
    child, pid = _holder(root)
    running = Process(pid, 1, sys.executable, f'{sys.executable} -c <hold>', 1.0, str(tmp_path))
    try:
        assert dep.main(['--bootstrap', str(root)], run=_uv, cwd=tmp_path, census=lambda: [running]) == 1
        out = capsys.readouterr().out
        assert f'pid {pid}' in out, out
        assert 'started' in out, out
        assert f'dev_lab.dev.stoprun --pid {pid}' in out, out
        assert venvpointer.named(root) == old, 'the refused run published nothing'
        assert [p.name for p in (root / venvpointer.HOME).iterdir() if p.is_dir()] == ['old'], 'and built nothing'
    finally:
        _release(child, pid, root)
    assert dep.main(['--bootstrap', str(root)], run=_uv, cwd=tmp_path, census=list) == 0, 'a dead holder is taken over'
    assert venvpointer.named(root) != old


def test_a_single_bootstrap_holds_the_lock_only_while_it_runs(tmp_path) -> None:
    root = tmp_path / 'wt'
    _project(root)
    seen: list[bool] = []

    def uv(argv: list[str], **options: object) -> SimpleNamespace:
        with held(root / venvpointer.HOME / venvcurrent.BUILD_LOCK) as free:
            seen.append(free)
        return _uv(argv, **options)

    assert dep.main(['--bootstrap', str(root)], run=uv, cwd=tmp_path, census=list) == 0
    assert seen, 'the fake uv ran'
    assert not any(seen), 'PLANTED CONTROL: the lock is held during the build'
    with venvcurrent.exclusive_build(root):
        pass  # released after the run


def test_a_reclaim_while_a_build_holds_the_worktree_removes_nothing(tmp_path) -> None:
    """A reclaim racing a build deleted the environment the build was about to publish (two runs, one worktree).

    Reclaim reads the live pointer, then walks ``.venvs``; a build that publishes between the two had its new
    environment reclaimed as 'not current'. So a reclaim outside the build takes the same build lock and skips.
    """
    root = tmp_path / 'wt'
    _project(root)
    fresh = root / venvpointer.HOME / 'fresh'  # unmarked and unpublished: exactly what the race sees
    venv.EnvBuilder(with_pip=False).create(fresh)
    child, pid = _holder(root)
    try:
        lines = venvcurrent.reclaim(root, census=list)
        assert fresh.is_dir(), lines
        assert any(f'pid {pid}' in line for line in lines), lines
    finally:
        _release(child, pid, root)
    assert any(line.startswith('reclaimed') for line in venvcurrent.reclaim(root, census=list)), 'PLANTED CONTROL'
    assert not fresh.exists(), 'PLANTED CONTROL: unheld, the same environment is reclaimed'


def _refusal(root: Path, recorded: int, census: Callable[[], list[Process]]) -> str:
    """The wall a build meets while this process holds *root*'s lock with *recorded* written as its holder."""
    lock = root / venvpointer.HOME / venvcurrent.BUILD_LOCK
    with held(lock) as mine:
        assert mine
        with lock.open('r+b') as handle:  # past the locked byte 0, where the holder writes it
            handle.seek(1)
            handle.write(f'{recorded} 2026-11-26T10:00:00Z\n'.encode())
        with pytest.raises(venvcurrent.BuildBusy) as refused, venvcurrent.exclusive_build(root, census=census):
            pass
    return str(refused.value)


def test_a_held_lock_whose_recorded_pid_is_dead_says_so_and_names_the_run_left_behind(tmp_path: Path) -> None:
    """#1002: the wall named a dead pid as the holder and sent its reader to stop a process that did not exist."""
    root = tmp_path / 'wt'
    python = str(Path(sys.executable))
    left = Process(4242, 1, python, f'{python} -m dev_lab.dev.dep --bootstrap {root}', 60.0, str(root))
    dead = 4141  # in no process table the census returns
    said = _refusal(root, dead, lambda: [left])
    assert f'pid {dead}' in said
    assert 'NOT running' in said, said
    assert 'pid 4242' in said, 'the run left behind is named'
    assert f'stoprun --pid {dead}' not in said, 'never a door onto a dead pid'
    nobody = _refusal(root, dead, list)
    assert 'No process working in this worktree' in nobody, nobody


def test_planted_a_held_lock_whose_recorded_pid_runs_names_it_as_running(tmp_path: Path) -> None:
    """PLANTED CONTROL: a live recorded holder is the holder; the probe tells the two apart."""
    root = tmp_path / 'wt'
    python = str(Path(sys.executable))
    holder = Process(4141, 1, python, f'{python} -m dev_lab.dev.dep --bootstrap {root}', 60.0, str(root))
    said = _refusal(root, holder.pid, lambda: [holder])
    assert 'running' in said, said
    assert 'NOT running' not in said, said
    assert 'stoprun --pid 4141' in said


def test_a_lock_left_behind_by_an_exited_holder_is_taken_naming_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hook-started bootstrap died and left ``build.lock`` naming its pid: the next run takes it, naming it.

    The OS lock went with its holder, so the lock is taken at once and records the new pid. A LIVE holder is refused:
    test_a_second_bootstrap_on_one_worktree_is_refused_naming_the_first.
    """
    lock = tmp_path / venvpointer.HOME / venvcurrent.BUILD_LOCK
    lock.parent.mkdir(parents=True)
    lock.write_bytes(b'\x004141 2026-12-17T10:00:00Z\n')
    with venvcurrent.exclusive_build(tmp_path), lock.open('rb') as handle:
        handle.seek(1)  # byte 0 is the locked region, unreadable on Windows while held
        assert handle.read().split()[0] == str(os.getpid()).encode()
    said = capsys.readouterr().out
    assert 'pid 4141' in said, said
    assert lock.read_bytes()[1:] == b'', 'released, it names no holder'
    with venvcurrent.exclusive_build(tmp_path):
        pass
    assert 'pid' not in capsys.readouterr().out, 'PLANTED CONTROL: a lock released cleanly names no one'


def test_a_held_file_is_found_before_any_removal_and_a_free_tree_has_none(tmp_path: Path) -> None:
    """The scan over a built environment; the OS's held-image probe is faked so it runs on every OS."""
    env = built_env(tmp_path / 'env')
    (env / 'Lib').mkdir()
    (env / 'Lib' / 'mod.pyd').write_bytes(b'')
    assert diskusage.held_file(env, probe=lambda _p: False) is None, 'PLANTED CONTROL: nothing holds a free tree'
    assert diskusage.held_file(env, probe=lambda p: p.name == 'mod.pyd') == env / 'Lib' / 'mod.pyd'


def _hardlinked_env(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A built environment whose ``mod.pyd`` is one link of a file another tree also holds (uv's cache, hardlinked)."""
    env = built_env(tmp_path / 'env')
    (env / 'Lib').mkdir()
    mine = env / 'Lib' / 'mod.pyd'
    other = tmp_path / 'cache' / 'mod.pyd'
    other.parent.mkdir()
    other.write_bytes(b'')
    os.link(other, mine)
    return env, mine, other


def test_a_hardlink_another_tree_loads_is_not_held_by_this_tree(tmp_path: Path) -> None:
    """A hardlink another tree's process loads is not held here.

    Incident 2026-12-06: uv hardlinks from its cache, so a ``.pyd`` ANY python loads refuses the write-open through
    every link and 23 lanes read as held. Windows deletes a link nothing maps THROUGH (measured), so for a hardlinked
    file only a loaded image path inside the tree is evidence.
    """
    env, mine, other = _hardlinked_env(tmp_path)
    assert diskusage.held_file(env, probe=lambda p: p == mine, loaded=lambda: {os.path.normcase(other)}) is None
    held = diskusage.held_file(env, probe=lambda p: p == mine, loaded=lambda: {os.path.normcase(mine)})
    assert held == mine, 'PLANTED CONTROL: a process loading the link inside the tree holds it'


def test_a_single_link_file_keeps_the_write_open_as_its_evidence(tmp_path: Path) -> None:
    """One link: the write-open refusal stays the evidence (an open handle the image census cannot see)."""
    env = built_env(tmp_path / 'env')
    (env / 'Lib').mkdir()
    (env / 'Lib' / 'mod.pyd').write_bytes(b'')
    assert diskusage.held_file(env, probe=lambda p: p.name == 'mod.pyd', loaded=frozenset) == env / 'Lib' / 'mod.pyd'


def test_a_reclaim_the_census_cannot_see_a_holder_for_keeps_the_held_environment_whole(
    tmp_path: Path, monkeypatch
) -> None:
    """Measured 2026-12-04: ``kept ... ([WinError 5] Access is denied: '...<env>.reclaiming/Scripts/python.exe')``.

    A process launched through the ``.venv`` link keeps that launch path, so the census of ``.venvs/<name>`` misses
    it once the link moves on; the reclaim moved the env aside and deleted all but the running interpreter under it.
    Held, an environment is kept WHOLE under its own name. The OS's held-image probe is faked on a mapped image
    (``.pyd``) every OS's layout carries alike -- POSIX's ``bin/python`` has no mapped suffix, so faking the hold on
    it tested nothing there. PLANTED CONTROL: freed, it is reclaimed.
    """
    root = tmp_path / 'main'
    old = _project(root)
    new = built_env(root / venvpointer.HOME / 'new')
    venvcurrent.publish(root, new, census=list)
    image = old / 'Lib' / 'mod.pyd'
    image.parent.mkdir(parents=True, exist_ok=True)
    image.touch()
    # The same FILE, not the same spelling: on a case-insensitive disk (macOS) ``Lib`` is the venv's own ``lib``,
    # which the walk spells in lowercase.
    monkeypatch.setattr(venvcurrent, 'held_file', lambda t: diskusage.held_file(t, probe=image.samefile))
    (line,) = venvcurrent.reclaim(root, census=list)  # the census sees no holder
    assert line.startswith(f'kept     {old}'), line
    named = line.split('(a process holds ', 1)[1].split('; reclaimed once it exits)', 1)[0]
    assert Path(named).samefile(image), f'the held file is named: {line}'
    assert image.is_file(), 'the held image stays'
    assert (old / 'pyvenv.cfg').is_file(), 'nothing of the held environment is removed'
    assert not old.with_name(old.name + venvcurrent.RECLAIMING).exists(), 'nor moved aside'
    monkeypatch.setattr(venvcurrent, 'held_file', lambda t: diskusage.held_file(t, probe=lambda _p: False))
    assert venvcurrent.reclaim(root, census=list) == (f'reclaimed {old}',)
    assert not old.exists()
    assert venvpointer.named(root) == new.resolve()


def test_a_moved_aside_environment_still_held_is_kept_as_it_is(tmp_path: Path, monkeypatch) -> None:
    """A ``.reclaiming`` tree a process still holds is retried later, never torn at; a free one goes."""
    aside = built_env(tmp_path / venvpointer.HOME / f'x{venvcurrent.RECLAIMING}')
    held_file = aside.joinpath(*TAIL)
    monkeypatch.setattr(venvcurrent, 'held_file', lambda tree: held_file if tree == aside else None)
    assert venvcurrent.reclaimed(aside).startswith(f'kept     {aside}')
    assert held_file.is_file()
    monkeypatch.undo()
    assert venvcurrent.reclaimed(aside) == f'reclaimed {aside}', 'PLANTED CONTROL: freed, it goes'
    assert not aside.exists()


def test_a_published_environment_without_its_interpreter_keeps_every_other_and_names_the_door(tmp_path: Path) -> None:
    """Measured 2026-12-04: ``.venv`` linked to an environment whose ``python.exe`` was gone; nothing launched.

    Its siblings are then the only interpreters left to rebuild it from, so the reclaim keeps every one and names
    the bootstrap door. PLANTED CONTROL: rebuilt, the sibling is reclaimed.
    """
    root = tmp_path / 'main'
    old = _project(root)
    new = built_env(root / venvpointer.HOME / 'new')
    venvcurrent.publish(root, new, census=list)
    new.joinpath(*TAIL).unlink()
    why = venvcurrent.interpreterless(root)
    assert f'holds no interpreter ({new.joinpath(*TAIL)})' in why
    assert f'-m dev_lab.dev.dep --bootstrap {root}' in why, 'the door'
    (line,) = venvcurrent.reclaim(root, census=list)
    assert line.startswith(f'kept     every environment of {root}'), line
    assert why in line
    assert old.joinpath(*TAIL).is_file()
    built_env(new)
    assert venvcurrent.interpreterless(root) == ''
    assert venvcurrent.reclaim(root, census=list) == (f'reclaimed {old}',)
