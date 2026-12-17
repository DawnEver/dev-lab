"""REVIEW BY ANOTHER SESSION (2026-11-29, F): the merge gate refuses a head its own author session approved.

Every refusal has its planted control: the same head approved from another session (another host on a guarded
path) passes; a cross-harness review is a note, never a pass or a refusal by itself.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _branch_repos import advance
from _forge_state import StateForge
from test_dev_forgemerge import _MANIFEST, _work

from dev_lab.dev.forgemerge import judged
from dev_lab.dev.forgereview_independent import FORMAT, approvals, guarded, judge
from dev_lab.dev.frozen import FREEZE_FILE, SELF
from dev_lab.dev.labsession import Signature, signature, signatures
from dev_lab.dev.lanepolicy import load_policy

_HEAD = 'abcdef1234567890'
_AUTHOR = Signature('claude:s1', 'host-a1')
_GUARDED = ('contracts/ir.py',)


def _approval(session: str, host: str, sha: str = _HEAD) -> str:
    lines = [f'Integrator review: approved at {sha[:12]}']
    lines += [f'Lab-Session: {session}'] if session else []
    lines += [f'Forge-Host: {host}'] if host else []
    return '\n'.join(lines)


def test_the_one_reader_takes_both_trailers_and_the_agent_half() -> None:
    found = signature('feat: x\n\nLab-Session: codex:abc123\nForge-Host: host-c3\n')
    assert found == Signature('codex:abc123', 'host-c3')
    assert found.agent == 'codex'
    assert signature('no trailers') == Signature('')


def test_a_head_its_author_session_approved_is_refused_naming_both_and_the_door() -> None:
    """PLANTED: same session authored and approved."""
    said = judge(approvals([_approval('claude:s1', 'host-b2')], _HEAD), [_AUTHOR], (), _HEAD).refusals
    assert len(said) == 1
    assert 'session claude:s1 authored it and approved it' in said[0]
    assert 'another session' in said[0]


def test_control_another_session_approving_passes() -> None:
    assert judge(approvals([_approval('claude:s2', 'host-a1')], _HEAD), [_AUTHOR], (), _HEAD).refusals == ()


def test_an_approval_naming_no_session_or_host_is_refused_naming_the_format() -> None:
    for body in (_approval('', ''), _approval('claude:s2', '')):
        said = judge(approvals([body], _HEAD), [_AUTHOR], (), _HEAD).refusals
        assert said == (f'head {_HEAD[:12]}: an approval names no reviewer -- an approval comment carries {FORMAT}',)


def test_an_approval_at_another_head_is_not_this_heads() -> None:
    assert approvals([_approval('claude:s1', 'host-a1', sha='0123456789ab')], _HEAD) == ()


def test_a_guarded_path_approved_from_an_author_host_is_refused_and_another_host_passes() -> None:
    same = judge(approvals([_approval('claude:s2', 'host-a1')], _HEAD), [_AUTHOR], _GUARDED, _HEAD).refusals
    assert len(same) == 1
    assert 'host host-a1 authored it and host host-a1 approved it' in same[0]
    assert 'contracts/ir.py' in same[0]
    assert 'another host' in same[0]
    other = judge(approvals([_approval('claude:s2', 'host-b2')], _HEAD), [_AUTHOR], _GUARDED, _HEAD)
    assert other.refusals == ()


def test_a_guarded_path_with_an_author_naming_no_host_fails_closed() -> None:
    authors = [_AUTHOR, Signature('claude:s3')]
    said = judge(approvals([_approval('claude:s2', 'host-b2')], _HEAD), authors, _GUARDED, _HEAD).refusals
    assert len(said) == 1
    assert 'a commit naming no host' in said[0]


def test_cross_harness_alone_neither_passes_nor_fails() -> None:
    """A codex reviewer of a claude head: a note when independent; still refused when the host rule refuses."""
    passing = judge(approvals([_approval('codex:r1', 'host-b2')], _HEAD), [_AUTHOR], _GUARDED, _HEAD)
    assert passing.refusals == ()
    assert passing.notes == ('cross-harness review (a bonus): codex reviewed claude',)
    refused = judge(approvals([_approval('codex:r1', 'host-a1')], _HEAD), [_AUTHOR], _GUARDED, _HEAD)
    assert len(refused.refusals) == 1
    assert refused.notes == ()
    same_harness = judge(approvals([_approval('claude:s2', 'host-b2')], _HEAD), [_AUTHOR], _GUARDED, _HEAD)
    assert same_harness.refusals == ()
    assert same_harness.notes == ()


def test_a_human_commit_is_no_author() -> None:
    said = judge(approvals([_approval('claude:s1', 'host-a1')], _HEAD), [Signature('')], _GUARDED, _HEAD)
    assert said.refusals == ()


def test_guarded_paths_derive_from_the_declarations(tmp_path: Path) -> None:
    """Frozen (file and directory), contracts and schema paths are guarded; an undeclared path is not."""
    paths = ('docs/guide/a.md', 'pkg/contracts/x.py', 'schema/ir.toml', 'src/y.py', FREEZE_FILE)
    assert guarded(tmp_path, paths) == ('pkg/contracts/x.py',)
    (tmp_path / 'pyproject.toml').write_text(
        "[tool.dev_lab.freeze]\nrepo = 'r'\n[tool.dev_lab.ir_schema]\nversion_file = 'schema/VERSION'\npackage = 'p'\n"
        "package_dir = 'p'\nquantities = 'schema/q.toml'\nboundary = 'b'\nmodules = { ir = 'schema/ir.toml' }\n",
        encoding='utf-8',
    )
    (tmp_path / 'schema').mkdir()
    (tmp_path / 'schema' / 'VERSION').write_text('0.1.0\n', encoding='utf-8')
    (tmp_path / FREEZE_FILE).write_text(
        f'[frozen]\n"{FREEZE_FILE}" = "{SELF}"\n"docs/guide" = "{"a" * 40}"\n', encoding='utf-8'
    )
    assert guarded(tmp_path, paths) == ('docs/guide/a.md', 'pkg/contracts/x.py', 'schema/ir.toml', FREEZE_FILE)


@pytest.mark.parametrize(('reviewer', 'refused'), [('claude:s1', True), ('claude:s2', False)])
def test_the_merge_decision_carries_the_refusal_from_commit_trailers_and_the_approval(
    tmp_path: Path, reviewer: str, *, refused: bool
) -> None:
    """End to end on real git and the stateful forge: authors from the range trailers, reviewer from the comment."""
    work, _ = _work(tmp_path)
    head = advance(work, 'pr/x', 'y.txt', 'y\n', 'feat: y\n\nLab-Session: claude:s1\nForge-Host: host-a1\n')
    manifest = _MANIFEST + "[tool.dev_lab.integrator]\nintegration = 'integrate/main'\n"
    (work / 'pyproject.toml').write_text(manifest, encoding='utf-8')
    assert signatures(work, 'refs/remotes/origin/integrate/main', head)[0] == _AUTHOR
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', sha=head)
    forge.issue_comment(number, _approval(reviewer, 'host-b2', sha=head))
    found = judged(work, forge, load_policy(work), branch='pr/x', number=number, head=head)
    assert any('authored it and approved it' in one for one in found.missing) is refused
