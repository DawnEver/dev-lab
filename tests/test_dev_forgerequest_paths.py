"""D5: a box that cannot admit a selection OFFERS it -- the repository's test producer over validated paths.

Only producer ``tests`` takes paths, and each must be a ``.py`` test file that exists at the sha under the
declared test roots. PLANTED CONTROLS: a path outside the roots, a missing file and an argv-looking string
are each refused BY NAME; a valid selection runs the declared door over exactly those files.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import lab_commons.launch as door
import pytest
from _forge_fake import git_out, run_git
from lab_commons.hpc.retired import MOVED_TABLES

from dev_lab.dev import forgepublish, forgerequestpaths
from dev_lab.dev.forgerequest import (
    TESTS,
    UndeclaredRequest,
    declared_request,
    parse_body,
    parse_paths,
    prefetch_requests,
    request_body,
)
from dev_lab.dev.forgerequestpaths import placement

_PYPROJECT = """
[tool.lab_commons.tests]
produce = ["-m", "dev_lab.dev.verify", "--part", "{part}"]

[tool.pytest.ini_options]
testpaths = ["tests"]
"""


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    """A committed repository with one test file under its declared root, and one file outside it."""
    run_git(tmp_path, 'init', '-q')
    (tmp_path / 'pyproject.toml').write_text(_PYPROJECT, encoding='utf-8')
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_a.py').write_text('def test_a():\n    pass\n', encoding='utf-8')
    (tmp_path / 'tools').mkdir()
    (tmp_path / 'tools' / 'test_b.py').write_text('', encoding='utf-8')
    run_git(tmp_path, 'add', '-A')
    run_git(tmp_path, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'init')
    return tmp_path, git_out(tmp_path, 'rev-parse', 'HEAD')


def test_a_valid_selection_runs_the_declared_door_over_exactly_its_files(repo: tuple[Path, str]) -> None:
    root, sha = repo
    declared = declared_request(root, sha, TESTS, ('tests/test_a.py',))
    assert declared.argv == ('-m', 'dev_lab.dev.verify', '--', 'tests/test_a.py')
    assert declared.cpu > 0
    assert declared.mem > 0
    assert declared.wall > 0


def test_a_test_request_refuses_the_local_need_in_its_pinned_manifest(repo: tuple[Path, str]) -> None:
    root, plain_sha = repo
    manifest = root / 'pyproject.toml'
    manifest.write_text(f'{_PYPROJECT}\n[tool.dev_lab.parts]\noptional_needs = ["linux"]\n', encoding='utf-8')
    run_git(root, 'add', 'pyproject.toml')
    run_git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'local only')
    local_sha = git_out(root, 'rev-parse', 'HEAD')
    manifest.write_text(_PYPROJECT, encoding='utf-8')
    paths = ('tests/test_a.py',)
    assert declared_request(root, plain_sha, TESTS, paths).needs == frozenset({'linux'})
    with pytest.raises(UndeclaredRequest, match=rf'{local_sha[:12]} needs linux, a local need'):
        declared_request(root, local_sha, TESTS, paths)


@pytest.mark.parametrize(
    ('path', 'named'),
    [
        ('tools/test_b.py', 'outside the declared test roots'),
        ('tests/test_missing.py', 'does not exist'),
        ('--deselect=x', 'looks like an option'),
        ('tests/*.py', 'glob'),
        ('../tests/test_a.py', 'leaves the repository'),
        ('tests/conftest.txt', 'not a test file'),
    ],
)
def test_each_bad_path_is_refused_by_name(repo: tuple[Path, str], path: str, named: str) -> None:
    root, sha = repo
    with pytest.raises(UndeclaredRequest, match=named):
        declared_request(root, sha, TESTS, ('tests/test_a.py', path))


def test_only_the_test_producer_takes_paths_and_it_needs_some(repo: tuple[Path, str]) -> None:
    root, sha = repo
    with pytest.raises(UndeclaredRequest, match='only producer'):
        declared_request(root, sha, 'femm_goldens', ('tests/test_a.py',))
    with pytest.raises(UndeclaredRequest, match='runs named test files'):
        declared_request(root, sha, TESTS)


def test_the_body_carries_the_paths_and_reads_them_back() -> None:
    body = request_body(TESTS, 'a' * 40, ('tests/test_a.py', 'tests/u/test_b.py'))
    assert parse_body(body) == (TESTS, 'a' * 40)
    assert parse_paths(body) == ('tests/test_a.py', 'tests/u/test_b.py')
    assert parse_paths(request_body('femm', 'a' * 40)) == (), 'a producer row request names no paths'


def test_request_cli_keeps_all_path_groups(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sha = 'a' * 40
    outputs: list[str] = []

    def publish(
        _root: Path, _client: object, producer: str, commit: str, *, paths: tuple[str, ...], **_: object
    ) -> SimpleNamespace:
        outputs.append(request_body(producer, commit, paths))
        return SimpleNamespace(number=9, url='https://forge.example/issues/9')

    monkeypatch.setattr(forgepublish, 'publish', publish)
    monkeypatch.setattr(forgepublish, 'client_for', lambda *_args, **_kwargs: object())
    monkeypatch.setattr(forgepublish, 'load_schedule', lambda _root: SimpleNamespace(request_label='forge:request'))
    first, second, third = ('tests/test_a.py', 'tests/test_b.py', 'tests/test_c.py')
    args = [TESTS, '--sha', sha, '--paths', first, second, '--paths', third]
    assert forgepublish.main(args, cwd=tmp_path, fetch=lambda _root: None) == 0
    assert [parse_paths(body) for body in outputs] == [(first, second, third)]


def test_a_request_at_a_sha_whose_manifest_the_kit_retires_is_refused_by_name(repo: tuple[Path, str]) -> None:
    """PLANTED (live 2026-10-28, Ada): a request pinned to a pre-A3 sha spells a moved table.

    The kit's RetiredTable escaped the serve on every tick, so no consumer-a part was claimed; it is refused
    per request instead.
    """
    root, _sha = repo
    (root / 'pyproject.toml').write_text(f'{_PYPROJECT}\n[tool.lab_commons.{MOVED_TABLES[0]}]\n', encoding='utf-8')
    run_git(root, 'add', 'pyproject.toml')
    run_git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'old spelling')
    old = git_out(root, 'rev-parse', 'HEAD')
    with pytest.raises(UndeclaredRequest, match=r'retired'):
        declared_request(root, old, TESTS, ('tests/test_a.py',))


def test_a_selection_reads_its_files_in_one_git_process_however_many_it_names(
    repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PLANTED (measured 2026-11-13): ``forge queue`` spent ~120 s of its 170 s in 1,033 sequential git children.

    Each named file cost a ``cat-file -e`` and a ``show`` (~0.1 s each on Windows), so 53 request issues paid
    ~800 processes while the forge answered its 25 HTTP calls in 5 s. A selection is read as ONE batch; the
    control is that the count stays flat as the selection grows, and a missing file is still refused by name.
    """
    root, sha = repo
    names = [f'tests/test_n{i}.py' for i in range(6)]
    for name in names:
        (root / name).write_text('import pytest\n\n@pytest.mark.linux\ndef test_x():\n    pass\n', encoding='utf-8')
    run_git(root, 'add', '-A')
    run_git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'more')
    sha = git_out(root, 'rev-parse', 'HEAD')
    reads: list[list[str]] = []
    real = forgerequestpaths._door.run

    def counted(argv: list[str], *args: object, **kwargs: Any) -> object:  # noqa: ANN401 -- subprocess keywords, passed through
        if 'cat-file' in argv or 'show' in argv:
            reads.append(list(argv))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(forgerequestpaths._door, 'run', counted)
    declared_request(root, sha, TESTS, tuple(names[:1]))  # a selection never read at this commit before
    one = len(reads)
    reads.clear()
    declared_request(root, sha, TESTS, tuple(names))
    assert len(reads) == one, reads
    with pytest.raises(UndeclaredRequest, match=r'tests/test_gone.py.*does not exist'):
        declared_request(root, sha, TESTS, (*names, 'tests/test_gone.py'))


