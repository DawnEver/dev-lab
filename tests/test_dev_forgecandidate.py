"""The merge candidate (D125 (b)): a PR's parts are produced once on ``merge(tip, head)``, a forge-owned ref."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _forge_fake import git_out, run_git
from _forge_state import StateForge
from _roles_fixtures import EVERY_CI, HPC_REPO, carry
from test_dev_forgemerge_ready import _pr

from dev_lab.dev import forgecandidate
from dev_lab.dev.forgegates import EVIDENCE, ready_walls
from dev_lab.dev.forgeintegration import tick
from dev_lab.dev.forgemerge import judged, merge_message
from dev_lab.dev.forgestatus import status_list, status_post
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.trialmerge import trial

_LATER = datetime.now(UTC) + timedelta(hours=1)


def _built(work: Path, number: int, head: str) -> str:
    tip = git_out(work, 'rev-parse', 'origin/integrate/main')
    tried = trial(work, tip, head)
    return forgecandidate.build(work, tip, head, tried.tree, merge_message('pr/x', number, load_policy(work)))


def _nothing(_root: Path, _client: object, _head: str, _sha: str) -> tuple[str, ...]:
    return ()


def _unbuilt(tmp_path: Path) -> tuple[Path, StateForge, int, str]:
    """A green PR (:func:`_pr`) whose candidate this host does not hold yet."""
    work, forge, number, head = _pr(tmp_path)
    run_git(work, 'update-ref', '-d', forgecandidate.ref(number))
    return work, forge, number, head


def _decided(work: Path, forge: StateForge, number: int, head: str) -> tuple[str, ...]:
    return judged(work, forge, load_policy(work), branch='pr/x', number=number, head=head).missing


def test_a_candidate_is_merge_of_tip_and_head_and_the_same_inputs_build_the_same_commit(tmp_path: Path) -> None:
    work, _, number, head = _pr(tmp_path)
    sha = _built(work, number, head)
    tip = git_out(work, 'rev-parse', 'origin/integrate/main')
    assert git_out(work, 'rev-list', '--parents', '-n', '1', sha).split()[1:] == [tip, head]
    assert _built(work, number, head) == sha
    assert git_out(work, 'show', '-s', '--format=%an', sha) == forgecandidate.IDENTITY[0]


def test_publish_pushes_the_forge_owned_ref_once_and_a_host_holds_it_as_current(tmp_path: Path) -> None:
    work, forge, number, head = _unbuilt(tmp_path)
    sha = _built(work, number, head)
    tip = git_out(work, 'rev-parse', 'origin/integrate/main')
    assert forgecandidate.current(work, number, tip, head) is None
    said = forgecandidate.publish(work, forge, number, head=head, sha=sha, carry=_nothing)
    assert sha[:12] in said
    assert git_out(tmp_path / 'origin.git', 'rev-parse', forgecandidate.ref(number)) == sha
    assert git_out(tmp_path / 'origin.git', 'branch', '--list', '*candidate*') == ''  # no branch: P6 has nothing
    assert forgecandidate.current(work, number, tip, head) == sha
    assert forgecandidate.publish(work, forge, number, head=head, sha=sha, carry=_nothing) == ''
    assert forgecandidate.current(work, number, head, tip) is None  # parents in that order only


def test_a_rebuilt_candidate_of_the_same_tree_takes_the_settled_parts(tmp_path: Path) -> None:
    work, forge, number, head = _unbuilt(tmp_path)
    first = _built(work, number, head)
    forgecandidate.publish(work, forge, number, head=head, sha=first, carry=_nothing)
    status_post(forge, first, context='tests/base', state='success', description='scope=incremental ran=1 hands=-')
    tree = git_out(work, 'rev-parse', f'{first}^{{tree}}')
    second = git_out(work, 'commit-tree', tree, '-p', head, '-m', 'same tree, other parents')
    said = forgecandidate.publish(work, forge, number, head=head, sha=second, carry=_nothing)
    assert 'tests/base' in said
    (base,) = [one for one in status_list(forge, second) if one.context == 'tests/base']
    assert base.state == 'success'
    assert first[:12] in base.description


def test_a_closed_pr_s_candidate_is_pruned_and_an_open_one_kept(tmp_path: Path) -> None:
    work, forge, number, head = _unbuilt(tmp_path)
    forgecandidate.publish(work, forge, number, head=head, sha=_built(work, number, head), carry=_nothing)
    assert forgecandidate.prune(work, [number]) == ()
    assert forgecandidate.prune(work, []) == (number,)
    assert git_out(tmp_path / 'origin.git', 'for-each-ref', 'refs/merge-candidates/') == ''


def test_the_decision_reads_the_candidate_s_parts_never_the_head_s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PLANTED CONTROL: the head stands green throughout; only the candidate's parts move the decision."""
    carry(monkeypatch, HPC_REPO)
    work, forge, number, head = _unbuilt(tmp_path)
    assert any('its merge candidate' in wall for wall in _decided(work, forge, number, head))
    sha = _built(work, number, head)
    forgecandidate.publish(work, forge, number, head=head, sha=sha, carry=_nothing)
    status_post(forge, sha, context='tests/base', state='failure', description='scope=incremental ran=3 hands=-')
    assert any('tests/base' in wall or 'they stand' in wall for wall in _decided(work, forge, number, head))
    status_post(forge, sha, context='tests/base', state='success', description='scope=incremental ran=3 hands=-')
    assert not [wall for wall in _decided(work, forge, number, head) if 'test parts' in wall or 'candidate' in wall]


