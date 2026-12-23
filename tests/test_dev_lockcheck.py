"""The PIN is the forge's alone (user rulings 2026-10-17, 2026-10-22, 2026-10-24); sibling freshness is the relock's.

The repo's own suite judges the checked-out commit's PIN on the forge (:mod:`dev_lab.dev.famtests.lockpin`): it
commits ``uv.lock`` and holds nothing below the newest unreasoned. No pre-push row reads the PIN.
The staleness reading :func:`stale` is the forge relock's (dev_lab.dev.relock), driven here on REAL planted
repositories with the REAL ``uv``, offline: the in-house git dependency is a local repository, and the PyPI-shaped
one a find-links directory of planted wheels. Each refusal has a planted control that passes.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from dev_lab.dev import forgeheadgate
from dev_lab.dev.famtests.lockpin import LockNotPinned, assert_the_lock_is_pinned
from dev_lab.dev.githooks.table import base_rows
from dev_lab.dev.lockcheck import (
    DOOR,
    NOT_RENDERED,
    REMEDY,
    UNREASONED_HOLD,
    UNRESOLVED,
    UV_PIN,
    lock_problems,
    newest_stable,
    newest_uv,
    pin_stable,
    pin_uv,
    refreshable,
    stale,
    unreasoned_holds,
    unrendered,
    uv_version,
)
from dev_lab.dev.nativelane import SCRATCH_KEY
from dev_lab.dev.throwawaytree import detached_worktree

_GIT = shutil.which('git') or 'git'
_UV = shutil.which('uv') or 'uv'


def _run(cwd: Path, *argv: str) -> str:
    done = subprocess.run(
        list(argv), cwd=cwd, check=False, capture_output=True, text=True, encoding='utf-8', timeout=300
    )  # fmt: skip
    assert done.returncode == 0, f'{argv} exited {done.returncode}: {done.stderr}'
    return done.stdout.strip()


def _git(root: Path, *argv: str) -> str:
    return _run(root, _GIT, '-c', 'user.name=t', '-c', 'user.email=t@t', *argv)


def _commit(root: Path, files: dict[str, str]) -> str:
    for name, text in files.items():
        (root / name).write_text(text, encoding='utf-8')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-q', '--allow-empty', '-m', 'c')
    return _git(root, 'rev-parse', 'HEAD')


def _wheel(index: Path, version: str) -> None:
    info = f'dep-{version}.dist-info'
    with zipfile.ZipFile(index / f'dep-{version}-py3-none-any.whl', 'w') as wheel:
        wheel.writestr('dep/__init__.py', '')
        wheel.writestr(f'{info}/METADATA', f'Metadata-Version: 2.1\nName: dep\nVersion: {version}\n')
        wheel.writestr(f'{info}/WHEEL', 'Wheel-Version: 1.0\nGenerator: t\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
        wheel.writestr(f'{info}/RECORD', '')


def _manifest(kit: Path, index: Path, dep: str) -> str:
    return f"""[project]
name = "planted"
version = "0"
requires-python = ">=3.12"
dependencies = [
    "kit @ git+{kit.as_uri()}",
    {dep}
]

