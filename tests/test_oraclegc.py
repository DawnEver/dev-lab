"""The oracle GC report: every branch of every repo is a root; a partial root set aborts by name."""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable, Collection, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from dev_lab.dev import oraclegc, oraclegcstore
from dev_lab.dev.oraclegc import RootsUnread, render, report

NOW = datetime(2026, 11, 25, tzinfo=UTC)
KEPT, LOOSE, ABSENT, MAIN = ('a' * 64), ('b' * 64), ('c' * 64), ('d' * 64)


def _git(root: Path, *args: str) -> str:
    argv = ['git', '-C', str(root), *args]
    done = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8', check=True)
    return done.stdout.strip()


def _commit(root: Path, files: Mapping[str, str]) -> str:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding='utf-8')
    _git(root, 'add', '-A')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'c')
    return _git(root, 'rev-parse', 'HEAD')


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A repo whose default branch names MAIN and ABSENT, and whose side branch alone names KEPT."""
    root = tmp_path / 'alpha'
    root.mkdir()
    _git(root, 'init', '-q')
    main = _commit(
        root, {'cases/x/references.lock': f'[[object]]\nsha256 = "{MAIN}"\n[[object]]\nsha256 = "{ABSENT}"\n'}
    )
    side = _commit(
        root, {'cases/y/references.lock': f'{{"sha256": "{KEPT}"}}\n', 'uv.lock': f'hash = "sha256:{LOOSE}"\n'}
    )
    _git(root, 'reset', '-q', '--hard', main)
    return root, {'main': main, 'pr/side': side}


class FakeForge:
    def __init__(self, heads: Mapping[str, Mapping[str, str]], refuse: frozenset[str] = frozenset()) -> None:
        """Heads per repo; *refuse* names repos whose listing fails."""
        self._heads, self._refuse = heads, refuse

    def heads(self, name: str, checkout: Path) -> Mapping[str, str]:
        if name in self._refuse:
            msg = f'{name}: the forge listed no branches (refused)'
            raise RootsUnread(msg)
        return self._heads[name]


class FakeStore:
    def __init__(self, rows: list[dict[str, Any]], objects: Mapping[str, bytes] | None = None) -> None:
        """The lsjson rows, and the bytes read back: each listed object a payload, else *objects* (absent refuses)."""
        payloads = {str(row['Path']).rpartition('/')[2]: b'payload' for row in rows}
        self.rows, self.asked, self.read_back = rows, 0, list[str]()
        self.objects = payloads if objects is None else dict(objects)

    def files(self) -> list[dict[str, Any]]:
        self.asked += 1
        return self.rows

    def read(self, sha256: str, named: Collection[str]) -> bytes:
        assert sha256 in named, 'only a named object is read'
        self.read_back.append(sha256)
        if sha256 not in self.objects:
            msg = f'rclone copyto exited 3: {sha256[:12]} refused'
            raise OSError(msg)
        return self.objects[sha256]


def _row(sha: str, size: int, days: int) -> dict[str, Any]:
    return {'Path': f'sha256/{sha}', 'Size': size, 'ModTime': (NOW - timedelta(days=days)).isoformat()}


STORE = [_row(KEPT, 10, 3), _row(LOOSE, 2048, 40), _row(MAIN, 7, 1), {'Path': 'stray.txt', 'Size': 1,
         'ModTime': NOW.isoformat()}]  # fmt: skip


def test_an_object_named_only_on_a_non_default_branch_is_kept(repo: tuple[Path, dict[str, str]]) -> None:
    root, heads = repo
    found = report({'alpha': root}, FakeForge({'alpha': heads}), FakeStore(STORE), now=NOW)
    assert KEPT not in {u.stored.sha256 for u in found.unreferenced}
    assert found.referenced == 2  # KEPT and MAIN
    assert found.branches == 2


def test_an_unnamed_object_is_reported_with_size_and_age(repo: tuple[Path, dict[str, str]]) -> None:
    """LOOSE's sha256 sits in a uv.lock, which is not a lock naming objects: it is still unreferenced."""
    root, heads = repo
    found = report({'alpha': root}, FakeForge({'alpha': heads}), FakeStore([*STORE, _row(ABSENT, 1, 1)]), now=NOW)
    assert [(u.stored.sha256, u.stored.bytes, round(u.age_days)) for u in found.unreferenced] == [(LOOSE, 2048, 40)]
    assert found.foreign == ('stray.txt',)
    text = render(found, now=NOW)
    assert LOOSE in text
    assert '- unreferenced: 1 objects' in text