def test_a_repo_whose_parts_actions_post_reads_the_head(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    carry(monkeypatch, EVERY_CI)
    work, forge, number, head = _pr(tmp_path)
    assert not [wall for wall in _decided(work, forge, number, head) if 'candidate' in wall]


def test_the_tick_publishes_a_clean_pr_s_candidate_and_a_closed_pr_s_is_pruned(tmp_path: Path) -> None:
    work, forge, number, head = _unbuilt(tmp_path)
    policy = dataclasses.replace(load_policy(work), pr_merges_since='0' * 40)

    def ticked() -> tuple[str, ...]:
        return tick(work, forge, policy, fetch_pull=lambda _r, _m, _n: head, host='h1', clock=lambda _c: _LATER).lines

    lines = ticked()
    tip = git_out(work, 'rev-parse', 'origin/integrate/main')
    candidate = forgecandidate.current(work, number, tip, head)
    assert candidate is not None
    assert any(f'merge candidate {candidate[:12]}' in line for line in lines)
    assert git_out(tmp_path / 'origin.git', 'rev-parse', forgecandidate.ref(number)) == candidate
    forge.pulls[number]['state'] = 'closed'
    assert f'merge candidates of closed PRs deleted: #{number}' in ticked()


def test_evidence_at_head_takes_a_passing_part_of_the_current_candidate(tmp_path: Path) -> None:
    """D125 (d): the candidate's parts are the evidence. PLANTED CONTROL: a candidate whose part failed is none."""
    work, forge, number, head = _unbuilt(tmp_path)
    with (work / 'pyproject.toml').open('a', encoding='utf-8') as manifest:
        manifest.write('\n[tool.dev_lab.ready]\nevidence_at_head = true\n')
    sha = _built(work, number, head)
    forgecandidate.publish(work, forge, number, head=head, sha=sha, carry=_nothing)
    status_post(forge, sha, context='tests/base', state='failure', description='scope=incremental ran=3 hands=-')
    assert [wall.rule for wall in ready_walls(work, forge, forge.pr_view(number))] == [EVIDENCE]
    status_post(forge, sha, context='tests/base', state='success', description='scope=incremental ran=3 hands=-')
    assert ready_walls(work, forge, forge.pr_view(number)) == []