def test_a_selection_is_declared_from_one_git_child(repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch) -> None:
    """The sha's pyproject and every selected file come from ONE ``git cat-file --batch``.

    ``forge queue`` declares every request issue: three children each (``ls-tree`` and ``show`` for the
    pyproject, then the blobs) cost ~0.1-0.25 s apiece on Windows, ~30 s of a 91 s read (2026-11-18).
    PLANTED CONTROL: a path absent at the sha is still refused by name from that one read.
    """
    spawned: list[list[str]] = []
    real = door.run

    def counted(argv: list[str], *args: object, **kwargs: Any) -> object:  # noqa: ANN401 -- subprocess keywords, passed through
        spawned.append([str(one) for one in argv])
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(door, 'run', counted)
    root, sha = repo
    declared_request(root, sha, TESTS, ('tests/test_a.py',))
    assert [argv for argv in spawned if 'cat-file' in argv or 'ls-tree' in argv or 'show' in argv] == [
        [spawned[0][0], '-C', str(root), 'cat-file', '--batch']
    ]
    spawned.clear()
    with pytest.raises(UndeclaredRequest, match=r'tests/test_gone\.py'):
        declared_request(root, sha, TESTS, ('tests/test_gone.py',))
    assert sum('cat-file' in argv for argv in spawned) == 1


