"""PER-ROW RECEIPTS (PROPOSED, a consumer board ask, #705 c163955): consent covers named frozen rows, not a file.

Planted both ways: a receipt for one row covers that row only -- an unrelated changed row is named as uncovered and
never voided by it; several small receipts settle one promotion; a request names the rows it asks for (all changed
rows by default, a chosen few by ``--row``, the whole file by ``--whole-file``); a rows-mode row is covered by a
receipt as by a ratification; an old whole-file credential converts while the file it approves stands.
"""

from __future__ import annotations

import io
import json
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from dev_lab.dev import _frozen_apply, _frozen_forum, _frozen_pins, _frozen_receipts, frozen
from dev_lab.dev._frozen_receipts import Row
from dev_lab.dev.layout_table import Layout, _with_family_rows
from dev_lab.ops.consent.credential import params_hash, sign

_SETTINGS = '.vscode/settings.json'
_CFG = 'cfg.json'
_SCHEMA = 'schema'
_RULED = '[enum.Kind]  # RULED D90\nwords = ["a", "b"]\n'
_REPO = 'acme-repo'
_ISSUER = Ed25519PrivateKey.generate()
_TASK = 'v1-migration'
_JOURNAL = '- 2026-12-08 D700: (forum, the forum seat) pass: the change is sound\n'


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args],  # noqa: S607
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        encoding='utf-8',
    )
    return done.stdout.strip()


def _credential(subject: str) -> dict[str, object]:
    issued = time.time() - 86400
    fields = {
        'id': str(uuid.uuid4()), 'action': frozen.ACTION, 'subject': subject, 'params': {},
        'params_hash': params_hash({}), 'scope': 'single', 'cap': None, 'plan': None, 'issued': issued,
        'expires': issued + 900, 'issuer': 'test',
    }  # fmt: skip
    return sign(fields, _ISSUER)


def _freeze_text(root: Path) -> str:
    oids = {path: _git(root, 'hash-object', path) for path in (_SETTINGS, _CFG)}
    lines = ''.join(f'"{path}" = "{oid}"\n' for path, oid in oids.items())
    return f'[frozen]\n{lines}"{_SCHEMA}" = {{ mode = "rows" }}\n"{frozen.FREEZE_FILE}" = "self"\n'


def _receive(root: Path, rows: set[Row]) -> None:
    """The user's code granted for *rows*: its entry added to the receipt file, staged."""
    entry = {
        'rows': [r.as_json() for r in sorted(rows)],
        'credential': _credential(_frozen_receipts.subject(_REPO, rows)),
    }
    receipt = root / frozen.RECEIPT_FILE
    receipt.write_bytes(_frozen_receipts.add(receipt.read_bytes() if receipt.is_file() else None, entry))
    _git(root, 'add', frozen.RECEIPT_FILE)


def _repin(root: Path, path: str, data: bytes) -> Row:
    """Change frozen *path* and re-pin it in freeze.toml (no receipt); the row the user must consent to."""
    (root / path).write_bytes(data)
    (root / frozen.FREEZE_FILE).write_text(_freeze_text(root), encoding='utf-8')
    _git(root, 'add', '.')
    return Row(path, None, _git(root, 'hash-object', path))


@pytest.fixture(autouse=True)
def issuer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(frozen, 'issuer_key', _ISSUER.public_key)


@pytest.fixture(autouse=True)
def judged_as_on_the_trunk(monkeypatch: pytest.MonkeyPatch) -> None:
    """The hooks' judgment itself, as the trunk meets it; off it they only warn (D82, test_dev_frozen_promotion)."""
    monkeypatch.setattr(frozen, '_deferred_to', lambda _root: None)