[tool.uv]
no-index = true
find-links = ["{index.as_posix()}"]
"""


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    """``(consumer, kit, index)``: a consumer of an in-house git ``kit`` and a PyPI-shaped ``dep`` (1.0 only)."""
    monkeypatch.setenv('UV_CACHE_DIR', str(tmp_path / 'uv-cache'))
    monkeypatch.setenv('UV_PYTHON', sys.executable)
    kit, index, root = tmp_path / 'kit', tmp_path / 'index', tmp_path / 'consumer'
    for path in (kit, index, root):
        path.mkdir()
    _git(kit, 'init', '-q', '-b', 'main')
    _commit(kit, {'pyproject.toml': '[project]\nname = "kit"\nversion = "1.0"\n'})
    _wheel(index, '1.0')
    _git(root, 'init', '-q', '-b', 'main')
    return root, kit, index


def _locked(root: Path, manifest: str, *, upgrade: bool = False) -> str:
    (root / 'pyproject.toml').write_text(manifest, encoding='utf-8')
    _run(root, _UV, 'lock', *(['--upgrade'] if upgrade else []))
    return _commit(root, {})


def test_a_stale_in_house_pin_is_refused_and_the_newest_admitted(world: tuple[Path, Path, Path]) -> None:
    """PLANTED: the kit moves after the lock pinned it -- refused naming it; `uv lock --upgrade` admits."""
    root, kit, index = world
    _locked(root, _manifest(kit, index, '"dep",'))
    assert stale(root) == (), 'CONTROL: a lock at the newest resolution is admitted'
    _commit(kit, {'README': 'moved'})
    (why,) = stale(root)
    assert why.startswith('uv.lock is not the newest resolution: Update kit'), why
    _locked(root, _manifest(kit, index, '"dep",'), upgrade=True)
    assert stale(root) == ()


def test_pypi_is_held_at_latest_unless_a_declared_range_says_why(world: tuple[Path, Path, Path]) -> None:
    """PLANTED: dep 2.0 is published. Unheld -> refused; a reasoned `<2` -> admitted; an unreasoned one -> refused."""
    root, kit, index = world
    _locked(root, _manifest(kit, index, '"dep",'))
    _wheel(index, '2.0')
    (why,) = stale(root)
    assert 'Update dep' in why, why
    reasoned = _locked(root, _manifest(kit, index, '"dep<2",  # planted: 2.0 breaks the ABI'))
    assert stale(root) == (), 'a reasoned range resolves at the newest it admits'
    assert lock_problems(root, reasoned) == (), 'a reasoned range is admitted below latest'
    bare = _locked(root, _manifest(kit, index, '"dep<2",'))
    (why,) = lock_problems(root, bare)
    assert why == 'line 7: "dep<2" ' + UNREASONED_HOLD


def test_a_resolution_that_cannot_reach_its_source_refuses_with_its_diagnosis(world: tuple[Path, Path, Path]) -> None:
    """PLANTED: the in-house source vanishes (the network is down) -- refused, never admitted unjudged."""
    root, kit, index = world
    _locked(root, _manifest(kit, index, '"dep",'))
    shutil.rmtree(kit, onexc=lambda func, path, _: (Path(path).chmod(0o700), func(path)))
    (why,) = stale(root)
    assert why.startswith(f'{UNRESOLVED} ('), why
    assert 'REFUSED' in why or 'gave up' in why, 'the netverb diagnosis is carried'


def test_no_lock_is_refused_on_the_forge_and_a_pinned_checkout_passes(tmp_path: Path) -> None:
    """PLANTED: a checkout committing no lock reds through the consumer body; committing one greens it."""
    root = tmp_path / 'r'
    root.mkdir()
    _git(root, 'init', '-q', '-b', 'main')
    bare = _commit(root, {'pyproject.toml': '[project]\nname = "x"\nversion = "0"\n'})
    assert lock_problems(root, bare) == (
        f'{bare[:12]} commits no uv.lock: its environment would be whatever resolves on the day',
    )
    with pytest.raises(LockNotPinned, match=re.escape(REMEDY)):
        assert_the_lock_is_pinned(root)
    _commit(root, {'uv.lock': 'version = 1\n'})
    assert_the_lock_is_pinned(root)


def test_this_repo_pins_its_lock() -> None:
    assert_the_lock_is_pinned(Path(__file__).resolve().parents[1])


def test_the_remedy_names_a_door_an_agent_guard_admits() -> None:
    """A refusal's remedy must be runnable: it names the dep door, which no env-mutation row matches.

    PLANTED CONTROL: the bare spelling the remedy used to name is what a guard row refuses.
    """
    assert DOOR in REMEDY
    assert DOOR.split()[2:5] == ['-m', 'dev_lab.dev.dep', '--lock-upgrade']
    bare_uv_mutation = re.compile(r'(?:^|\s)uv\s+(?:add|remove|sync|lock)\b')
    assert not bare_uv_mutation.search(DOOR)
    assert bare_uv_mutation.search('uv lock --upgrade')


def test_a_hold_names_its_reason_on_its_line_or_the_line_above() -> None:
    text = (
        '[project]\n'
        'requires-python = ">=3.13,<3.14"\n'
        'dependencies = ["a>=1", "b==2", "c~=1.0  ; python_version < \'3.13\'", "d!=3"]\n'
        '[project.optional-dependencies]\n'
        'x = ["lab @ git+https://h/o/lab.git@' + 'a' * 40 + '", "lab @ git+https://h/o/lab.git"]\n'
        '[dependency-groups]\n'
        'y = ["e<2"]  # held: e 2 drops Windows\n'
        '[tool.uv.sources]\n'
        'f = { git = "https://h/o/f.git", rev = "' + 'b' * 40 + '" }\n'
        '# pinned: g 2 is not yet released for us\n'
        'g = { git = "https://h/o/g.git", tag = "v1" }\n'
        '[tool.ci]\n'
        'install = "uv sync --frozen --all-extras"\n'
    )
    assert unreasoned_holds(text) == (
        'line 2: ">=3.13,<3.14"',
        'line 3: "b==2"',
        'line 3: "c~=1.0  ; python_version < \'3.13\'"',
        f'line 5: "lab @ git+https://h/o/lab.git@{"a" * 40}"',
        f'line 9: "{"b" * 40}"',
    )


def test_a_requirement_inside_a_ci_string_is_no_hold() -> None:
    """A CI step's multi-line ``run`` string naming a pinned install is text, not a requirement (hosts-config)."""
    text = (
        '[project]\n'
        'name = "hosts-config"\n'
        'dependencies = ["dev-lab[ops]"]\n'
        '[tool.ci.step]\n'
        "run = '''\n"
        'uv pip install "dev-lab[ops] @ git+https://h/o/dev-lab.git@main"\n'
        'pin = "x==1"\n'
        "'''\n"
        'other = ["y<2"]\n'
    )
    assert unreasoned_holds(text) == ()


