"""The oracle GC: every branch and archive tag is a root; the whole store is listed; a delete is bound to its list."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from dev_lab.dev import _oraclegc_sweep as sweep
from dev_lab.dev import oraclegc
from dev_lab.dev.oraclegc import RootsUnread, report

NOW = datetime(2026, 11, 25, tzinfo=UTC)
KEPT, LOOSE, ABSENT, MAIN, OLD = ('a' * 64), ('b' * 64), ('c' * 64), ('d' * 64), ('f' * 64)
CAP = 4000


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
    """Default branch: MAIN and ABSENT. Side branch alone: KEPT. An archive tag alone: OLD (a migration baseline)."""
    root = tmp_path / 'alpha'
    root.mkdir()
    _git(root, 'init', '-q')
    main = _commit(
        root, {'cases/x/references.lock': f'[[object]]\nsha256 = "{MAIN}"\n[[object]]\nsha256 = "{ABSENT}"\n'}
    )
    side = _commit(root, {'cases/y/references.lock': f'{{"sha256": "{KEPT}"}}\n', 'uv.lock': f'hash = "{LOOSE}"\n'})
    _git(root, 'reset', '-q', '--hard', main)
    archived = _commit(root, {'migration/baselines.lock': f'{{"name": "old", "sha256": "{OLD}"}}\n'})
    _git(root, 'reset', '-q', '--hard', main)
    return root, {'main': main, 'pr/side': side, 'tags/archive/v1-migration': archived}


class FakeForge:
    def __init__(self, refs: Mapping[str, Mapping[str, str]], refuse: frozenset[str] = frozenset()) -> None:
        """Root refs per repo; *refuse* names repos whose listing fails."""
        self._refs, self._refuse = refs, refuse

    def refs(self, name: str, checkout: Path) -> Mapping[str, str]:
        if name in self._refuse:
            msg = f'{name}: the forge listed no branches (refused)'
            raise RootsUnread(msg)
        return self._refs[name]


class FakeStore:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        """The lsjson rows the store answers; a delete removes exactly the keys it is handed."""
        self.rows, self.asked, self.deleted = list(rows), 0, []

    def files(self) -> list[dict[str, Any]]:
        self.asked += 1
        return self.rows

    def delete(self, keys: Sequence[str], record: Path) -> None:
        self.deleted.append((list(keys), record))
        self.rows = [row for row in self.rows if row['Path'] not in set(keys)]


def _row(key: str, size: int, days: int = 1) -> dict[str, Any]:
    return {'Path': key, 'Size': size, 'ModTime': (NOW - timedelta(days=days)).isoformat()}


#: KEPT and MAIN where the one namespace puts them; OLD still in the retired sharded layout; LOOSE named by no lock;
#: two run outputs under results/; one stray file at the root.
STORE = [
    _row(f'sha256/{KEPT}', 10, 3),
    _row(f'sha256/{MAIN}', 7),
    _row(f'results/{OLD[:2]}/{OLD}', 5),
    _row(f'sha256/{LOOSE}', 2048, 40),
    _row('results/run-1/out.bin', 3000),
    _row('results/run-1/log.txt', 100),
    _row('stray.txt', 1),
]
DOOMED = ['results/run-1/log.txt', 'results/run-1/out.bin', f'sha256/{LOOSE}', 'stray.txt']


def _found(repo: tuple[Path, dict[str, str]], store: FakeStore | None = None) -> oraclegc.Report:
    root, refs = repo
    return report({'alpha': root}, FakeForge({'alpha': refs}), store or FakeStore(STORE))


def test_an_object_named_only_on_a_non_default_branch_is_kept(repo: tuple[Path, dict[str, str]]) -> None:
    found = _found(repo)
    assert f'sha256/{KEPT}' not in {item.key for item in found.unnamed}
    assert found.refs == 3


def test_an_object_named_only_by_an_archive_tag_is_kept(repo: tuple[Path, dict[str, str]]) -> None:
    """D44: an archived migration baseline is never collected. PLANTED CONTROL: without the tag it is unnamed."""
    root, refs = repo
    assert f'results/{OLD[:2]}/{OLD}' not in {item.key for item in _found(repo).unnamed}
    heads = {name: sha for name, sha in refs.items() if not name.startswith('tags/')}
    untagged = report({'alpha': root}, FakeForge({'alpha': heads}), FakeStore(STORE))
    assert f'results/{OLD[:2]}/{OLD}' in {item.key for item in untagged.unnamed}


def test_what_no_lock_names_is_listed_whatever_its_prefix(repo: tuple[Path, dict[str, str]]) -> None:
    """LOOSE's sha256 sits in a uv.lock, which names no objects; run output under results/ is named by nothing."""
    found = _found(repo)
    assert sorted(item.key for item in found.unnamed) == DOOMED
    assert [(item.key, item.named) for item in sweep.misplaced(found)] == [(f'results/{OLD[:2]}/{OLD}', (OLD,))]