@pytest.fixture
def repo(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Two frozen files and a rows-mode schema on ``main`` (also ``origin/main``), receipted whole-file by the user."""
    root = tmp_path_factory.mktemp('repo')
    _git(root, 'init', '-q', '-b', 'main')
    manifest = f'[project]\nname = "x"\n\n[tool.dev_lab.freeze]\nrepo = "{_REPO}"\n'
    (root / 'pyproject.toml').write_text(manifest, encoding='utf-8')
    (root / '.vscode').mkdir()
    (root / _SETTINGS).write_bytes(b'{"a": 1}\n')
    (root / _CFG).write_bytes(b'{"c": 1}\n')
    (root / _SCHEMA).mkdir()
    (root / _SCHEMA / 'case.toml').write_text(_RULED, encoding='utf-8')
    text = _freeze_text(root)
    (root / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    whole = {'freeze': text, 'credential': _credential(frozen.subject(_REPO, text.encode()))}
    (root / frozen.RECEIPT_FILE).write_bytes(_frozen_receipts.add(None, whole))
    _git(root, 'add', '.')
    _git(root, 'commit', '-qm', 'chore: freeze')
    _git(root, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    _git(root, 'switch', '-qc', f'pr/{_TASK}/integration')
    ledger = tmp_path_factory.mktemp('ledger')
    (ledger / _TASK).mkdir()
    (ledger / _TASK / 'TASK.md').write_text('---\nstatus: open\nauthority: user\n---\n', encoding='utf-8')
    (ledger / _TASK / 'JOURNAL.md').write_text(_JOURNAL, encoding='utf-8')
    monkeypatch.setattr('dev_lab.dev.taskledger.ledger', lambda: ledger)
    monkeypatch.setattr('dev_lab.dev.taskpublish.refresh', lambda _ledger: None)
    monkeypatch.setattr(_frozen_forum, 'trunk_of', lambda _root: 'main')
    monkeypatch.chdir(root)
    return root


def _said(argv: list[str]) -> str:
    """The refusal *argv* yields; ``''`` when it succeeds (what a success reports is not a refusal)."""
    out = io.BytesIO()
    code = frozen.main(argv, stdout=out)
    said = out.getvalue().decode('utf-8')
    assert code == 0 or said, 'a refusal names its cause'
    return said if code else ''


def _commit(root: Path, message: str) -> str:
    _git(root, 'commit', '-qm', message)
    return _git(root, 'rev-parse', 'HEAD')


# ---- the row set and its subject ------------------------------------------------------------------------------------


def test_the_subject_is_the_digest_of_the_row_set_in_any_order() -> None:
    a, b = Row('a', None, 'x' * 40), Row('s.toml', '[t]', None)
    assert _frozen_receipts.subject(_REPO, [a, b]) == _frozen_receipts.subject(_REPO, [b, a])
    assert _frozen_receipts.subject(_REPO, [a]) != _frozen_receipts.subject(_REPO, [a, b])
    assert _frozen_receipts.subject(_REPO, [a]).startswith(f'{_REPO} ')


def test_a_freeze_change_names_only_the_entries_that_moved() -> None:
    old = frozen.parse(f'[frozen]\n"a" = "{"1" * 40}"\n"b" = "{"2" * 40}"\n"{frozen.FREEZE_FILE}" = "self"\n')
    new = frozen.parse(f'[frozen]\n"a" = "{"3" * 40}"\n"b" = "{"2" * 40}"\n"c" = {{ mode = "rows" }}\n'
                       f'"{frozen.FREEZE_FILE}" = "self"\n')  # fmt: skip
    assert _frozen_receipts.freeze_changes(old, new) == {Row('a', None, '3' * 40), Row('c', None, 'rows')}


# ---- commit time: a receipt covers its rows only --------------------------------------------------------------------


def test_a_receipt_for_one_row_admits_that_row_and_names_the_other_uncovered(repo: Path) -> None:
    _git(repo, 'switch', '-qc', f'pr/{_TASK}/feature')  # no provisional deferral off the integration branch
    settings = _repin(repo, _SETTINGS, b'{"a": 2}\n')
    _receive(repo, {settings})
    assert _said(['commit']) == ''
    _repin(repo, _CFG, b'{"c": 2}\n')
    said = _said(['commit'])
    assert f'no receipt covers the changed frozen row {_CFG}' in said
    assert _SETTINGS not in said.split('Door:')[0]


def test_a_forged_or_foreign_receipt_covers_nothing(repo: Path) -> None:
    _git(repo, 'switch', '-qc', f'pr/{_TASK}/feature')
    settings = _repin(repo, _SETTINGS, b'{"a": 2}\n')
    other = Row(_SETTINGS, None, '0' * 40)
    entry = {'rows': [settings.as_json()], 'credential': _credential(_frozen_receipts.subject(_REPO, {other}))}
    (repo / frozen.RECEIPT_FILE).write_bytes(_frozen_receipts.add((repo / frozen.RECEIPT_FILE).read_bytes(), entry))
    _git(repo, 'add', frozen.RECEIPT_FILE)
    assert 'covers nothing' in _said(['commit'])


# ---- the door: request names its rows ------------------------------------------------------------------------------


def _draft(repo: Path, path: str, data: bytes) -> None:
    source = repo / '.git' / 'proposed'
    source.write_bytes(data)
    assert _said(['draft', path, '--from', str(source)]) == ''


def _request(repo: Path, *flags: str) -> dict[str, object]:
    assert _said(['request', *flags]) == ''
    newest = max((repo / 'output' / 'logs').rglob('freeze-*.json'), key=lambda p: p.stat().st_mtime_ns)
    return json.loads(newest.read_text(encoding='utf-8'))


def _grant(repo: Path, request: dict[str, object]) -> str:
    credential = repo / '.git' / 'granted.json'
    credential.write_text(json.dumps(_credential(str(request['subject']))), encoding='utf-8')
    return _said(['receipt', str(credential)])


def test_a_request_per_row_then_the_rest_settles_the_apply(repo: Path) -> None:
    _git(repo, 'switch', '-qc', 'work')  # no task's branch: there apply needs every receipt
    _draft(repo, _SETTINGS, b'{"a": 5}\n')
    _draft(repo, _CFG, b'{"c": 5}\n')
    one = _request(repo, '--row', _SETTINGS)
    assert one['action'] == frozen.ACTION
    assert _grant(repo, one) == ''
    said = _said(['apply'])
    assert f'no receipt covers the changed frozen row {_CFG}' in said
    assert f'row {_SETTINGS}' not in said
    rest = _request(repo)  # every changed row no receipt yet covers: cfg alone
    assert rest['subject'] != one['subject']
    assert _grant(repo, rest) == ''
    assert _said(['apply']) == ''
    assert (repo / _SETTINGS).read_bytes() == b'{"a": 5}\n'


def test_a_move_is_a_removal_and_a_new_file_under_one_receipt(repo: Path) -> None:
    """Measured 2026-12-29: 25 ruled moves waited, for no door drafted a frozen file's removal."""
    _git(repo, 'switch', '-qc', 'work')
    held = (repo / _CFG).read_bytes()
    assert _said(['draft', _CFG, '--remove']) == ''
    _draft(repo, f'moved/{_CFG}', held)
    assert f'no receipt covers the changed frozen row {_CFG} = (deleted)' in _said(['apply'])
    assert (repo / _CFG).is_file(), 'nothing goes before the receipt'
    assert _grant(repo, _request(repo)) == ''
    assert _said(['apply']) == ''
    assert not (repo / _CFG).exists()
    assert (repo / 'moved' / _CFG).read_bytes() == held
    rows = frozen.parse((repo / frozen.FREEZE_FILE).read_text(encoding='utf-8')).frozen
    assert _CFG not in rows
    assert f'moved/{_CFG}' in rows
    _git(repo, 'add', '-A', '.')
    assert _said(['commit']) == ''


def test_a_removal_inside_a_frozen_directory_repins_it_and_the_last_one_drops_its_row(repo: Path) -> None:
    tree = _git(repo, 'rev-parse', f'HEAD:{Path(_SETTINGS).parent.as_posix()}')
    text = _frozen_apply.set_row(_frozen_apply.set_row(frozen.FIRST_FREEZE, '.vscode', f'"{tree}"'), 'gone', None)
    two, row, oid = _frozen_pins.pin(repo, text, '.vscode/b.json', b'{}\n')
    assert (row, oid != tree) == ('.vscode', True)
    assert _frozen_pins.pin(repo, two, '.vscode/b.json', None)[2] == tree
    assert _frozen_pins.pin(repo, text, _SETTINGS, None)[1:] == ('.vscode', None)
    with pytest.raises(ValueError, match='holds no absent'):
        _frozen_pins.pin(repo, text, '.vscode/absent', None)
    with pytest.raises(ValueError, match='is not frozen'):
        _frozen_pins.pin(repo, text, 'free.txt', None)


def test_a_whole_file_request_approves_the_freeze_file_as_drafted(repo: Path) -> None:
    _draft(repo, _SETTINGS, b'{"a": 6}\n')
    request = _request(repo, '--whole-file')
    draft = frozen.drafted(repo)
    assert draft is not None
    drafted = draft['freeze'].encode('utf-8')
    assert request['subject'] == frozen.subject(_REPO, drafted)
    assert _grant(repo, request) == ''
    assert _said(['apply']) == ''


def test_one_request_holds_a_whole_file_row_beside_a_row_frozen_one(repo: Path) -> None:
    _draft(repo, _SETTINGS, b'{"a": 8}\n')
    (repo / _SCHEMA / 'case.toml').write_text(_RULED.replace('"b"]', '"b", "c"]'), encoding='utf-8')
    request = _request(repo)  # no --row: every changed row, of both kinds
    digest = str(request['subject']).rsplit(' ', 1)[1]
    approves = next((repo / 'output' / 'logs').rglob(f'frozen-approves-{digest}.json'))
    rows = json.loads(approves.read_text(encoding='utf-8'))['rows']
    assert [(r['path'], 'row' in r) for r in rows] == [(_SETTINGS, False), (f'{_SCHEMA}/case.toml', True)]


def test_the_whole_file_row_orders_before_a_row_of_the_same_path() -> None:
    whole, keyed = Row('s.toml', None, 'x'), Row('s.toml', '[t]', None)
    assert sorted({keyed, whole}) == [whole, keyed]
    assert _frozen_receipts.canonical([keyed, whole]) == _frozen_receipts.canonical([whole, keyed])


def test_draft_of_a_row_frozen_file_is_refused_naming_the_row_door(repo: Path) -> None:
    source = repo / '.git' / 'proposed'
    source.write_bytes(_RULED.encode())
    said = _said(['draft', f'{_SCHEMA}/case.toml', '--from', str(source)])
    assert 'frozen per row' in said
    assert f'request --row {_SCHEMA}/case.toml' in said


def test_a_receipt_for_no_request_is_refused(repo: Path) -> None:
    _draft(repo, _SETTINGS, b'{"a": 7}\n')
    assert 'no request' in _grant(repo, {'subject': f'{_REPO} {"0" * 64}'})


def test_an_old_whole_file_credential_converts_while_its_file_stands(repo: Path) -> None:
    legacy = repo / frozen.RECEIPT_FILE
    legacy.write_text(json.dumps(_credential(frozen.subject(_REPO, (repo / frozen.FREEZE_FILE).read_bytes()))))
    assert _said(['receipt', str(legacy)]) == ''
    entries = _frozen_receipts.entries_of(legacy.read_bytes())
    assert [set(e) for e in entries] == [{'freeze', 'credential'}]


# ---- promotion: every changed row past the trunk is covered, by any number of receipts ------------------------------


def test_several_small_receipts_settle_one_promotion_naming_only_what_is_uncovered(repo: Path) -> None:
    settings = _repin(repo, _SETTINGS, b'{"a": 2}\n')
    _commit(repo, f'feat: settings\n\nForum-Pass: {_TASK}/D700\n')
    cfg = _repin(repo, _CFG, b'{"c": 2}\n')
    sha = _commit(repo, f'feat: cfg\n\nForum-Pass: {_TASK}/D700\n')
    said = '\n'.join(_frozen_forum.unreceipted(repo, 'origin/main', sha))
    assert _SETTINGS in said
    assert _CFG in said
    _receive(repo, {settings})
    said = '\n'.join(_frozen_forum.unreceipted(repo, 'origin/main', _commit(repo, 'chore: receipt one')))
    assert _CFG in said
    assert _SETTINGS not in said
    _receive(repo, {cfg})
    assert _frozen_forum.unreceipted(repo, 'origin/main', _commit(repo, 'chore: receipt two')) == []


def test_a_rows_grant_is_settled_by_a_receipt_for_its_row(repo: Path) -> None:
    (repo / _SCHEMA / 'case.toml').write_text(_RULED.replace('"b"', '"z"'), encoding='utf-8')
    _git(repo, 'add', _SCHEMA)
    sha = _commit(repo, f'feat: row\n\nForum-Pass: {_TASK}/D700\n')
    assert 'not yet ratified' in '\n'.join(_frozen_forum.unreceipted(repo, 'origin/main', sha))
    request = _request(repo)
    assert _grant(repo, request) == ''
    _git(repo, 'add', frozen.RECEIPT_FILE)
    assert _frozen_forum.unreceipted(repo, 'origin/main', _commit(repo, 'chore: receipt')) == []


# ---- the door's own output is declared: dated consent records, found across dates (v1 c165012) ----------------------


def _family_layout() -> Layout:
    return Layout(rows=_with_family_rows(Path('layout.toml'), {'output': frozenset(), 'output/logs': frozenset()}))


def test_what_the_door_writes_passes_declared_layout(repo: Path) -> None:
    """A draft and a request sidecar land in the family's dated consent kind, so DECLARED-LAYOUT admits them."""
    from dev_lab.dev.layout import judge  # noqa: PLC0415

    _draft(repo, _SETTINGS, b'{"a": 9}\n')
    _request(repo)
    written = [p.relative_to(repo).as_posix() for p in (repo / 'output').rglob('*') if p.is_file()]
    assert any('frozen-draft' in w for w in written), written
    assert any('frozen-approves-' in w for w in written), written
    assert not (repo / 'output' / 'consent').exists()
    layout = _family_layout()
    assert {w: judge(w, layout) for w in written if judge(w, layout)} == {}


def test_a_receipt_finds_the_request_written_on_an_earlier_date(repo: Path) -> None:
    """Draft and request on one day, receipt and apply on a later one: the sidecar and draft are found by digest."""
    with pytest.MonkeyPatch.context() as earlier:
        earlier.setattr('dev_lab.dev.datedlog.date_parts', lambda: ('26', '01', '02'))
        _draft(repo, _SETTINGS, b'{"a": 9}\n')
        request = _request(repo)
    assert list((repo / 'output' / 'logs' / '26' / '01' / '02' / 'consent').glob('frozen-approves-*.json'))
    assert _grant(repo, request) == ''
    assert _said(['apply']) == ''
    assert (repo / _SETTINGS).read_bytes() == b'{"a": 9}\n'


# ---- FORMATS-MIGRATE-ONCE: a legacy whole-file receipt converts on the relock, and is refused by name elsewhere -----


def _legacy(repo: Path) -> Path:
    """The pre-#1775 receipt: one bare credential approving the committed freeze file, committed."""
    placed = repo / frozen.RECEIPT_FILE
    placed.write_text(json.dumps(_credential(frozen.subject(_REPO, (repo / frozen.FREEZE_FILE).read_bytes()))))
    _git(repo, 'add', frozen.RECEIPT_FILE)
    _git(repo, 'commit', '-qm', 'chore: the receipt as the old pin wrote it')
    return placed


def test_a_relock_across_the_format_change_converts_the_legacy_receipt_and_it_passes(repo: Path) -> None:
    from dev_lab.dev import famfiles  # noqa: PLC0415

    placed = _legacy(repo)
    ran: list[list[str]] = []

    def run(argv: list[str], root: Path) -> tuple[int, str]:  # the new pin's interpreter, in-process here
        ran.append(argv)
        if argv[1:3] == ['-m', 'dev_lab.dev.frozen']:
            assert root == repo
            return frozen.main(argv[3:], stdout=io.BytesIO()), ''
        return 0, ''

    famfiles.render_repo(repo, 'new-pin-python', run)
    assert ['new-pin-python', '-m', 'dev_lab.dev.frozen', 'receipt', frozen.RECEIPT_FILE] in ran
    assert [set(e) for e in _frozen_receipts.entries_of(placed.read_bytes())] == [{'freeze', 'credential'}]
    _git(repo, 'add', frozen.RECEIPT_FILE)
    assert _said(['commit']) == ''
    ran.clear()
    famfiles.render_repo(repo, 'new-pin-python', run)  # once: a converted receipt is left alone
    assert not [argv for argv in ran if argv[1:3] == ['-m', 'dev_lab.dev.frozen']]


def test_a_legacy_receipt_at_pre_commit_is_refused_naming_the_conversion_door(repo: Path) -> None:
    _legacy(repo)
    said = ' | '.join(frozen._problems(repo))  # the staged index pre-commit and the CI check judge, no grant
    assert f'dev_lab.dev.frozen receipt {frozen.RECEIPT_FILE}' in said
    assert 'no receipt covers' not in said
    assert said.count('FORMATS-MIGRATE-ONCE') == 1
    assert '\n' not in said


_PIN = f'{_SCHEMA}/pin.toml'


@pytest.fixture
def pinned(repo: Path) -> Path:
    """*repo* with one file pinned whole-file inside the row-frozen schema directory, on ``main``."""
    (repo / _PIN).write_text('[enum.Pin]  # RULED D91\nwords = ["p"]\n', encoding='utf-8')
    pin = _git(repo, 'hash-object', _PIN)
    text = _freeze_text(repo).replace(f'"{_SCHEMA}" =', f'"{_PIN}" = "{pin}"\n"{_SCHEMA}" =')
    (repo / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    whole = {'freeze': text, 'credential': _credential(frozen.subject(_REPO, text.encode()))}
    (repo / frozen.RECEIPT_FILE).write_bytes(_frozen_receipts.add(None, whole))
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-qm', 'chore: pin')
    _git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    return repo


def test_a_whole_file_pin_inside_a_row_frozen_directory_requests_receipts_and_applies(pinned: Path) -> None:
    new = b'[enum.Pin]  # RULED D91\nwords = ["p", "q"]\n'
    _draft(pinned, _PIN, new)
    request = _request(pinned, '--row', _PIN)
    assert _grant(pinned, request) == ''
    assert _said(['apply']) == ''
    assert (pinned / _PIN).read_bytes() == new


def test_canonical_bytes_of_rows_of_one_kind_are_unchanged() -> None:
    whole = [Row('a', None, 'x'), Row('b', None, None)]
    keyed = [Row('s.toml', '[t]', 'y'), Row('s.toml', '[u]', None)]
    assert _frozen_receipts.canonical(whole) == '[{"path":"a","value":"x"},{"path":"b","value":null}]'
    assert _frozen_receipts.canonical(keyed) == (
        '[{"path":"s.toml","row":"[t]","value":"y"},{"path":"s.toml","row":"[u]","value":null}]'
    )


def test_a_whole_file_row_and_a_keyed_row_of_one_path_order_totally() -> None:
    rows = [Row('s/p.toml', '[t]', 'y'), Row('s/p.toml', None, 'x'), Row('s/p.toml', None, None)]
    assert _frozen_receipts.canonical(rows) == _frozen_receipts.canonical(reversed(rows))
    assert [r.row for r in sorted(rows)] == [None, None, '[t]']


def test_a_row_request_over_only_added_rows_says_they_need_none_and_names_what_commit_requires(repo: Path) -> None:
    """A wall: a row request over only ADDED rows said nothing awaits consent, and not what commit needs.

    ``request --row`` over a change that only ADDS rows said only that nothing awaits consent,
    while ``frozen commit`` of the same change named other files. The refusal says an added row needs no consent
    and names what ``frozen commit`` requires. PLANTED CONTROL: with nothing else staged, it says commit admits it.
    """
    case = repo / _SCHEMA / 'case.toml'
    case.write_text(_RULED + '\n[enum.Other]\nwords = ["c"]\n', encoding='utf-8')
    _git(repo, 'add', '.')
    said = _said(['request', '--row', f'{_SCHEMA}/case.toml'])
    assert 'ADDED' in said
    assert 'frozen commit admits the staged index' in said
    _repin(repo, _CFG, b'{"c": 9}\n')
    said = _said(['request', '--row', f'{_SCHEMA}/case.toml'])
    assert 'ADDED' in said
    assert f'no receipt covers the changed frozen row {_CFG}' in said
    assert '--row' in said.split('frozen commit')[-1]


# ---- a request names exactly the working change (the integrator's wall, 2026-12-11) ---------------------------------


def test_rows_sort_when_one_path_holds_an_entry_and_a_row() -> None:
    """A file both pinned in [frozen] (row ``None``) and under a rows-mode entry sorts, never comparing None to str."""
    rows = {Row('s/case.toml', None, 'x' * 40), Row('s/case.toml', '[t]', None), Row('a', None, None)}
    assert [r.path for r in sorted(rows)] == ['a', 's/case.toml', 's/case.toml']
    assert _frozen_receipts.canonical(rows)


def test_a_request_skips_a_trunk_pin_no_receipt_covers(repo: Path) -> None:
    """A pin the trunk already holds is no change of this branch: the request names only the drafted change."""
    _repin(repo, _CFG, b'{"c": 9}\n')
    _commit(repo, 'chore: a trunk pin with no receipt of its own')
    _git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    _draft(repo, _SETTINGS, b'{"a": 9}\n')
    _request(repo)
    approves = json.loads(next((repo / 'output' / 'logs').rglob('frozen-approves-*.json')).read_text('utf-8'))
    assert [r['path'] for r in approves['rows']] == [_SETTINGS]


def test_a_new_request_supersedes_the_old_and_a_stale_grant_is_refused(repo: Path) -> None:
    _draft(repo, _SETTINGS, b'{"a": 8}\n')
    old = _request(repo)
    _draft(repo, _SETTINGS, b'{"a": 10}\n')
    new = _request(repo)
    assert old['subject'] != new['subject']
    logs = repo / 'output' / 'logs'
    assert len(list(logs.rglob('freeze-*.json'))) == 1
    assert len(list(logs.rglob('frozen-approves-*.json'))) == 1
    assert 'no request' in _grant(repo, old)
    assert _grant(repo, new) == ''


def test_a_grant_for_a_request_the_change_outgrew_is_refused(repo: Path) -> None:
    _draft(repo, _SETTINGS, b'{"a": 11}\n')
    request = _request(repo)
    _draft(repo, _SETTINGS, b'{"a": 12}\n')  # the change moved on; no new request yet
    said = _grant(repo, request)
    assert 'no longer' in said
    assert _SETTINGS in said
