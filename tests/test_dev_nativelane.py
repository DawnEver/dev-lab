"""A bootstrap publishes the Python env first, queues the native build, and a refusal leaves nothing behind.

Consumer reports v1 #1319 (comments 97741, 97790) and #1813: a bootstrap the memory queue refused left a
``.building`` marker and a ``build.lock`` naming its exited pid (13 in an hour on one worktree), a commit hook waited
hours for the 8 GB native admission, and a source-only lane had no declared way to skip the native build.
"""

import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from _box_fake import ended, record
from _venv_fake import own_snapshot, uv_child
from lab_commons.box import Refused

from dev_lab.dev import _dep_build, buildidentity, dep, heavybox, nativelane, nativescope, venvcurrent, venvpointer

#: What the fake build leaves in an env it built the native into: what buildidentity.installed reads.
_NATIVE = 'native.stamp'
_NOT_ADMITTED = 'dep build: not admitted -- lacking mem_gb (8 asked, 6.5 free)'


@pytest.fixture
def lane(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A git worktree over a native tree whose native inputs moved, on a box whose build claim is enforced."""
    root = tmp_path / 'lane'
    root.mkdir()
    (root / 'pyproject.toml').write_text('[project]\nname="example"\nversion="0"\n', encoding='utf-8')
    git = shutil.which('git')
    assert git is not None
    subprocess.run([git, 'init', '-q', str(root)], check=True)
    monkeypatch.setattr(dep, '_snapshot', own_snapshot)
    monkeypatch.setattr(_dep_build.cargostep, 'tracked_workspaces', lambda _root: ('rust',))
    monkeypatch.setattr(_dep_build, '_origin', lambda _root: '')
    monkeypatch.setattr(heavybox, 'UNENFORCED_PLATFORMS', frozenset())
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: False)
    monkeypatch.setattr(dep, 'current_env_key', lambda: 'stable')
    monkeypatch.setattr(buildidentity, 'declared', lambda _root: {'native': 'moved'})
    monkeypatch.setattr(
        buildidentity, 'installed', lambda prefix: {'native': 'moved'} if (prefix / _NATIVE).exists() else {}
    )
    return root


def _box(*, admits: bool) -> tuple[list[tuple[str, ...]], Callable[..., SimpleNamespace]]:
    """A uv child recording every sync; the boxed native build is refused unless *admits*."""
    syncs: list[tuple[str, ...]] = []

    def run(argv, **kwargs: object) -> SimpleNamespace:
        if 'sync' in argv:
            syncs.append(tuple(argv))
        if '--outcome' in argv and not admits:
            record(argv, Refused(_NOT_ADMITTED))
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        if '--outcome' in argv:
            record(argv, ended(0))
        done = uv_child(argv, kwargs)
        if 'sync' in argv and '--no-install-package=native' not in argv:
            env = Path(cast('dict[str, str]', kwargs['env'])['UV_PROJECT_ENVIRONMENT'])
            (env / _NATIVE).touch()
        return done

    return syncs, run


def _left(root: Path) -> list[str]:
    home = root / venvpointer.HOME
    return sorted(p.name for p in home.iterdir() if p.name != venvcurrent.BUILD_LOCK) if home.is_dir() else []


def test_a_refused_native_build_leaves_no_marker_no_half_env_and_no_pid_in_the_lock(lane, capsys) -> None:
    _syncs, run = _box(admits=False)
    assert dep.main(['--bootstrap', str(lane)], run=run, cwd=lane) == 1
    published = venvpointer.current(lane)
    assert _left(lane) == [published.name], 'only the published Python env stays'
    holder = (lane / venvpointer.HOME / venvcurrent.BUILD_LOCK).read_bytes()[1:].strip()
    assert holder == b'', f'the released build lock still names a holder: {holder!r}'
    assert 'lacking mem_gb' in ''.join(capsys.readouterr())


def test_the_python_env_is_published_before_the_native_build_asks_the_box(lane, capsys) -> None:
    syncs, run = _box(admits=False)
    assert dep.main(['--bootstrap', str(lane)], run=run, cwd=lane) == 1
    first = syncs[0]
    assert '--outcome' not in first, 'the Python env asked the box for the native build claim'
    assert '--no-install-package=native' in first
    assert venvpointer.current(lane) is not None, 'no Python env was published while the native build waited'
    said = ''.join(capsys.readouterr())
    assert nativelane.KEY in said or 'dep --bootstrap' in said, 'the refused native build named no door'


def test_a_native_build_that_lands_republishes_over_the_python_env(lane) -> None:
    syncs, run = _box(admits=True)
    assert dep.main(['--bootstrap', str(lane)], run=run, cwd=lane) == 0
    assert len(syncs) == 2
    assert '--no-install-package=native' not in syncs[1]
    assert any('--outcome' in s for s in syncs[1:]), 'the native build ran unboxed'
    assert _left(lane) == [venvpointer.current(lane).name], 'the Python-only env was not reclaimed'


def test_a_lane_opted_out_stops_after_the_python_env_and_asks_the_box_nothing(lane, capsys) -> None:
    assert nativelane.main(['off', str(lane)]) == 0
    syncs, run = _box(admits=False)
    assert dep.main(['--bootstrap', str(lane)], run=run, cwd=lane) == 0
    assert len(syncs) == 1
    assert '--outcome' not in syncs[0]
    assert 'nativelane on' in ''.join(capsys.readouterr())
    assert nativelane.main(['on', str(lane)]) == 0
    assert not nativelane.opted_out(lane)


def test_a_source_only_lane_asks_the_box_nothing_on_a_later_bootstrap_too(lane) -> None:
    """Consumer #2044: a lane whose env already existed took the one-sync path and asked for the 8 GB build.

    PLANTED: the second bootstrap finds a live env lacking the native, which the one-sync path rebuilds boxed.
    """
    assert nativelane.main(['off', str(lane)]) == 0
    syncs, run = _box(admits=False)
    assert dep.main(['--bootstrap', str(lane)], run=run, cwd=lane) == 0
    assert dep.main(['--bootstrap', str(lane)], run=run, cwd=lane) == 0
    assert len(syncs) == 2
    assert not any('--outcome' in sync for sync in syncs), 'a source-only lane asked the box for the native build'


def _commit(root: Path) -> None:
    git = shutil.which('git') or 'git'
    who = ['-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'commit.gpgsign=false']
    subprocess.run([git, '-C', str(root), 'add', '-A'], check=True)
    subprocess.run([git, '-C', str(root), *who, 'commit', '-q', '-m', 'x'], check=True)


def test_a_lane_created_with_the_key_on_the_command_line_is_source_only_before_its_first_bootstrap(lane) -> None:
    """Consumer #1816: ``nativelane off`` after ``worktree add`` came after the post-checkout bootstrap had started.

    PLANTED: the post-checkout hook (the follow's seat) adopts ``git -c lab.nativeBuild=false worktree add``'s key
    into the new worktree's own config. CONTROL: the main checkout and a sibling added without it build natives.
    """
    _commit(lane)
    hooks = lane / '.git' / 'hooks'
    adopt = 'from pathlib import Path; from dev_lab.dev import nativelane; nativelane.adopt(Path.cwd())'
    (hooks / 'post-checkout').write_text(f'#!/bin/sh\n"{Path(sys.executable).as_posix()}" -c "{adopt}"\n')
    (hooks / 'post-checkout').chmod(0o755)  # git runs only an executable hook on POSIX
    git = shutil.which('git') or 'git'
    source_only, sibling = lane.parent / 'source-only', lane.parent / 'sibling'
    subprocess.run([git, '-C', str(lane), '-c', f'{nativelane.KEY}=false', 'worktree', 'add', '-q', str(source_only)],
                   check=True)  # fmt: skip
    subprocess.run([git, '-C', str(lane), 'worktree', 'add', '-q', str(sibling)], check=True)
    assert nativelane.opted_out(source_only), 'the creation-time key was not kept in the worktree'
    assert not nativelane.opted_out(sibling)
    assert not nativelane.opted_out(lane)


def test_adopt_without_the_key_declares_nothing(lane) -> None:
    assert nativelane.adopt(lane) == ''
    assert not nativelane.opted_out(lane)


def test_the_queued_line_names_the_up_front_spelling(lane) -> None:
    assert f'git -c {nativelane.KEY}=false worktree add' in nativelane.queued(lane)


def test_a_bootstrap_sweeps_what_a_stopped_one_left(lane) -> None:
    home = lane / venvpointer.HOME
    home.mkdir()
    (home / 'abc-20260101T000000Z.building').write_text('4242', encoding='utf-8')
    (home / 'abc-20260101T000000Z').mkdir()
    (home / venvcurrent.BUILD_LOCK).write_bytes(b'\x004242 2026-01-01T00:00:00Z\n')
    _syncs, run = _box(admits=True)
    assert dep.main(['--bootstrap', str(lane)], run=run, cwd=lane) == 0
    assert not any(name.startswith('abc-') for name in _left(lane))


def test_verify_over_an_env_missing_its_native_names_the_pending_build(lane) -> None:
    why = nativelane.refusal(lane, lane / 'no-env')
    assert why is not None
    assert 'native' in why
    assert f'-m dev_lab.dev.dep --bootstrap {lane}' in why


def test_a_lane_without_its_native_names_the_forge_part_and_the_cc_route(lane) -> None:
    # v1 #705 c162294: a fan-out worktree on a box that can never build native needs a door that opens there.
    pending = nativelane.refusal(lane, lane / 'no-env')
    assert nativelane.main(['off', str(lane)]) == 0
    opted = nativelane.refusal(lane, lane / 'no-env')
    for why in (pending, opted):
        assert why is not None
        assert 'tests/rust' in why
        assert 'D632' in why


def test_verify_over_an_opted_out_lane_names_the_door_to_turn_it_back_on(lane) -> None:
    assert nativelane.main(['off', str(lane)]) == 0
    why = nativelane.refusal(lane, lane / 'no-env')
    assert why is not None
    assert f'-m dev_lab.dev.nativelane on {lane}' in why


def test_an_env_carrying_its_natives_is_not_refused(lane, monkeypatch) -> None:
    monkeypatch.setattr(buildidentity, 'installed', lambda _prefix: {'native': 'moved'})
    assert nativelane.refusal(lane, Path(sys.prefix)) is None


def test_a_targeted_run_that_never_imports_the_missing_native_is_admitted(lane) -> None:
    (lane / 'tests').mkdir()
    (lane / 'tests' / 'test_pure.py').write_text('def test_x():\n    pass\n', encoding='utf-8')
    (lane / 'tests' / 'test_native.py').write_text('import native\n\ndef test_y():\n    pass\n', encoding='utf-8')
    subprocess.run([shutil.which('git') or 'git', '-C', str(lane), 'add', '-A'], check=True)
    pure = nativescope.refusal(lane, ('tests/test_pure.py',), targeted=True, distributions=(), prefix=lane / 'x')
    assert pure[0] is None
    native = nativescope.refusal(lane, ('tests/test_native.py',), targeted=True, distributions=(), prefix=lane / 'x')
    assert native[0] is not None
    assert 'tests/test_native.py imports native at module level' in native[0]
    assert 'forge' in native[0], 'native evidence of a held-back build comes from the forge parts'


def test_a_weak_host_holds_the_native_back_before_the_box_claim_and_names_the_forge_door(
    lane: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """weakhost-1 met 'needs 8.0 GB; this box has at most 6.4 GB free' mid-way (2026-12-06): a weak host never asks."""
    from dev_lab.dev import hoststrength, native_session  # noqa: PLC0415

    clone = tmp_path / 'hosts-config'
    (clone / 'hosts').mkdir(parents=True)
    (clone / 'hosts' / 'weakhost.toml').write_text('[dev.resources]\ncores = 4\n', encoding='utf-8')
    (clone / 'hosts' / 'stronghost.toml').write_text('[dev.resources]\ncores = 24\n', encoding='utf-8')
    monkeypatch.setattr(hoststrength, 'hosts_clone', lambda: clone)
    monkeypatch.setattr(native_session, 'machine_name', lambda: 'weakhost')
    syncs, run = _box(admits=True)
    assert dep.main(['--bootstrap', str(lane)], run=run, cwd=lane) == 0
    assert dep.main(['--bootstrap', str(lane)], run=run, cwd=lane) == 0
    assert len(syncs) == 2
    assert not any('--outcome' in sync for sync in syncs), 'a weak host asked the box for the native build'
    assert venvpointer.current(lane) is not None, 'the Python-only env was not published'
    said = ''.join(capsys.readouterr())
    assert 'weak host: weakhost has 4 physical cores < 8' in said
    assert "forge's tests/rust part; push and read it" in said
    assert 'strong host: stronghost' in said


def test_a_build_the_box_never_admits_names_the_published_env_and_the_doors(lane, capsys) -> None:
    """A seat sat 40 min on ``lacking mem_gb`` not knowing its Python env (and so its hooks) already worked."""
    _syncs, run = _box(admits=False)
    dep.main(['--bootstrap', str(lane)], run=run, cwd=lane)
    said = ''.join(capsys.readouterr())
    published = venvpointer.current(lane)
    assert f'ALREADY published at {published} with dev-lab ' in said
    assert f'-m dev_lab.dev.nativelane off {lane}' in said
    assert '-m dev_lab.dev.stoprun --pid ' in said


def test_the_waiting_line_repeats_until_the_box_admits(lane, capsys) -> None:
    # Paced by the beat itself, not the wall clock: a slow runner (macOS CI) said only 2 lines in a fixed 0.2 s.
    gate = threading.Event()
    asked = threading.Semaphore(0)

    def build() -> int:
        for _ in range(3):
            assert asked.acquire(timeout=30), 'the waiting line stopped asking the box'
        gate.set()
        return 0

    def admitted(_root: Path) -> bool:
        asked.release()
        return gate.is_set()

    assert nativelane.while_queued(lane, build, admitted, every=0.01) == 0
    said = ''.join(capsys.readouterr())
    assert said.count('is queued for the box') >= 3, said


def test_a_queued_build_before_any_env_says_none_is_published(lane) -> None:
    line = nativelane.queued(lane, pid=4242)
    assert 'NOT yet published' in line
    assert '--pid 4242' in line


def test_a_source_only_lane_borrows_without_asking_the_box_for_the_native_price(lane, monkeypatch) -> None:
    """A seat's `nativelane off` lane met `dep build: not admitted -- lacking mem_gb (8 asked)` borrowing an env."""
    assert nativelane.main(['off', str(lane)]) == 0
    seen: dict[str, object] = {}

    def borrow(_root: Path, **kw: object) -> int:
        seen.update(kw)
        return 0

    monkeypatch.setattr(dep._dep_bootstrap, 'borrow', borrow)
    seq = iter(range(9))
    monkeypatch.setattr(dep.venvpointer, 'current', lambda _root: Path(f'env-{next(seq)}'))
    _syncs, run = _box(admits=False)
    assert dep.main(['--bootstrap', str(lane)], run=run, cwd=lane) == 0
    assert seen['natives'] is None, 'a source-only lane borrowed with the 8 GB native build'


def test_a_bootstrap_that_published_nothing_exits_nonzero_and_names_the_door(lane, monkeypatch, capsys) -> None:
    monkeypatch.setattr(dep, '_run', lambda *_a, **_k: 0)
    assert dep.main(['--bootstrap', str(lane)], cwd=lane) == 1
    said = ''.join(capsys.readouterr())
    assert 'published no environment' in said
    assert f'-m dev_lab.dev.dep --bootstrap {lane}' in said


def test_a_published_bootstrap_wires_the_lanes_hooks(lane, monkeypatch, capsys) -> None:
    """2026-12-16: a ``-c lab.venvFollow=false`` lane skips the follow that wires hooks; its first push was refused."""
    wired: list[Path] = []
    hooks = dep._dep_bootstrap.hook_install
    monkeypatch.setattr(hooks, 'rewire', lambda root: wired.append(root) or f'hooks {root}: reinstalled')
    monkeypatch.setattr(dep, '_run', lambda *_a, **_k: 0)
    seq = iter(range(9))
    monkeypatch.setattr(dep.venvpointer, 'current', lambda _root: Path(f'env-{next(seq)}'))
    assert dep.main(['--bootstrap', str(lane)], cwd=lane) == 0
    assert wired == [lane.resolve()] or wired == [lane]
    assert 'reinstalled' in ''.join(capsys.readouterr())
    monkeypatch.setattr(dep.venvpointer, 'current', lambda _root: Path('env'))
    assert dep.main(['--bootstrap', str(lane)], cwd=lane) == 1
    assert len(wired) == 1, 'PLANTED CONTROL: a bootstrap that published nothing wires nothing'
