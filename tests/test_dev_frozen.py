"""USER-FROZEN-FILES: the three layers over one judgment, each with its planted controls.

Every layer is shown saying NO on a planted violation -- a frozen file modified or deleted (blob id moved), a file
changed inside a frozen directory (tree id moved), a missing, forged, foreign-digest or foreign-action receipt -- and
YES on the user's consented change, so a green is a measurement. The issuer is a test key: the check reads its public
half where it reads the declared one.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from dev_lab.dev import (
    _frozen_forum,
    _frozen_pins,
    _frozen_receipts,
    _frozen_since,
    _frozen_unreceipted,
    codeplace,
    frozen,
    indextree,
    mergeresolution,
    walls,
)
from dev_lab.dev._deny_frozen_row import USER_FROZEN_FILES
from dev_lab.dev.famtests import alwayson
from dev_lab.ops.consent.actions import ACTIONS
from dev_lab.ops.consent.credential import params_hash, sign

_SETTINGS = '.vscode/settings.json'
_DOCS = 'docs/guide'
_BYTES = b'{"editor.rulers": [120]}\n'
_REPO = 'acme-repo'
_ISSUER = Ed25519PrivateKey.generate()


def _credential(subject: str, *, key: Ed25519PrivateKey = _ISSUER, action: str = frozen.ACTION) -> bytes:
    """A credential as the issuer signs one (:func:`dev_lab.ops.consent.credential.sign`), issued a day ago."""
    issued = time.time() - 86400
    fields = {
        'id': str(uuid.uuid4()), 'action': action, 'subject': subject, 'params': {}, 'params_hash': params_hash({}),
        'scope': 'single', 'cap': None, 'plan': None, 'issued': issued, 'expires': issued + 900, 'issuer': 'test',
    }  # fmt: skip
    return json.dumps(sign(fields, key)).encode()


def _whole_file(freeze: bytes, **kwargs: object) -> bytes:
    """The receipt file holding the user's whole-file approval of *freeze* (per-row receipts, PROPOSED)."""
    credential = json.loads(_credential(frozen.subject(_REPO, freeze), **kwargs))  # type: ignore[arg-type]
    return _frozen_receipts.add(None, {'freeze': freeze.decode('utf-8'), 'credential': credential})


def _git(root: Path, *args: str) -> None:
    subprocess.run(['git', *args], cwd=root, check=True, capture_output=True)  # noqa: S607


