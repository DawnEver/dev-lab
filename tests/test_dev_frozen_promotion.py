"""USER-FROZEN-FILES acts at promotion, never at landing (user ruling D82).

Planted: a frozen edit with no receipt commits, and merges, into integrate/main -- the hook says it and exits 0 --
while the same commit on the registered trunk is refused; break-glass lands it; ``integrate promote`` over that span
refuses naming the receipt door. The span judgment's controls (moved from the break-glass gate it replaced): a
re-pinned freeze with its receipt passes, a span touching nothing frozen passes, an undeclared repo is unaffected.
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from dev_lab.dev import _frozen_forum, _frozen_receipts, _frozen_unreceipted, forgelanding, frozen, integrate
from dev_lab.dev._forge_records import PullRequest
from dev_lab.dev.lanepolicy import Policy
from dev_lab.ops.consent.credential import params_hash, sign

_KEPT = 'layout.toml'
_REPO = 'acme-repo'
_INTEGRATION = 'integrate/main'
_ISSUER = Ed25519PrivateKey.generate()


@pytest.fixture(autouse=True)
def issuer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(frozen, 'issuer_key', _ISSUER.public_key)


_GIT = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> str:
    done = subprocess.run([_GIT, *args], cwd=root, check=True, capture_output=True, text=True, encoding='utf-8')
    return done.stdout.strip()


def _credential(subject: str) -> bytes:
    issued = time.time() - 86400
    fields = {
        'id': str(uuid.uuid4()), 'action': frozen.ACTION, 'subject': subject, 'params': {},
        'params_hash': params_hash({}), 'scope': 'single', 'cap': None, 'plan': None, 'issued': issued,
        'expires': issued + 900, 'issuer': 'test',
    }  # fmt: skip
    return json.dumps(sign(fields, _ISSUER)).encode()


def _pin(root: Path) -> None:
    """Freeze :data:`_KEPT` at its current content, with the user's receipt, and commit."""
    _git(root, 'add', '.')
    oid = _git(root, 'rev-parse', f':{_KEPT}')
    text = f'[frozen]\n"{_KEPT}" = "{oid}"\n"{frozen.FREEZE_FILE}" = "{frozen.SELF}"\n'
    (root / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    credential = json.loads(_credential(frozen.subject(_REPO, text.encode())))
    (root / frozen.RECEIPT_FILE).write_bytes(_frozen_receipts.add(None, {'freeze': text, 'credential': credential}))
    _git(root, 'add', '.')
    _git(root, 'commit', '-qm', 'pin')


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A declared repo registering integrate/main, freezing layout.toml on main (= origin/main), on a PR branch."""
    _git(tmp_path, 'init', '-q', '-b', 'main')
    _git(tmp_path, 'config', 'user.email', 't@t')
    _git(tmp_path, 'config', 'user.name', 't')
    manifest = (
        f'[project]\nname = "x"\n\n[tool.dev_lab.freeze]\nrepo = "{_REPO}"\n\n'
        f'[tool.dev_lab.integrator]\nintegration = "{_INTEGRATION}"\n'
    )
    (tmp_path / 'pyproject.toml').write_text(manifest, encoding='utf-8')
    (tmp_path / _KEPT).write_text('[layout]\n', encoding='utf-8')
    (tmp_path / 'free.txt').write_text('a\n', encoding='utf-8')
    _pin(tmp_path)
    _git(tmp_path, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    _git(tmp_path, 'branch', _INTEGRATION)
    _git(tmp_path, 'switch', '-qc', 'pr/x/y')
    return tmp_path


def _commit(root: Path, path: str, text: str) -> str:
    (root / path).write_text(text, encoding='utf-8')
    _git(root, 'commit', '-qam', f'change {path}')
    return _git(root, 'rev-parse', 'HEAD')


def _problems(root: Path, head: str) -> list[str]:
    return _frozen_forum.unreceipted(root, 'origin/main', head)


def _hook(root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[int, str]:
    monkeypatch.chdir(root)
    out = io.BytesIO()
    code = frozen.main(['commit'], stdout=out)
    return code, out.getvalue().decode('utf-8')


# ---- landing: said, never refused --------------------------------------------------------------------------------


def test_a_frozen_edit_commits_off_the_trunk_with_a_warning(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / _KEPT).write_text('[layout]\nnew = 1\n', encoding='utf-8')
    _git(repo, 'add', _KEPT)
    code, said = _hook(repo, monkeypatch)
    assert code == 0
    assert 'warning (USER-FROZEN-FILES, user ruling D82)' in said
    assert _KEPT in said
    assert 'integrate promote' in said


def test_the_same_edit_merges_into_integration_with_a_warning(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _commit(repo, _KEPT, '[layout]\nnew = 1\n')
    _git(repo, 'switch', '-q', _INTEGRATION)
    _git(repo, 'merge', '--no-ff', '--no-commit', 'pr/x/y')
    code, said = _hook(repo, monkeypatch)
    assert code == 0
    assert _KEPT in said


def test_the_same_edit_on_the_registered_trunk_is_refused(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The control: the trunk is the one branch a commit lands on without a promotion."""
    _git(repo, 'switch', '-q', 'main')
    (repo / _KEPT).write_text('[layout]\nnew = 1\n', encoding='utf-8')
    _git(repo, 'add', _KEPT)
    code, said = _hook(repo, monkeypatch)
    assert code == 1
    assert said.startswith(frozen.RULE_ID)


class _Admitted:
    empty = False
    conflict = False
    evidence_present = True


def test_break_glass_lands_it_with_no_frozen_wall(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    head = _commit(repo, _KEPT, '[layout]\nnew = 1\n')
    _git(repo, 'update-ref', f'refs/remotes/origin/{_INTEGRATION}', _INTEGRATION)
    monkeypatch.setattr(forgelanding, 'admitted', lambda *_a, **_k: (head, _Admitted()))
    monkeypatch.setattr(forgelanding, 'static_walls', lambda *_a: [])
    monkeypatch.setattr(forgelanding, 'security_walls', lambda *_a: [])  # no judge verdict on this head
    pull = PullRequest(7, 'x', 'open', '', 'u', 'a', 'pr/x/y', _INTEGRATION, head_sha=head)
    assert forgelanding.breakglass_landing(repo, object(), pull) == []  # type: ignore[arg-type]


# ---- promotion: the one gate -------------------------------------------------------------------------------------


def test_promote_over_the_span_refuses_naming_the_receipt_door(repo: Path) -> None:
    _commit(repo, _KEPT, '[layout]\nnew = 1\n')
    _git(repo, 'switch', '-q', _INTEGRATION)
    _git(repo, 'merge', '-q', '--no-ff', '-m', 'land', 'pr/x/y')
    tip = _git(repo, 'rev-parse', 'HEAD')
    _git(repo, 'update-ref', f'refs/remotes/origin/{_INTEGRATION}', tip)
    found = integrate.decide(repo, object(), Policy(integration=_INTEGRATION), tip)  # type: ignore[arg-type]
    assert found.action == 'refused'
    assert any(_KEPT in reason for reason in found.reasons)
    assert any(reason.startswith('Door:') and 'frozen receipt' in reason for reason in found.reasons)


def test_a_span_changing_a_frozen_file_without_a_receipt_is_named(repo: Path) -> None:
    (problem,) = _problems(repo, _commit(repo, _KEPT, '[layout]\nnew = 1\n'))
    assert _KEPT in problem
    assert 'changed' in problem


def test_the_change_carried_by_a_receipted_freeze_passes(repo: Path) -> None:
    (repo / _KEPT).write_text('[layout]\nnew = 1\n', encoding='utf-8')
    _pin(repo)
    assert _problems(repo, _git(repo, 'rev-parse', 'HEAD')) == []


def test_a_span_touching_nothing_frozen_passes(repo: Path) -> None:
    assert _problems(repo, _commit(repo, 'free.txt', 'b\n')) == []


def test_an_undeclared_repo_is_unaffected(repo: Path) -> None:
    (repo / 'pyproject.toml').write_text('[project]\nname = "x"\n', encoding='utf-8')
    _git(repo, 'commit', '-qam', 'opt out')
    _git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    assert _problems(repo, _commit(repo, _KEPT, '[layout]\nnew = 1\n')) == []


@pytest.mark.parametrize('gone', ['the freeze file', 'the declaration'])
def test_a_span_that_ends_the_freeze_itself_is_refused(repo: Path, gone: str) -> None:
    """The promotion holds the whole control, so nothing in the span may switch it off."""
    if gone == 'the freeze file':
        _git(repo, 'rm', '-q', frozen.FREEZE_FILE)
    else:
        (repo / 'pyproject.toml').write_text('[project]\nname = "x"\n', encoding='utf-8')
    _git(repo, 'commit', '-qam', 'end it')
    (problem,) = _problems(repo, _git(repo, 'rev-parse', 'HEAD'))
    assert _frozen_unreceipted.REMOVES in problem


# ---- the always-on family check: defers off the trunk too ---------------------------------------------------------


def test_the_family_check_warns_and_passes_off_the_trunk(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Else every PR's test parts red and promote refuses on red parts before it reaches the receipt door."""
    _commit(repo, _KEPT, '[layout]\nnew = 1\n')
    frozen.check(repo)
    said = capsys.readouterr()
    assert 'user ruling D82' in said.out + said.err
    assert _KEPT in said.out + said.err


def test_the_family_check_passes_on_a_detached_head_past_the_trunk(repo: Path) -> None:
    """A CI checkout is detached at the pushed commit, which lands toward integration."""
    _git(repo, 'switch', '-q', '--detach', _commit(repo, _KEPT, '[layout]\nnew = 1\n'))
    frozen.check(repo)


def test_the_family_check_still_fails_on_the_trunk(repo: Path) -> None:
    _git(repo, 'switch', '-q', 'main')
    _commit(repo, _KEPT, '[layout]\nnew = 1\n')
    with pytest.raises(AssertionError, match=frozen.RULE_ID):
        frozen.check(repo)


def test_the_family_check_still_fails_detached_on_a_trunk_commit(repo: Path) -> None:
    _git(repo, 'switch', '-q', 'main')
    tip = _commit(repo, _KEPT, '[layout]\nnew = 1\n')
    _git(repo, 'update-ref', 'refs/remotes/origin/main', tip)
    _git(repo, 'switch', '-q', '--detach', tip)
    with pytest.raises(AssertionError, match=frozen.RULE_ID):
        frozen.check(repo)


# ---- the two levels (D213): what waits for the user, break-glass or not, and what is only told ---------------------


def _pin_both(root: Path) -> None:
    """Freeze :data:`_KEPT` and ``uv.lock`` at their current content, with the user's receipt, and commit."""
    _git(root, 'add', '.')
    pins = ''.join(f'"{path}" = "{_git(root, "rev-parse", f":{path}")}"\n' for path in (_KEPT, 'uv.lock'))
    text = f'[frozen]\n{pins}"{frozen.FREEZE_FILE}" = "{frozen.SELF}"\n'
    (root / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    credential = json.loads(_credential(frozen.subject(_REPO, text.encode())))
    (root / frozen.RECEIPT_FILE).write_bytes(_frozen_receipts.add(None, {'freeze': text, 'credential': credential}))
    _git(root, 'add', '.')
    _git(root, 'commit', '-qm', 'pin both')
    _git(root, 'update-ref', 'refs/remotes/origin/main', 'HEAD')


@pytest.fixture
def locked(repo: Path) -> Path:
    (repo / 'uv.lock').write_text('version = 1\n', encoding='utf-8')
    _pin_both(repo)
    return repo


@pytest.mark.parametrize(('path', 'text'), [('uv.lock', 'version = 2\n'), (_KEPT, '[layout]\nnew = 1\n')])
def test_break_glass_passes_no_change_the_user_must_confirm(
    locked: Path, capsys: pytest.CaptureFixture[str], path: str, text: str
) -> None:
    """PLANTED: a dependency file and the architecture, each refused before the wave is asked."""
    head = _commit(locked, path, text)
    held = integrate.unconfirmed(locked, head)
    assert any(path in line for line in held)
    assert held[-1].startswith('Door:')
    asked: list[str] = []
    code = integrate.main(['promote', head, '--breakglass', '--reason', 'CI down'], cwd=locked,
                          fetch=lambda _root: None, breakglass=lambda _r, sha, _w: asked.append(sha) or 0)  # fmt: skip
    assert code == 2
    assert asked == []
    assert path in capsys.readouterr().err


def test_break_glass_passes_what_only_adds_a_row(locked: Path) -> None:
    """A pinned vocabulary: one more term is told, the same term with its bar moved waits."""
    first = '[terms.torque]\nmeaning = "band torque"\nbar = 1\n'
    pinned = _pin_terms(locked, first)
    _git(locked, 'update-ref', 'refs/remotes/origin/main', pinned)
    added = _pin_terms(locked, first + '[terms.flux]\nmeaning = "linkage"\n')
    confirm, notice = _frozen_forum.by_level(locked, 'origin/main', added)
    assert confirm == []
    assert len(notice) == 1
    assert integrate.unconfirmed(locked, added) == ()
    moved = _pin_terms(locked, first.replace('bar = 1', 'bar = 9') + '[terms.flux]\nmeaning = "linkage"\n')
    held = '\n'.join(integrate.unconfirmed(locked, moved))
    assert 'terms.torque.bar was 1, is 9' in held
    _git(locked, 'update-ref', 'refs/remotes/origin/main', added)  # told once and on the trunk, never receipted
    later = _pin_terms(locked, first + '[terms.flux]\nmeaning = "linkage"\nbar = 2\n')
    assert 'terms.flux.bar is added to a row that stood' in '\n'.join(integrate.unconfirmed(locked, later))


def _pin_terms(root: Path, text: str) -> str:
    """``terms.toml`` as *text*, pinned with no receipt."""
    (root / 'terms.toml').write_text(text, encoding='utf-8', newline='\n')
    _git(root, 'add', 'terms.toml')
    freeze = (root / frozen.FREEZE_FILE).read_text(encoding='utf-8')
    kept = [line for line in freeze.splitlines() if not line.startswith('"terms.toml"')]
    pin = f'"terms.toml" = "{_git(root, "rev-parse", ":terms.toml")}"'
    (root / frozen.FREEZE_FILE).write_text('\n'.join([*kept, pin]) + '\n', encoding='utf-8', newline='\n')
    _git(root, 'add', '.')
    _git(root, 'commit', '-qm', 'terms')
    return _git(root, 'rev-parse', 'HEAD')


def test_a_sha_the_checkout_does_not_hold_is_refused_never_waved_through(locked: Path) -> None:
    (held,) = integrate.unconfirmed(locked, '0' * 40)
    assert 'git fetch origin' in held


# ---- the tool moves the pin, the promotion lists what the user has not seen (user ruling 2026-12-23) ---------------


def _pinned(root: Path, rev: str) -> str:
    return frozen.parse(_git(root, 'show', f'{rev}:{frozen.FREEZE_FILE}')).frozen[_KEPT]


def test_a_commit_carries_the_moved_pin_in_the_index_and_the_working_tree(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / _KEPT).write_text('[layout]\nnew = 1\n', encoding='utf-8')
    _git(repo, 'add', _KEPT)
    code, said = _hook(repo, monkeypatch)
    assert code == 0
    assert f'pin moved to the committed {_KEPT}' in said
    assert _git(repo, 'diff', '--name-only') == '', 'the index and the working tree agree: the runner sees no rewrite'
    _git(repo, 'commit', '-qm', 'change')
    assert _pinned(repo, 'HEAD') == _git(repo, 'rev-parse', f'HEAD:{_KEPT}')
    (problem,) = _problems(repo, _git(repo, 'rev-parse', 'HEAD'))
    assert _frozen_unreceipted.REPLACES in problem
    assert _hook(repo, monkeypatch)[1].count('pin moved') == 0, 'a pin that holds is not touched'


def test_a_deleted_frozen_file_takes_its_row_along_and_is_listed_as_removed(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git(repo, 'rm', '-q', _KEPT)
    assert _hook(repo, monkeypatch)[0] == 0
    _git(repo, 'commit', '-qm', 'gone')
    assert f'"{_KEPT}"' not in _git(repo, 'show', f'HEAD:{frozen.FREEZE_FILE}')
    (problem,) = _problems(repo, _git(repo, 'rev-parse', 'HEAD'))
    assert _frozen_unreceipted.REMOVES in problem


def test_a_pathspec_commit_says_the_lag_and_moves_nothing(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = _pinned(repo, 'HEAD')
    (repo / _KEPT).write_text('[layout]\nnew = 1\n', encoding='utf-8')
    _git(repo, 'add', _KEPT)
    index = repo / '.git' / 'next-index-7.lock'
    shutil.copyfile(repo / '.git' / 'index', index)
    monkeypatch.setenv('GIT_INDEX_FILE', str(index))
    code, said = _hook(repo, monkeypatch)
    monkeypatch.delenv('GIT_INDEX_FILE')
    assert code == 0
    assert 'the next plain commit does' in said
    assert _pinned(repo, '') == before


def test_the_trunk_itself_moves_no_pin(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: a commit on the trunk passes no promotion, so there the pin still refuses."""
    _git(repo, 'switch', '-q', 'main')
    before = _pinned(repo, 'HEAD')
    (repo / _KEPT).write_text('[layout]\nnew = 1\n', encoding='utf-8')
    _git(repo, 'add', _KEPT)
    assert _hook(repo, monkeypatch)[0] == 1
    assert _pinned(repo, '') == before


def test_the_list_puts_a_replaced_ruled_row_before_an_addition_and_names_it_inside_the_file(repo: Path) -> None:
    """A new pin alone hides that a RULED row inside the file changed (missed once, 2026-12-23)."""
    (repo / _KEPT).write_text('[a]  # RULED D1\nx = 1\n\n[b]\ny = 1\n', encoding='utf-8')
    _pin(repo)
    _git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    (repo / _KEPT).write_text('[a]  # RULED D1\nx = 2\n\n[b]\ny = 2\n', encoding='utf-8')
    (repo / 'an.txt').write_text('new\n', encoding='utf-8')
    _git(repo, 'add', '.')
    text = (repo / frozen.FREEZE_FILE).read_text(encoding='utf-8')
    text = text.replace('[frozen]\n', f'[frozen]\n"an.txt" = "{_git(repo, "rev-parse", ":an.txt")}"\n')
    text = text.replace(_pinned(repo, 'HEAD'), _git(repo, 'rev-parse', f':{_KEPT}'))
    (repo / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    _git(repo, 'commit', '-qam', 'both')
    first, second = _problems(repo, _git(repo, 'rev-parse', 'HEAD'))
    assert _frozen_unreceipted.REPLACES in first
    assert '[a]' in first
    assert 'was changed' in first
    assert 'b.y was 1, is 2' in first, 'a value nobody ruled waits too (D213)'
    assert _frozen_unreceipted.ADDS in second


def test_a_row_receipted_after_the_trunk_and_then_replaced_is_a_replacement(repo: Path) -> None:
    (repo / 'late.txt').write_text('1\n', encoding='utf-8')
    _git(repo, 'add', '.')
    pin = _git(repo, 'rev-parse', ':late.txt')
    text = _git(repo, 'show', f'HEAD:{frozen.FREEZE_FILE}').replace('[frozen]\n', f'[frozen]\n"late.txt" = "{pin}"\n')
    (repo / frozen.FREEZE_FILE).write_text(text + '\n', encoding='utf-8')
    credential = json.loads(_credential(frozen.subject(_REPO, (text + '\n').encode())))
    receipt = repo / frozen.RECEIPT_FILE
    receipt.write_bytes(_frozen_receipts.add(receipt.read_bytes(), {'freeze': text + '\n', 'credential': credential}))
    _git(repo, 'commit', '-qam', 'ruled')
    assert _problems(repo, _git(repo, 'rev-parse', 'HEAD')) == []
    (repo / frozen.FREEZE_FILE).write_text(text.replace(f'"late.txt" = "{pin}"\n', ''), encoding='utf-8')
    _git(repo, 'commit', '-qam', 'dropped')
    (problem,) = _problems(repo, _git(repo, 'rev-parse', 'HEAD'))
    assert _frozen_unreceipted.REMOVES in problem
    assert 'late.txt' in problem


def test_one_citation_in_the_span_settles_no_other_commits_ruled_row(repo: Path) -> None:
    """The gate once read every ruled row as settled when ANY commit of the span cited a ruling."""
    (repo / 'schema').mkdir()
    rows = repo / 'schema' / 'a.toml'
    rows.write_text('[a]  # RULED D1\nx = 1\n\n[b]  # RULED D1\ny = 1\n', encoding='utf-8')
    text = (repo / frozen.FREEZE_FILE).read_text(encoding='utf-8') + '"schema" = { mode = "rows" }\n'
    (repo / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    credential = json.loads(_credential(frozen.subject(_REPO, text.encode())))
    (repo / frozen.RECEIPT_FILE).write_bytes(_frozen_receipts.add(None, {'freeze': text, 'credential': credential}))
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-qm', 'rows')
    _git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    rows.write_text(rows.read_text(encoding='utf-8').replace('x = 1', 'x = 2'), encoding='utf-8')
    _git(repo, 'commit', '-qam', 'cited\n\nUser-Ruling: toolchain/D1')
    assert _problems(repo, _git(repo, 'rev-parse', 'HEAD')) == []
    rows.write_text(rows.read_text(encoding='utf-8').replace('y = 1', 'y = 2'), encoding='utf-8')
    _git(repo, 'commit', '-qam', 'not cited')
    (problem,) = _problems(repo, _git(repo, 'rev-parse', 'HEAD'))
    assert '[b]' in problem


def test_a_receipt_of_the_whole_file_settles_the_ruled_rows_it_holds(repo: Path) -> None:
    """A file pinned whole inside a rows-mode directory: approving its new version approves the rows in it."""
    (repo / 'schema').mkdir()
    rows = repo / 'schema' / 'a.toml'
    rows.write_text('[a]  # RULED D1\nx = 1\n', encoding='utf-8')
    plain = (repo / frozen.FREEZE_FILE).read_text(encoding='utf-8') + '"schema" = { mode = "rows" }\n'

    def ruled(value: str) -> None:
        rows.write_text(f'[a]  # RULED D1\nx = {value}\n', encoding='utf-8')
        _git(repo, 'add', '.')
        text = plain + f'"schema/a.toml" = "{_git(repo, "rev-parse", ":schema/a.toml")}"\n'
        (repo / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
        entry = {'freeze': text, 'credential': json.loads(_credential(frozen.subject(_REPO, text.encode())))}
        (repo / frozen.RECEIPT_FILE).write_bytes(_frozen_receipts.add(None, entry))
        _git(repo, 'add', '.')
        _git(repo, 'commit', '-qm', f'ruled {value}')

    ruled('1')
    _git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    ruled('2')
    assert _problems(repo, _git(repo, 'rev-parse', 'HEAD')) == []
    rows.write_text('[a]  # RULED D1\nx = 3\n', encoding='utf-8')
    _git(repo, 'commit', '-qam', 'past the receipt')
    assert any('[a]' in problem for problem in _problems(repo, _git(repo, 'rev-parse', 'HEAD')))


def test_the_verb_prints_the_promotions_list(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _commit(repo, _KEPT, '[layout]\nnew = 1\n')
    monkeypatch.chdir(repo)
    out = io.BytesIO()
    assert frozen.main(['unreceipted'], stdout=out) == 0
    assert _KEPT in out.getvalue().decode('utf-8')


def _apply(root: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> str:
    """:data:`_KEPT` drafted as *text*, applied and committed on this task branch; the new commit."""
    monkeypatch.chdir(root)
    proposed = root / '.git' / 'proposed'
    proposed.write_text(text, encoding='utf-8')
    assert frozen.main(['draft', _KEPT, '--from', str(proposed)], stdout=io.BytesIO()) == 0
    assert frozen.main(['apply'], stdout=io.BytesIO()) == 0
    _git(root, 'commit', '-qm', f'why {text.strip()[-1]}', '--', _KEPT, frozen.FREEZE_FILE)
    return _git(root, 'rev-parse', 'HEAD')


def _confirm(root: Path) -> str:
    """The user's consent to the freeze file as it stands, committed; the new commit."""
    text = (root / frozen.FREEZE_FILE).read_text(encoding='utf-8')
    credential = json.loads(_credential(frozen.subject(_REPO, text.encode())))
    receipt = root / frozen.RECEIPT_FILE
    receipt.write_bytes(_frozen_receipts.add(receipt.read_bytes(), {'freeze': text, 'credential': credential}))
    _git(root, 'commit', '-qm', 'the user confirmed', '--', frozen.RECEIPT_FILE)
    return _git(root, 'rev-parse', 'HEAD')


def test_an_unreceipted_row_reaches_no_main_until_the_user_confirmed_it_and_again_once_it_changed(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """User ruling 2026-12-24 (integrator D205): written first, confirmed once, asked again only for a new change."""
    head = _apply(repo, monkeypatch, '[layout]\nnew = 1\n')
    (problem,) = _problems(repo, head)
    wrote = _git(repo, 'show', '-s', '--format=%an, %as', head)
    assert f'{_KEPT}' in problem
    assert f'by {wrote}, {head[:7]}' in problem, 'who, when and the commit'
    assert 'why 1' in problem, 'and why'
    assert _problems(repo, _confirm(repo)) == [], 'a confirmed row is not asked again'
    (again,) = _problems(repo, _apply(repo, monkeypatch, '[layout]\nnew = 2\n'))
    assert 'why 2' in again
    assert _frozen_unreceipted.REPLACES in again


def test_a_pin_moved_by_hand_is_listed_with_its_commit_like_one_the_tool_moved(repo: Path) -> None:
    (repo / _KEPT).write_text('[layout]\nnew = 3\n', encoding='utf-8')
    _git(repo, 'add', _KEPT)
    freeze = repo / frozen.FREEZE_FILE
    old, new = _pinned(repo, 'HEAD'), _git(repo, 'rev-parse', f':{_KEPT}')
    freeze.write_text(freeze.read_text(encoding='utf-8').replace(old, new), encoding='utf-8')
    _git(repo, 'commit', '-qam', 'moved by hand')
    (problem,) = _problems(repo, _git(repo, 'rev-parse', 'HEAD'))
    assert _KEPT in problem
    assert 'moved by hand' in problem