def test_the_same_selection_at_the_same_commit_is_read_once(
    repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One ``forge queue`` read asked for the same (sha, selection) 59 times: 58 identical git children (2026-11-18).

    A commit's blobs never change, so the answer is held per full commit id. PLANTED CONTROL: another selection
    at the same commit, and a ref name (which can move), are read again.
    """
    spawned: list[list[str]] = []
    real = door.run

    def counted(argv: list[str], *args: object, **kwargs: Any) -> object:  # noqa: ANN401 -- subprocess keywords, passed through
        spawned.append([str(one) for one in argv])
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(door, 'run', counted)
    root, sha = repo
    for _ in range(3):
        declared_request(root, sha, TESTS, ('tests/test_a.py',))
    assert sum('cat-file' in argv for argv in spawned) == 1, 'an identical commit read was repeated'
    with pytest.raises(UndeclaredRequest):
        declared_request(root, sha, TESTS, ('tools/test_b.py',))
    assert sum('cat-file' in argv for argv in spawned) == 2, 'another selection was served from the held read'
    declared_request(root, 'HEAD', TESTS, ('tests/test_a.py',))
    declared_request(root, 'HEAD', TESTS, ('tests/test_a.py',))
    assert sum('cat-file' in argv for argv in spawned) == 4, 'a movable ref name was served from the held read'


def test_every_request_of_a_queue_read_is_declared_from_one_git_child(
    repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``forge queue`` declared each request issue in its own ``git cat-file --batch``: 59 of 218 children (2026-11-18).

    :func:`prefetch_requests` reads every test request's selection in one child; each declaration then finds its
    answer held. PLANTED CONTROL: a request the prefetch did not name is still read (one more child) and judged.
    """
    root, sha = repo
    (root / 'tests' / 'test_c.py').write_text('def test_c():\n    pass\n', encoding='utf-8')
    run_git(root, 'add', '-A')
    run_git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'c')
    second = git_out(root, 'rev-parse', 'HEAD')
    spawned: list[list[str]] = []
    real = door.run

    def counted(argv: list[str], *args: object, **kwargs: Any) -> object:  # noqa: ANN401 -- subprocess keywords, passed through
        spawned.append([str(one) for one in argv])
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(door, 'run', counted)
    asks = [(sha, TESTS, ('tests/test_a.py',)), (second, TESTS, ('tests/test_c.py',)), (second, 'docs', ())]
    prefetch_requests(root, asks)
    for one, _, paths in asks[:2]:
        assert declared_request(root, one, TESTS, paths).part
    assert sum('cat-file' in argv for argv in spawned) == 1, 'a prefetched request was read again'
    assert declared_request(root, second, TESTS, ('tests/test_a.py',)).part
    assert sum('cat-file' in argv for argv in spawned) == 2, 'an unprefetched request was served without a read'