def test_no_family_pre_push_row_reads_the_lock_or_the_branch_set() -> None:
    """User ruling 2026-10-24: lock and branch set are judged on the forge only, never at a local push."""
    runs = {' '.join(row['run']) for row in base_rows()['pre-push']}
    assert not {run for run in runs if 'lockcheck' in run or 'branchset' in run or 'behind' in run}, runs


_GIT_EXE = shutil.which('git') or 'git'


def _git_ok(cwd: Path, *argv: str) -> str:
    return subprocess.run(
        [_GIT_EXE, *argv], cwd=cwd, check=True, capture_output=True, text=True, encoding='utf-8'
    ).stdout.strip()


def test_the_resolved_tree_carries_its_submodules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """C5: a path dependency into a submodule (a product's engine crate) must exist in the tree that is resolved.

    Planted control: HEAD moves past the mounted sha, so the tree is a fresh worktree, not the checkout.
    """
    # The test's engine is a local path; git refuses file:// submodules unless told, and only the env reaches
    # the clone `submodule update` runs.
    monkeypatch.setenv('GIT_CONFIG_COUNT', '1')
    monkeypatch.setenv('GIT_CONFIG_KEY_0', 'protocol.file.allow')
    monkeypatch.setenv('GIT_CONFIG_VALUE_0', 'always')
    sub, repo = tmp_path / 'engine', tmp_path / 'product'
    for path in (sub, repo):
        path.mkdir()
        _git_ok(path, 'init', '-q', '-b', 'main')
        _git_ok(path, 'config', 'user.email', 't@t')
        _git_ok(path, 'config', 'user.name', 't')
    (sub / 'crate.txt').write_text('engine', encoding='utf-8')
    _git_ok(sub, 'add', 'crate.txt')
    _git_ok(sub, 'commit', '-qm', 'engine')
    _git_ok(repo, 'submodule', 'add', '-q', sub.as_uri(), 'components/engine')
    _git_ok(repo, 'commit', '-qm', 'mount')
    mounted = _git_ok(repo, 'rev-parse', 'HEAD')
    (repo / 'later.txt').write_text('x', encoding='utf-8')
    _git_ok(repo, 'add', 'later.txt')
    _git_ok(repo, 'commit', '-qm', 'later')
    shared = _git_ok(repo / 'components' / 'engine', 'rev-parse', '--git-dir')
    before = (Path(repo / 'components' / 'engine') / shared / 'config').read_text(encoding='utf-8')
    # A pre-push hook runs with GIT_DIR naming the repository pushing: the mount must not inherit it.
    monkeypatch.setenv('GIT_DIR', _git_ok(repo, 'rev-parse', '--absolute-git-dir'))
    with detached_worktree(repo, mounted) as tree:
        assert tree != repo, 'the control: HEAD moved on, so a separate tree is built'
        assert (tree / 'components' / 'engine' / 'crate.txt').is_file()
    monkeypatch.delenv('GIT_DIR')  # the checks below are the repository's own, outside the hook
    after = (Path(repo / 'components' / 'engine') / shared / 'config').read_text(encoding='utf-8')
    assert after == before, 'the submodule state every other checkout shares was written'
    assert _git_ok(repo / 'components' / 'engine', 'status', '--porcelain') == '', 'the checkout still works'