def test_a_lock_naming_a_missing_object_is_reported(repo: tuple[Path, dict[str, str]]) -> None:
    root, heads = repo
    found = report({'alpha': root}, FakeForge({'alpha': heads}), FakeStore(STORE), now=NOW)
    assert [(m.sha256, m.named_by) for m in found.missing] == [
        (ABSENT, ('alpha:main:cases/x/references.lock', 'alpha:pr/side:cases/x/references.lock'))
    ]


def test_an_unreadable_repo_aborts_by_name_before_the_store_is_asked(
    repo: tuple[Path, dict[str, str]], tmp_path: Path
) -> None:
    root, heads = repo
    store = FakeStore(STORE)
    forge = FakeForge({'alpha': heads, 'beta': {}}, refuse=frozenset({'beta'}))
    with pytest.raises(RootsUnread, match='beta'):
        report({'alpha': root, 'beta': tmp_path / 'beta'}, forge, store, now=NOW)
    assert store.asked == 0


def test_a_branch_tip_absent_locally_aborts_naming_the_fetch(repo: tuple[Path, dict[str, str]]) -> None:
    root, heads = repo
    forge = FakeForge({'alpha': {**heads, 'pr/unfetched': 'e' * 40}})
    with pytest.raises(RootsUnread, match=r'alpha: eeeeeeeeeeee is not in the local checkout.*fetch origin'):
        report({'alpha': root}, forge, FakeStore(STORE), now=NOW)


def test_the_git_forge_reads_heads_and_refuses_an_empty_answer() -> None:
    def answering(stdout: str, code: int = 0) -> Callable[..., subprocess.CompletedProcess[str]]:
        def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
            assert argv[-3:] == ['ls-remote', '--heads', 'origin']
            return subprocess.CompletedProcess(argv, code, stdout, '')

        return run

    sha = '1' * 40
    heads = oraclegc.GitForge(run=answering(f'{sha}\trefs/heads/pr/x\n')).heads('alpha', Path())
    assert heads == {'pr/x': sha}
    with pytest.raises(RootsUnread, match='alpha: the forge listed no branches'):
        oraclegc.GitForge(run=answering('fatal: repository not found\n', 128)).heads('alpha', Path())


def test_there_is_no_delete_verb() -> None:
    with pytest.raises(SystemExit):
        oraclegc.main(['delete'])
    assert {'delete', 'apply', 'prune'}.isdisjoint(oraclegc.__all__), 'the public surface names no delete'


GOLDEN = 'e' * 64
SAMPLES = [_row(GOLDEN, 5, 2)]
FIELD = oraclegc.Pattern('cases/**/*.toml', 'sha256')


