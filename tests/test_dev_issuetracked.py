"""An integrator-tracked issue: opened only on a complete plan, closed only on a sha on origin/<integration>.

Driven on a REAL clone of a bare remote; the forge client is a recorder. The planted control is the verified close
that passes -- without it every refusal below would also pass a door that refuses everything.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from dev_lab.dev.forgework import Issue
from dev_lab.dev.issuetracked import TRACKED, TrackedRefused, close, plan_refusal, tracking

_GIT = shutil.which('git') or 'git'
_INTEGRATION = 'integrate/main'


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        [_GIT, *args], cwd=cwd, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60
    )
    return done.stdout.strip()


@dataclass
class _Client:
    labels: tuple[str, ...]
    body: str = ''
    acts: list[tuple[str, int, str]] = field(default_factory=list)

    def issue_view(self, number: int) -> Issue:
        return Issue(number, 't', 'open', self.body, 'u', 'a', self.labels)

    def issue_comment(self, number: int, body: str) -> None:
        self.acts.append(('comment', number, body))

    def issue_close(self, number: int) -> Issue:
        self.acts.append(('close', number, ''))
        return Issue(number, 't', 'closed', '', 'u', 'a', self.labels)


@pytest.fixture
def clone(tmp_path: Path) -> tuple[Path, str, str]:
    """A clone whose origin/integrate/main holds one commit, plus one local commit that origin never saw."""
    bare, work = tmp_path / 'forge.git', tmp_path / 'work'
    _git(tmp_path, 'init', '-q', '--bare', str(bare))
    _git(tmp_path, 'init', '-q', '-b', _INTEGRATION, str(work))
    for key, value in (('user.name', 't'), ('user.email', 't@t'), ('commit.gpgsign', 'false')):
        _git(work, 'config', key, value)
    _git(work, 'remote', 'add', 'origin', str(bare))
    _git(work, 'commit', '-q', '--allow-empty', '--no-verify', '-m', 'landed')
    landed = _git(work, 'rev-parse', 'HEAD')
    _git(work, 'push', '-q', '--no-verify', 'origin', _INTEGRATION)
    _git(work, 'commit', '-q', '--allow-empty', '--no-verify', '-m', 'local only')
    return work, landed, _git(work, 'rev-parse', 'HEAD')


def _line(sha: str, branch: str = _INTEGRATION) -> str:
    return f'Verified: {sha} on origin/{branch}; acceptance: tests/test_x.py 3 passed'


def test_a_verified_close_posts_its_line_then_closes(clone: tuple[Path, str, str]) -> None:
    root, landed, _ = clone
    client = _Client((TRACKED,))
    assert close(client, root, 7, _line(landed), _INTEGRATION).state == 'closed'
    assert client.acts == [('comment', 7, _line(landed)), ('close', 7, '')]


@pytest.mark.parametrize(
    ('verified', 'said'),
    [
        (None, 'carries no verification line'),
        ('done, see the forum', 'carries no verification line'),
        ('Verified: abcdef1 on origin/integrate/main; acceptance: ', 'carries no verification line'),
        ('OFF', 'is not on origin/integrate/main'),
        ('MAIN', 'not the integration branch'),
    ],
)
def test_an_unverified_or_off_branch_close_is_refused_naming_line_and_door(
    clone: tuple[Path, str, str], verified: str | None, said: str
) -> None:
    root, landed, local = clone
    verified = {'OFF': _line(local), 'MAIN': _line(landed, 'main')}.get(verified or '', verified)
    client = _Client((TRACKED,))
    with pytest.raises(TrackedRefused, match=said) as refused:
        close(client, root, 7, verified, _INTEGRATION)
    assert 'Verified: <sha> on origin/<integration>; acceptance:' in str(refused.value)
    assert 'forge task verify 7 --close' in str(refused.value)
    assert client.acts == []


def test_the_forge_issue_close_door_takes_no_typed_claim_and_names_the_derived_close(
    clone: tuple[Path, str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`forge issue close` takes no `--verified`: a tracked issue is refused there, its door `forge task verify`."""
    from dev_lab.dev import forgeissuepr  # noqa: PLC0415

    root, landed, _ = clone
    declared = f'[tool.dev_lab.integrator]\nintegration = "{_INTEGRATION}"\n'
    (root / 'pyproject.toml').write_text(declared, encoding='utf-8')
    client = _Client((TRACKED,))
    monkeypatch.setattr(forgeissuepr, 'client_for', lambda *_a, **_k: client)
    with pytest.raises(SystemExit):
        forgeissuepr.issue_and_pr(['issue', 'close', '7', '--verified', _line(landed)], cwd=root, env={})
    assert forgeissuepr.issue_and_pr(['issue', 'close', '7'], cwd=root, env={}) != 0
    assert 'forge task verify 7 --close' in capsys.readouterr().err
    assert client.acts == []


def test_an_untracked_issue_closes_without_a_line(clone: tuple[Path, str, str]) -> None:
    root, _, _ = clone
    client = _Client(('defect',))
    close(client, root, 8, None, _INTEGRATION)
    assert client.acts == [('close', 8, '')]


_PLAN = (
    'Goal: one upload door\nRulings: D312, #13 59279\nDecisions: sha256 names it\n'
    'Acceptance: planted refusal\nOwner: toolchain'
)


def test_a_complete_plan_with_one_owner_is_tracked() -> None:
    """PLANTED CONTROL: the plan below passes, so each refusal after it is the field it removes."""
    assert plan_refusal('#1', _PLAN) is None
    tracking(_Client((), body=_PLAN), 1)


@pytest.mark.parametrize(
    ('body', 'said'),
    [
        (_PLAN.replace('Rulings: D312, #13 59279', 'Rulings:'), 'lacks Rulings'),
        (_PLAN.replace('Goal:', 'Aim:'), 'lacks Goal'),
        (_PLAN.replace('Owner: toolchain', 'Owner: toolchain, seat-b'), 'not exactly one'),
        (f'{_PLAN}\nOwner: seat-c', 'not exactly one'),
        ('', 'lacks Goal, Rulings, Decisions, Acceptance, Owner'),
    ],
)
def test_a_plan_missing_a_field_or_with_two_owners_is_refused(body: str, said: str) -> None:
    with pytest.raises(TrackedRefused, match=said) as refused:
        tracking(_Client((), body=body), 1)
    assert '`Owner: ...`' in str(refused.value)
    assert f'--label {TRACKED}' in str(refused.value)