def _src(*marks: str) -> bytes:
    lines = ['import pytest', '', *(f'@pytest.mark.{one}' for one in marks), 'def test_x():', '    pass', '']
    return '\n'.join(lines).encode()


_RESOURCES = ('heavy', 'jmag', 'linux', 'reference', 'windows')


def test_a_heavy_selection_runs_on_linux_where_heavy_is_supplied() -> None:
    """#513: a test the developer's box cannot hold is placed on the host that declares ``heavy``, not refused."""
    assert placement({'tests/test_h.py': _src('heavy')}, 'a' * 40, _RESOURCES) == frozenset({'heavy', 'linux'})


def test_a_plain_selection_still_runs_on_linux_alone() -> None:
    """PLANTED CONTROL: no resource mark -> the bare Linux need-set, as before."""
    assert placement({'tests/test_p.py': _src()}, 'a' * 40, _RESOURCES) == frozenset({'linux'})


def test_a_jmag_selection_still_runs_on_windows() -> None:
    """PLANTED CONTROL: jmag keeps Windows, with every mark it carries."""
    got = placement({'tests/test_j.py': _src('jmag', 'heavy')}, 'a' * 40, _RESOURCES)
    assert got == frozenset({'jmag', 'heavy', 'windows'})


@pytest.fixture
def cargo_repo(repo: tuple[Path, str]) -> tuple[Path, str]:
    """*repo* plus a Cargo workspace: a crate with an integration test, and a stray ``.rs`` no package owns."""
    root, _sha = repo
    (root / 'Cargo.toml').write_text('[workspace]\nmembers = ["crates/numerics"]\n', encoding='utf-8')
    crate = root / 'crates' / 'numerics'
    (crate / 'tests').mkdir(parents=True)
    (crate / 'Cargo.toml').write_text('[package]\nname = "numerics"\nversion = "0.1.0"\n', encoding='utf-8')
    (crate / 'tests' / 'dynamic_stiffness.rs').write_text('#[test]\nfn it() {}\n', encoding='utf-8')
    (root / 'tools' / 'stray.rs').write_text('fn main() {}\n', encoding='utf-8')
    run_git(root, 'add', '-A')
    run_git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'cargo')
    return root, git_out(root, 'rev-parse', 'HEAD')


def test_a_rust_test_file_selects_its_owning_crate_outside_the_pytest_roots(cargo_repo: tuple[Path, str]) -> None:
    """v1 #1282: ``forge try crates/numerics/tests/dynamic_stiffness.rs`` was refused as outside the roots ``tests``.

    A ``.rs`` file a Cargo package owns at the sha is a selector (verify runs its crate's ``cargo test``), placed on
    Linux; one no package owns is refused by name.
    """
    root, sha = cargo_repo
    rust = 'crates/numerics/tests/dynamic_stiffness.rs'
    declared = declared_request(root, sha, TESTS, (rust,))
    assert declared.argv == ('-m', 'dev_lab.dev.verify', '--', rust)
    assert forgerequestpaths.LINUX in declared.needs
    assert forgerequestpaths.owning_crate(
        rust, forgerequestpaths.blobs(root, sha, forgerequestpaths.crate_manifests(rust))
    ) == ('crates/numerics/Cargo.toml')
    with pytest.raises(UndeclaredRequest, match='no Cargo package owns'):
        declared_request(root, sha, TESTS, ('tools/stray.rs',))
    with pytest.raises(UndeclaredRequest, match='does not exist'):
        declared_request(root, sha, TESTS, ('crates/numerics/tests/missing.rs',))
