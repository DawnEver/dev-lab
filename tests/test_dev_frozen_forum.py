"""PROVISIONAL GRANTS (user ruling v1-migration D656): a forum pass lets a frozen change land on pr/<task>/integration.

Planted both ways at each layer: the pre-commit row defers the receipt only on a task's integration branch; the
commit-msg row admits a missing receipt only under a ``Forum-Pass: <task>/D<n>`` trailer whose journal row is a
forum pass (or a user ruling); the always-on check admits it only while the grant sits off the trunk; and the
promotion gate (:func:`dev_lab.dev._frozen_forum.unreceipted`) names every grant still lacking the user's receipt,
with the batch door.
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

from dev_lab.dev import _frozen_forum, _frozen_receipts, frozen, walls
from dev_lab.dev.taskledger import LedgerUnresolvedError
from dev_lab.ops.consent.credential import params_hash, sign

_SETTINGS = '.vscode/settings.json'
_SCHEMA = 'schema'
_RULED = '[enum.Kind]  # RULED D90\nwords = ["a", "b"]\n'
_REPO = 'acme-repo'
_ISSUER = Ed25519PrivateKey.generate()
_TASK = 'v1-migration'
_JOURNAL = (
    '- 2026-12-08 D656 [standing]: (user, 2026-12-08) a forum pass lets a frozen change proceed\n'
    '- 2026-12-08 D700: (forum, the forum seat) pass: the settings change is sound\n'
    '- 2026-12-08 D701: agent proposal: rename the kind table\n'
)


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


def _credential(subject: str) -> bytes:
    issued = time.time() - 86400
    fields = {
        'id': str(uuid.uuid4()), 'action': frozen.ACTION, 'subject': subject, 'params': {},
        'params_hash': params_hash({}), 'scope': 'single', 'cap': None, 'plan': None, 'issued': issued,
        'expires': issued + 900, 'issuer': 'test',
    }  # fmt: skip
    return json.dumps(sign(fields, _ISSUER)).encode()


def _pin(root: Path, *, receipt: bool) -> None:
    """Freeze the settings file at its working bytes and the schema per row; a receipt for it when *receipt*."""
    _git(root, 'add', '.')
    oid = _git(root, 'hash-object', _SETTINGS)
    text = f'[frozen]\n"{_SETTINGS}" = "{oid}"\n"{_SCHEMA}" = {{ mode = "rows" }}\n"{frozen.FREEZE_FILE}" = "self"\n'
    (root / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    if receipt:
        (root / frozen.RECEIPT_FILE).write_bytes(_whole_file((root / frozen.FREEZE_FILE).read_bytes()))
    _git(root, 'add', '.')


def _whole_file(freeze: bytes) -> bytes:
    """The receipt file holding the user's whole-file approval of *freeze* (per-row receipts, PROPOSED)."""
    credential = json.loads(_credential(frozen.subject(_REPO, freeze)))
    return _frozen_receipts.add(None, {'freeze': freeze.decode('utf-8'), 'credential': credential})


@pytest.fixture(autouse=True)
def issuer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(frozen, 'issuer_key', _ISSUER.public_key)


#: The real D82 deferral, before the autouse fixture below replaces it.
_DEFERRED_TO = frozen._deferred_to


@pytest.fixture(autouse=True)
def judged_as_on_the_trunk(monkeypatch: pytest.MonkeyPatch) -> None:
    """The hooks' judgment itself, as the trunk meets it; off it they only warn (D82, test_dev_frozen_promotion)."""
    monkeypatch.setattr(frozen, '_deferred_to', lambda _root: None)


