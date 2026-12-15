"""THE LOCK IS NAMED OR INFERRED (D278, D230): ``--lock`` wins; without it a qualified name or the row's test picks it.

Ported from pr/toolchain/baselines-declared-locks onto the one store of lock-named objects: every object lands in
the one store, and a declared per-lock namespace is refused as dropped (user ruling on #2027).
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from collections.abc import Collection
from pathlib import Path, PurePosixPath

import pytest

from dev_lab.dev import baselines
from dev_lab.dev.baselinelocks import LOCK, Lock, LockRefused, declared

_GIT = shutil.which('git') or 'git'
_MIGRATION = 'migration/baselines.lock'


class _Store:
    """A planted store of lock-named objects: the object door's put/get contract, one flat directory."""

    name = 'planted'

    def __init__(self, where: Path) -> None:
        self.where = where
        self.where.mkdir(parents=True, exist_ok=True)

    def put(self, path: Path, *, lock: Collection[str], kind: str) -> str:
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        assert sha in lock, kind
        shutil.copyfile(path, self.where / sha)
        return sha

    def get(self, sha256: str, dest: Path, *, lock: Collection[str]) -> Path:
        assert sha256 in lock
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.where / sha256, dest)
        return dest


def _declare(root: Path, body: str) -> None:
    (root / 'pyproject.toml').write_text(f'[tool.dev_lab.baselines]\nlocks = [{body}]\n', encoding='utf-8')


def _both(root: Path) -> None:
    _declare(root, '"tests/baselines.lock", { lock = "migration/baselines.lock" }')


def _file(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.write_text(text, encoding='utf-8')
    return path


def _put(
    root: Path, source: Path, store: _Store, *, name: str = 'torque', test: str = 't', **lock: PurePosixPath
) -> baselines.Row:
    return baselines.put(
        root, source, name=name, test=test, command='c', source_sha='s' * 40, kind='reference', store=store, **lock
    )


def test_a_lock_is_declared_as_a_path_or_a_lock_table(tmp_path: Path) -> None:
    assert declared(tmp_path) == (Lock(str(LOCK)),)
    _both(tmp_path)
    assert declared(tmp_path) == (Lock('tests/baselines.lock'), Lock(_MIGRATION))


@pytest.mark.parametrize(
    'body',
    [
        '{ lock = "" }',
        '{ path = "migration/baselines.lock" }',
        '{ lock = "migration/baselines.lock", extra = 1 }',
    ],
)
def test_a_malformed_lock_declaration_is_refused_naming_the_key(tmp_path: Path, body: str) -> None:
    _declare(tmp_path, body)
    with pytest.raises(LockRefused, match=r'\[tool\.dev_lab\.baselines\] locks'):
        declared(tmp_path)


@pytest.mark.parametrize('body', ['{ lock = "m/baselines.lock", namespace = "m" }', '{ namespace = "m" }'])
def test_a_declared_namespace_is_refused_as_dropped_naming_the_door(tmp_path: Path, body: str) -> None:
    _declare(tmp_path, body)
    with pytest.raises(LockRefused, match=r'namespace, which is dropped.*\{ lock = "<path>" \} or a plain path'):
        declared(tmp_path)


def test_put_chooses_the_lock_by_the_test_and_writes_the_one_store(tmp_path: Path) -> None:
    """Two locks each holding ``torque``: the row's test picks the lock; both objects land in the one store."""
    _both(tmp_path)
    store = _Store(tmp_path / 'oracle')
    old = _put(tmp_path, _file(tmp_path, 'old.csv', '1\n'), store, test='migration/equivalence/test_x.py::t')
    new = _put(tmp_path, _file(tmp_path, 'new.csv', '2\n'), store, test='tests/unit/test_x.py::t')
    assert baselines.read_lock(tmp_path / _MIGRATION) == [old]
    assert baselines.read_lock(tmp_path / LOCK) == [new]
    assert (store.where / old.sha256).is_file()
    assert (store.where / new.sha256).is_file()


def test_an_explicit_lock_wins_over_the_inferred_one(tmp_path: Path) -> None:
    """PLANTED CONTROL for inference: the same test, ``--lock`` given, writes the named lock, not the inferred one."""
    _both(tmp_path)
    store = _Store(tmp_path / 'oracle')
    row = _put(
        tmp_path, _file(tmp_path, 'x.csv', '1\n'), store, test='tests/test_x.py::t', lock=PurePosixPath(_MIGRATION)
    )
    assert baselines.read_lock(tmp_path / _MIGRATION) == [row]
    assert not (tmp_path / LOCK).exists()
    assert baselines.get(tmp_path, 'torque', lock=PurePosixPath(_MIGRATION), store=store).read_text('utf-8') == '1\n'


def test_get_reads_a_qualified_name_from_its_declared_lock(tmp_path: Path) -> None:
    _both(tmp_path)
    store = _Store(tmp_path / 'oracle')
    for text, test in (('1\n', 'migration/test_x.py::t'), ('2\n', 'tests/test_x.py::t')):
        _put(tmp_path, _file(tmp_path, 'torque.csv', text), store, test=test)
    assert baselines.get(tmp_path, 'migration/torque', store=store).read_text(encoding='utf-8') == '1\n'
    assert baselines.get(tmp_path, 'torque', store=store).read_text(encoding='utf-8') == '2\n'


def test_put_by_a_qualified_name_chooses_that_declared_lock(tmp_path: Path) -> None:
    _both(tmp_path)
    row = _put(tmp_path, _file(tmp_path, 'torque.csv', '1\n'), _Store(tmp_path / 'oracle'), name='migration/torque')
    assert row.name == 'torque'
    assert baselines.read_lock(tmp_path / _MIGRATION) == [row]


@pytest.mark.parametrize('name', ['legacy/torque', 'migration/sub/torque', 'tests/torque'])
def test_a_name_qualified_by_an_undeclared_lock_is_refused_naming_the_declaration(tmp_path: Path, name: str) -> None:
    _both(tmp_path)
    store = _Store(tmp_path / 'oracle')
    with pytest.raises(LockRefused, match=r'no declared lock.*\[tool\.dev_lab\.baselines\] locks'):
        baselines.get(tmp_path, name, store=store)
    with pytest.raises(LockRefused, match=r'no declared lock.*\[tool\.dev_lab\.baselines\] locks'):
        _put(tmp_path, _file(tmp_path, 'x.csv', '1\n'), store, name=name, test='tests/test_x.py::t')


def test_a_test_under_no_declared_lock_is_refused_naming_the_locks(tmp_path: Path) -> None:
    _both(tmp_path)
    with pytest.raises(LockRefused, match=r'scripts/test_x\.py.*migration/baselines\.lock.*\[tool\.dev_lab'):
        _put(tmp_path, _file(tmp_path, 'x.csv', '1\n'), _Store(tmp_path / 'oracle'), test='scripts/test_x.py::t')


def test_get_reads_a_glob_declared_lock_by_its_directory(tmp_path: Path) -> None:
    """A glob-declared references lock is written and read by its directory, a test under it inferring it too."""
    _declare(tmp_path, '"data/cases/**/references.lock"')
    store = _Store(tmp_path / 'oracle')
    row = _put(tmp_path, _file(tmp_path, 'export.csv', '7\n'), store, name='data/cases/ipm/torque')
    assert baselines.read_lock(tmp_path / 'data/cases/ipm/references.lock') == [row]
    assert baselines.get(tmp_path, 'data/cases/ipm/torque', store=store).read_text(encoding='utf-8') == '7\n'
    by_test = _put(tmp_path, _file(tmp_path, 'f.csv', '8\n'), store, name='flux', test='data/cases/ipm/test_c.py::t')
    assert baselines.read_lock(tmp_path / 'data/cases/ipm/references.lock') == [by_test, row]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, '-C', str(root), *args], check=True, capture_output=True, text=True, encoding='utf-8', timeout=60
    ).stdout.strip()