def test_the_report_gives_sizes_per_prefix_against_the_cap(repo: tuple[Path, dict[str, str]]) -> None:
    found = _found(repo)
    assert sweep.by_prefix(found) == [
        ('results', 3, 3105, 2, 3100),
        ('sha256', 3, 2065, 1, 2048),
        ('stray.txt', 1, 1, 1, 1),
    ]
    said = sweep.summary(found, cap=CAP)
    assert 'stored: 7 objects, 5171 bytes (0.00 GiB); cap 4000 bytes (0.00 GiB), OVER it' in said
    assert '  results/: 3 objects, 3105 bytes (0.00 GiB); no lock names 2 of them, 3100 bytes (0.00 GiB)' in said
    assert 'named by no lock: 4 objects, 5149 bytes (0.00 GiB)' in said
    assert 'lock-named and held: 3 (outside sha256/: 1)' in said
    text = sweep.render(found, now=NOW, cap=CAP)
    listed = text.split('```')[1].strip().splitlines()
    assert [line.split('\t')[0] for line in listed] == DOOMED, 'the report lists exactly what --delete would delete'
    assert f'--delete --confirm {sweep.token(found)}' in text


def test_a_lock_naming_a_missing_object_is_reported(repo: tuple[Path, dict[str, str]]) -> None:
    assert [(m.sha256, m.named_by) for m in _found(repo).missing] == [
        (
            ABSENT,
            (
                'alpha:main:cases/x/references.lock',
                'alpha:pr/side:cases/x/references.lock',
                'alpha:tags/archive/v1-migration:cases/x/references.lock',
            ),
        )
    ]


def test_an_unreadable_repo_aborts_by_name_before_the_store_is_asked(
    repo: tuple[Path, dict[str, str]], tmp_path: Path
) -> None:
    root, refs = repo
    store = FakeStore(STORE)
    forge = FakeForge({'alpha': refs, 'beta': {}}, refuse=frozenset({'beta'}))
    with pytest.raises(RootsUnread, match='beta'):
        report({'alpha': root, 'beta': tmp_path / 'beta'}, forge, store)
    assert store.asked == 0


def test_a_tip_absent_locally_aborts_naming_the_fetch(repo: tuple[Path, dict[str, str]]) -> None:
    root, refs = repo
    forge = FakeForge({'alpha': {**refs, 'pr/unfetched': 'e' * 40}})
    with pytest.raises(RootsUnread, match=r'alpha: eeeeeeeeeeee is not in the local checkout.*fetch origin'):
        report({'alpha': root}, forge, FakeStore(STORE))


