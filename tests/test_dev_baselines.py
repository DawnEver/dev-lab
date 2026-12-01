"""BASELINES LIVE IN THE OBJECT STORE (H2, 2026-11-24): the repo keeps one lock, a rewrite quotes its numbers."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from collections.abc import Collection
from pathlib import Path

import pytest

from dev_lab.dev import baselines
from dev_lab.dev.baselines import Row

_GIT = shutil.which('git') or 'git'


class _Store:
    """A planted store with the upload door's contract: only what the lock names, of a stored class, under a cap."""

    name = 'planted'

    def __init__(self, where: Path, *, cap: int = 1 << 20) -> None:
        self.where, self.cap = where, cap
        self.where.mkdir(parents=True, exist_ok=True)

    def put(self, path: Path, *, lock: Collection[str], kind: str) -> str:
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if kind not in {'reference', 'raw-input'} or sha not in lock:
            msg = f'ORACLE-SCOPE: {path.name} as {kind!r}'
            raise baselines.ObjectRefused(msg)
        if path.stat().st_size > self.cap:
            msg = f'ORACLE-CAPACITY: {path.name}'
            raise baselines.ObjectRefused(msg)
        shutil.copyfile(path, self.where / sha)
        return sha

    def get(self, sha256: str, dest: Path, *, lock: Collection[str]) -> Path:
        assert sha256 in lock, 'only a lock-named object is read'
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.where / sha256, dest)
        return dest


def _row(name: str = 'torque', sha: str = 'a' * 64) -> Row:
    return Row(test='tests/test_x.py::test_torque', sha256=sha, name=name, command='produce x', source_sha='f' * 40)


def test_a_lock_round_trips_as_one_json_row_per_baseline(tmp_path: Path) -> None:
    lock = tmp_path / 'baselines.lock'
    rows = [_row('b'), _row('a')]
    baselines.write_lock(lock, rows)
    assert baselines.read_lock(lock) == sorted(rows, key=lambda row: row.name)
    assert len(lock.read_text(encoding='utf-8').splitlines()) == 2


@pytest.mark.parametrize(
    ('text', 'named'),
    [
        ('{"test": "t", "name": "x"}\n', 'sha256'),
        ('not json\n', 'line 1'),
        ('{"test": "t", "sha256": "zz", "name": "x", "command": "c", "source_sha": "s"}\n', 'sha256'),
    ],
)
def test_a_malformed_lock_row_is_refused_by_line(tmp_path: Path, text: str, named: str) -> None:
    lock = tmp_path / 'baselines.lock'
    lock.write_text(text, encoding='utf-8')
    with pytest.raises(baselines.LockRefused, match=named):
        baselines.read_lock(lock)


def test_put_then_get_reads_through_the_local_cache(tmp_path: Path) -> None:
    store = _Store(tmp_path / 'oracle')
    source = tmp_path / 'torque.csv'
    source.write_text('1,2\n', encoding='utf-8')
    root = tmp_path / 'repo'
    root.mkdir()
    row = baselines.put(
        root, source, name='torque', test='t', command='c', source_sha='s' * 40, kind='reference', store=store
    )
    assert baselines.read_lock(root / baselines.LOCK) == [row]
    got = baselines.get(root, 'torque', store=store)
    assert got == root / 'output' / 'cache' / 'planted' / 'baselines' / row.sha256
    assert got.read_text(encoding='utf-8') == '1,2\n'
    (store.where / row.sha256).unlink()  # the cache answers without the store now
    assert baselines.get(root, 'torque', store=store).read_text(encoding='utf-8') == '1,2\n'


def test_a_cached_file_that_no_longer_hashes_is_refetched_never_served(tmp_path: Path) -> None:
    """PLANTED CONTROL: a tampered cache entry is a miss."""
    store = _Store(tmp_path / 'oracle')
    source = tmp_path / 'torque.csv'
    source.write_text('1,2\n', encoding='utf-8')
    root = tmp_path / 'repo'
    root.mkdir()
    row = baselines.put(
        root, source, name='torque', test='t', command='c', source_sha='s' * 40, kind='reference', store=store
    )
    cached = baselines.get(root, 'torque', store=store)
    cached.write_text('9,9\n', encoding='utf-8')
    assert baselines.get(root, 'torque', store=store).read_text(encoding='utf-8') == '1,2\n'
    assert row.sha256 == hashlib.sha256(source.read_bytes()).hexdigest()


