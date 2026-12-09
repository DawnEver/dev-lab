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

from dev_lab.dev import _frozen_forum, _frozen_receipts, forgelanding, frozen, integrate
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
    assert said.startswith('warning (USER-FROZEN-FILES, user ruling D82)')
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
    monkeypatch.setattr(forgelanding, 'breakglass_walls', lambda *_a: [])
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
    assert _problems(repo, _commit(repo, _KEPT, '[layout]\nnew = 1\n')) == []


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