def test_the_git_forge_fetches_what_it_lists_so_a_fresh_push_is_read_not_refused(tmp_path: Path) -> None:
    """A branch and an archive tag pushed AFTER the checkout last fetched are roots, their trees local.

    The wall this closes: listing the remote and hoping each tip was local refused the whole report whenever a busy
    repo was pushed to between a fetch and the listing. PLANTED CONTROL: a tag outside archive/ is no root.
    """
    origin, work, checkout = tmp_path / 'origin.git', tmp_path / 'work', tmp_path / 'checkout'
    _git(tmp_path, 'init', '-q', '--bare', str(origin))
    work.mkdir()
    _git(work, 'init', '-q')
    _git(work, 'remote', 'add', 'origin', str(origin))
    first = _commit(work, {'references.lock': f'{{"sha256": "{MAIN}"}}' + chr(10)})
    _git(work, 'push', '-q', 'origin', 'HEAD:refs/heads/main')
    _git(tmp_path, 'clone', '-q', str(origin), str(checkout))
    late = _commit(work, {'cases/y/references.lock': f'{{"sha256": "{KEPT}"}}' + chr(10)})
    _git(work, 'push', '-q', 'origin', 'HEAD:refs/heads/pr/late')
    _git(work, 'tag', 'archive/v1-migration')
    _git(work, 'tag', 'v9')
    _git(work, 'push', '-q', 'origin', 'archive/v1-migration', 'v9')
    forge = oraclegc.GitForge()
    assert forge.refs('alpha', checkout) == {'main': first, 'pr/late': late, 'tags/archive/v1-migration': late}
    roots, count = oraclegc.collect_roots({'alpha': checkout}, forge)
    assert (set(roots), count) == ({MAIN, KEPT}, 3)


def test_the_git_forge_refuses_by_name_when_the_fetch_fails(tmp_path: Path) -> None:
    lonely = tmp_path / 'lonely'
    lonely.mkdir()
    _git(lonely, 'init', '-q')
    _git(lonely, 'remote', 'add', 'origin', str(tmp_path / 'absent.git'))
    with pytest.raises(RootsUnread, match='alpha: its branches and archive tags could not be fetched'):
        oraclegc.GitForge(attempts=1).refs('alpha', lonely)


def _main(
    repo: tuple[Path, dict[str, str]], store: FakeStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *argv: str
) -> int:
    root, refs = repo
    tree = tmp_path / 'tree'
    tree.mkdir(exist_ok=True)
    (tree / 'pyproject.toml').write_text('[tool.dev_lab.parts]\noutput = "output/logs"\n', encoding='utf-8')
    monkeypatch.setattr(oraclegc, 'section', lambda _name: {})
    return oraclegc.main(
        ['report', *argv], family_repos={'alpha': root}, forge=FakeForge({'alpha': refs}), store=store, cap=CAP,
        tree=tree,
    )  # fmt: skip


