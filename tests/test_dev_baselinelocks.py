"""EVERY DECLARED LOCK IS SERVED (D278, 2026-11-29): get/put/verify read ``[tool.dev_lab.baselines] locks``.

A lock is chosen by the test its row belongs to, or by a name qualified with a DECLARED lock's directory; each lock
reads and writes its own run-store namespace, declared beside it. There is no ``--lock`` flag: the declaration is
the one source.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import baselines
from dev_lab.dev.baselinelocks import LOCK, Lock, LockRefused, declared

_GIT = shutil.which('git') or 'git'
_MIGRATION = 'migration/baselines.lock'


class _Store:
    """A planted content-addressed store whose namespaces are subdirectories: the run store's contract."""

    name = 'planted'

    def __init__(self, where: Path) -> None:
        self.where = where
        self.where.mkdir(parents=True, exist_ok=True)

    def within(self, namespace: str) -> _Store:
        return _Store(self.where / namespace)

    def put(self, path: Path) -> str:
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        shutil.copyfile(path, self.where / sha)
        return sha

    def get(self, sha256: str, dest: Path) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.where / sha256, dest)
        return dest


def _declare(root: Path, body: str) -> None:
    (root / 'pyproject.toml').write_text(f'[tool.dev_lab.baselines]\nlocks = [{body}]\n', encoding='utf-8')


def _both(root: Path) -> None:
    _declare(root, '"tests/baselines.lock", { lock = "migration/baselines.lock", namespace = "migration" }')


def _file(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.write_text(text, encoding='utf-8')
    return path


def test_a_lock_is_declared_as_a_path_or_with_its_own_namespace(tmp_path: Path) -> None:
    assert declared(tmp_path) == (Lock(str(LOCK)),)
    _both(tmp_path)
    assert declared(tmp_path) == (Lock('tests/baselines.lock'), Lock(_MIGRATION, 'migration'))


@pytest.mark.parametrize(
    'body',
    [
        '{ lock = "migration/baselines.lock", namespace = "" }',
        '{ lock = "migration/baselines.lock", namespace = "a//b" }',
        '{ namespace = "migration" }',
        '{ lock = "migration/baselines.lock", namespace = "migration", extra = 1 }',
    ],
)
def test_a_malformed_lock_declaration_is_refused_naming_the_key(tmp_path: Path, body: str) -> None:
    _declare(tmp_path, body)
    with pytest.raises(LockRefused, match=r'\[tool\.dev_lab\.baselines\] locks'):
        declared(tmp_path)


def test_put_chooses_the_lock_by_the_test_and_writes_its_namespace(tmp_path: Path) -> None:
    """Two locks each holding ``torque``: the row's test picks the lock, the lock picks the namespace."""
    _both(tmp_path)
    store = _Store(tmp_path / 'oracle')
    old = baselines.put(
        tmp_path, _file(tmp_path, 'old.csv', '1\n'), name='torque', test='migration/equivalence/test_x.py::t',
        command='c', source_sha='s' * 40, store=store,
    )  # fmt: skip
    new = baselines.put(
        tmp_path, _file(tmp_path, 'new.csv', '2\n'), name='torque', test='tests/unit/test_x.py::t', command='c',
        source_sha='s' * 40, store=store,
    )  # fmt: skip
    assert baselines.read_lock(tmp_path / _MIGRATION) == [old]
    assert baselines.read_lock(tmp_path / LOCK) == [new]
    assert (store.where / 'migration' / old.sha256).is_file()
    assert (store.where / new.sha256).is_file()  # PLANTED CONTROL: an undeclared namespace is the store's own
    assert not (store.where / 'migration' / new.sha256).exists()


def test_get_reads_a_qualified_name_from_its_declared_lock_and_namespace(tmp_path: Path) -> None:
    _both(tmp_path)
    store = _Store(tmp_path / 'oracle')
    for text, test in (('1\n', 'migration/test_x.py::t'), ('2\n', 'tests/test_x.py::t')):
        source = _file(tmp_path, 'torque.csv', text)
        baselines.put(tmp_path, source, name='torque', test=test, command='c', source_sha='s' * 40, store=store)
    assert baselines.get(tmp_path, 'migration/torque', store=store).read_text(encoding='utf-8') == '1\n'
    assert baselines.get(tmp_path, 'torque', store=store).read_text(encoding='utf-8') == '2\n'


def test_put_by_a_qualified_name_chooses_that_declared_lock(tmp_path: Path) -> None:
    _both(tmp_path)
    store = _Store(tmp_path / 'oracle')
    source = _file(tmp_path, 'torque.csv', '1\n')
    row = baselines.put(
        tmp_path, source, name='migration/torque', test='t', command='c', source_sha='s' * 40, store=store
    )
    assert row.name == 'torque'
    assert baselines.read_lock(tmp_path / _MIGRATION) == [row]


@pytest.mark.parametrize('name', ['legacy/torque', 'migration/sub/torque'])
def test_a_name_qualified_by_an_undeclared_lock_is_refused_naming_the_declaration(tmp_path: Path, name: str) -> None:
    _both(tmp_path)
    store = _Store(tmp_path / 'oracle')
    with pytest.raises(LockRefused, match=r'no declared lock.*\[tool\.dev_lab\.baselines\] locks'):
        baselines.get(tmp_path, name, store=store)
    with pytest.raises(LockRefused, match=r'no declared lock.*\[tool\.dev_lab\.baselines\] locks'):
        baselines.put(
            tmp_path, _file(tmp_path, 'x.csv', '1\n'), name=name, test='tests/test_x.py::t', command='c',
            source_sha='s' * 40, store=store,
        )  # fmt: skip


def test_a_test_under_no_declared_lock_is_refused_naming_the_locks(tmp_path: Path) -> None:
    _both(tmp_path)
    with pytest.raises(LockRefused, match=r'scripts/test_x\.py.*migration/baselines\.lock'):
        baselines.put(
            tmp_path, _file(tmp_path, 'x.csv', '1\n'), name='torque', test='scripts/test_x.py::t', command='c',
            source_sha='s' * 40, store=_Store(tmp_path / 'oracle'),
        )  # fmt: skip


def test_get_reads_a_glob_declared_lock_by_its_directory(tmp_path: Path) -> None:
    """A references lock (its own row schema, a ``name`` and a ``sha256``) is served by its directory."""
    _declare(tmp_path, '{ lock = "data/cases/**/references.lock", namespace = "vendor" }')
    store = _Store(tmp_path / 'oracle')
    sha = store.within('vendor').put(_file(tmp_path, 'export.csv', '7\n'))
    lock = tmp_path / 'data' / 'cases' / 'ipm' / 'references.lock'
    lock.parent.mkdir(parents=True)
    lock.write_text(f'{{"kind": "result", "name": "torque", "sha256": "{sha}"}}\n', encoding='utf-8')
    assert baselines.get(tmp_path, 'data/cases/ipm/torque', store=store).read_text(encoding='utf-8') == '7\n'
    with pytest.raises(LockRefused, match=r'put writes only a declared baselines\.lock'):
        baselines.put(
            tmp_path, _file(tmp_path, 'x.csv', '1\n'), name='data/cases/ipm/torque', test='t', command='c',
            source_sha='s' * 40, store=store,
        )  # fmt: skip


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