def _commit(root: Path, message: str) -> str:
    _git(root, 'add', '-A')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--no-verify', '-m', message)
    return _git(root, 'rev-parse', 'HEAD')


def _row(sha: str) -> baselines.Row:
    return baselines.Row(test='migration/test_x.py::t', sha256=sha, name='torque', command='c', source_sha='f' * 40)


def test_verify_judges_every_declared_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A rewrite of a declared non-default lock quotes its qualified name; a malformed one is refused by line.

    PLANTED CONTROL: the same rewrite in an undeclared lock passes, so the declaration is what reaches it.
    """
    _git(tmp_path, 'init', '-q')
    monkeypatch.chdir(tmp_path)
    baselines.write_lock(tmp_path / _MIGRATION, [_row('a' * 64)])
    _commit(tmp_path, 'add')
    baselines.write_lock(tmp_path / _MIGRATION, [_row('b' * 64)])
    silent = _commit(tmp_path, 'refresh torque')
    assert baselines.main(['verify', '--commit', silent]) == 0
    _both(tmp_path)
    assert baselines.main(['verify', '--commit', silent]) == 1
    assert 'baseline migration/torque: old <number> new <number>' in capsys.readouterr().err
    baselines.write_lock(tmp_path / _MIGRATION, [_row('c' * 64)])
    quoted = _commit(tmp_path, 'refresh\n\nbaseline migration/torque: old 0.02 new 0.01')
    assert baselines.main(['verify', '--commit', quoted]) == 0
    (tmp_path / _MIGRATION).write_text('not json\n', encoding='utf-8')
    assert baselines.main(['verify']) == 1
    assert 'migration/baselines.lock line 1' in capsys.readouterr().err