def test_the_report_alone_deletes_nothing(
    repo: tuple[Path, dict[str, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    store = FakeStore(STORE)
    assert _main(repo, store, tmp_path, monkeypatch) == 0
    assert store.deleted == []
    said = capsys.readouterr().out
    assert 'named by no lock: 4 objects' in said
    (written,) = (tmp_path / 'tree').rglob('report-*.md')
    assert said.strip().splitlines()[-1] == str(written)


def test_delete_without_a_confirmation_token_is_refused_and_deletes_nothing(
    repo: tuple[Path, dict[str, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    store = FakeStore(STORE)
    assert _main(repo, store, tmp_path, monkeypatch, '--delete') == 2
    assert store.deleted == []
    refused = capsys.readouterr().err
    assert 'REFUSED: --delete needs --confirm <token>: it would delete 4 object(s), 5149 bytes' in refused
    assert sweep.token(_found(repo)) not in refused, 'the token is read off the list, never handed out by the refusal'
    (written,) = (tmp_path / 'tree').rglob('report-*.md')
    assert str(written) in refused, 'the door: the report holding the list and its token'


@pytest.mark.parametrize('confirm', ['0' * 16, 'yes', 'DELETE'])
def test_delete_with_a_token_that_is_not_the_current_list_s_is_refused(
    repo: tuple[Path, dict[str, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, confirm: str
) -> None:
    store = FakeStore(STORE)
    assert _main(repo, store, tmp_path, monkeypatch, '--delete', '--confirm', confirm) == 2
    assert store.deleted == []


def test_a_token_goes_stale_when_the_store_moves(
    repo: tuple[Path, dict[str, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The token names ONE list: an object arriving after the report was read is not deleted on that reading."""
    token = sweep.token(_found(repo))
    store = FakeStore([*STORE, _row('results/run-2/new.bin', 9)])
    assert _main(repo, store, tmp_path, monkeypatch, '--delete', '--confirm', token) == 2
    assert store.deleted == []


def test_a_confirmed_delete_removes_exactly_the_list_and_never_a_lock_named_sha(
    repo: tuple[Path, dict[str, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance: a lock-named object and an archive-tag-named one both survive gc, the retired layout included."""
    store = FakeStore(STORE)
    token = sweep.token(_found(repo))
    assert _main(repo, store, tmp_path, monkeypatch, '--delete', '--confirm', token) == 0
    ((keys, record),) = store.deleted
    assert sorted(keys) == DOOMED
    assert record.name.startswith('deleted-')
    assert sorted(row['Path'] for row in store.rows) == sorted(
        [f'sha256/{KEPT}', f'sha256/{MAIN}', f'results/{OLD[:2]}/{OLD}']
    )
    assert _found(repo, store).unnamed == ()


def test_confirm_without_delete_is_a_usage_error(
    repo: tuple[Path, dict[str, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(SystemExit):
        _main(repo, FakeStore(STORE), tmp_path, monkeypatch, '--confirm', 'x')


def test_the_bucket_hands_rclone_exactly_the_keys_by_file_never_a_pattern(tmp_path: Path) -> None:
    log, script = tmp_path / 'argv.jsonl', tmp_path / 'rclone.py'
    script.write_text(
        f"import json, sys\nopen({str(log)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n",
        encoding='utf-8',
    )
    bucket = sweep.Bucket(sweep.RcloneObjects('bucket:vault', (sys.executable, str(script)), CAP))
    record = tmp_path / 'deleted.txt'
    bucket.delete(['results/a b.bin', 'stray.txt'], record)
    assert [json.loads(line) for line in log.read_text().splitlines()] == [
        ['delete', '--files-from-raw', str(record), 'bucket:vault']
    ]
    assert record.read_text(encoding='utf-8') == 'results/a b.bin\nstray.txt\n'


GOLDEN = 'e' * 64
SAMPLES = [_row(f'sha256/{GOLDEN}', 5, 2)]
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
    root, refs = frozen
    found = report({'frozen': root}, FakeForge({'frozen': refs}), FakeStore(SAMPLES), family={'frozen': (FIELD,)})
    assert found.unnamed == ()
    assert sweep.misplaced(found) == ()


def test_a_field_named_golden_is_reported_when_undeclared(frozen: tuple[Path, dict[str, str]]) -> None:
    root, refs = frozen
    found = report({'frozen': root}, FakeForge({'frozen': refs}), FakeStore(SAMPLES))
    assert [item.key for item in found.unnamed] == [f'sha256/{GOLDEN}']


def test_a_repo_declares_its_own_roots_per_ref(tmp_path: Path) -> None:
    root = tmp_path / 'own'
    root.mkdir()
    _git(root, 'init', '-q')
    own = '[tool.dev_lab.oraclegc]\nroots = [{ glob = "**/*.toml", key = "golden" }]\n'
    sha = _commit(root, {'pyproject.toml': own, 'golden.toml': f'golden = "{GOLDEN}"\n'})
    found = report({'own': root}, FakeForge({'own': {'pr/x': sha}}), FakeStore(SAMPLES))
    assert found.unnamed == ()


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
        report({'bad': root}, FakeForge({'bad': {'main': sha}}), store)
    assert store.asked == 0


def test_the_family_table_is_read_from_the_oraclegc_section() -> None:
    section = {'repos': {'frozen': {'roots': [{'glob': 'cases/**/*.toml', 'key': 'sha256'}]}}}
    assert oraclegc.family_patterns(section) == {'frozen': (FIELD,)}
    assert oraclegc.family_patterns({}) == {}
    with pytest.raises(oraclegc.PatternRefused, match=r'\[oraclegc.repos\] frozen'):
        oraclegc.family_patterns({'repos': {'frozen': {'roots': [{'key': 'sha256'}]}}})
    with pytest.raises(oraclegc.PatternRefused, match='holds only repos'):
        oraclegc.family_patterns({'roots': []})