def _put(root: Path, source: Path, store: _Store, *, kind: str = 'reference', name: str = 'torque') -> Row:
    return baselines.put(root, source, name=name, test='t', command='c', source_sha='s' * 40, kind=kind, store=store)


def test_the_lock_row_is_written_before_the_upload_so_the_door_sees_the_object_named(tmp_path: Path) -> None:
    """One step (D153): the planted store refuses a sha256 its lock argument does not name, and this put lands."""
    store, root = _Store(tmp_path / 'oracle'), tmp_path / 'repo'
    source = tmp_path / 'torque.csv'
    source.write_text('1,2\n', encoding='utf-8')
    row = _put(root, source, store)
    assert (store.where / row.sha256).is_file()


@pytest.mark.parametrize(
    ('kind', 'cap', 'refusal'),
    [('regenerable', 1 << 20, 'ORACLE-SCOPE'), ('reference', 1, 'ORACLE-CAPACITY')],
    ids=['a-class-never-stored', 'over-the-cap'],
)
def test_a_refused_upload_leaves_the_lock_as_it_was(tmp_path: Path, kind: str, cap: int, refusal: str) -> None:
    """ORACLE-SCOPE and ORACLE-CAPACITY reach the caller, and no lock row names an object that never went up.

    PLANTED CONTROL: the row locked before stays, byte for byte; with no lock before, none is left.
    """
    store, root = _Store(tmp_path / 'oracle', cap=cap), tmp_path / 'repo'
    source = tmp_path / 'new.csv'
    source.write_text('3,4\n', encoding='utf-8')
    with pytest.raises(baselines.ObjectRefused, match=refusal):
        _put(root, source, store, kind=kind, name='new')
    assert not (root / baselines.LOCK).exists()
    kept = tmp_path / 'kept.csv'
    kept.write_text('k', encoding='utf-8')
    _put(root, kept, _Store(tmp_path / 'oracle'), name='kept')
    before = (root / baselines.LOCK).read_bytes()
    with pytest.raises(baselines.ObjectRefused, match=refusal):
        _put(root, source, store, kind=kind, name='new')
    assert (root / baselines.LOCK).read_bytes() == before
    assert list(store.where.iterdir()) == [store.where / hashlib.sha256(b'k').hexdigest()]


def test_the_door_refuses_by_name_and_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``put --kind regenerable`` through ``main``: the store's own refusal is printed, never a traceback."""
    source = tmp_path / 'log.txt'
    source.write_text('x', encoding='utf-8')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(baselines, 'object_store', lambda _root: _Store(tmp_path / 'oracle'))
    argv = ['put', str(source), '--name', 'log', '--test', 't', '--command', 'c', '--source-sha', 's' * 40]
    assert baselines.main([*argv, '--kind', 'regenerable']) == 1
    assert 'baselines: refused -- ORACLE-SCOPE: log.txt' in capsys.readouterr().err
    assert baselines.main([*argv, '--kind', 'raw-input']) == 0


def test_an_unknown_baseline_is_refused_naming_the_lock(tmp_path: Path) -> None:
    with pytest.raises(baselines.LockRefused, match=r'nope.*baselines\.lock'):
        baselines.get(tmp_path, 'nope', store=_Store(tmp_path / 'o'))


def test_a_rewrite_must_quote_old_and_new_numbers() -> None:
    old, new = [_row(sha='a' * 64)], [_row(sha='b' * 64)]
    assert baselines.rewritten(old, new) == ('torque',)
    refused = baselines.unquoted(baselines.rewritten(old, new), 'refresh the torque golden')
    assert refused == ('torque',)
    quoted = 'refresh\n\nbaseline torque: old 0.0213 new 0.0108\n'
    assert baselines.unquoted(baselines.rewritten(old, new), quoted) == ()


def test_an_added_row_is_not_a_rewrite() -> None:
    """PLANTED CONTROL: a new baseline has no old number to quote."""
    assert baselines.rewritten([], [_row()]) == ()


@pytest.mark.parametrize(
    ('tracked', 'refused'),
    [
        (['tests/test_a.py', 'tests/baselines.lock', 'tests/crate/Cargo.toml', 'tests/x.rs'], []),
        (
            ['tests/test_a.py', 'tests/goldens/torque.csv', 'tests/data/mesh.npz'],
            ['tests/data/mesh.npz', 'tests/goldens/torque.csv'],
        ),
    ],
)
def test_a_tracked_data_file_under_tests_is_refused_naming_the_door(tracked: list[str], refused: list[str]) -> None:
    assert baselines.data_files(tracked) == refused