@pytest.fixture
def frozen(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A repo naming GOLDEN only by a ``sha256 = ...`` field of a cases TOML (an inline table), no lock."""
    root = tmp_path / 'frozen'
    root.mkdir()
    _git(root, 'init', '-q')
    sha = _commit(root, {'cases/m/golden.toml': f'[source]\nref = {{ sha256 = "{GOLDEN}" }}\n', 'note.toml': ''})
    return root, {'main': sha}


def test_a_field_named_golden_is_kept_when_the_family_declares_it(frozen: tuple[Path, dict[str, str]]) -> None:
    root, heads = frozen
    found = report({'frozen': root}, FakeForge({'frozen': heads}), FakeStore(SAMPLES), now=NOW,
                   family={'frozen': (FIELD,)})  # fmt: skip
    assert found.unreferenced == ()
    assert found.referenced == 1


def test_a_field_named_golden_is_reported_when_undeclared(frozen: tuple[Path, dict[str, str]]) -> None:
    root, heads = frozen
    found = report({'frozen': root}, FakeForge({'frozen': heads}), FakeStore(SAMPLES), now=NOW)
    assert [u.stored.sha256 for u in found.unreferenced] == [GOLDEN]


def test_a_repo_declares_its_own_roots_per_branch(tmp_path: Path) -> None:
    root = tmp_path / 'own'
    root.mkdir()
    _git(root, 'init', '-q')
    own = '[tool.dev_lab.oraclegc]\nroots = [{ glob = "**/*.toml", key = "golden" }]\n'
    sha = _commit(root, {'pyproject.toml': own, 'golden.toml': f'golden = "{GOLDEN}"\n'})
    found = report({'own': root}, FakeForge({'own': {'pr/x': sha}}), FakeStore(SAMPLES), now=NOW)
    assert found.unreferenced == ()


@pytest.mark.parametrize(
    'table',
    [
        {'roots': [{'glob': 'cases/**/*.toml'}]},
        {'roots': [{'glob': '../x/*.toml', 'key': 'sha256'}]},
        {'roots': [{'glob': '*.toml', 'key': 'sha 256'}]},
        {'roots': 'cases/**/*.toml'},
        {'root': []},
    ],
)
def test_a_malformed_pattern_is_refused(table: object) -> None:
    with pytest.raises(oraclegc.PatternRefused, match='family'):
        oraclegc.patterns_of(table, 'family')


def test_a_malformed_own_declaration_aborts_the_report_by_name(tmp_path: Path) -> None:
    root = tmp_path / 'bad'
    root.mkdir()
    _git(root, 'init', '-q')
    sha = _commit(root, {'pyproject.toml': '[tool.dev_lab.oraclegc]\nroots = [{ glob = "*.toml" }]\n'})
    store = FakeStore(SAMPLES)
    with pytest.raises(RootsUnread, match=r'bad@.*\[tool.dev_lab.oraclegc\] roots'):
        report({'bad': root}, FakeForge({'bad': {'main': sha}}), store, now=NOW)
    assert store.asked == 0


def test_the_family_table_is_read_from_the_oraclegc_section() -> None:
    section = {'repos': {'frozen': {'roots': [{'glob': 'cases/**/*.toml', 'key': 'sha256'}]}}}
    assert oraclegc.family_patterns(section) == {'frozen': (FIELD,)}
    assert oraclegc.family_patterns({}) == {}
    with pytest.raises(oraclegc.PatternRefused, match=r'\[oraclegc.repos\] frozen'):
        oraclegc.family_patterns({'repos': {'frozen': {'roots': [{'key': 'sha256'}]}}})
    with pytest.raises(oraclegc.PatternRefused, match='holds only repos'):
        oraclegc.family_patterns({'roots': []})


LOCKED = ('1' * 64, '2' * 64, '3' * 64)


@pytest.fixture
def three_locks(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """The offline control: three objects, each named by a different lock only."""
    root = tmp_path / 'gamma'
    root.mkdir()
    _git(root, 'init', '-q')
    sha = _commit(root, {
        'data/cases/a/references.lock': f'{{"sha256": "{LOCKED[0]}"}}\n',
        'tests/baselines.lock': f'{{"name": "t", "sha256": "{LOCKED[1]}"}}\n',
        'migration/baselines.lock': f'{{"name": "m", "object": "{LOCKED[2]}"}}\n',
    })  # fmt: skip
    return root, {'main': sha}


def test_every_tracked_object_lock_is_a_root_by_default(three_locks: tuple[Path, dict[str, str]]) -> None:
    root, heads = three_locks
    store = FakeStore([_row(sha, 1, 9) for sha in LOCKED])
    found = report({'gamma': root}, FakeForge({'gamma': heads}), store, now=NOW)
    assert found.unreferenced == ()
    assert found.referenced == 3


def test_a_named_lock_only_adds_to_the_root_set(three_locks: tuple[Path, dict[str, str]]) -> None:
    root, heads = three_locks
    store = FakeStore([_row(sha, 1, 9) for sha in LOCKED])
    found = report({'gamma': root}, FakeForge({'gamma': heads}), store, now=NOW, names=('baselines.lock',))
    assert found.unreferenced == ()


def test_the_report_lists_the_lock_files_it_rooted(three_locks: tuple[Path, dict[str, str]]) -> None:
    root, heads = three_locks
    found = report({'gamma': root}, FakeForge({'gamma': heads}), FakeStore([]), now=NOW)
    text = render(found, now=NOW)
    for path in ('data/cases/a/references.lock', 'tests/baselines.lock', 'migration/baselines.lock'):
        assert f'- `gamma:main:{path}`' in text


def test_apply_refuses_a_repo_with_no_declared_lock_list(
    three_locks: tuple[Path, dict[str, str]], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root, _ = three_locks
    monkeypatch.setattr(oraclegc, 'repos', lambda: {'gamma': root})
    assert oraclegc.main(['apply']) == 1
    err = capsys.readouterr().err
    assert 'gamma: declares no [tool.dev_lab.oraclegc] locks' in err
    assert 'pyproject.toml' in err
    _commit(root, {'pyproject.toml': '[tool.dev_lab.oraclegc]\nlocks = ["**/*.lock"]\n'})
    assert oraclegc.undeclared_locks({'gamma': root}) == []
    assert oraclegc.main(['apply']) == 1, 'a declared list still deletes nothing until the D86 ruling'


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


ROW, RECEIPT, ORPHANED = b'{"torque": 1.5}', b'{"captured": "2026-12-16"}', b'not named anywhere'
MANIFEST = json.dumps(
    {'characteristic_row.json': _sha(ROW), 'capture_receipt.json': _sha(RECEIPT)}, sort_keys=True, separators=(',', ':')
).encode()
BIG = 'f' * 64


def _locking(tmp_path: Path, *named: str) -> tuple[Path, dict[str, str]]:
    root = tmp_path / 'consumer'
    root.mkdir()
    _git(root, 'init', '-q')
    rows = ''.join(f'[[object]]\nsha256 = "{sha}"\n' for sha in named)
    return root, {'main': _commit(root, {'cases/r/references.lock': rows})}


def _held(*objects: bytes) -> tuple[list[dict[str, Any]], dict[str, bytes]]:
    return [_row(_sha(data), len(data), 5) for data in objects], {_sha(data): data for data in objects}


def test_a_reference_manifest_roots_its_members(tmp_path: Path) -> None:
    """The lock names only the manifest; its two members are kept and only the true orphan is unreferenced."""
    root, heads = _locking(tmp_path, _sha(MANIFEST))
    rows, objects = _held(MANIFEST, ROW, RECEIPT, ORPHANED)
    found = report({'consumer': root}, FakeForge({'consumer': heads}), FakeStore(rows, objects), now=NOW)
    assert [u.stored.sha256 for u in found.unreferenced] == [_sha(ORPHANED)]
    assert found.referenced == 3
    assert (found.unread, found.unknown) == ((), ())


def test_a_manifest_names_its_members_transitively(tmp_path: Path) -> None:
    outer = json.dumps({'inner': _sha(MANIFEST), 'row.json': _sha(ROW)}).encode()
    root, heads = _locking(tmp_path, _sha(outer))
    rows, objects = _held(outer, MANIFEST, ROW, RECEIPT, ORPHANED)
    found = report({'consumer': root}, FakeForge({'consumer': heads}), FakeStore(rows, objects), now=NOW)
    assert [u.stored.sha256 for u in found.unreferenced] == [_sha(ORPHANED)]
    assert found.referenced == 4
    assert 'consumer:main:cases/r/references.lock' in found.rooted


def test_a_root_missing_from_the_store_keeps_every_unnamed_object_unknown(tmp_path: Path) -> None:
    """A missing root may be a manifest whose members the store still holds: what it names cannot be known."""
    absent, lost = 'c' * 64, 'e' * 64
    outer = json.dumps({'lost.json': lost}).encode()
    root, heads = _locking(tmp_path, _sha(MANIFEST), absent, _sha(outer))
    rows, objects = _held(MANIFEST, ROW, RECEIPT, ORPHANED, outer)
    found = report({'consumer': root}, FakeForge({'consumer': heads}), FakeStore(rows, objects), now=NOW)
    assert found.unreferenced == ()
    assert [u.stored.sha256 for u in found.unknown] == [_sha(ORPHANED)]
    assert [(u.sha256, u.cause) for u in found.unread] == sorted(
        [(absent, 'missing from the store'), (lost, 'missing from the store')]
    )
    assert [(m.sha256, m.named_by) for m in found.missing] == [
        (absent, ('consumer:main:cases/r/references.lock',)),
        (lost, (f'sha256/{_sha(outer)}',)),
    ]


def test_a_root_over_the_read_bound_keeps_every_unnamed_object_unknown(tmp_path: Path) -> None:
    """An object past the bound is never fetched, so whether it is a manifest is unknown: it is unread by name."""
    root, heads = _locking(tmp_path, _sha(MANIFEST), BIG)
    rows, objects = _held(MANIFEST, ROW, RECEIPT, ORPHANED)
    size = oraclegcstore.MANIFEST_BYTES + 1
    store = FakeStore([*rows, _row(BIG, size, 5)], objects)
    found = report({'consumer': root}, FakeForge({'consumer': heads}), store, now=NOW)
    assert BIG not in store.read_back
    assert found.unreferenced == ()
    assert [u.stored.sha256 for u in found.unknown] == [_sha(ORPHANED)]
    assert [(u.sha256, u.cause) for u in found.unread] == [(BIG, f'over the read bound, {size} bytes')]


def test_an_unreadable_manifest_keeps_every_unnamed_object_unknown(tmp_path: Path) -> None:
    """The control: what an unread root names cannot be known, so nothing is called unreferenced."""
    root, heads = _locking(tmp_path, _sha(MANIFEST))
    rows, objects = _held(MANIFEST, ROW, RECEIPT, ORPHANED)
    del objects[_sha(MANIFEST)]
    found = report({'consumer': root}, FakeForge({'consumer': heads}), FakeStore(rows, objects), now=NOW)
    assert found.unreferenced == ()
    assert sorted(u.stored.sha256 for u in found.unknown) == sorted(_sha(d) for d in (ROW, RECEIPT, ORPHANED))
    assert [(u.sha256, 'refused' in u.cause) for u in found.unread] == [(_sha(MANIFEST), True)]
    text = render(found, now=NOW)
    assert '- unreferenced: 0 objects' in text
    assert '- unknown, kept: 3 objects' in text
    assert f'| `{_sha(MANIFEST)}` | rclone copyto exited 3' in text


def test_a_lock_named_object_that_is_no_manifest_is_a_plain_root(tmp_path: Path) -> None:
    """The control: a JSON row, or text quoting a sha256, names nothing; read and small, the orphan stays loose."""
    quoting = f'see {_sha(ORPHANED)}'.encode()
    root, heads = _locking(tmp_path, _sha(ROW), _sha(quoting))
    rows, objects = _held(ROW, quoting, ORPHANED)
    store = FakeStore(rows, objects)
    found = report({'consumer': root}, FakeForge({'consumer': heads}), store, now=NOW)
    assert [u.stored.sha256 for u in found.unreferenced] == [_sha(ORPHANED)]
    assert found.referenced == 2
    assert sorted(store.read_back) == sorted([_sha(ROW), _sha(quoting)])
    assert (found.unread, found.unknown) == ((), ())
