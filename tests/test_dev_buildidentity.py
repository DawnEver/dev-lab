"""NATIVE BUILD IDENTITY: an editable path dependency is keyed by its build inputs, and a stale native refuses.

Planted on a real git tree and a real ``.dist-info`` (read through :mod:`importlib.metadata`), both directions:
the same inputs key the same (an mtime, another commit), a moved input keys apart (a dirty edit), and a native
built from other inputs than the tree's refuses naming ``dep --sync`` while a matching one passes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from importlib import metadata
from pathlib import Path

import pytest

from dev_lab.dev import buildidentity, nativescope, verdictenv, verify

_GIT = shutil.which('git') or 'git'
MATURIN = '[build-system]\nrequires = ["maturin"]\nbuild-backend = "maturin"\n'


def _git(root: Path, *args: str) -> None:
    subprocess.run([_GIT, '-C', str(root), *args], check=True, capture_output=True)


def _repo(tmp_path: Path) -> Path:
    """A checkout with a cargo workspace ``rust/`` holding a pybind crate, and a pure-Python sibling ``lib/``."""
    root = tmp_path / 'repo'
    crate = root / 'rust' / 'pybind' / 'native'
    crate.mkdir(parents=True)
    (root / 'rust' / 'Cargo.toml').write_text('[workspace]\nmembers = ["pybind/native"]\n', encoding='utf-8')
    (root / 'rust' / 'Cargo.lock').write_text('version = 4\n', encoding='utf-8')
    (crate / 'Cargo.toml').write_text('[package]\nname = "native"\n', encoding='utf-8')
    (crate / 'pyproject.toml').write_text(MATURIN, encoding='utf-8')
    (crate / 'lib.rs').write_text('fn a() {}\n', encoding='utf-8')
    (root / 'lib').mkdir()
    (root / 'lib' / 'mod.py').write_text('A = 1\n', encoding='utf-8')
    (root / 'README').write_text('x\n', encoding='utf-8')
    _git(root, 'init', '-q')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'one')
    return root


def _site(tmp_path: Path, name: str, source: Path, stamp: str | None = None) -> Path:
    """A site directory holding *name* installed editable from *source*, stamped with *stamp* when given."""
    site = tmp_path / 'site'
    info = site / f'{name}-0.0.0.dist-info'
    info.mkdir(parents=True, exist_ok=True)
    (info / 'METADATA').write_text(f'Metadata-Version: 2.1\nName: {name}\nVersion: 0.0.0\n', encoding='utf-8')
    url = {'url': source.as_uri(), 'dir_info': {'editable': True}}
    (info / 'direct_url.json').write_text(json.dumps(url), encoding='utf-8')
    if stamp is not None:
        (info / buildidentity.STAMP).write_text(stamp, encoding='utf-8')
    return site


def _dists(site: Path) -> list[metadata.Distribution]:
    return list(metadata.distributions(path=[str(site)]))


def test_the_identity_is_the_tracked_contents_not_the_mtime_nor_the_commit(tmp_path: Path) -> None:
    """Same inputs key the same across a touch and an unrelated commit; a dirty edit keys apart, and back."""
    root = _repo(tmp_path)
    rust = root / 'rust'
    first = buildidentity.identity(rust)
    source = rust / 'pybind' / 'native' / 'lib.rs'
    os.utime(source, (1_000_000, 1_000_000))
    assert buildidentity.identity(rust) == first
    (root / 'README').write_text('moved outside the inputs\n', encoding='utf-8')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qam', 'two')
    assert buildidentity.identity(rust) == first
    source.write_text('fn b() {}\n', encoding='utf-8')
    assert buildidentity.identity(rust) != first
    source.write_text('fn a() {}\n', encoding='utf-8')
    (rust / 'Cargo.lock').write_text('version = 5\n', encoding='utf-8')
    assert buildidentity.identity(rust) != first


@pytest.mark.parametrize(
    'written',
    [
        'const T: &str = include_str!("../../../data/table.toml");\n',
        'const T: &[u8] = include_bytes!(\n    "../../../data/table.toml"\n);\n',
        'const T: &str =\n    include_str!(concat!(env!("CARGO_MANIFEST_DIR"), "/../../../data/table.toml"));\n',
    ],
)
def test_a_file_the_rust_includes_from_outside_its_workspace_is_a_build_input(tmp_path: Path, written: str) -> None:
    """The binary holds that file, so its content names another build; one beside it that nothing includes does not."""
    root = _repo(tmp_path)
    (root / 'data').mkdir()
    table, other = root / 'data' / 'table.toml', root / 'data' / 'other.toml'
    table.write_text('a = 1\n', encoding='utf-8')
    other.write_text('a = 1\n', encoding='utf-8')
    (root / 'rust' / 'pybind' / 'native' / 'lib.rs').write_text(written, encoding='utf-8')
    first = buildidentity.identity(root / 'rust')
    other.write_text('a = 2\n', encoding='utf-8')
    assert buildidentity.identity(root / 'rust') == first
    table.write_text('a = 2\n', encoding='utf-8')
    assert buildidentity.identity(root / 'rust') != first
    table.unlink()
    assert buildidentity.identity(root / 'rust') != first


def test_the_ir_a_checkout_declares_is_a_build_input_of_its_native(tmp_path: Path) -> None:
    """Its schema files, its version, their terms and the declaration are; the rest of the pyproject is not."""
    root = _repo(tmp_path)
    declared = '[tool.dev_lab.ir_schema]\nversion_file = "V"\nquantities = "q.toml"\nmodules = { case = "case.toml" }\n'
    files = {
        'V': '1.0.0\n',
        'q.toml': 'a = 1\n',
        'case.toml': '[enum.Kind]\nterms = "t.toml"\ntable = "a"\n',
        't.toml': 'a = 1\n',
    }
    for name, text in {**files, 'pyproject.toml': declared}.items():
        (root / name).write_text(text, encoding='utf-8')
    first = buildidentity.identity(root / 'rust')
    (root / 'pyproject.toml').write_text(f'[project]\nname = "x"\n{declared}', encoding='utf-8')
    assert buildidentity.identity(root / 'rust') == first
    for name, text in files.items():
        (root / name).write_text(f'{text}# moved\n', encoding='utf-8')
        assert buildidentity.identity(root / 'rust') != first, name
        (root / name).write_text(text, encoding='utf-8')
    assert buildidentity.identity(root / 'rust') == first
    (root / 'pyproject.toml').write_text(declared.replace('q.toml', 't.toml'), encoding='utf-8')
    assert buildidentity.identity(root / 'rust') != first


def test_a_crate_inside_a_cargo_workspace_builds_from_the_whole_workspace(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    assert buildidentity.inputs_root(root / 'rust' / 'pybind' / 'native') == (root / 'rust', True)
    assert buildidentity.inputs_root(root / 'lib') == (root / 'lib', False)


@pytest.mark.parametrize('backend', ['hatchling.build', 'setuptools.build_meta'])
def test_a_python_build_over_a_cargo_workspace_is_no_native(tmp_path: Path, backend: str) -> None:
    """A root built by hatchling or setuptools beside a cargo workspace (a standalone binary crate) is pure Python.

    Called native, its identity hashed every tracked file: each ``.py`` edit staled it and refused ``verify`` until a
    ``dep --sync`` that built nothing, and moved the env key the run cache is keyed by.
    """
    root = tmp_path / 'repo'
    (root / 'rust' / 'gate').mkdir(parents=True)
    (root / 'Cargo.toml').write_text('[workspace]\nmembers = ["rust/gate"]\n', encoding='utf-8')
    (root / 'rust' / 'gate' / 'Cargo.toml').write_text('[package]\nname = "gate"\n', encoding='utf-8')
    (root / 'pyproject.toml').write_text(
        f'[project]\nname = "app"\n[build-system]\nbuild-backend = "{backend}"\n', encoding='utf-8'
    )
    assert buildidentity.inputs_root(root) == (root, False)
    assert buildidentity.sources(root) == {}, 'no native to stamp or judge'
    (root / 'pyproject.toml').write_text(MATURIN + '[project]\nname = "app"\n', encoding='utf-8')
    assert buildidentity.inputs_root(root) == (root, True), 'PLANTED CONTROL: the same tree built by maturin is native'
    assert set(buildidentity.sources(root)) == {'app'}


def test_the_env_key_names_the_installed_build_not_the_version(tmp_path: Path) -> None:
    """Two builds of ``native==0.0.0`` from other inputs are two environments; an unstamped one says so."""
    root = _repo(tmp_path)
    crate = root / 'rust' / 'pybind' / 'native'
    lines = verdictenv.verdict_manifest(
        tmp_path, ('cpython', 'native==0.0.0'), _dists(_site(tmp_path, 'native', crate, 'aaaa'))
    )
    assert lines == ('cpython', 'native==0.0.0+build.aaaa')
    (crate.parent.parent / 'Cargo.lock').write_text('moved\n', encoding='utf-8')
    again = verdictenv.verdict_manifest(tmp_path, ('cpython', 'native==0.0.0'), _dists(tmp_path / 'site'))
    assert again == lines  # the INSTALLED build keys the environment, never the tree it may lag
    (tmp_path / 'site' / 'native-0.0.0.dist-info' / buildidentity.STAMP).unlink()
    unstamped = verdictenv.verdict_manifest(tmp_path, ('cpython', 'native==0.0.0'), _dists(tmp_path / 'site'))
    assert unstamped == ('cpython', f'native==0.0.0+build.{buildidentity.UNSTAMPED}')


def test_a_pure_python_editable_keeps_its_line_and_its_tree_is_never_hashed(tmp_path: Path) -> None:
    """dev-lab #1212: hashing an imported editable's whole tree on every env-key read timed workers out."""
    root = _repo(tmp_path)
    site = _site(tmp_path, 'lib', root / 'lib')
    assert verdictenv.verdict_manifest(tmp_path, ('lib==0.0.0',), _dists(site)) == ('lib==0.0.0',)