@pytest.fixture
def repo(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A receipted freeze on ``main`` (also ``origin/main``), checked out on ``pr/v1-migration/integration``."""
    root = tmp_path_factory.mktemp('repo')
    _git(root, 'init', '-q', '-b', 'main')
    manifest = f'[project]\nname = "x"\n\n[tool.dev_lab.freeze]\nrepo = "{_REPO}"\n'
    (root / 'pyproject.toml').write_text(manifest, encoding='utf-8')
    (root / '.vscode').mkdir()
    (root / _SETTINGS).write_bytes(b'{"a": 1}\n')
    (root / _SCHEMA).mkdir()
    (root / _SCHEMA / 'case.toml').write_text(_RULED, encoding='utf-8')
    _pin(root, receipt=True)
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


def _change_settings_provisionally(root: Path) -> None:
    """The seat's drafted change: new bytes, re-pinned in freeze.toml, no receipt for it yet."""
    (root / _SETTINGS).write_bytes(b'{"a": 2}\n')
    _pin(root, receipt=False)


def _said(argv: list[str]) -> str:
    out = io.BytesIO()
    code = frozen.main(argv, stdout=out)
    said = out.getvalue().decode('utf-8')
    assert (code == 1) == bool(said)
    return said


def _message(root: Path, message: str) -> str:
    (root / '.git' / 'MSG').write_text(message, encoding='utf-8')
    return _said(['commit-msg', str(root / '.git' / 'MSG')])


# ---- commit time ----------------------------------------------------------------------------------------------------


def test_pre_commit_defers_the_receipt_only_on_a_task_integration_branch(repo: Path) -> None:
    _change_settings_provisionally(repo)
    assert _said(['commit']) == ''
    _git(repo, 'switch', '-qc', 'pr/v1-migration/feature')
    said = _said(['commit'])
    assert f'{frozen.RECEIPT_FILE}' in said
    assert 'Forum-Pass' in said  # the refusal names the provisional door too
    assert walls.names_its_door(said)


def test_pre_commit_still_refuses_a_frozen_file_freeze_toml_does_not_pin(repo: Path) -> None:
    (repo / _SETTINGS).write_bytes(b'{"a": 3}\n')
    _git(repo, 'add', _SETTINGS)
    assert 'is frozen and its blob changed' in _said(['commit'])


def test_commit_msg_admits_a_missing_receipt_only_under_a_forum_pass(repo: Path) -> None:
    _change_settings_provisionally(repo)
    said = _message(repo, 'feat: change settings\n')
    assert f'no receipt covers the changed frozen row {_SETTINGS}' in said
    assert 'Forum-Pass: <task>/D<n>' in said
    assert walls.names_its_door(said)
    assert _message(repo, f'feat: change settings\n\nForum-Pass: {_TASK}/D700\n') == ''
    assert _message(repo, f'feat: change settings\n\nForum-Pass: {_TASK}/D656\n') == ''  # a user ruling outranks


def test_a_forum_pass_that_is_not_one_is_refused_naming_its_door(repo: Path) -> None:
    _change_settings_provisionally(repo)
    said = _message(repo, f'feat: x\n\nForum-Pass: {_TASK}/D701\n')
    assert 'D701' in said
    assert 'not a forum pass' in said
    assert 'task --task v1-migration decide "(forum) pass:' in said
    assert 'no decision D999' in _message(repo, f'feat: x\n\nForum-Pass: {_TASK}/D999\n')
    assert 'names no task' in _message(repo, 'feat: x\n\nForum-Pass: D700\n')


def test_a_forum_pass_off_a_task_integration_branch_grants_nothing(repo: Path) -> None:
    _change_settings_provisionally(repo)
    _git(repo, 'switch', '-qc', 'pr/v1-migration/feature')
    said = _message(repo, f'feat: x\n\nForum-Pass: {_TASK}/D700\n')
    assert 'pr/<task>/integration' in said
    assert f'no receipt covers the changed frozen row {_SETTINGS}' in said


def test_a_ruled_row_changes_under_a_forum_pass_on_the_integration_branch(repo: Path) -> None:
    (repo / _SCHEMA / 'case.toml').write_text(_RULED.replace('"b"', '"z"'), encoding='utf-8')
    _git(repo, 'add', _SCHEMA)
    assert 'schema/case.toml [enum.Kind]' in _message(repo, 'feat: row\n')
    assert _message(repo, f'feat: row\n\nForum-Pass: {_TASK}/D700\n') == ''


def test_apply_writes_a_draft_without_a_receipt_under_a_forum_pass(repo: Path) -> None:
    source = repo / '.git' / 'new-settings'
    source.write_bytes(b'{"a": 9}\n')
    assert frozen.main(['draft', _SETTINGS, '--from', str(source)], stdout=io.BytesIO()) == 0
    assert f'no receipt covers the changed frozen row {_SETTINGS}' in _said(['apply'])
    said = _said(['apply', '--forum-pass', f'{_TASK}/D701'])
    assert 'not a forum pass' in said
    assert _said(['apply', '--forum-pass', f'{_TASK}/D700']) == ''
    assert (repo / _SETTINGS).read_bytes() == b'{"a": 9}\n'


def test_a_forum_pass_commit_off_the_trunk_over_an_old_shape_receipt_only_warns(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v1 D82 follow-up: `apply --forum-pass` then a trailer commit, the repo's receipt an older credential shape."""
    monkeypatch.setattr(frozen, '_deferred_to', _DEFERRED_TO)
    old = json.loads((repo / frozen.RECEIPT_FILE).read_text(encoding='utf-8'))
    for entry in old['receipts']:
        del entry['credential']['params_hash']  # the older shape: no longer "exactly the fields"
    (repo / frozen.RECEIPT_FILE).write_text(json.dumps(old), encoding='utf-8')
    _git(repo, 'add', frozen.RECEIPT_FILE)
    _git(repo, 'commit', '-qm', 'chore: an old-shape receipt')
    source = repo / '.git' / 'new-settings'
    source.write_bytes(b'{"a": 9}\n')
    assert frozen.main(['draft', _SETTINGS, '--from', str(source)], stdout=io.BytesIO()) == 0
    assert frozen.main(['apply', '--forum-pass', f'{_TASK}/D700'], stdout=io.BytesIO()) == 0
    _git(repo, 'add', '.')
    (repo / '.git' / 'MSG').write_text(f'feat: x\n\nForum-Pass: {_TASK}/D700\n', encoding='utf-8')
    for argv in (['commit'], ['commit-msg', str(repo / '.git' / 'MSG')]):
        out = io.BytesIO()
        assert frozen.main(argv, stdout=out) == 0
        said = out.getvalue().decode('utf-8')
        assert not said or said.startswith('warning (USER-FROZEN-FILES, user ruling D82)')


# ---- the always-on check and the promotion gate ---------------------------------------------------------------------


def _land_provisionally(root: Path) -> str:
    _change_settings_provisionally(root)
    _git(root, 'commit', '-qm', f'feat: change settings\n\nForum-Pass: {_TASK}/D700\n')
    return _git(root, 'rev-parse', 'HEAD')


def test_the_family_check_admits_a_grant_only_while_it_is_off_the_trunk(repo: Path) -> None:
    _land_provisionally(repo)
    frozen.check(repo)
    _git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')  # the grant reached the trunk without a receipt
    with pytest.raises(AssertionError, match='no receipt covers the changed frozen row'):
        frozen.check(repo)


def test_promotion_names_every_unreceipted_grant_and_the_batch_door(repo: Path) -> None:
    sha = _land_provisionally(repo)
    found = _frozen_forum.unreceipted(repo, 'origin/main', sha)
    said = '\n'.join(found)
    assert f'no receipt covers the changed frozen row {_SETTINGS}' in said
    assert 'frozen request' in _frozen_forum.BATCH_DOOR
    assert 'ratify' in _frozen_forum.BATCH_DOOR
    freeze = (repo / frozen.FREEZE_FILE).read_bytes()  # the batch: one whole-file receipt, committed
    (repo / frozen.RECEIPT_FILE).write_bytes(_whole_file(freeze))
    _git(repo, 'add', frozen.RECEIPT_FILE)
    _git(repo, 'commit', '-qm', 'chore: the batch receipt')
    assert _frozen_forum.unreceipted(repo, 'origin/main', _git(repo, 'rev-parse', 'HEAD')) == []


def test_a_rows_grant_is_settled_only_by_the_users_ratification(repo: Path) -> None:
    (repo / _SCHEMA / 'case.toml').write_text(_RULED.replace('"b"', '"z"'), encoding='utf-8')
    _git(repo, 'add', _SCHEMA)
    _git(repo, 'commit', '-qm', f'feat: row\n\nForum-Pass: {_TASK}/D700\n')
    sha = _git(repo, 'rev-parse', 'HEAD')
    assert 'not yet ratified' in '\n'.join(_frozen_forum.unreceipted(repo, 'origin/main', sha))
    from dev_lab.dev import taskledger  # noqa: PLC0415 -- the fixture's patched ledger

    journal = taskledger.ledger() / _TASK / 'JOURNAL.md'
    journal.write_text(_JOURNAL.replace('D700: (forum, the forum seat)', 'D700: (user, ratified)'), encoding='utf-8')
    assert _frozen_forum.unreceipted(repo, 'origin/main', sha) == []


def test_a_host_without_the_ledger_reads_a_rows_grant_as_unratified_and_says_why(repo: Path) -> None:
    """Fail closed, never a crash: no verification account holds the ledger clone (measured 2026-12-22)."""

    def absent(_slug: str) -> str:
        msg = 'the task ledger is not a git clone'
        raise LedgerUnresolvedError(msg)

    (repo / _SCHEMA / 'case.toml').write_text(_RULED.replace('"b"', '"z"'), encoding='utf-8')
    _git(repo, 'add', _SCHEMA)
    _git(repo, 'commit', '-qm', f'feat: row\n\nForum-Pass: {_TASK}/D700\n')
    said = '\n'.join(_frozen_forum.unreceipted(repo, 'origin/main', _git(repo, 'rev-parse', 'HEAD'), journal=absent))
    assert 'not yet ratified' in said
    assert 'not a git clone' in said


def test_a_tree_with_no_grants_and_a_good_receipt_is_not_gated(repo: Path) -> None:
    assert _frozen_forum.unreceipted(repo, 'origin/main', _git(repo, 'rev-parse', 'HEAD')) == []


def test_apply_grants_on_the_integration_n_head_of_the_tasks_one_open_pr(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pr/<task>/integration's PR closed unmerged; integration-2 heads the task's one open PR (taskhead)."""
    _git(repo, 'switch', '-qc', f'pr/{_TASK}/integration-2')
    source = repo / '.git' / 'new-settings'
    source.write_bytes(b'{"a": 9}\n')
    assert frozen.main(['draft', _SETTINGS, '--from', str(source)], stdout=io.BytesIO()) == 0
    monkeypatch.setattr(_frozen_forum, 'forge_head', lambda _root, task: f'pr/{task}/integration-3')
    assert 'grants only on task' in _said(['apply', '--forum-pass', f'{_TASK}/D700'])  # PLANTED: not its open head
    monkeypatch.setattr(_frozen_forum, 'forge_head', lambda _root, task: f'pr/{task}/integration-2')
    assert _said(['apply', '--forum-pass', f'{_TASK}/D700']) == ''
    assert (repo / _SETTINGS).read_bytes() == b'{"a": 9}\n'


# ---- apply writes only the rows its draft names ----------------------------------------------------------------------


def _freeze(root: Path, pins: dict[str, str]) -> str:
    """Write and commit freeze.toml pinning *pins* beside the schema rows and itself; its text."""
    lines = ''.join(f'"{path}" = "{oid}"\n' for path, oid in pins.items())
    text = f'[frozen]\n{lines}"{_SCHEMA}" = {{ mode = "rows" }}\n"{frozen.FREEZE_FILE}" = "self"\n'
    (root / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    _git(root, 'add', '.')
    _git(root, 'commit', '-qm', 'chore: re-pin')
    return text


def _commit_file(root: Path, path: str, data: bytes) -> str:
    (root / path).write_bytes(data)
    _git(root, 'add', path)
    return _git(root, 'hash-object', path)


def _draft_settings(root: Path, data: bytes) -> None:
    source = root / '.git' / 'new-settings'
    source.write_bytes(data)
    assert frozen.main(['draft', _SETTINGS, '--from', str(source)], stdout=io.BytesIO()) == 0


def test_apply_re_pins_only_the_drafted_row_over_the_freeze_as_it_stands(repo: Path) -> None:
    settings = _git(repo, 'hash-object', _SETTINGS)
    _freeze(repo, {_SETTINGS: settings, 'pyproject.toml': _commit_file(repo, 'pyproject.toml', b'[x]\n')})
    _draft_settings(repo, b'{"a": 9}\n')  # the draft's snapshot pins pyproject.toml at [x] and knows no notes.txt
    manifest = f'[project]\nname = "x"\n\n[tool.dev_lab.freeze]\nrepo = "{_REPO}"\n'.encode()
    pins = {_SETTINGS: settings, 'pyproject.toml': _commit_file(repo, 'pyproject.toml', manifest)}
    pins['notes.txt'] = _commit_file(repo, 'notes.txt', b'n\n')
    before = _freeze(repo, pins)
    assert _said(['apply', '--forum-pass', f'{_TASK}/D700']) == ''
    new = _git(repo, 'hash-object', _SETTINGS)
    assert (repo / frozen.FREEZE_FILE).read_text(encoding='utf-8') == before.replace(settings, new)


def test_apply_refuses_a_drafted_row_that_moved_under_the_draft(repo: Path) -> None:
    _draft_settings(repo, b'{"a": 9}\n')
    _freeze(repo, {_SETTINGS: _commit_file(repo, _SETTINGS, b'{"a": 5}\n')})
    said = _said(['apply', '--forum-pass', f'{_TASK}/D700'])
    assert f'{_SETTINGS} moved under the draft' in said
    assert 'request' in said
    assert walls.names_its_door(said)
    assert (repo / _SETTINGS).read_bytes() == b'{"a": 5}\n'


def test_repair_restores_the_rows_an_apply_commit_dropped_or_clobbered(repo: Path) -> None:
    settings = _git(repo, 'hash-object', _SETTINGS)
    notes = _commit_file(repo, 'notes.txt', b'n\n')
    manifest = _git(repo, 'hash-object', 'pyproject.toml')
    before = _freeze(repo, {_SETTINGS: settings, 'pyproject.toml': manifest, 'notes.txt': notes})
    new = _commit_file(repo, _SETTINGS, b'{"a": 9}\n')
    _freeze(repo, {_SETTINGS: new, 'pyproject.toml': '0' * 40})  # the whole stale snapshot an apply once wrote
    out = io.BytesIO()
    assert frozen.main(['repair'], stdout=out) == 0
    said = out.getvalue().decode()
    assert 'restored notes.txt' in said
    assert 'restored pyproject.toml' in said
    text = (repo / frozen.FREEZE_FILE).read_text(encoding='utf-8')
    assert frozen.parse(text) == frozen.parse(before.replace(settings, new))


def test_repair_refuses_a_restored_pin_the_tree_no_longer_matches(repo: Path) -> None:
    settings = _git(repo, 'hash-object', _SETTINGS)
    _freeze(repo, {_SETTINGS: settings, 'notes.txt': _commit_file(repo, 'notes.txt', b'n\n')})
    _commit_file(repo, 'notes.txt', b'moved\n')
    _git(repo, 'commit', '-qm', 'docs: notes moved')
    _freeze(repo, {_SETTINGS: _commit_file(repo, _SETTINGS, b'{"a": 9}\n')})
    said = _said(['repair'])
    assert 'notes.txt: the tree holds' in said
    assert walls.names_its_door(said)