def _git(root: Path, *args: str) -> None:
    subprocess.run([_GIT, '-C', str(root), *args], check=True, capture_output=True, timeout=60)


def _commit(root: Path, rows: list[Row], message: str) -> str:
    baselines.write_lock(root / baselines.LOCK, rows)
    _git(root, 'add', '-A')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', message)
    return subprocess.run(
        [_GIT, '-C', str(root), 'rev-parse', 'HEAD'],
        check=True,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=60,
    ).stdout.strip()


def test_verify_refuses_an_unquoted_rewrite_and_passes_a_quoted_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The door end to end on a planted repo: both sides of the rewrite rule, and the tracked-data refusal."""
    _git(tmp_path, 'init', '-q')
    monkeypatch.chdir(tmp_path)
    _commit(tmp_path, [_row(sha='a' * 64)], 'add the torque baseline')
    silent = _commit(tmp_path, [_row(sha='b' * 64)], 'refresh torque')
    assert baselines.main(['verify', '--commit', silent]) == 1
    assert 'baseline torque: old <number> new <number>' in capsys.readouterr().err
    quoted = _commit(tmp_path, [_row(sha='c' * 64)], 'refresh torque\n\nbaseline torque: old 0.0213 new 0.0108')
    assert baselines.main(['verify', '--commit', quoted]) == 0
    (tmp_path / 'tests' / 'golden.csv').write_text('1\n', encoding='utf-8')
    _git(tmp_path, 'add', 'tests/golden.csv')
    assert baselines.main(['verify']) == 1
    assert (
        f'tests/golden.csv: a tracked data file under tests/ -- move it to the object store with {baselines.DOOR} put'
        in (capsys.readouterr().err)
    )


def test_the_commit_msg_row_judges_the_staged_lock_before_the_commit_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BASELINE-REWRITE-QUOTED at commit time: a staged rewrite is refused unquoted and admitted quoted."""
    _git(tmp_path, 'init', '-q')
    monkeypatch.chdir(tmp_path)
    _commit(tmp_path, [_row(sha='a' * 64)], 'add the torque baseline')
    baselines.write_lock(tmp_path / baselines.LOCK, [_row(sha='b' * 64)])
    _git(tmp_path, 'add', '-A')
    message = tmp_path / 'MSG'
    message.write_text('refresh torque\n', encoding='utf-8')
    assert baselines.main(['check-message', str(message)]) == 1
    assert 'BASELINE-REWRITE-QUOTED: this commit rewrites baseline' in capsys.readouterr().err
    message.write_text('refresh torque\n\nbaseline torque: old 0.0213 new 0.0108\n', encoding='utf-8')
    assert baselines.main(['check-message', str(message)]) == 0


def test_the_commit_msg_row_is_registered() -> None:
    base = (Path(baselines.__file__).parent / 'githooks' / 'base.toml').read_text(encoding='utf-8')
    assert 'run = ["python", "-m", "dev_lab.dev.baselines", "check-message"]' in base


def test_baselines_verify_is_its_own_verify_step_red_by_name(tmp_path: Path) -> None:
    """PLANTED CONTROL, both sides: a clean tree's step passes; a tracked test data file reds it by its name."""
    _git(tmp_path, 'init', '-q')
    _commit(tmp_path, [_row()], 'add the torque baseline')
    clean = baselines.step(tmp_path)
    assert (clean.reported, clean.failures) == (('baselines verify',), ())
    (tmp_path / 'tests' / 'golden.csv').write_text('1\n', encoding='utf-8')
    _git(tmp_path, 'add', 'tests/golden.csv')
    assert baselines.step(tmp_path).failures == ('baselines verify',)


_REFS = 'data/cases/ipm/references.lock'


def _declare(root: Path, locks: list[str]) -> None:
    quoted = ', '.join(f'"{one}"' for one in locks)
    (root / 'pyproject.toml').write_text(f'[tool.dev_lab.baselines]\nlocks = [{quoted}]\n', encoding='utf-8')


def _ref_lock(root: Path, deviation: float) -> None:
    lock = root / _REFS
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(f'{{"name": "torque", "deviation": {deviation}}}\n', encoding='utf-8', newline='\n')