def test_a_native_built_from_other_inputs_refuses_naming_dep_sync(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    crate = root / 'rust' / 'pybind' / 'native'
    built = buildidentity.identity(root / 'rust')
    assert buildidentity.refusal(_dists(_site(tmp_path, 'native', crate, built))) is None
    (crate / 'lib.rs').write_text('fn moved() {}\n', encoding='utf-8')
    why = buildidentity.refusal(_dists(tmp_path / 'site'))
    assert why is not None
    assert 'native' in why
    assert built in why
    assert buildidentity.identity(root / 'rust') in why
    assert 'dev_lab.dev.dep --sync' in why


def test_a_lenders_shadowed_native_is_neither_judged_nor_keyed(tmp_path: Path) -> None:
    """Measured 2026-12-22: verify refused a worktree whose own native was right, over its lender's moved checkout.

    PLANTED CONTROL: the same two installs in the other order, where the stale one is what Python imports.
    """
    own, lent = tmp_path / 'own', tmp_path / 'lent'
    own.mkdir()
    lent.mkdir()
    mine, theirs = _repo(own) / 'rust', _repo(lent) / 'rust'
    right = _dists(_site(own, 'native', mine / 'pybind' / 'native', stamp=buildidentity.identity(mine)))
    moved = _dists(_site(lent, 'native', theirs / 'pybind' / 'native', stamp='0' * 12))
    assert buildidentity.refusal([*right, *moved]) is None
    assert buildidentity.keyed_lines([*right, *moved]) == buildidentity.keyed_lines(right)
    assert buildidentity.refusal([*moved, *right]) is not None


def test_an_unstamped_native_refuses_and_a_pure_editable_never_does(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    why = buildidentity.refusal(_dists(_site(tmp_path, 'native', root / 'rust' / 'pybind' / 'native')))
    assert why is not None
    assert buildidentity.UNSTAMPED in why
    assert buildidentity.refusal(_dists(_site(tmp_path / 'pure', 'lib', root / 'lib'))) is None


def test_the_stale_native_refusal_names_a_door_a_seat_that_never_builds_native_can_use(tmp_path: Path) -> None:
    """D73: a seat holding native builds back cannot take ``dep --sync``; the wall names push + forge verdict."""
    root = _repo(tmp_path)
    why = buildidentity.refusal(_dists(_site(tmp_path, 'native', root / 'rust' / 'pybind' / 'native')))
    assert why is not None
    assert 'push' in why
    assert 'VERDICTS-FROM-THE-FORGE' in why
    assert 'do not import' in why  # the import-scoped targeted run is named as the other door


def test_dep_stamps_the_declared_natives_with_the_identity_it_built_from(tmp_path: Path) -> None:
    """The declared editable natives (``[tool.uv.sources]``) are read before the build and stamped after it."""
    root = _repo(tmp_path)
    (root / 'pyproject.toml').write_text(
        '[tool.uv.sources]\n'
        'native = { path = "rust/pybind/native", editable = true }\n'
        'lib = { path = "lib", editable = true }\n'
        'other = { git = "https://example.invalid/o" }\n',
        encoding='utf-8',
    )
    declared = buildidentity.declared(root)
    assert declared == {'native': buildidentity.identity(root / 'rust')}
    prefix = tmp_path / 'env'
    site = prefix / 'Lib' / 'site-packages'
    site.parent.mkdir(parents=True)
    _site(tmp_path, 'native', root / 'rust' / 'pybind' / 'native').rename(site)
    buildidentity.stamp(prefix, declared)
    assert buildidentity.installed(prefix) == declared
    assert buildidentity.refusal(_dists(site)) is None


def test_verify_refuses_a_stale_native_before_it_runs_anything(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal is verify's own, ahead of the run cache and pytest: exit USAGE, the door printed."""
    planted = 'verify: refused -- planted stale native; door dep --sync'
    monkeypatch.setattr(verify.nativescope.buildidentity, 'refusal', lambda _d=None: planted)
    assert verify.main(['--', 'tests/test_dev_buildidentity.py']) == verify.ProducerExit.USAGE
    assert 'planted stale native' in capsys.readouterr().err


def test_a_well_formed_prior_build_of_the_same_version_newer_mtime_is_still_refused(tmp_path: Path) -> None:
    """v1 #1 65843 negative control: same version and env line, a NEWER mtime than the tree -- refused all the same.

    The refusal names where the stale build is installed, both identities, and the sync and bootstrap doors.
    """
    root = _repo(tmp_path)
    crate = root / 'rust' / 'pybind' / 'native'
    site = _site(tmp_path, 'native', crate, buildidentity.identity(root / 'rust'))
    (crate / 'lib.rs').write_text('fn moved() {}\n', encoding='utf-8')
    stamp = site / 'native-0.0.0.dist-info' / buildidentity.STAMP
    os.utime(stamp, (4_000_000_000, 4_000_000_000))
    why = buildidentity.refusal(_dists(site))
    assert why is not None
    assert str(site / 'native-0.0.0.dist-info') in why
    assert '--sync' in why
    assert '--bootstrap' in why


def test_a_sync_over_moved_rust_rebuilds_the_native_and_its_key_moves(tmp_path: Path) -> None:
    """v1 #1 67154, the exact sequence: a native built, rust/ moves, `dep --sync` on the SAME lock.

    The sync must not report the environment unchanged over the stale native: it reinstalls the native by name,
    stamps the new build, and dep's environment key moves with the stamp.
    """
    root = _repo(tmp_path)
    (root / 'pyproject.toml').write_text(
        '[tool.uv.sources]\nnative = { path = "rust/pybind/native", editable = true }\n', encoding='utf-8'
    )
    crate = root / 'rust' / 'pybind' / 'native'
    live = tmp_path / 'live'
    (live / 'Lib').mkdir(parents=True)
    _site(tmp_path, 'native', crate, buildidentity.identity(root / 'rust')).rename(live / 'Lib' / 'site-packages')
    assert buildidentity.reinstall(live, buildidentity.declared(root)) == []  # inputs unchanged: nothing to rebuild
    before = buildidentity.native_suffix(live)
    (crate / 'lib.rs').write_text('fn moved() {}\n', encoding='utf-8')  # rust/ moves; the lock does not
    natives = buildidentity.declared(root)
    assert buildidentity.reinstall(live, natives) == ['--reinstall-package=native']
    assert buildidentity.stamped(lambda: 0, live, natives)() == 0
    assert buildidentity.native_suffix(live) != before
    assert buildidentity.refusal(_dists(live / 'Lib' / 'site-packages')) is None


def _wheel_site(prefix: Path, source: Path) -> Path:
    """*prefix* holding ``pkg-native`` the way uv/maturin install it: the ``.dist-info`` name is normalized."""
    info = prefix / 'Lib' / 'site-packages' / 'pkg_native-0.0.0.dist-info'
    info.mkdir(parents=True)
    (info / 'METADATA').write_text('Metadata-Version: 2.1\nName: pkg-native\nVersion: 0.0.0\n', encoding='utf-8')
    url = {'url': source.as_uri(), 'dir_info': {'editable': True}}
    (info / 'direct_url.json').write_text(json.dumps(url), encoding='utf-8')
    return info


def test_a_sync_after_a_lock_move_stamps_the_native_in_the_new_environment(tmp_path: Path) -> None:
    """v1 forge #1 76090: after a lock move the sync stamps the native in the new environment.

    A merge moves uv.lock, `dep --sync` builds a side-by-side environment whose native is
    installed from uv's cache (no rebuild asked: the live one's stamp matches); it must leave that native stamped,
    under its normalized ``.dist-info`` name, so verify does not refuse the published environment as stale.
    """
    root = _repo(tmp_path)
    (root / 'pyproject.toml').write_text(
        '[tool.uv.sources]\npkg-native = { path = "rust/pybind/native", editable = true }\n', encoding='utf-8'
    )
    (root / 'uv.lock').write_text('version = 1\n# moved by a merge\n', encoding='utf-8')  # the planted lock move
    crate = root / 'rust' / 'pybind' / 'native'
    natives = buildidentity.declared(root)
    live = tmp_path / 'live'
    (_wheel_site(live, crate) / buildidentity.STAMP).write_text(natives['pkg-native'], encoding='utf-8')
    assert buildidentity.reinstall(live, natives) == []  # unmoved native inputs: no rebuild asked
    fresh = tmp_path / 'fresh'
    _wheel_site(fresh, crate)  # installed unstamped from the cache
    assert buildidentity.stamped(lambda: 0, fresh, natives)() == 0
    assert buildidentity.installed(fresh) == natives
    assert buildidentity.refusal(_dists(fresh / 'Lib' / 'site-packages')) is None


def test_a_sync_that_cannot_stamp_a_declared_native_refuses_to_publish_naming_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A declared native the sync left absent (or unstampable) fails the sync with its name, never exits 0."""
    root = _repo(tmp_path)
    (root / 'pyproject.toml').write_text(
        '[tool.uv.sources]\npkg-native = { path = "rust/pybind/native", editable = true }\n', encoding='utf-8'
    )
    fresh = tmp_path / 'fresh'
    (fresh / 'Lib' / 'site-packages').mkdir(parents=True)  # the sync installed no native
    assert buildidentity.stamped(lambda: 0, fresh, buildidentity.declared(root))() == 1
    assert 'pkg-native' in capsys.readouterr().out


def test_a_root_project_that_is_itself_native_is_declared_and_stamped(tmp_path: Path) -> None:
    """A root pyproject over a cargo workspace (numerics-lab) is an editable native refusal judges, so it is stamped."""
    root = tmp_path / 'repo'
    (root / 'src').mkdir(parents=True)
    (root / 'Cargo.toml').write_text('[workspace]\nmembers = ["src"]\n', encoding='utf-8')
    (root / 'src' / 'lib.rs').write_text('fn a() {}\n', encoding='utf-8')
    (root / 'pyproject.toml').write_text(
        MATURIN + '[project]\nname = "Root_Lab"\nversion = "0.0.0"\n', encoding='utf-8'
    )
    _git(root, 'init', '-q')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'one')
    declared = buildidentity.declared(root)
    assert declared == {'root-lab': buildidentity.identity(root)}
    prefix = tmp_path / 'env'
    site = prefix / 'Lib' / 'site-packages'
    site.parent.mkdir(parents=True)
    _site(tmp_path, 'root_lab', root).rename(site)
    assert buildidentity.refusal(_dists(site)) is not None  # unstamped: refused
    buildidentity.stamp(prefix, declared)
    assert buildidentity.refusal(_dists(site)) is None
    (root / 'src' / 'lib.rs').write_text('fn b() {}\n', encoding='utf-8')
    assert buildidentity.refusal(_dists(site)) is not None  # a genuinely stale root native still refuses


def test_a_pure_python_root_project_is_not_declared(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / 'pyproject.toml').write_text('[project]\nname = "pure"\nversion = "0.0.0"\n', encoding='utf-8')
    assert buildidentity.declared(root) == {}


def test_a_hosted_sync_rebuilds_the_root_native_from_the_tree_and_stamps_it(tmp_path: Path) -> None:
    """v1 #1274: a hosted part synced numerics-lab with bare ``uv sync`` and verify refused it as unstamped.

    The rendered sync runs through :func:`buildidentity.synced`: the job's own ``uv sync`` argv plus the dep --sync
    reinstall of each stale declared native, then the stamp -- so the job's environment is the tree's build.
    """
    root = tmp_path / 'repo'
    (root / 'src').mkdir(parents=True)
    (root / 'Cargo.toml').write_text('[workspace]\nmembers = ["src"]\n', encoding='utf-8')
    (root / 'src' / 'lib.rs').write_text('fn a() {}\n', encoding='utf-8')
    (root / 'pyproject.toml').write_text(
        MATURIN + '[project]\nname = "root-lab"\nversion = "0.0.0"\n', encoding='utf-8'
    )
    _git(root, 'init', '-q')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'one')
    prefix = tmp_path / 'env'
    site = prefix / 'Lib' / 'site-packages'
    site.parent.mkdir(parents=True)
    _site(tmp_path, 'root_lab', root).rename(site)  # what the bare sync left: unstamped
    ran: list[list[str]] = []

    def run(argv: list[str]) -> int:
        ran.append(argv)
        return 0

    sync = ['uv', 'sync', '--frozen', '--extra', 'dev']
    assert buildidentity.synced(sync, root=root, prefix=prefix, run=run) == 0
    assert ran == [[*sync, '--reinstall-package=root-lab']]
    assert buildidentity.refusal(_dists(site)) is None
    ran.clear()
    assert buildidentity.synced(sync, root=root, prefix=prefix, run=run) == 0
    assert ran == [sync], 'PLANTED CONTROL: a stamped native of the same inputs is not rebuilt'
    assert buildidentity.synced(sync, root=root, prefix=prefix, run=lambda _argv: 2) == 2, (
        'a failed sync stamps nothing'
    )


def _scoped(tmp_path: Path) -> tuple[Path, list[metadata.Distribution]]:
    """#1634: the planted repo, a pure-Python test, a test importing ``native`` through a helper, a stale build."""
    root = _repo(tmp_path)
    (root / 'tests').mkdir()
    (root / 'tests' / 'test_pure.py').write_text('from lib import mod\n', encoding='utf-8')
    (root / 'lib' / 'fast.py').write_text('import native\n', encoding='utf-8')
    (root / 'tests' / 'test_native.py').write_text('from lib import fast\n', encoding='utf-8')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'tests')
    return root, _dists(_site(tmp_path, 'native', root / 'rust' / 'pybind' / 'native', 'stale'))


def test_a_targeted_pure_python_measure_runs_over_a_stale_native_naming_why(tmp_path: Path) -> None:
    root, dists = _scoped(tmp_path)
    why, note = nativescope.refusal(root, ('tests/test_pure.py', '-q'), targeted=True, distributions=dists)
    assert why is None
    assert note is not None
    assert 'do not import native' in note


def test_a_targeted_test_whose_closure_imports_the_native_is_still_refused(tmp_path: Path) -> None:
    """Planted control: the import is TRANSITIVE (through ``lib/fast.py``), and a directory holding it refuses too."""
    root, dists = _scoped(tmp_path)
    for selected in (('tests/test_native.py',), ('tests/test_pure.py', 'tests/test_native.py::t'), ('tests',)):
        why, note = nativescope.refusal(root, selected, targeted=True, distributions=dists)
        assert why is not None
        assert '--sync' in why
        assert 'tests/test_native.py reaches native import(s): native' in why
        assert note is None


def test_an_untargeted_run_over_a_stale_native_is_still_refused(tmp_path: Path) -> None:
    root, dists = _scoped(tmp_path)
    why, note = nativescope.refusal(root, (), targeted=False, distributions=dists)
    assert why is not None
    assert note is None


def test_a_targeted_test_names_the_module_importing_the_native_and_where(tmp_path: Path) -> None:
    """The refusal names WHICH module imports the native, and whether at module level or inside a function."""
    root, dists = _scoped(tmp_path)
    (root / 'tests' / 'conftest.py').write_text('def fixture():\n    import native\n', encoding='utf-8')
    why, _note = nativescope.refusal(root, ('tests/test_native.py',), targeted=True, distributions=dists)
    assert why is not None
    assert 'lib/fast.py imports native at module level' in why
    assert 'tests/conftest.py imports native inside fixture()' in why


def test_a_path_read_cannot_import_a_native_so_it_is_admitted(tmp_path: Path) -> None:
    """A read by path (``__file__``, a data literal) loads no extension, so it is admitted.

    It widens the CARRY footprint, never the
    native question -- reading a file loads no extension, and the imports past it are still walked.
    """
    root, dists = _scoped(tmp_path)
    (root / 'lib' / 'pathprobe.py').write_text('X = __file__\n', encoding='utf-8')
    (root / 'tests' / 'test_path.py').write_text('from lib import pathprobe\n', encoding='utf-8')
    why, note = nativescope.refusal(root, ('tests/test_path.py',), targeted=True, distributions=dists)
    assert why is None
    assert note is not None
    (root / 'lib' / 'pathprobe.py').write_text('X = __file__\nfrom lib import fast\n', encoding='utf-8')
    why, _note = nativescope.refusal(root, ('tests/test_path.py',), targeted=True, distributions=dists)
    assert why is not None, 'PLANTED CONTROL: a native import BEYOND the path-reading module is still reached'
    assert 'lib/fast.py imports native at module level' in why


def test_a_dynamic_import_or_a_non_python_selection_fails_closed(tmp_path: Path) -> None:
    """A dynamic import, or a non-Python selection, keeps the refusal.

    A module importing by a name the AST cannot see (``import_module``, a subprocess) is named with its mechanism,
    naming the module and the mechanism; carry.reads is NOT its door (it bounds reads, not imports).
    """
    root, dists = _scoped(tmp_path)
    (root / 'lib' / 'reads.py').write_text('from importlib.resources import files\n', encoding='utf-8')
    (root / 'tests' / 'test_reads.py').write_text('from lib import reads\n', encoding='utf-8')
    assert nativescope.refusal(root, ('tests/test_reads.py',), targeted=True, distributions=dists)[0] is None, (
        'importlib.resources reads; it imports nothing'
    )
    (root / 'lib' / 'dyn.py').write_text('import importlib\nM = importlib.import_module("x")\n', encoding='utf-8')
    (root / 'tests' / 'test_dyn.py').write_text('from lib import dyn\n', encoding='utf-8')
    for selected in (('tests/test_dyn.py',), ('README',)):
        why, _note = nativescope.refusal(root, selected, targeted=True, distributions=dists)
        assert why is not None
        if selected == ('tests/test_dyn.py',):
            assert 'lib/dyn.py can import dynamically (import_module)' in why
            assert 'carry.reads' not in why

    why, note = nativescope.refusal(
        root, ('tests/test_dyn.py', 'tests/test_native.py', 'tests/test_dyn.py'), targeted=True, distributions=dists
    )
    assert why is not None
    assert why.count('tests/test_dyn.py: lib/dyn.py can import dynamically') == 1
    assert 'tests/test_native.py reaches native import(s): native' in why
    assert note is None


def _target(tmp_path: Path) -> Path:
    """A flat ``pip install --target`` directory holding the ``native`` distribution, unstamped."""
    target = tmp_path / 'target'
    info = target / 'native-0.0.0.dist-info'
    info.mkdir(parents=True)
    (info / 'METADATA').write_text('Metadata-Version: 2.1\nName: native\nVersion: 0.0.0\n', encoding='utf-8')
    return target


def _native_root(tmp_path: Path) -> Path:
    root = _repo(tmp_path)
    (root / 'pyproject.toml').write_text(
        '[project]\nname = "app"\n[tool.uv.sources]\nnative = { path = "rust/pybind/native", editable = true }\n',
        encoding='utf-8',
    )
    return root


def test_a_cluster_target_is_stamped_with_the_tree_identity_and_checked_per_tree(tmp_path: Path) -> None:
    """User ruling D196 A: the per-key native is stamped after its build and every sha's tree is gated on it."""
    root, target = _native_root(tmp_path), _target(tmp_path)
    refused = buildidentity.target_refusal(root, target)
    assert refused is not None
    assert 'installed unstamped' in refused
    assert 'Door:' in refused
    assert buildidentity.stamp_target(root, target) == 0
    assert buildidentity.target_refusal(root, target) is None
    (root / 'rust' / 'pybind' / 'native' / 'lib.rs').write_text('fn b() {}\n', encoding='utf-8')
    moved = buildidentity.target_refusal(root, target)
    assert moved is not None, "another tree's inputs refuse"
    assert 'native (installed' in moved


def test_a_stamp_over_a_target_missing_the_native_fails_naming_it(tmp_path: Path) -> None:
    root, empty = _native_root(tmp_path), tmp_path / 'empty'
    empty.mkdir()
    assert buildidentity.stamp_target(root, empty) == 1
    refused = buildidentity.target_refusal(root, empty)
    assert refused is not None
    assert 'installed absent' in refused


def test_the_target_doors_run_from_the_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, target = _native_root(tmp_path), _target(tmp_path)
    monkeypatch.chdir(root)
    assert buildidentity.main(['--check-target', str(target)]) == 1
    assert buildidentity.main(['--stamp-target', str(target)]) == 0
    assert buildidentity.main(['--check-target', str(target)]) == 0


def test_native_free_ignores_each_test_reaching_the_native_and_the_refusal_names_it(tmp_path: Path) -> None:
    """A wall: verify over a pending native had no door for the tests that never import it.

    After a crate move every verify was refused (NATIVE-BUILD-PENDING) until a native rebuild
    that itself waited on a frozen grant, with no door for the pure-Python tests. ``verify --native-free`` narrows
    to the tests no stale native reaches -- the whole suite when none is named -- and the refusal names it.
    PLANTED CONTROL: the same selection without the narrowing is still refused.
    """
    root, dists = _scoped(tmp_path)
    narrowed = nativescope.native_free(root, (), distributions=dists)
    assert narrowed == ('tests', '--ignore=tests/test_native.py')
    why, note = nativescope.refusal(root, narrowed, targeted=True, distributions=dists)
    assert why is None
    assert note is not None
    why, _note = nativescope.refusal(root, ('tests',), targeted=True, distributions=dists)
    assert why is not None
    assert nativescope.native_free(root, ('tests/test_native.py',), distributions=dists)[-1].startswith('--ignore=')
    assert nativescope.NATIVE_FREE in nativescope.DOOR


def test_a_selection_native_free_leaves_nothing_of_is_told_which_import_reaches_the_native(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2027-01-02: ``verify --native-free -- <one guard>`` was refused with itself named as the way on."""
    root, dists = _scoped(tmp_path)
    narrowed = nativescope.native_free(root, ('tests/test_native.py',), distributions=dists)
    why, _note = nativescope.refusal(root, narrowed, targeted=True, distributions=dists)
    assert why is not None
    assert 'lib/fast.py imports native at module level' in why
    monkeypatch.setattr(nativescope, 'refusal', lambda *_a, **_k: (why, None))
    said = nativescope.gate(root, narrowed, targeted=True)
    assert said is not None
    assert said.endswith(nativescope.NONE_FREE)
    assert nativescope.DOOR not in said
    monkeypatch.setattr(nativescope, 'refusal', lambda *_a, **_k: ('stale', None))
    assert nativescope.gate(root, (), targeted=False) == f'stale\n{nativescope.DOOR}', 'PLANTED CONTROL'