def test_the_pin_is_never_judged_on_freshness(world: tuple[Path, Path, Path]) -> None:
    """FRESHNESS is the forge relock's alone (user ruling 2026-10-22): the PIN reading never resolves.

    PLANTED CONTROL: the lock really is behind its kit and still pins; an unreasoned hold is still refused.
    """
    root, kit, index = world
    old = _locked(root, _manifest(kit, index, '"dep",'))
    _commit(kit, {'README': 'moved'})
    assert stale(root), 'CONTROL: the lock really is behind its kit'
    assert lock_problems(root, old) == ()
    unheld = _locked(root, _manifest(kit, index, '"dep<2",'))
    assert lock_problems(root, unheld)


def test_an_unrendered_lock_is_named_and_a_lock_behind_its_kit_is_not(world: tuple[Path, Path, Path]) -> None:
    """Issue #575: the lock's VALIDITY -- it renders from its own manifest -- is a fact apart from its freshness.

    PLANTED CONTROL: a lock behind its moved kit still renders (``None``); a requirement dropped from the manifest
    without a relock is named, with the one door.
    """
    root, kit, index = world
    _locked(root, _manifest(kit, index, '"dep",'))
    _commit(kit, {'README': 'moved'})
    assert stale(root), 'CONTROL: the lock really is behind its kit'
    assert unrendered(root) is None, 'behind is not unrendered'
    (root / 'pyproject.toml').write_text(_manifest(kit, index, ''), encoding='utf-8')  # dep dropped, no relock
    why = unrendered(root)
    assert why is not None, 'an unrelocked manifest edit is named'
    assert why.startswith(f'{NOT_RENDERED}: run `{DOOR}`, then commit uv.lock'), why