def test_the_declared_locks_default_to_the_baselines_lock_and_read_the_declaration(tmp_path: Path) -> None:
    assert baselines.declared_locks(tmp_path) == (str(baselines.LOCK),)
    _declare(tmp_path, ['tests/baselines.lock', 'data/cases/**/references.lock'])
    assert baselines.declared_locks(tmp_path) == ('tests/baselines.lock', 'data/cases/**/references.lock')


@pytest.mark.parametrize(
    ('path', 'matched'),
    [
        ('data/cases/ipm/references.lock', True),
        ('data/cases/a/b/references.lock', True),
        ('data/cases/references.lock', True),
        ('data/other/ipm/references.lock', False),  # PLANTED CONTROL: outside the declared tree
        ('data/cases/ipm/references.lock.bak', False),
    ],
)
def test_a_declared_glob_matches_by_path_segment(path: str, matched: bool) -> None:  # noqa: FBT001
    assert baselines.lock_matches(path, ('data/cases/**/references.lock',)) is matched


def test_the_commit_msg_row_judges_every_declared_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """FAM-02: a rewritten row of a DECLARED lock quotes its numbers, qualified by the lock's directory.

    PLANTED CONTROL: the same rewrite in an UNDECLARED repo passes, so the declaration is what reaches it.
    """
    _git(tmp_path, 'init', '-q')
    monkeypatch.chdir(tmp_path)
    _ref_lock(tmp_path, 0.021)
    _git(tmp_path, 'add', '-A')
    _git(tmp_path, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--no-verify', '-m', 'add')
    _ref_lock(tmp_path, 0.011)
    _git(tmp_path, 'add', '-A')
    message = tmp_path / 'MSG'
    message.write_text('refresh torque\n', encoding='utf-8')
    assert baselines.main(['check-message', str(message)]) == 0
    _declare(tmp_path, ['data/cases/**/references.lock'])
    assert baselines.main(['check-message', str(message)]) == 1
    assert "rewrites baseline 'data/cases/ipm/torque'" in capsys.readouterr().err
    message.write_text('refresh torque\n\nbaseline data/cases/ipm/torque: old 0.021 new 0.011\n', encoding='utf-8')
    assert baselines.main(['check-message', str(message)]) == 0


def _tracked_fixture(root: Path, text: str) -> None:
    _git(root, 'init', '-q')
    _commit(root, [_row()], 'add the torque baseline')
    (root / 'tests' / 'golden.csv').write_text(text, encoding='utf-8')
    _git(root, 'add', 'tests/golden.csv')


def test_h2_refuses_tracked_test_data_only_in_a_private_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Ruling 2026-11-30, PLANTED CONTROL: private still refused; public keeps the fixture and says so in one line."""
    monkeypatch.setattr('dev_lab.dev._baselines_scope.public_names', lambda _root: ())
    monkeypatch.setattr('dev_lab.dev._baselines_scope.MARKERS_FILE', tmp_path / 'none')
    _tracked_fixture(tmp_path, '1\n')
    assert baselines.refusals(tmp_path, visibility=lambda _root: (True, '')) == [
        (
            f'tests/golden.csv: a tracked data file under tests/ -- move it to the object store with {baselines.DOOR} '
            'put and delete it'
        )
    ]
    assert baselines.refusals(tmp_path, visibility=lambda _root: (False, '')) == []
    assert 'is public -- its 1 tracked test fixtures stay in git (H2 binds private repos only)' in (
        capsys.readouterr().err
    )
    unread = baselines.refusals(tmp_path, visibility=lambda _root: (False, 'no origin'))
    assert unread[0].endswith('(visibility unread: no origin; H2 applies)')


def test_a_public_fixture_naming_a_private_value_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('dev_lab.dev._baselines_scope.public_names', lambda _root: ())
    markers = tmp_path / 'markers'
    markers.write_text('secret-host\n', encoding='utf-8')
    monkeypatch.setattr('dev_lab.dev._baselines_scope.MARKERS_FILE', markers)
    _tracked_fixture(tmp_path, 'node,load\nsecret-host,1\n')
    [refused] = baselines.refusals(tmp_path, visibility=lambda _root: (False, ''))
    assert refused.startswith('tests/golden.csv:2: a public fixture names a private value (private marker')