def _freeze(root: Path, **kwargs: object) -> None:
    """Freeze the settings file and the docs directory at their staged ids, with the user's receipt; stage it all."""
    _git(root, 'add', '.')
    rows = {path: frozen.index_object(root, path)[1] for path in (_SETTINGS, _DOCS)}  # type: ignore[index]
    lines = [f'"{path}" = "{oid}"' for path, oid in rows.items()]
    text = '[frozen]\n' + '\n'.join([*lines, f'"{frozen.FREEZE_FILE}" = "{frozen.SELF}"']) + '\n'
    (root / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    (root / frozen.RECEIPT_FILE).write_bytes(_whole_file((root / frozen.FREEZE_FILE).read_bytes(), **kwargs))
    _git(root, 'add', '.')


@pytest.fixture(autouse=True)
def issuer(monkeypatch: pytest.MonkeyPatch) -> None:
    """The declared issuer key is the test issuer's public half."""
    monkeypatch.setattr(frozen, 'issuer_key', _ISSUER.public_key)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repo opting in, freezing a file and a directory, with the user's receipt; everything staged."""
    _git(tmp_path, 'init', '-q')
    manifest = f'[project]\nname = "x"\n\n[tool.dev_lab.freeze]\nrepo = "{_REPO}"\n'
    (tmp_path / 'pyproject.toml').write_text(manifest, encoding='utf-8')
    (tmp_path / '.vscode').mkdir()
    (tmp_path / _SETTINGS).write_bytes(_BYTES)
    (tmp_path / _DOCS).mkdir(parents=True)
    (tmp_path / _DOCS / 'a.md').write_text('# A\n', encoding='utf-8')
    _freeze(tmp_path)
    return tmp_path


def _commit_refusal(root: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.chdir(root)
    out = io.BytesIO()
    code = frozen.main(['commit'], stdout=out)
    said = out.getvalue().decode('utf-8')
    assert (code == 1) == bool(said)
    return said


def _change_settings(root: Path) -> None:
    (root / _SETTINGS).write_bytes(b'{}\n')
    _git(root, 'add', _SETTINGS)


# ---- the judgment --------------------------------------------------------------------------------------------------


def test_parse_refuses_a_freeze_file_that_does_not_freeze_itself() -> None:
    with pytest.raises(ValueError, match='must freeze itself'):
        frozen.parse('[frozen]\n')


def test_parse_refuses_a_frozen_row_without_an_object_id() -> None:
    with pytest.raises(ValueError, match='git object id'):
        frozen.parse(f'[frozen]\n"a" = "abc"\n"{frozen.FREEZE_FILE}" = "self"\n')


def test_parse_accepts_a_real_freeze_with_self_rows_mode_and_object_ids() -> None:
    """A consumer repo's real freeze.toml shape: ``self``, a rows-mode path and object ids all parse."""
    oid = 'bb860d1a03127353b8cad851de76393da212bef8'
    text = f'[frozen]\n"{frozen.FREEZE_FILE}" = "self"\n"cfg" = "{oid}"\n"src/schema" = {{ mode = "rows" }}   # D401\n'
    found = frozen.parse(text)
    assert found.frozen == {frozen.FREEZE_FILE: 'self', 'cfg': oid}
    assert found.rows == frozenset({'src/schema'})


def test_a_bad_row_is_named_with_its_value_and_door() -> None:
    with pytest.raises(ValueError, match=r'"a" = "abc".*door: set each to `git rev-parse :<path>`'):
        frozen.parse(f'[frozen]\n"a" = "abc"\n"{frozen.FREEZE_FILE}" = "self"\n')


def test_self_on_another_path_is_refused_by_name() -> None:
    with pytest.raises(ValueError, match=r"\['CLAUDE\.md'\] = \"self\": only"):
        frozen.parse(f'[frozen]\n"CLAUDE.md" = "self"\n"{frozen.FREEZE_FILE}" = "self"\n')


def test_parse_refuses_a_retired_inventory() -> None:
    with pytest.raises(ValueError, match='only \\[frozen\\]'):
        frozen.parse(f'tracked = []\n[frozen]\n"{frozen.FREEZE_FILE}" = "self"\n')


def test_the_action_is_registered_where_consent_actions_are() -> None:
    row = ACTIONS[frozen.ACTION]
    assert (row.scope, row.params) == ('single', {})


# ---- layer 2: the pre-commit row, on the INDEX ----------------------------------------------------------------------


def test_commit_admits_the_consented_tree(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _commit_refusal(repo, monkeypatch) == ''


def test_commit_refuses_a_modified_frozen_file(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _change_settings(repo)
    said = _commit_refusal(repo, monkeypatch)
    assert f'{_SETTINGS} is frozen and its blob changed' in said
    assert 'Only the USER approves' in said
    assert '-m dev_lab.dev.frozen request' in said  # the door
    assert walls.names_its_door(said)


def test_commit_refuses_a_deleted_frozen_file(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _git(repo, 'rm', '-q', '-f', _SETTINGS)
    assert f'{_SETTINGS} is frozen and was deleted' in _commit_refusal(repo, monkeypatch)


def test_a_failed_inspection_of_a_present_directory_is_not_a_deletion(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Consumer #2048: ``git write-tree --prefix`` failing on a present, unchanged directory read as "deleted".

    PLANTED: write-tree exits nonzero while the directory's files are staged. CONTROL: a removed file is deleted.
    """
    real = indextree.run

    def failing(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        """Only the scratch-index ``write-tree`` (and a ``rev-parse``) reaches ``run``: it fails."""
        return subprocess.CompletedProcess(argv, 128, b'', b'fatal: unable to write tree')

    monkeypatch.setattr(indextree, 'run', failing)
    freeze = frozen.parse((repo / frozen.FREEZE_FILE).read_text(encoding='utf-8'))
    said = frozen.judge(freeze, lambda path: frozen.index_object(repo, path))
    assert any(f'{_DOCS} is frozen and could not be inspected' in line and 'exited 128' in line for line in said)
    assert not any(f'{_DOCS} is frozen and was deleted' in line for line in said)
    monkeypatch.setattr(indextree, 'run', real)
    _git(repo, 'rm', '-q', '-f', _SETTINGS)
    assert f'{_SETTINGS} is frozen and was deleted' in _commit_refusal(repo, monkeypatch)


def test_commit_refuses_a_changed_file_inside_a_frozen_directory(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / _DOCS / 'a.md').write_text('# A, edited\n', encoding='utf-8')
    _git(repo, 'add', '.')
    assert f'{_DOCS} is frozen and its tree changed' in _commit_refusal(repo, monkeypatch)


def test_commit_refuses_a_new_file_inside_a_frozen_directory(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / _DOCS / 'b.md').write_text('# B\n', encoding='utf-8')
    _git(repo, 'add', '.')
    assert f'{_DOCS} is frozen and its tree changed' in _commit_refusal(repo, monkeypatch)


def test_commit_admits_a_change_the_user_consented_to(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _change_settings(repo)
    _freeze(repo)  # re-frozen at the new blob, with a receipt for the new freeze file
    assert _commit_refusal(repo, monkeypatch) == ''


def test_commit_refuses_a_redraft_without_a_receipt(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _change_settings(repo)
    _freeze(repo)
    _git(repo, 'rm', '-q', '--cached', frozen.RECEIPT_FILE)
    assert f'{frozen.RECEIPT_FILE} is missing' in _commit_refusal(repo, monkeypatch)


def test_commit_refuses_a_receipt_for_another_digest(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old = (repo / frozen.RECEIPT_FILE).read_bytes()
    _change_settings(repo)
    _freeze(repo)
    (repo / frozen.RECEIPT_FILE).write_bytes(old)  # the user approved the OLD freeze file
    _git(repo, 'add', '.')
    assert f'no receipt covers the changed frozen row {_SETTINGS}' in _commit_refusal(repo, monkeypatch)


def test_commit_refuses_a_forged_receipt(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _change_settings(repo)
    _freeze(repo, key=Ed25519PrivateKey.generate())  # the agent's own key, not the issuer's
    assert 'does not verify' in _commit_refusal(repo, monkeypatch)


def test_commit_refuses_a_receipt_for_another_action(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _freeze(repo, action='desktop.open')
    assert 'approves desktop.open' in _commit_refusal(repo, monkeypatch)


def test_commit_refuses_when_no_issuer_key_is_declared(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(frozen, 'issuer_key', lambda: None)
    assert 'no consent issuer key is declared' in _commit_refusal(repo, monkeypatch)


def test_commit_judges_the_staged_bytes_not_the_working_tree(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / _SETTINGS).write_bytes(b'{}\n')  # unstaged: the commit would not carry it
    assert _commit_refusal(repo, monkeypatch) == ''


def test_a_repo_that_does_not_declare_is_never_judged(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / 'pyproject.toml').write_text('[project]\nname = "x"\n', encoding='utf-8')
    _change_settings(repo)
    _git(repo, 'add', '.')
    assert _commit_refusal(repo, monkeypatch) == ''


# ---- the door: request and receipt ----------------------------------------------------------------------------------


def test_request_writes_the_consent_request_for_the_draft(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(repo)
    out = io.BytesIO()
    assert frozen.main(['request'], stdout=io.BytesIO()) == 1  # every changed row is already receipted
    assert frozen.main(['request', '--whole-file'], stdout=out) == 0
    written = next((repo / 'output').rglob('freeze-*.json'))
    request = json.loads(written.read_text(encoding='utf-8'))
    assert request == {
        'action': frozen.ACTION,
        'subject': frozen.subject(_REPO, (repo / frozen.FREEZE_FILE).read_bytes()),
        'params': {},
    }
    assert '-m dev_lab.ops.consent grant' in out.getvalue().decode()


@pytest.mark.parametrize('stage', [False, True])
def test_request_refuses_a_draft_whose_blob_does_not_match_the_tree(
    repo: Path, monkeypatch: pytest.MonkeyPatch, *, stage: bool
) -> None:
    """The frozen file edited, freeze.toml not yet updated: a receipt would approve the unchanged file."""
    monkeypatch.chdir(repo)
    (repo / _SETTINGS).write_bytes(b'{"editor.rulers": [100]}\n')
    if stage:
        _git(repo, 'add', _SETTINGS)
    out = io.BytesIO()
    assert frozen.main(['request'], stdout=out) == 1
    said = out.getvalue().decode()
    assert _SETTINGS in said, said
    assert f'git hash-object {_SETTINGS}' in said, said
    assert not (repo / 'output').exists(), 'no request is written'


def test_receipt_places_only_a_credential_for_the_draft(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(repo)
    stale = repo / 'stale.json'
    stale.write_bytes(_credential(frozen.subject(_REPO, b'another draft')))
    assert frozen.main(['receipt', str(stale)], stdout=io.BytesIO()) == 1  # the control: another approval
    good = repo / 'good.json'
    good.write_bytes(_credential(frozen.subject(_REPO, (repo / frozen.FREEZE_FILE).read_bytes())))
    assert frozen.main(['receipt', str(good)], stdout=io.BytesIO()) == 0
    entries = _frozen_receipts.entries_of((repo / frozen.RECEIPT_FILE).read_bytes())
    assert json.loads(good.read_bytes()) in [entry['credential'] for entry in entries]


# ---- layer 3: the always-on family check ----------------------------------------------------------------------------


def test_family_check_reds_on_each_planted_violation(repo: Path) -> None:
    frozen.check(repo)  # the control: the consented tree passes
    _change_settings(repo)
    (repo / _DOCS / 'a.md').write_text('# A, edited\n', encoding='utf-8')
    _git(repo, 'add', '.')
    with pytest.raises(AssertionError) as caught:
        frozen.check(repo)
    assert 'its blob changed' in str(caught.value)
    assert 'its tree changed' in str(caught.value)


def test_family_check_reds_on_a_forged_receipt(repo: Path) -> None:
    _freeze(repo, key=Ed25519PrivateKey.generate())
    with pytest.raises(AssertionError, match='does not verify'):
        frozen.check(repo)


def test_family_check_is_wired_where_the_repo_declares(repo: Path) -> None:
    assert alwayson._applicable(repo).get(frozen.RULE_ID) is frozen.check
    (repo / 'pyproject.toml').write_text('[project]\nname = "x"\n\n[tool.dev_lab]\n', encoding='utf-8')
    assert frozen.RULE_ID not in alwayson._applicable(repo)  # the control: a member that does not declare


# ---- layer 1: the agent hooks ---------------------------------------------------------------------------------------


def test_write_hook_refuses_frozen_paths_but_admits_the_draft(repo: Path) -> None:
    assert frozen.RULE_ID in (frozen.refuse_write(repo / _SETTINGS) or '')
    assert 'inside frozen docs/guide' in (frozen.refuse_write(repo / _DOCS / 'new.md') or '')
    assert frozen.refuse_write(repo / frozen.FREEZE_FILE) is None  # the agent drafts; the receipt approves
    assert frozen.refuse_write(repo / 'docs' / 'guided.md') is None  # a sibling sharing the prefix is not inside
    assert frozen.refuse_write(repo / 'pyproject.toml') is None


def test_codeplace_hook_denies_an_edit_of_a_frozen_file(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    emitted: list[str] = []
    monkeypatch.setattr(codeplace, 'emit', emitted.append)
    monkeypatch.setattr(codeplace, 'refuse_outside_tree', lambda _path: None)  # the temp repo is outside every tree
    payload = {'tool_name': 'Edit', 'tool_input': {'file_path': str(repo / _SETTINGS)}, 'cwd': str(repo)}
    codeplace.main([], stdin=io.StringIO(json.dumps(payload)))
    assert any('"deny"' in line and frozen.RULE_ID in line for line in emitted)


@pytest.mark.parametrize(
    ('command', 'refused'),
    [
        (f'echo x > {_SETTINGS}', True),
        (f'echo x >> {_SETTINGS}', True),
        (f'echo x > {_DOCS}/b.md', True),
        (f'rm {_SETTINGS}', True),
        (f'git rm {_SETTINGS}', True),
        (f'sed -i "s/a/b/" {_SETTINGS}', True),
        (f'cp other.json {_SETTINGS}', True),
        (f'Set-Content -Path {_SETTINGS} -Value x', True),
        (f'cat {_SETTINGS} > copy.json', False),
        (f'cp {_SETTINGS} copy.json', False),
        (f'cat {_SETTINGS} 2>&1', False),
        ('echo x > pyproject.toml', False),
    ],
)
def test_shell_judge_refuses_writes_onto_frozen_paths(repo: Path, command: str, *, refused: bool) -> None:
    payload = {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(repo)}
    out = io.BytesIO()
    code = frozen.main(['--admit'], stdin=io.BytesIO(json.dumps(payload).encode()), stdout=out)
    assert (code == 1) is refused, out.getvalue()


def test_deny_row_asks_the_judge() -> None:
    assert USER_FROZEN_FILES['asks'] == 'dev_lab.dev.frozen'
    assert USER_FROZEN_FILES['id'] == frozen.RULE_ID


def _admit(command: str, cwd: Path) -> int:
    payload = {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(cwd)}
    return frozen.main(['--admit'], stdin=io.BytesIO(json.dumps(payload).encode()), stdout=io.BytesIO())


def _plain_checkout(root: Path) -> Path:
    """A checkout that freezes nothing, holding the same settings file."""
    root.mkdir(parents=True)
    _git(root, 'init', '-q')
    (root / '.vscode').mkdir()
    (root / _SETTINGS).write_bytes(_BYTES)
    return root


@pytest.mark.parametrize(
    'shape',
    [
        'cd {tree} && rm {path}',
        "timeout 50m bash -c 'cd {tree} && rm {path}'",
        'cd {tree}; echo x > {path}',
    ],
)
def test_shell_judge_reads_the_freeze_of_the_tree_the_line_targets(repo: Path, tmp_path: Path, shape: str) -> None:
    """#1199: the frozen set is the TARGET tree's, reached through a leading ``cd`` (inside ``bash -c`` too).

    PLANTED CONTROL both ways: from the frozen session checkout into an unfrozen tree admits; from an unfrozen
    session checkout into the frozen tree refuses.
    """
    other = _plain_checkout(tmp_path / 'other')
    assert _admit(shape.format(tree=other.as_posix(), path=_SETTINGS), repo) == 0
    assert _admit(shape.format(tree=repo.as_posix(), path=_SETTINGS), other) == 1


def test_shell_judge_reads_the_freeze_of_the_repo_owning_an_absolute_path(repo: Path) -> None:
    """#1199: a path in another checkout (a worktree nested under the session's) is judged by that checkout."""
    nested = _plain_checkout(repo / '.claude' / 'worktrees' / 'x')
    assert _admit(f'rm {(nested / _SETTINGS).as_posix()}', repo) == 0
    assert _admit(f'rm {(repo / _SETTINGS).as_posix()}', nested) == 1


def test_a_path_is_judged_only_by_the_freeze_of_the_repo_holding_it(
    repo: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """A session in A (freezing the file) edited B's same-named file (no freeze in B): A's freeze refused it.

    The line's `cd B` moved the write into B: a relative target resolves against the dir its segment runs in, and a
    repo with no freeze.toml has no frozen files. PLANTED CONTROL: the same edit landing in A is refused.
    """
    other = tmp_path_factory.mktemp('other')
    _git(other, 'init', '-q')
    (other / '.vscode').mkdir()
    (other / _SETTINGS).write_bytes(_BYTES)
    edit = f'sed -i "s/a/b/" {_SETTINGS}'
    assert _admit(f'cd {other.as_posix()} && {edit}', repo) == 0
    assert _admit(f'cd "{other.as_posix()}"; {edit}', repo) == 0
    assert _admit(f'{edit.replace(_SETTINGS, (other / _SETTINGS).as_posix())}', repo) == 0
    assert _admit(edit, other) == 0
    assert _admit(edit, repo) == 1
    assert _admit(f'cd {repo.as_posix()} && {edit}', other) == 1
    assert _admit(f'cd {other.as_posix()} && cd {repo.as_posix()} && {edit}', repo) == 1


# ---- per-row freezing (v1-migration D401): a rows-mode directory, judged row by row against the user's rulings ----

_SCHEMA = 'schema'
_RULED = '[enum.Kind]  # RULED D90\nwords = ["a", "b"]\n'
_JOURNAL = (
    "- 2026-12-01 D401: (user) the frozen schema moves to per-row freezing by each row's own ruling status\n"
    '- 2026-12-01 D402: agent proposal: rename the kind table\n'
)


@pytest.fixture
def rows_repo(repo: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """*repo* with ``schema`` frozen per row, committed on a task branch whose ledger journals D401 (user), D402."""
    (repo / _SCHEMA).mkdir()
    (repo / _SCHEMA / 'case.toml').write_text(_RULED, encoding='utf-8')
    _git(repo, 'add', '.')
    text = (repo / frozen.FREEZE_FILE).read_text(encoding='utf-8') + f'"{_SCHEMA}" = {{ mode = "rows" }}\n'
    (repo / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    (repo / frozen.RECEIPT_FILE).write_bytes(_whole_file((repo / frozen.FREEZE_FILE).read_bytes()))
    _git(repo, 'add', '.')
    _git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'chore: freeze')
    _git(repo, 'switch', '-qc', 'pr/v1-migration/rows')
    ledger = tmp_path_factory.mktemp('ledger')
    (ledger / 'v1-migration').mkdir()
    (ledger / 'v1-migration' / 'TASK.md').write_text('---\nstatus: open\nauthority: user\n---\n', encoding='utf-8')
    (ledger / 'v1-migration' / 'JOURNAL.md').write_text(_JOURNAL, encoding='utf-8')
    monkeypatch.setattr('dev_lab.dev.taskledger.ledger', lambda: ledger)
    monkeypatch.chdir(repo)
    return repo


def _message_refusal(root: Path, message: str) -> str:
    (root / 'MSG').write_text(message, encoding='utf-8')
    out = io.BytesIO()
    code = frozen.main(['commit-msg', str(root / 'MSG')], stdout=out)
    said = out.getvalue().decode('utf-8')
    assert (code == 1) == bool(said)
    return said


def _stage_schema(root: Path, text: str) -> None:
    (root / _SCHEMA / 'case.toml').write_text(text, encoding='utf-8')
    _git(root, 'add', _SCHEMA)


def test_rows_mode_parses_and_is_not_a_whole_tree_freeze(rows_repo: Path) -> None:
    freeze = frozen.parse((rows_repo / frozen.FREEZE_FILE).read_text(encoding='utf-8'))
    assert freeze.rows == frozenset({_SCHEMA})
    assert _SCHEMA not in frozen.frozen_paths(rows_repo)
    assert frozen.refuse_write(rows_repo / _SCHEMA / 'case.toml') is None


def test_a_proposed_row_added_passes(rows_repo: Path) -> None:
    _stage_schema(rows_repo, _RULED + '\n[enum.Other]  # PROPOSED\nwords = ["c"]\n')
    assert _message_refusal(rows_repo, 'feat: add a proposed row\n') == ''
    assert _commit_refusal(rows_repo, pytest.MonkeyPatch()) == ''
    frozen.check(rows_repo)


def test_a_ruled_row_changed_without_a_citation_is_refused_naming_it(rows_repo: Path) -> None:
    _stage_schema(rows_repo, _RULED.replace('"b"', '"z"'))
    said = _message_refusal(rows_repo, 'feat: change a ruled row\n')
    assert 'schema/case.toml [enum.Kind]' in said
    assert 'RULED D90' in said
    assert 'User-Ruling: D' in said
    assert walls.names_its_door(said)
    with pytest.raises(AssertionError, match=r'\[enum\.Kind\]'):
        frozen.check(rows_repo)


def test_a_ruled_row_deleted_without_a_citation_is_refused(rows_repo: Path) -> None:
    _stage_schema(rows_repo, '')
    assert 'schema/case.toml [enum.Kind]' in _message_refusal(rows_repo, 'feat: drop it\n')


def test_a_ruled_row_changed_under_a_user_ruling_passes(rows_repo: Path) -> None:
    _stage_schema(rows_repo, _RULED.replace('"b"', '"z"'))
    assert _message_refusal(rows_repo, 'feat: change a ruled row\n\nUser-Ruling: D401\n') == ''
    assert _message_refusal(rows_repo, 'feat: change a ruled row\n\nUser-Ruling: v1-migration/D401\n') == ''


def test_promotion_to_ruled_without_a_citation_is_refused(rows_repo: Path) -> None:
    _stage_schema(rows_repo, _RULED + '\n[enum.Other]\ndecided_by = "D401"\nwords = ["c"]\n')
    assert 'schema/case.toml [enum.Other]' in _message_refusal(rows_repo, 'feat: promote\n')
    assert _message_refusal(rows_repo, 'feat: promote\n\nUser-Ruling: D401\n') == ''


def test_citing_a_journal_row_that_is_not_a_user_ruling_is_refused(rows_repo: Path) -> None:
    _stage_schema(rows_repo, _RULED.replace('"b"', '"z"'))
    said = _message_refusal(rows_repo, 'feat: change a ruled row\n\nUser-Ruling: D402\n')
    assert 'D402' in said
    assert 'not a user ruling' in said
    assert 'no decision D999' in _message_refusal(rows_repo, 'feat: x\n\nUser-Ruling: D999\n')


def test_a_rows_path_that_does_not_parse_is_refused_at_pre_commit(rows_repo: Path) -> None:
    _stage_schema(rows_repo, '[enum.Kind\n')
    assert 'schema/case.toml' in _commit_refusal(rows_repo, pytest.MonkeyPatch())


def test_a_whole_file_entry_behaves_as_before_beside_rows(rows_repo: Path) -> None:
    _change_settings(rows_repo)
    assert 'its blob changed' in _commit_refusal(rows_repo, pytest.MonkeyPatch())


def test_a_freeze_file_in_a_newer_format_names_the_rebootstrap_door(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A consumer (#1): a venv older than its freeze.toml format died on parse inside ``git merge``, naming no door."""
    text = (repo / frozen.FREEZE_FILE).read_text(encoding='utf-8') + '"docs" = { mode = "a-later-format" }\n'
    (repo / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    _git(repo, 'add', frozen.FREEZE_FILE)
    said = _commit_refusal(repo, monkeypatch)
    assert 'dev_lab.dev.dep --bootstrap' in said
    assert frozen.UNREADABLE in said


NL = chr(10)
_PROMOTED = _RULED + '\n[enum.Other]  # RULED D401\nwords = ["c"]\n'


def _commit(root: Path, message: str) -> None:
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', message)


@pytest.fixture
def stale_branch(rows_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A branch cut before integration (``integ``, mirrored at ``origin/integ``) landed a RULED promotion."""
    monkeypatch.setattr('dev_lab.dev.checkoutfollow.integration', lambda _root: 'integ')
    _git(rows_repo, 'switch', '-qc', 'integ')
    _stage_schema(rows_repo, _PROMOTED)
    _commit(rows_repo, 'feat: promote\n\nUser-Ruling: D401')
    _git(rows_repo, 'update-ref', 'refs/remotes/origin/integ', 'integ')
    _git(rows_repo, 'switch', '-q', 'pr/v1-migration/rows')
    (rows_repo / 'other.txt').write_text('branch work\n', encoding='utf-8')
    _git(rows_repo, 'add', 'other.txt')
    _commit(rows_repo, 'feat: branch work')
    return rows_repo


def test_merging_integrations_landed_promotion_into_a_stale_branch_passes(stale_branch: Path) -> None:
    _git(stale_branch, 'merge', '-q', '--no-commit', '--no-ff', 'origin/integ')
    assert _message_refusal(stale_branch, "Merge branch 'main' into pr/v1-migration/rows\n") == ''


def test_a_merge_whose_branch_itself_flips_a_ruled_row_is_still_refused(stale_branch: Path) -> None:
    """PLANTED CONTROL: the branch's own change to a RULED row is judged against the integration parent."""
    _git(stale_branch, 'merge', '-q', '--no-commit', '--no-ff', 'origin/integ')
    _stage_schema(stale_branch, _PROMOTED.replace('"b"', '"z"'))
    assert 'schema/case.toml [enum.Kind]' in _message_refusal(stale_branch, 'Merge main\n')


def test_a_refused_citation_names_both_accepted_trailer_forms(rows_repo: Path) -> None:
    _stage_schema(rows_repo, _RULED.replace('"b"', '"z"'))
    said = _message_refusal(rows_repo, 'feat: x\n\nUser-Ruling: v1-migration/D402\n')
    assert 'not a user ruling' in said
    assert 'User-Ruling: D<n>' in said
    assert 'User-Ruling: <task>/D<n>' in said


def test_merging_integrations_landed_demotion_into_a_branch_cut_after_the_promotion_passes(
    stale_branch: Path,
) -> None:
    """Integration demotes the RULED row it promoted; a branch cut after the promotion merges that demotion."""
    _git(stale_branch, 'merge', '-q', 'origin/integ')
    _git(stale_branch, 'switch', '-q', 'integ')
    _stage_schema(stale_branch, _RULED + NL + '[enum.Other]  # PROPOSED' + NL + 'words = ["c"]' + NL)
    _commit(stale_branch, 'chore: demote' + NL + NL + 'User-Ruling: D401')
    _git(stale_branch, 'update-ref', 'refs/remotes/origin/integ', 'integ')
    _git(stale_branch, 'switch', '-q', 'pr/v1-migration/rows')
    _git(stale_branch, 'merge', '-q', '--no-commit', '--no-ff', 'origin/integ')
    assert _message_refusal(stale_branch, 'Merge integ' + NL) == ''


def test_a_ruling_journaled_only_upstream_in_the_ledger_is_found(
    rows_repo: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ledger checkout lags its upstream: a ruling landed there is read from the upstream ref, not missed."""
    # The planted upstream is a repository of its own, cloned: the reader fetches origin first, so an origin that is
    # the clone itself rewound the hand-set upstream ref, and a hard-coded `main` depended on the machine's
    # init.defaultBranch.
    upstream = tmp_path_factory.mktemp('ledger-upstream')
    (upstream / 'v1-migration').mkdir()
    journal = upstream / 'v1-migration' / 'JOURNAL.md'
    (upstream / 'v1-migration' / 'TASK.md').write_text('---\nstatus: open\nauthority: user\n---\n', encoding='utf-8')
    journal.write_text(_JOURNAL, encoding='utf-8')
    _git(upstream, 'init', '-q')
    _git(upstream, 'add', '.')
    _commit(upstream, 'journal')
    journal.write_text(_JOURNAL + '- 2026-12-01 D403: (user) rename the kind words' + NL, encoding='utf-8')
    _git(upstream, 'add', '.')
    _commit(upstream, 'upstream ruling')
    ledger = tmp_path_factory.mktemp('ledger-git')
    _git(ledger, 'clone', '-q', upstream.as_posix(), '.')
    _git(ledger, 'reset', '-q', '--hard', 'HEAD~1')
    monkeypatch.setattr('dev_lab.dev.taskledger.ledger', lambda: ledger)
    _stage_schema(rows_repo, _RULED.replace('"b"', '"z"'))
    assert _message_refusal(rows_repo, 'feat: x' + NL + NL + 'User-Ruling: D403' + NL) == ''


# ---- the door owns the draft: draft -> request -> receipt -> apply --------------------------------------------------

_NEW = b'{"editor.rulers": [100]}\n'


def _draft(repo: Path, path: str, data: bytes) -> int:
    source = repo / 'scratch' / 'proposed'
    source.parent.mkdir(exist_ok=True)
    source.write_bytes(data)
    return frozen.main(['draft', path, '--from', str(source)], stdout=io.BytesIO())


def _drafted_subject(repo: Path) -> str:
    draft = frozen.drafted(repo)
    assert draft is not None
    return frozen.subject(_REPO, draft['freeze'].encode('utf-8'))


def test_draft_request_receipt_apply_writes_the_exact_bytes(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(repo)
    assert _draft(repo, _SETTINGS, _NEW) == 0
    assert _draft(repo, f'{_DOCS}/b.md', b'# B\n') == 0
    assert (repo / _SETTINGS).read_bytes() == _BYTES  # the draft never touches the frozen file
    assert frozen.main(['request'], stdout=io.BytesIO()) == 0
    request = json.loads(next((repo / 'output' / 'logs').rglob('freeze-*.json')).read_text(encoding='utf-8'))
    assert request['subject'] != _drafted_subject(repo)  # it names the changed rows, not the drafted file
    credential = repo / 'granted.json'
    credential.write_bytes(_credential(request['subject']))
    assert frozen.main(['receipt', str(credential)], stdout=io.BytesIO()) == 0
    assert frozen.main(['apply'], stdout=io.BytesIO()) == 0
    assert (repo / _SETTINGS).read_bytes() == _NEW
    assert (repo / _DOCS / 'b.md').read_bytes() == b'# B\n'
    assert frozen.drafted(repo) is None
    _git(repo, 'add', '.')
    assert _commit_refusal(repo, monkeypatch) == ''


def test_apply_refuses_without_a_draft_or_a_matching_receipt(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(repo)
    out = io.BytesIO()
    assert frozen.main(['apply'], stdout=out) == 1
    assert 'frozen draft' in out.getvalue().decode()
    assert _draft(repo, _SETTINGS, _NEW) == 0
    out = io.BytesIO()
    assert frozen.main(['apply'], stdout=out) == 1  # the old receipt approves the old freeze.toml
    assert f'no receipt covers the changed frozen row {_SETTINGS}' in out.getvalue().decode()
    (repo / frozen.RECEIPT_FILE).write_bytes(_credential(frozen.subject(_REPO, b'another draft')))
    assert frozen.main(['apply'], stdout=io.BytesIO()) == 1
    assert (repo / _SETTINGS).read_bytes() == _BYTES


def test_withdraw_drops_an_unapproved_draft_so_apply_writes_only_the_approved_bytes(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale draft the receipt never covered blocks apply, names the withdraw door; withdrawn, it stays unwritten."""
    monkeypatch.chdir(repo)
    assert _draft(repo, _SETTINGS, _NEW) == 0
    assert frozen.main(['request'], stdout=io.BytesIO()) == 0
    request = json.loads(next((repo / 'output' / 'logs').rglob('freeze-*.json')).read_text(encoding='utf-8'))
    credential = repo / 'granted.json'
    credential.write_bytes(_credential(request['subject']))
    assert frozen.main(['receipt', str(credential)], stdout=io.BytesIO()) == 0
    assert _draft(repo, f'{_DOCS}/b.md', b'# B\n') == 0  # the unrelated draft no receipt covers
    out = io.BytesIO()
    assert frozen.main(['apply'], stdout=out) == 1
    assert 'frozen withdraw <file>' in out.getvalue().decode(), out.getvalue()
    out = io.BytesIO()
    assert frozen.main(['withdraw', 'nowhere.txt'], stdout=out) == 1
    assert f'drafted: {_SETTINGS}, {_DOCS}/b.md' in out.getvalue().decode(), out.getvalue()
    out = io.BytesIO()
    assert frozen.main(['withdraw', f'{_DOCS}/b.md'], stdout=out) == 0
    assert f'still drafted: {_SETTINGS}' in out.getvalue().decode()
    receipt = (repo / frozen.RECEIPT_FILE).read_bytes()
    assert frozen.main(['apply'], stdout=io.BytesIO()) == 0
    assert (repo / _SETTINGS).read_bytes() == _NEW
    assert not (repo / _DOCS / 'b.md').exists()
    assert (repo / frozen.RECEIPT_FILE).read_bytes() == receipt
    _git(repo, 'add', '.')
    assert _commit_refusal(repo, monkeypatch) == ''


def test_the_shell_judge_admits_the_door_and_still_refuses_a_hand_write(repo: Path) -> None:
    assert _admit(f'python -m dev_lab.dev.frozen draft {_SETTINGS} --from scratch/proposed', repo) == 0
    assert _admit('python -m dev_lab.dev.frozen apply', repo) == 0
    assert _admit(f'cp scratch/proposed {_SETTINGS}', repo) == 1
    assert 'frozen draft' in frozen.REMEDY


def test_a_git_timeout_is_a_named_refusal_with_its_door_never_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v1 #3027 gap E: a 60 s `git log` overrun killed the commit hook with a raw TimeoutExpired traceback."""
    from dev_lab.dev import _frozen_since  # noqa: PLC0415

    def hung(argv: list[str], **_: object) -> object:
        raise subprocess.TimeoutExpired(argv, _frozen_since.GIT_TIMEOUT_S)

    monkeypatch.setattr(_frozen_since, 'run', hung)
    monkeypatch.setattr(frozen, 'declared', lambda _root: True)
    monkeypatch.chdir(tmp_path)
    out = io.BytesIO()
    assert frozen.main(['commit'], stdout=out) == 1
    said = out.getvalue().decode('utf-8')
    assert said.startswith('USER-FROZEN-FILES: could not judge the frozen paths -- `git ')
    assert 'timed out after 60 s' in said
    assert 'Door: retry the commit' in said
    assert 'Traceback' not in said
    with pytest.raises(AssertionError, match='could not judge the frozen paths'):
        frozen.check(tmp_path)


def test_a_failed_git_read_is_a_named_refusal_with_gits_words_and_its_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `git show :<path>` that failed once, for a moment, left the commit hook with a bare traceback."""
    from dev_lab.dev import _frozen_since  # noqa: PLC0415

    def failed(argv: list[str], **_: object) -> object:
        return subprocess.CompletedProcess(argv, 128, b'', b'fatal: unable to read the index')

    monkeypatch.setattr(_frozen_since, 'run', failed)
    monkeypatch.setattr(frozen, 'declared', lambda _root: True)
    monkeypatch.chdir(tmp_path)
    out = io.BytesIO()
    assert frozen.main(['commit'], stdout=out) == 1
    said = out.getvalue().decode('utf-8')
    assert said.startswith('USER-FROZEN-FILES: could not judge the frozen paths -- `git ')
    assert 'fatal: unable to read the index' in said
    assert 'Door: retry' in said
    assert 'Traceback' not in said
    with pytest.raises(AssertionError, match='could not judge the frozen paths'):
        frozen.check(tmp_path)


@pytest.fixture
def fold(rows_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """v1 D558: a receipted PR (its RULED row changed, judged when committed) folds into a NON-integration branch."""
    monkeypatch.setattr('dev_lab.dev.checkoutfollow.integration', lambda _root: 'integ')
    _git(rows_repo, 'update-ref', 'refs/remotes/origin/integ', 'HEAD')
    _git(rows_repo, 'branch', '-q', 'pr/v1-migration/fold')
    _stage_schema(rows_repo, _RULED.replace('"b"', '"z"'))
    _commit(rows_repo, 'feat: change a ruled row')  # its receipt was judged at its own commit, not re-read here
    _git(rows_repo, 'switch', '-q', 'pr/v1-migration/fold')
    (rows_repo / 'other.txt').write_text('fold work\n', encoding='utf-8')
    _git(rows_repo, 'add', 'other.txt')
    _commit(rows_repo, 'feat: fold work')
    _git(rows_repo, 'merge', '-q', '--no-commit', '--no-ff', 'pr/v1-migration/rows')
    return rows_repo


def test_a_merge_bringing_a_parents_receipted_rows_passes(fold: Path) -> None:
    """The fold changes nothing frozen: the index holds the row exactly as the merged parent carries it."""
    assert _message_refusal(fold, 'Merge pr/v1-migration/rows into the fold\n\nUser-Ruling: v1-migration/D448\n') == ''
    assert _message_refusal(fold, 'Merge pr/v1-migration/rows into the fold\n') == ''
    frozen.check(fold)


def test_a_merge_that_itself_changes_a_frozen_row_is_refused_naming_the_door(fold: Path) -> None:
    """PLANTED CONTROL: a resolution differing from EVERY parent is the merge's own change, judged and refused."""
    _stage_schema(fold, _RULED.replace('"b"', '"q"'))
    said = _message_refusal(fold, 'Merge pr/v1-migration/rows into the fold\n')
    assert 'schema/case.toml [enum.Kind]' in said
    assert 'User-Ruling: D' in said
    assert walls.names_its_door(said)


@pytest.fixture
def pushed_stale(rows_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An already-pushed commit whose citation went stale (D402 is no user ruling) under its upstream ref."""
    monkeypatch.setattr('dev_lab.dev.checkoutfollow.integration', lambda _root: 'integ')
    _git(rows_repo, 'update-ref', 'refs/remotes/origin/integ', 'HEAD')
    _stage_schema(rows_repo, _RULED.replace('"b"', '"z"'))
    _commit(rows_repo, 'feat: change a ruled row\n\nUser-Ruling: D402')
    branch = 'pr/v1-migration/rows'
    _git(rows_repo, 'update-ref', f'refs/remotes/origin/{branch}', 'HEAD')
    _git(rows_repo, 'config', f'branch.{branch}.remote', 'origin')
    _git(rows_repo, 'config', f'branch.{branch}.merge', f'refs/heads/{branch}')
    (rows_repo / 'other.txt').write_text('later work\n', encoding='utf-8')
    _git(rows_repo, 'add', 'other.txt')
    return rows_repo


def test_a_stale_citation_already_pushed_is_a_notice_not_a_wall(
    pushed_stale: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """v1 D558: one stale citation on origin blocked every later commit of a long branch."""
    assert _message_refusal(pushed_stale, 'feat: later clean work\n') == ''
    assert 'notice (USER-FROZEN-FILES, already pushed' in capsys.readouterr().err


def test_a_new_commit_with_a_stale_citation_is_still_refused(pushed_stale: Path) -> None:
    """PLANTED CONTROL: a citation this push adds is judged."""
    said = _message_refusal(pushed_stale, 'feat: later work\n\nUser-Ruling: v1-migration/D402\n')
    assert 'not a user ruling' in said


@pytest.fixture
def foreign_fold(rows_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A merge from origin brings in a commit citing ANOTHER task's ruling bare (judged there when it was pushed)."""
    monkeypatch.setattr('dev_lab.dev.checkoutfollow.integration', lambda _root: 'integ')
    _git(rows_repo, 'update-ref', 'refs/remotes/origin/integ', 'HEAD')
    _git(rows_repo, 'branch', '-q', 'pr/v1-migration/fold')
    _stage_schema(rows_repo, _RULED.replace('"b"', '"z"'))
    _commit(rows_repo, 'feat: change a ruled row' + NL + NL + 'User-Ruling: D457')
    _git(rows_repo, 'update-ref', 'refs/remotes/origin/pr/other-task/integration', 'HEAD')
    _git(rows_repo, 'switch', '-q', 'pr/v1-migration/fold')
    _git(rows_repo, 'merge', '-q', '--no-commit', '--no-ff', 'origin/pr/other-task/integration')
    _stage_schema(rows_repo, _RULED.replace('"b"', '"q"'))  # the resolution changes the row itself
    return rows_repo


def test_a_merged_in_published_citation_is_not_judged_against_this_task(foreign_fold: Path) -> None:
    """2026-12-05: a merged-in commit's bare `User-Ruling: D457` was judged as this task's D457 and refused."""
    assert _message_refusal(foreign_fold, 'Merge other-task' + NL + NL + 'User-Ruling: D401' + NL) == ''


# ---- the first freeze: a repo holding no freeze.toml ---------------------------------------------------------------


@pytest.fixture
def unfrozen(tmp_path: Path) -> Path:
    """A repo opting in with layout.toml and dependencies.toml but no freeze.toml yet."""
    _git(tmp_path, 'init', '-q')
    manifest = f'[project]\nname = "x"\n\n[tool.dev_lab.freeze]\nrepo = "{_REPO}"\n'
    (tmp_path / 'pyproject.toml').write_text(manifest, encoding='utf-8')
    (tmp_path / 'layout.toml').write_text('[layout]\n', encoding='utf-8')
    (tmp_path / 'dependencies.toml').write_text('[python.owners]\n', encoding='utf-8')
    _git(tmp_path, 'add', '.')
    return tmp_path


def test_request_without_freeze_or_draft_refuses_naming_the_first_freeze_door(
    unfrozen: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(unfrozen)
    out = io.BytesIO()
    assert frozen.main(['request'], stdout=out) == 1  # was an unhandled FileNotFoundError
    said = out.getvalue().decode('utf-8')
    assert 'holds no freeze.toml' in said
    assert 'draft <file> --from <file>' in said


def test_a_first_freeze_drafts_requests_receipts_and_applies(unfrozen: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(unfrozen)
    for name in ('layout.toml', 'dependencies.toml'):
        assert frozen.main(['draft', name, '--from', name], stdout=io.BytesIO()) == 0
    assert frozen.main(['request'], stdout=io.BytesIO()) == 0
    request = json.loads(next((unfrozen / 'output' / 'logs').rglob('freeze-*.json')).read_text(encoding='utf-8'))
    credential = unfrozen / 'granted.json'
    credential.write_bytes(_credential(request['subject']))
    assert frozen.main(['receipt', str(credential)], stdout=io.BytesIO()) == 0
    assert frozen.main(['apply'], stdout=io.BytesIO()) == 0
    pinned = frozen.parse((unfrozen / frozen.FREEZE_FILE).read_text(encoding='utf-8')).frozen
    assert pinned[frozen.FREEZE_FILE] == frozen.SELF
    assert pinned['layout.toml'] == (frozen.index_object(unfrozen, 'layout.toml') or ('', ''))[1]
    assert set(pinned) == {frozen.FREEZE_FILE, 'layout.toml', 'dependencies.toml'}


def test_a_first_freeze_applies_nothing_without_the_receipt(unfrozen: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(unfrozen)
    assert frozen.main(['draft', 'layout.toml', '--from', 'layout.toml'], stdout=io.BytesIO()) == 0
    assert frozen.main(['apply'], stdout=io.BytesIO()) == 1
    assert not (unfrozen / frozen.FREEZE_FILE).exists()


def test_a_repo_naming_no_freeze_table_is_refused_with_the_table_to_add(
    unfrozen: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (unfrozen / 'pyproject.toml').write_text('[project]\nname = "x"\n', encoding='utf-8')
    monkeypatch.chdir(unfrozen)
    assert frozen.main(['draft', 'layout.toml', '--from', 'layout.toml'], stdout=io.BytesIO()) == 0
    for argv in (['request'], ['apply']):
        out = io.BytesIO()
        assert frozen.main(argv, stdout=out) == 1  # a refusal, never a traceback
        said = out.getvalue().decode('utf-8')
        assert '[tool.dev_lab.freeze]' in said
        assert 'repo = ' in said
        assert 'Door:' in said


# ---- resolve: a sync merge's freeze file from pins each parent receipted ------------------------------------------

_EXTRA = 'cfg/extra.toml'


def _oid(root: Path, path: str) -> str:
    found = frozen.index_object(root, path)
    assert found is not None, path
    return found[1]


def _receipted(root: Path) -> None:
    """Re-pin every row to its staged object, with the user's whole-file receipt; stage and commit it."""
    _git(root, 'add', '.')
    listed = frozen.parse((root / frozen.FREEZE_FILE).read_text(encoding='utf-8')).frozen
    rows = {p: _oid(root, p) for p in listed if p != frozen.FREEZE_FILE}
    text = '[frozen]\n' + ''.join(f'"{p}" = "{o}"\n' for p, o in rows.items()) + f'"{frozen.FREEZE_FILE}" = "self"\n'
    (root / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    (root / frozen.RECEIPT_FILE).write_bytes(_whole_file(text.encode()))
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'pin', '--no-verify')


@pytest.fixture
def sync_merge(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Main re-pins the settings, the task freezes a new file, each receipted on its side; the task merges main."""
    _git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'base', '--no-verify')
    _git(repo, 'branch', '-M', 'main')
    _git(repo, 'checkout', '-qb', 'task')
    (repo / 'cfg').mkdir()
    (repo / _EXTRA).write_text('x = 1\n', encoding='utf-8')
    text = (repo / frozen.FREEZE_FILE).read_text(encoding='utf-8')
    (repo / frozen.FREEZE_FILE).write_text(text.replace('[frozen]\n', f'[frozen]\n"{_EXTRA}" = "{"0" * 40}"\n'))
    _receipted(repo)
    _git(repo, 'checkout', '-q', 'main')
    (repo / _SETTINGS).write_bytes(b'{}\n')
    _receipted(repo)
    _git(repo, 'checkout', '-q', 'task')
    with pytest.raises(subprocess.CalledProcessError):  # the freeze file conflicts
        _git(repo, 'merge', '--no-ff', 'main')
    monkeypatch.chdir(repo)
    return repo


def _resolve() -> tuple[int, str]:
    out = io.BytesIO()
    code = frozen.main(['resolve'], stdout=out)
    return code, out.getvalue().decode('utf-8')


def test_resolve_settles_a_merge_of_rows_each_side_receipted(sync_merge: Path) -> None:
    code, said = _resolve()
    assert code == 0, said
    pins = frozen.parse((sync_merge / frozen.FREEZE_FILE).read_text(encoding='utf-8')).frozen
    assert pins[_EXTRA] == _oid(sync_merge, _EXTRA)
    assert pins[_SETTINGS] == _oid(sync_merge, _SETTINGS)
    assert not _frozen_since.git(sync_merge, 'ls-files', '-u')
    assert frozen.main(['commit'], stdout=io.BytesIO()) == 0  # every row covered by a side's receipt
    message = (sync_merge / '.git' / 'MERGE_MSG').read_text(encoding='utf-8')
    assert not mergeresolution.undeclared(mergeresolution.conflicted(sync_merge, ['HEAD', 'MERGE_HEAD']), message)


def test_resolve_pins_merged_bytes_no_parent_receipted_and_the_list_names_them(sync_merge: Path) -> None:
    (sync_merge / _SETTINGS).write_bytes(b'{"new": 1}\n')
    _git(sync_merge, 'add', _SETTINGS)
    code, said = _resolve()
    assert (code, said) == (0, '')
    pins = frozen.parse((sync_merge / frozen.FREEZE_FILE).read_text(encoding='utf-8')).frozen
    assert pins[_SETTINGS] == _oid(sync_merge, _SETTINGS)
    assert _EXTRA in pins, 'the rows of both sides stay'
    _commit_unhooked(sync_merge, 'merge')
    head = _frozen_since.git(sync_merge, 'rev-parse', 'HEAD').decode().strip()
    (line,) = _frozen_forum.unreceipted(sync_merge, 'main', head)
    assert _frozen_unreceipted.REPLACES in line
    assert _SETTINGS in line


@pytest.mark.parametrize('dropping', ['main', 'task'])
def test_resolve_keeps_a_pin_one_side_took_out_out(repo: Path, monkeypatch: pytest.MonkeyPatch, dropping: str) -> None:
    """2026-12-29: a ruling took two pins out, and each merge with an older side brought them back."""
    _git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'base', '--no-verify')
    _git(repo, 'branch', '-M', 'main')
    _git(repo, 'branch', 'task')
    for side in ('main', 'task'):
        _git(repo, 'checkout', '-q', side)
        freeze = repo / frozen.FREEZE_FILE
        if side == dropping:
            text = freeze.read_text(encoding='utf-8')
            freeze.write_text(_frozen_pins.repinned(text, {_DOCS: None}), encoding='utf-8')
        else:
            (repo / _SETTINGS).write_bytes(b'{}\n')
        _receipted(repo)
    with pytest.raises(subprocess.CalledProcessError):  # the receipts conflict
        _git(repo, 'merge', '--no-ff', 'main')
    monkeypatch.chdir(repo)
    code, said = _resolve()
    assert code == 0, said
    pins = frozen.parse((repo / frozen.FREEZE_FILE).read_text(encoding='utf-8')).frozen
    assert _DOCS not in pins
    assert pins[_SETTINGS] == _oid(repo, _SETTINGS), 'PLANTED CONTROL: a pin both sides hold stays'
    assert (repo / _DOCS).exists(), 'only the pin went'


def test_resolve_drops_the_row_of_a_path_the_merge_deletes(sync_merge: Path) -> None:
    _git(sync_merge, 'rm', '-qf', _SETTINGS)
    assert _resolve() == (0, '')
    pins = frozen.parse((sync_merge / frozen.FREEZE_FILE).read_text(encoding='utf-8')).frozen
    assert _SETTINGS not in pins
    assert _DOCS in pins


def test_resolve_refuses_outside_a_merge(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(repo)
    _git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'base', '--no-verify')
    code, said = _resolve()
    assert code == 1
    assert 'MERGE_HEAD absent' in said


def test_every_frozen_wall_and_the_conflict_refusal_name_resolve(sync_merge: Path) -> None:
    assert 'frozen resolve' in frozen.LIVE_DOORS
    assert 'frozen resolve' in mergeresolution.FROZEN_DOOR
    msg = sync_merge / 'msg.txt'
    msg.write_text('Merge main\n', encoding='utf-8')
    assert mergeresolution.main([str(msg)]) == 1


# ---- resolve by row union: a pinned TOML file whose merged rows each parent receipted (user rulings D70, D78) -----

_TABLE = 'cfg/table.toml'
_TABLE_BASE = '[a]\nx = 1\n\n[m]\nk = 0\nj = 0\n\n[z]\ny = 2\n'


def _commit_unhooked(root: Path, message: str) -> None:
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', message, '--no-verify')


def _table_merge(repo: Path, monkeypatch: pytest.MonkeyPatch, task: str, main: str, *, task_pins: bool = True) -> Path:
    """Both sides change the pinned table, each re-pinning it under a receipt (the task only when *task_pins*)."""
    _commit_unhooked(repo, 'base')
    _git(repo, 'branch', '-M', 'main')
    (repo / 'cfg').mkdir()
    (repo / _TABLE).write_bytes(_TABLE_BASE.encode())
    text = (repo / frozen.FREEZE_FILE).read_text(encoding='utf-8')
    (repo / frozen.FREEZE_FILE).write_text(text.replace('[frozen]\n', f'[frozen]\n"{_TABLE}" = "{"0" * 40}"\n'))
    _receipted(repo)
    _git(repo, 'checkout', '-qb', 'task')
    (repo / _TABLE).write_bytes(task.encode())
    if task_pins:
        _receipted(repo)
    else:
        _git(repo, 'add', _TABLE)
        _commit_unhooked(repo, 'an unpinned row')
    _git(repo, 'checkout', '-q', 'main')
    (repo / _TABLE).write_bytes(main.encode())
    _receipted(repo)
    _git(repo, 'checkout', '-q', 'task')
    with contextlib.suppress(subprocess.CalledProcessError):  # a conflict, or a clean merge left uncommitted
        _git(repo, 'merge', '--no-ff', '--no-commit', 'main')
    monkeypatch.chdir(repo)
    return repo


def _settled(root: Path) -> str:
    """The merge settled: the table pinned at its staged blob, nothing unmerged, every conflict declared."""
    pins = frozen.parse((root / frozen.FREEZE_FILE).read_text(encoding='utf-8')).frozen
    assert pins[_TABLE] == _oid(root, _TABLE)
    assert not _frozen_since.git(root, 'ls-files', '-u')
    message = (root / '.git' / 'MERGE_MSG').read_text(encoding='utf-8')
    assert not mergeresolution.undeclared(mergeresolution.conflicted(root, ['HEAD', 'MERGE_HEAD']), message)
    return message


def test_resolve_repins_a_clean_union_of_two_receipted_rows(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    task = _TABLE_BASE.replace('[m]', '[b]\nx = 2\n\n[m]')
    main = _TABLE_BASE.replace('[z]', '[c]\nx = 3\n\n[z]')
    root = _table_merge(repo, monkeypatch, task, main)
    code, said = _resolve()
    assert code == 0, said
    assert (root / _TABLE).read_text(encoding='utf-8').count('x = ') == 3  # git merged it; resolve re-pinned it
    _settled(root)


def test_resolve_composes_two_appended_receipted_rows_git_left_conflicted(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _table_merge(repo, monkeypatch, _TABLE_BASE + '\n[b]\nx = 2\n', _TABLE_BASE + '\n[c]\nx = 3\n')
    assert _frozen_since.git(root, 'ls-files', '-u', '--', _TABLE)  # both appended: git conflicts
    code, said = _resolve()
    assert code == 0, said
    merged = (root / _TABLE).read_text(encoding='utf-8')
    assert '[b]' in merged
    assert '[c]' in merged
    assert '<<<<<<<' not in merged
    message = _settled(root)
    assert f'{_TABLE}: both-needed' in message
    heads = [_frozen_since.git(root, 'rev-parse', '--short=12', r).decode().strip() for r in ('HEAD', 'MERGE_HEAD')]
    (record,) = [line for line in message.splitlines() if line.startswith('Frozen-Row-Union:')]
    assert all(head in record for head in heads), 'the recorded reason names both parents'


def test_resolve_leaves_a_true_conflict_to_the_seat_and_settles_the_freeze_file(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _table_merge(repo, monkeypatch, _TABLE_BASE.replace('k = 0', 'k = 1'), _TABLE_BASE.replace('k = 0', 'k = 2'))
    code, said = _resolve()
    assert code == 0, said
    assert f'{_TABLE} row [m]: HEAD and MERGE_HEAD each changed it' in said
    assert 'resolve it and `git add` it' in said
    assert _frozen_since.git(root, 'ls-files', '-u', '--', _TABLE), 'no side is chosen for the seat'
    assert not _frozen_since.git(root, 'ls-files', '-u', '--', frozen.FREEZE_FILE)
    (root / _TABLE).write_bytes(_TABLE_BASE.replace('k = 0', 'k = 3').encode())
    _git(root, 'add', _TABLE)
    _frozen_pins.settle(root)  # what the commit does
    assert frozen.parse((root / frozen.FREEZE_FILE).read_text(encoding='utf-8')).frozen[_TABLE] == _oid(root, _TABLE)


def test_resolve_pins_a_row_receipted_on_neither_side(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    task = _TABLE_BASE.replace('[m]', '[b]\nx = 2\n\n[m]')
    main = _TABLE_BASE.replace('[z]', '[c]\nx = 3\n\n[z]')
    root = _table_merge(repo, monkeypatch, task, main, task_pins=False)
    assert _resolve() == (0, '')
    _settled(root)


def test_resolve_admits_comment_only_differences_per_row_semantics(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A comment-only line is no row: the task's, never re-pinned, needs no receipt to ride the union."""
    task = _TABLE_BASE.replace('[m]', '# the m table\n[m]')
    main = _TABLE_BASE.replace('[z]', '[c]\nx = 3\n\n[z]')
    root = _table_merge(repo, monkeypatch, task, main, task_pins=False)
    code, said = _resolve()
    assert code == 0, said
    assert '# the m table' in (root / _TABLE).read_text(encoding='utf-8')
    _settled(root)


# ---- withdraw: one file leaves the draft record, all or nothing ----------------------------------------------------


def _drafts(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Draft the settings file and a file inside the frozen docs directory; the drafted record's path."""
    monkeypatch.chdir(repo)
    for path, data in ((_SETTINGS, b'{"a": 1}\n'), (f'{_DOCS}/a.md', b'# B\n')):
        source = repo / 'proposed.bin'
        source.write_bytes(data)
        assert frozen.main(['draft', path, '--from', str(source)], stdout=io.BytesIO()) == 0
    return next((repo / 'output').rglob(frozen.DRAFT_NAME))


def test_withdraw_drops_one_draft_and_repins_only_the_rest(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _drafts(repo, monkeypatch)
    out = io.BytesIO()
    assert frozen.main(['withdraw', _SETTINGS], stdout=out) == 0
    assert f'still drafted: {_DOCS}/a.md' in out.getvalue().decode('utf-8')
    record = frozen.drafted(repo)
    assert record is not None
    assert set(record['files']) == {f'{_DOCS}/a.md'}
    pins = frozen.parse(record['freeze']).frozen
    assert pins[_SETTINGS] == _oid(repo, _SETTINGS)  # back to the root's
    assert pins[_DOCS] != _oid(repo, _DOCS)  # still the drafted tree


def test_withdraw_of_an_undrafted_file_refuses_naming_the_drafted(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _drafts(repo, monkeypatch)
    out = io.BytesIO()
    assert frozen.main(['withdraw', 'nope.txt'], stdout=out) == 1
    said = out.getvalue().decode('utf-8')
    assert 'nope.txt has no draft entry' in said
    assert _SETTINGS in said


def test_withdraw_is_all_or_nothing_when_a_repin_fails(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    where = _drafts(repo, monkeypatch)
    before = where.read_bytes()

    def broken(*_args: object) -> tuple[str, str, str]:
        msg = 'planted: a remaining file cannot be re-pinned'
        raise ValueError(msg)

    monkeypatch.setattr(frozen, '_DRAFTING', frozen._DRAFTING._replace(pin=broken))
    out = io.BytesIO()
    assert frozen.main(['withdraw', _SETTINGS], stdout=out) == 1
    assert 'planted' in out.getvalue().decode('utf-8')
    assert next((repo / 'output').rglob(frozen.DRAFT_NAME)).read_bytes() == before  # the old record, untouched


def test_withdrawing_the_last_draft_removes_the_record(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _drafts(repo, monkeypatch)
    assert frozen.main(['withdraw', _SETTINGS], stdout=io.BytesIO()) == 0
    assert frozen.main(['withdraw', f'{_DOCS}/a.md'], stdout=io.BytesIO()) == 0
    assert frozen.drafted(repo) is None


@pytest.mark.parametrize(
    'code',
    [
        "from pathlib import Path; (Path('scratch/row3') / '{name}').write_text('x')",
        "from pathlib import Path; root = Path('scratch/row3'); (root / '{name}').write_text('x')",
        "import os; from pathlib import Path; Path(os.path.join('scratch', 'row3', '{name}')).write_text('x')",
    ],
)
def test_a_same_named_copy_elsewhere_is_not_the_frozen_file(repo: Path, code: str) -> None:
    """2026-12-14: writing scratch/row3/<frozen name> was refused -- a bare literal was judged at the checkout root.

    The judge reads the REPO-RELATIVE path the code writes: a literal joined onto a base (``/``, ``os.path.join``)
    is that base's child, never the same-named root file. PLANTED CONTROL: the frozen path itself stays refused.
    """
    name = _SETTINGS.rsplit('/', 1)[-1]
    nested = code.replace("'scratch/row3'", "'scratch/row3/.vscode'").replace("'row3', ", "'row3', '.vscode', ")
    assert _admit(f'python -c "{nested.format(name=name)}"', repo) == 0
    assert _admit(f"""python -c "open('{_SETTINGS}', 'w').write('x')\"""", repo) == 1
    assert _admit(f"""python -c "from pathlib import Path; Path('{_SETTINGS}').write_text('x')\"""", repo) == 1
    assert _admit(f"""python -c "from pathlib import Path; (Path('.vscode') / '{name}').write_text('x')\"""", repo) == 1