def test_the_head_gate_posts_one_lock_status_and_reds_an_unrendered_head(
    world: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #575: ``lock/lag`` is the head's ONE lock status, judged on the REAL head tree.

    PLANTED CONTROL: a head behind its kit is ``success``; a head whose manifest is not relocked is ``failure``.
    The lag itself is its own judge's (``tests/test_dev_forgeheadgate.py``).
    """
    posted: dict[str, list[tuple[str, str, str]]] = {}

    def post(_client: object, sha: str, *, context: str, state: str, description: str) -> None:
        posted.setdefault(sha, []).append((context, state, description))

    def listed(_client: object, sha: str) -> tuple[object, ...]:
        return tuple(
            type('S', (), {'context': one[0], 'state': one[1], 'description': one[2]})() for one in posted.get(sha, [])
        )

    def judged(sha: str) -> list[str]:
        return [line for line in forgeheadgate.judge(root, None, sha, 'pr/x', integration='integrate/main')
                if line.startswith('lock/')]  # fmt: skip

    monkeypatch.setattr(forgeheadgate, 'status_post', post)
    monkeypatch.setattr(forgeheadgate, 'status_list', listed)
    monkeypatch.setattr(forgeheadgate, 'lag_verdict', lambda *_a: ('success', 'within the window'))
    root, kit, index = world
    _locked(root, _manifest(kit, index, '"dep",') + BRANCHSET)
    _commit(kit, {'README': 'moved'})
    behind = _commit(root, {'x.txt': 'x'})
    assert judged(behind) == ['lock/lag: success'], 'CONTROL: behind its kit is not a defect'
    unrelocked = _commit(root, {'pyproject.toml': _manifest(kit, index, '') + BRANCHSET})
    assert judged(unrelocked) == ['lock/lag: failure']
    ((_context, _state, text),) = [one for one in posted[unrelocked] if one[0] == 'lock/lag']
    assert text.startswith(NOT_RENDERED), text


BRANCHSET = """
[tool.dev_lab.branchset]
trunk = 'main'
sessions = ['integrate/main']
ephemeral = ['pr/*']
"""


def test_a_rust_repo_pins_one_exact_toolchain_version(tmp_path: Path) -> None:
    """User ruling 2026-10-25: the Rust toolchain is pinned like the lock -- one exact version, never a channel name.

    PLANTED control: the same repository pinned at an exact version, and one with no Rust, pass.
    """
    root = tmp_path / 'r'
    root.mkdir()
    _git(root, 'init', '-q', '-b', 'main')
    python = {'pyproject.toml': '[project]\nname = "x"\nversion = "0"\n', 'uv.lock': 'version = 1\n'}
    assert lock_problems(root, _commit(root, python)) == (), 'a repository with no Rust pins no toolchain'
    unpinned = _commit(root, {'Cargo.toml': '[workspace]\n'})
    assert lock_problems(root, unpinned) == (
        f'{unpinned[:12]} commits Rust but no rust-toolchain.toml: its toolchain would be whatever is installed',
    )
    for channel in ('stable', 'nightly', '1.99'):
        floating = _commit(root, {'rust-toolchain.toml': f'[toolchain]\nchannel = "{channel}"\n'})
        assert lock_problems(root, floating) == (
            f'{floating[:12]} rust-toolchain.toml pins channel "{channel}", not one exact version like "1.99.1"',
        )
    assert lock_problems(root, _commit(root, {'rust-toolchain.toml': '[toolchain]\nchannel = "1.99.1"\n'})) == ()


def test_the_newest_stable_is_the_highest_rust_release_tag_whatever_toolchains_this_host_holds() -> None:
    """#996: ``rustup check`` named no stable on a host holding only its pinned toolchain; the tags always do.

    ``1.100.0`` outranks ``1.99.1`` numerically; the old ``0.x`` and pre-release tags never count.
    PLANTED CONTROL: a listing with no release tag, or a failed one, raises naming the repository.
    """
    assert newest_stable(check=lambda: _tags('0.12.0', '1.99.1', '1.100.0', '1.101.0-beta.1', 'release-0.1')) == (
        '1.100.0'
    )
    with pytest.raises(OSError, match='rust-lang/rust listed no Rust release'):
        newest_stable(check=lambda: _tags('1.101.0-beta.1'))
    with pytest.raises(OSError, match='retry later'):
        newest_stable(check=lambda: _tags('1.99.1', ok=False))


def test_a_toolchain_behind_the_newest_stable_is_stale_and_pinning_moves_only_its_channel(tmp_path: Path) -> None:
    """PLANTED control: the same tree pinned at the newest stable is fresh."""
    (tmp_path / 'rust-toolchain.toml').write_text(
        '[toolchain]\nchannel = "1.99.0"\ncomponents = ["clippy"]\n', encoding='utf-8'
    )

    def fresh(_tree: Path) -> object:
        return _tags()

    assert stale(tmp_path, resolve=fresh, stable=lambda: '1.99.1') == (
        'rust-toolchain.toml is not the newest stable: 1.99.0 -> 1.99.1',
    )
    pin_stable(tmp_path, '1.99.1')
    assert (tmp_path / 'rust-toolchain.toml').read_text(encoding='utf-8') == (
        '[toolchain]\nchannel = "1.99.1"\ncomponents = ["clippy"]\n'
    )
    assert stale(tmp_path, resolve=fresh, stable=lambda: '1.99.1') == ()
    assert stale(tmp_path / 'none', resolve=fresh, stable=lambda: '9.9.9') == (), 'no toolchain, no reading'


def _tags(*names: str, ok: bool = True) -> object:
    attempt = type('Attempt', (), {'output': ''.join(f'{"0" * 40}\trefs/tags/{name}\n' for name in names)})()
    return type('Report', (), {'ok': ok, 'remedy': 'retry later', 'attempts': (attempt,)})()


def test_the_newest_uv_is_the_highest_release_tag_numerically() -> None:
    """User directive 2026-11-05: uv as new as possible; ``0.13.10`` outranks ``0.13.7``, a pre-release never counts."""
    assert newest_uv(check=lambda: _tags('0.9.9', '0.13.7', '0.13.10', '0.14.0-rc1')) == '0.13.10'


def test_planted_control_no_release_tag_or_a_failed_listing_raises() -> None:
    with pytest.raises(OSError, match='listed no uv release'):
        newest_uv(check=lambda: _tags('0.14.0-rc1'))
    with pytest.raises(OSError, match='retry later'):
        newest_uv(check=lambda: _tags('0.13.7', ok=False))


def test_a_uv_pin_below_the_newest_release_is_stale_refreshable_and_pinning_moves_only_its_version(
    tmp_path: Path,
) -> None:
    """PLANTED control: the same tree pinned at the newest uv is fresh, and a tree with no pin is never read."""
    pin = tmp_path / UV_PIN
    pin.parent.mkdir(parents=True)
    pin.write_text('# why\nversion = "0.13.7"\nfollow = "minor"\n', encoding='utf-8')

    def fresh(_tree: Path) -> object:
        return _tags()

    assert stale(tmp_path, resolve=fresh, uv=lambda: '0.13.8') == (), 'D101: a patch release never moves a minor pin'
    found = stale(tmp_path, resolve=fresh, uv=lambda: '0.14.0')
    assert found == (f'{UV_PIN} is not the newest uv: 0.13.7 -> 0.14.0',)
    assert refreshable(found[0])
    pin_uv(tmp_path, '0.14.0', {'linux-amd64': 'd' * 64})
    assert (
        pin.read_text(encoding='utf-8')
        == f'# why\nversion = "0.14.0"\nfollow = "minor"\n\n[sha256]\nlinux-amd64 = "{"d" * 64}"\n'
    )
    assert uv_version(tmp_path) == '0.14.0'
    assert stale(tmp_path, resolve=fresh, uv=lambda: '0.14.0') == ()

    def unread() -> str:
        msg = 'a tree without the uv pin reads no uv release'
        raise AssertionError(msg)

    assert stale(tmp_path / 'none', resolve=fresh, uv=unread) == ()


def test_the_uv_pin_never_falls_below_the_first_freshening() -> None:
    """The first freshening, by hand, raised 0.13.5 to 0.13.7 (the newest release on 2026-11-05).

    Since then every relock keeps the pin at the newest release (2638a1f5), so the pin is a FLOOR here, never an
    equality: an exact value would go red on the next relock while nothing is wrong. PLANTED CONTROL: the pre-2026-11-05
    pin sits below that floor.
    """
    floor = (0, 13, 7)
    assert tuple(int(part) for part in uv_version().split('.')) >= floor
    assert floor > (0, 13, 5)


@pytest.mark.parametrize('locked', [False, True])
def test_a_relock_tree_a_killed_run_left_registered_is_rebuilt(tmp_path: Path, *, locked: bool) -> None:
    """A run killed inside the tree leaves its registration (2026-11-09, an account): next add must not fail on it."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-q', '-b', 'main')
    sha = _commit(repo, {'a.txt': 'a'})
    _commit(repo, {'b.txt': 'b'})
    with detached_worktree(repo, sha) as tree:
        if locked:
            _git(repo, 'worktree', 'lock', str(tree))
        shutil.rmtree(tree)  # the killed run's tree is gone; its registration is not
        with detached_worktree(repo, sha) as again:
            assert (again / 'a.txt').is_file()


def test_the_relock_tree_is_added_as_a_scratch_tree_its_post_checkout_sees(tmp_path: Path) -> None:
    """The relock bootstraps its own tree: its add declares the scratch key, so post-checkout detaches no race.

    PLANTED CONTROL: the hook reads the key at all -- a plain add in the same repository reads nothing.
    """
    repo = tmp_path / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-q', '-b', 'main')
    sha = _commit(repo, {'a.txt': 'a'})
    _commit(repo, {'b.txt': 'b'})
    seen = tmp_path / 'seen.txt'
    hooks = tmp_path / 'hooks'
    hooks.mkdir()
    (hooks / 'post-checkout').write_text(
        f'#!/bin/sh\ngit config --get {SCRATCH_KEY} >> "{seen.as_posix()}" || echo unset >> "{seen.as_posix()}"\n',
        encoding='utf-8',
    )
    (hooks / 'post-checkout').chmod(0o755)
    _git(repo, 'config', 'core.hooksPath', hooks.as_posix())
    with detached_worktree(repo, sha):
        pass
    assert seen.read_text(encoding='utf-8').split() == ['false']
    _git(repo, 'worktree', 'add', '-q', '--detach', str(tmp_path / 'plain'), sha)
    assert seen.read_text(encoding='utf-8').split() == ['false', 'unset']


def test_a_relock_dir_left_unregistered_is_cleared(tmp_path: Path) -> None:
    """A pruned registration can leave its files: an add into a non-empty path fails (a cluster account, 2026-11-09)."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-q', '-b', 'main')
    sha = _commit(repo, {'a.txt': 'a'})
    _commit(repo, {'b.txt': 'b'})
    common = Path(_git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    leftover = common / 'relock' / sha[:12]
    leftover.mkdir(parents=True)
    (leftover / 'stale.txt').write_text('x', encoding='utf-8')
    with detached_worktree(repo, sha) as tree:
        assert (tree / 'a.txt').is_file()
        assert not (tree / 'stale.txt').exists()
