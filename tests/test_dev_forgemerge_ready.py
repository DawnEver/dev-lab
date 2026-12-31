"""ONE MERGE DECISION ON BOTH FORGES: a workflow job posts it as ``tests/merge-ready``; GitHub merges natively on it."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from _forge_fake import git_out, run_git
from _forge_state import StateForge
from _roles_fixtures import EVERY_CI, HPC_REVIEWED, carry
from test_dev_forgemerge import _MANIFEST, _work

from dev_lab.dev import forgecli, forgemerge, forgemergecall, forgemergeready
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgecontexts import MERGE_READY_CONTEXT, NOT_PARTS
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgemerge import EXTERNAL, judged
from dev_lab.dev.forgemergeready import READY, ready
from dev_lab.dev.forgemessages import MESSAGES_NOT_DECLARED
from dev_lab.dev.forgereview_claim import UNREVIEWED_STATUS
from dev_lab.dev.forgestatus import status_list, status_post
from dev_lab.dev.forgework import GITEA_ACTIONS_LOGIN, Client, PullRequest
from dev_lab.dev.lanepolicy import UNDECLARED_INTEGRATION, load_policy
from dev_lab.dev.netverb import Attempt, Diagnosis, Report
from dev_lab.dev.reviewcap import unreviewed_line

_INTEGRATOR = "[tool.dev_lab.integrator]\nintegration = 'integrate/main'\n"

_GREEN = (
    ('tests/base', 'scope=full ran=3 hands=-'),
    ('tests/review', 'reviewed abc: advice 1 HIGH, 0 MEDIUM, 0 LOW; none blocks'),
    ('tests/security', 'nothing found'),
    ('session-branch', 'pr/x is declared'),
    ('pr-current', 'pr/x holds origin/integrate/main'),
)


def _pr(
    tmp_path: Path, *, base: str = 'integrate/main', manifest: str = _MANIFEST + _INTEGRATOR, green: bool = True
) -> tuple[Path, StateForge, int, str]:
    work, head = _work(tmp_path)
    (work / 'pyproject.toml').write_text(manifest, encoding='utf-8')
    forge = StateForge()
    number = forge.add_pull('pr/x', base, sha=head)
    for context, description in _GREEN if green else _GREEN[:2]:
        forge.login = GITEA_ACTIONS_LOGIN if context == 'tests/review' else 'a'  # the review job: null creator
        status_post(forge, head, context=context, state='success', description=description)
    forge.login = 'a'
    return work, forge, number, head


def _merge_ready(forge: StateForge, head: str) -> tuple[str, str]:
    found = next(one for one in status_list(forge, head) if one.context == MERGE_READY_CONTEXT)
    return found.state, found.description


def test_a_green_pr_is_posted_ready_once_and_a_stale_red_decision_is_never_read_as_a_condition(tmp_path: Path) -> None:
    work, forge, number, head = _pr(tmp_path)
    status_post(forge, head, context=MERGE_READY_CONTEXT, state='failure', description='waits on: an earlier run')
    said = ready(work, forge, number)
    no_row = f'{READY} ({MESSAGES_NOT_DECLARED})'  # this PR's repo declares no message row
    assert _merge_ready(forge, head) == ('success', no_row)
    assert said.endswith(f'success: {no_row}')
    assert MERGE_READY_CONTEXT in NOT_PARTS, 'the decision is never a part'


def test_a_pr_only_waiting_on_a_check_is_posted_pending_naming_it(tmp_path: Path) -> None:
    """PLANTED CONTROL: the same PR with tests/security green is ready (the test above)."""
    work, forge, number, head = _pr(tmp_path, green=False)
    ready(work, forge, number)
    state, description = _merge_ready(forge, head)
    assert state == 'pending'
    assert description.startswith('waits on: its security check: tests/security is not yet judged')


def test_a_pr_whose_check_is_red_is_posted_failure(tmp_path: Path) -> None:
    """PLANTED CONTROL for the pending test above: a terminal red is no wait."""
    work, forge, number, head = _pr(tmp_path, green=False)
    status_post(forge, head, context='tests/security', state='failure', description='a finding')
    ready(work, forge, number)
    assert _merge_ready(forge, head)[0] == 'failure'


def test_a_pr_into_another_branch_than_integration_is_never_ready(tmp_path: Path) -> None:
    work, forge, number, head = _pr(tmp_path, base='main')
    ready(work, forge, number)
    assert _merge_ready(forge, head) == ('failure', 'waits on: a PR into integrate/main, not main')


def test_a_checkout_declaring_no_integrator_still_judges_a_pr_into_the_family_integration(tmp_path: Path) -> None:
    """cc-market #11: the PR that ADDS the table was judged from a base lacking it -- a wall with no exit."""
    work, forge, number, head = _pr(tmp_path, manifest=_MANIFEST)
    said = ready(work, forge, number)
    state, description = _merge_ready(forge, head)
    assert state == 'success', description
    assert UNDECLARED_INTEGRATION in description
    assert 'could not be judged' not in said


def test_a_checkout_declaring_no_integrator_refuses_a_pr_into_another_branch_naming_the_exit(tmp_path: Path) -> None:
    """PLANTED CONTROL for the test above: only the family's integration name is judged undeclared."""
    work, forge, number, head = _pr(tmp_path, base='main', manifest=_MANIFEST)
    assert forgemergeready.main(['ready', '--pr', str(number)], cwd=work, client=forge) == 0
    state, description = _merge_ready(forge, head)
    assert state == 'failure'
    assert 'names no integration branch' in description
    assert 'declare [tool.dev_lab.integrator] integration = "integrate/main"' in description
    assert 'ValueError' not in description


def test_the_merge_noun_is_the_forge_cli_door(tmp_path: Path) -> None:
    work, forge, number, head = _pr(tmp_path)
    door = forgecli.NOUNS['merge']
    assert isinstance(door, forgecli.Door)
    assert door.target() is forgemergeready.main
    assert forgemergeready.main(['ready', '--pr', str(number)], cwd=work, client=forge) == 0
    assert _merge_ready(forge, head)[0] == 'success'


class _Asked(Client):
    """A client answering each call from *answers* by ``METHOD path`` and recording what it was sent."""

    def __init__(self, forge: Forge, answers: dict[str, Any]) -> None:
        super().__init__(forge, 'T', sleep=lambda _s: None)
        self.answers, self.sent = answers, []

    def call(self, method: str, path: str, body: object = None, durable: object = None) -> object:
        del durable
        self.sent.append((method, path, body))
        return self.answers[f'{method} {path}']


def test_on_github_a_created_pr_asks_for_native_auto_merge_as_a_merge_commit_and_on_gitea_nothing() -> None:
    hub = _Asked(
        Forge('github.com', 'o', 'r'), {'GET /repos/o/r/pulls/7': {'node_id': 'PR_n7'}, 'POST /graphql': {'data': {}}}
    )
    assert 'auto-merge enabled' in forgemergecall.auto_merge(hub, 7)
    method, path, body = hub.sent[-1]
    assert (method, path, body['variables']) == ('POST', '/graphql', {'id': 'PR_n7'})
    assert 'enablePullRequestAutoMerge' in body['query']
    assert 'mergeMethod: MERGE' in body['query']
    hub.answers['POST /graphql'] = {'errors': [{'message': 'Auto merge is not allowed for this repository'}]}
    assert 'NOT enabled -- Auto merge is not allowed' in forgemergecall.auto_merge(hub, 7)
    tea = _Asked(Forge('forge.example.org', 'o', 'r'), {})
    assert 'serve tick merges it' in forgemergecall.auto_merge(tea, 7)
    assert tea.sent == []


def test_on_gitea_the_merge_job_merges_a_ready_pr_only_where_merge_is_bound_to_ci(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P3: Gitea's merge job runs the same decision and merges; PLANTED CONTROL: merge on hpc, the job only posts."""
    work, forge, number, head = _pr(tmp_path)
    carry(monkeypatch, HPC_REVIEWED)
    ready(work, forge, number)
    assert forge.merges == [], 'merge bound to hpc: the serve tick merges it'
    carry(monkeypatch, EVERY_CI)
    said = ready(work, forge, number)
    [(merged, body)] = forge.merges
    assert merged == number
    assert (body['Do'], body['head_commit_id'], body['delete_branch_after_merge']) == ('merge', head, False)
    assert said.endswith(
        '; merged; head branch pr/x deleted (its '
        + head[:12]
        + ' is in integrate/main by merge eeeeeeeeeeee); folds cleaned'
    )


def test_with_no_pr_the_door_judges_every_open_pr_into_integration(tmp_path: Path) -> None:
    work, forge, _number, head = _pr(tmp_path)
    elsewhere = 'e' * 40
    forge.add_pull('pr/y', 'main', sha=elsewhere)
    assert forgemergeready.main(['ready'], cwd=work, client=forge) == 0
    assert _merge_ready(forge, head)[0] == 'success'
    assert [one for one in status_list(forge, elsewhere) if one.context == MERGE_READY_CONTEXT] == []


_HUB = Forge('github.com', 'o', 'r')


def _hub_pr(tmp_path: Path, *, green: bool = True) -> tuple[Path, StateForge, int, str]:
    work, head = _work(tmp_path)
    (work / 'pyproject.toml').write_text(_MANIFEST + _INTEGRATOR, encoding='utf-8')
    forge = StateForge(_HUB)
    number = forge.add_pull('pr/x', 'integrate/main', sha=head)
    for context, description in _GREEN if green else _GREEN[:2]:
        forge.login = 'github-actions[bot]' if context == 'tests/review' else 'a'
        status_post(forge, head, context=context, state='success', description=description)
    forge.login = 'github-actions[bot]'
    return work, forge, number, head


def test_on_github_a_ready_pr_is_merged_by_the_job_posting_ready_pinned_to_the_judged_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #15: GitHub refuses auto-merge on an already-mergeable PR, so the job that posts ready merges it."""
    carry(monkeypatch, EVERY_CI)  # the job merges where merge is bound to ci
    work, forge, number, head = _hub_pr(tmp_path)
    hub = _Asked(_HUB, {'GET /repos/o/r/pulls/7': {'node_id': 'PR_n7'},
                        'POST /graphql': {'errors': [{'message': 'Pull request is in unstable status'}]}})  # fmt: skip
    assert 'NOT enabled -- Pull request is in unstable status' in forgemergecall.auto_merge(hub, 7)
    said = ready(work, forge, number)
    assert _merge_ready(forge, head) == ('success', f'{READY} ({MESSAGES_NOT_DECLARED})')  # no message row declared
    [(merged, body)] = forge.merges
    assert merged == number
    assert (body['sha'], body['merge_method']) == (head, 'merge')
    assert body['commit_title'] == f'chore(merge): pr/x into integrate/main (#{number})'
    assert 'Merged-Branch: pr/x' in body['commit_message']
    assert forge.deleted_refs == ['pr/x']
    assert 'merged' in said


def test_on_github_a_red_decision_is_never_merged(tmp_path: Path) -> None:
    """PLANTED CONTROL: the same PR with tests/security green is merged (the test above)."""
    work, forge, number, _head = _hub_pr(tmp_path, green=False)
    ready(work, forge, number)
    assert forge.merges == []


def test_on_github_a_head_moved_since_the_judgment_is_refused_by_the_forge_and_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    carry(monkeypatch, EVERY_CI)  # the job merges where merge is bound to ci
    work, forge, number, head = _hub_pr(tmp_path)
    original = forge.pr_view

    def moved(n: int) -> PullRequest:
        found = original(n)
        forge.pulls[n]['head']['sha'] = 'f' * 40  # a push lands between the judgment and the merge
        return found

    monkeypatch.setattr(forge, 'pr_view', moved)
    with pytest.raises(forgemergeready.NotMerged, match='NOT merged'):
        ready(work, forge, number)
    assert forge.merges == []
    assert forge.deleted_refs == []
    assert _merge_ready(forge, head)[0] == 'success'


def _refusing_deletes(forge: StateForge, monkeypatch: pytest.MonkeyPatch, code: int, said: str) -> None:
    """*forge* answers every ref DELETE with *code* saying *said*; every other call as before."""
    real = forge.call

    def call(method: str, path: str, body: object = None, durable: object = None) -> object:
        if method == 'DELETE' and '/git/refs/heads/' in path:
            refusal = Attempt(1, code, f'{{"message": "{said}"}}', Diagnosis.FORGE_REFUSED)
            raise ForgeCallFailed(Report(('DELETE', 'ref'), (refusal,), 1))
        return real(method, path, body, durable)

    monkeypatch.setattr(forge, 'call', call)


@pytest.mark.parametrize(('code', 'said'), [(422, 'Reference does not exist'), (404, 'Not Found')])
def test_a_merged_pr_whose_head_branch_is_already_gone_is_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, said: str
) -> None:
    """cc-market #12 (2026-11-13): GitHub merged it and auto-deleted the head; already gone is the delete done.

    The door's delete got 422 and said NOT merged, exiting non-zero -- a declaration that lies.
    """
    carry(monkeypatch, EVERY_CI)  # the job merges where merge is bound to ci
    work, forge, number, _head = _hub_pr(tmp_path)
    _refusing_deletes(forge, monkeypatch, code, said)
    line = ready(work, forge, number)
    assert line.endswith(' is in integrate/main by merge eeeeeeeeeeee); folds cleaned'), (
        'already gone is the delete done'
    )
    assert 'NOT merged' not in line
    assert [one[0] for one in forge.merges] == [number]


def test_a_head_branch_delete_refused_for_another_reason_still_surfaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PLANTED CONTROL: a 422 that is not "already gone" is SAID in the merge line, never raised: the merge stands."""
    carry(monkeypatch, EVERY_CI)  # the job merges where merge is bound to ci
    work, forge, number, _head = _hub_pr(tmp_path)
    _refusing_deletes(forge, monkeypatch, 422, 'Reference update failed')
    said = forgemergecall.merge(forge, number, head=forge.pr_view(number).head_sha, message='t', delete_branch=True)
    assert 'head branch pr/x NOT deleted' in said
    assert 'Reference update failed' in said
    forge.pulls[number] |= {'state': 'open', 'merged': False}
    forge.merges.clear()
    line = ready(work, forge, number)
    assert '; merged; head branch pr/x NOT deleted' in line
    assert 'Reference update failed' in line
    assert 'NOT merged' not in line


def test_a_failed_merge_call_on_a_pr_the_forge_holds_merged_is_said_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before NOT merged is said, the PR's state is read: the forge's word, never the failed call's.

    PLANTED CONTROL: the moved-head test above, whose PR stays unmerged, is still NOT merged.
    """
    carry(monkeypatch, EVERY_CI)  # the job merges where merge is bound to ci
    work, forge, number, _head = _hub_pr(tmp_path)

    def lost_answer(_client: Client, n: int, **_kwargs: object) -> None:
        forge.pulls[n] |= {'state': 'closed', 'merged': True}  # the merge landed; its answer did not
        raise ForgeCallFailed(Report(('PUT', 'merge'), (Attempt(1, 502, 'Bad Gateway', Diagnosis.TRANSIENT),), 3))

    monkeypatch.setattr(forgemergeready, 'merge', lost_answer)
    line = ready(work, forge, number)
    assert '; merged, but after it:' in line
    assert 'NOT merged' not in line


def _native(forge: StateForge, number: int) -> None:
    """GitHub's own merge of PR *number*: recorded beside the job's, so a second merge of it would show."""
    forge.merges.append((number, {'native': True}))
    forge.pulls[number] |= {'state': 'closed', 'merged': True}


def _auto_merging(forge: StateForge, monkeypatch: pytest.MonkeyPatch, *, when: str) -> list[str]:
    """*forge* merges a PR natively (GitHub auto-merge) once *when* happens, and refuses 405 a merge of a merged PR.

    *when* is ``'ready'`` (the merge-ready success posts) or ``'call'`` (the job's own merge call arrives: the
    native merge wins the race). Returns the merge calls the job sent.
    """
    real, sent = forge.call, []

    def call(method: str, path: str, body: dict[str, Any] | None = None, durable: object = None) -> object:
        sent_body = body or {}
        number = int(path.split('/pulls/')[1].split('/', maxsplit=1)[0]) if '/pulls/' in path else 0
        decided = sent_body.get('context') == MERGE_READY_CONTEXT
        if method == 'POST' and '/statuses/' in path and decided and when == 'ready':
            answer = real(method, path, body, durable)
            for n, pull in forge.pulls.items():
                if sent_body['state'] == 'success' and pull['head']['sha'] == path.rsplit('/', 1)[1]:
                    _native(forge, n)
            return answer
        if method == 'PUT' and path.endswith('/merge'):
            sent.append(path)
            if when == 'call' and not forge.pulls[number]['merged']:
                _native(forge, number)  # the native merge wins the race
            if forge.pulls[number]['merged']:
                refusal = Attempt(1, 405, '{"message": "Pull Request is not mergeable"}', Diagnosis.FORGE_REFUSED)
                raise ForgeCallFailed(Report(('PUT', path), (refusal,), 1))
        return real(method, path, body, durable)

    monkeypatch.setattr(forge, 'call', call)
    return sent


def test_a_pr_merged_natively_once_posted_ready_is_merged_once_and_said_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """dev-lab #1148: GitHub's auto-merge merged on the posted ready; the job's merge call then got 405, said refused.

    The job reads the PR before merging: already merged is said merged, and no second merge is asked.
    """
    carry(monkeypatch, EVERY_CI)
    work, forge, number, _head = _hub_pr(tmp_path)
    sent = _auto_merging(forge, monkeypatch, when='ready')
    assert forgemergeready.main(['ready', '--pr', str(number)], cwd=work, client=forge) == 0
    assert [one[0] for one in forge.merges] == [number], 'exactly ONE merge'
    assert sent == []
    out = capsys.readouterr().out
    assert 'merged' in out
    assert 'refused' not in out
    assert 'after it' not in out


def test_a_merge_call_refused_because_the_pr_was_merged_meanwhile_is_said_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The native merge lands between the read and the call: the refusal of a merged PR is its merge, not a failure.

    PLANTED CONTROL: the 405 of a still-open PR (the next test) is NOT merged.
    """
    carry(monkeypatch, EVERY_CI)
    work, forge, number, _head = _hub_pr(tmp_path)
    _auto_merging(forge, monkeypatch, when='call')
    line = ready(work, forge, number)
    assert line.endswith('; merged (by the forge before this call); folds cleaned')
    assert 'refused' not in line
    assert [one[0] for one in forge.merges] == [number]


def test_a_ready_pr_the_forge_refuses_to_merge_fails_the_tick_and_the_prs_after_it_are_still_judged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """hosts-config #25 (2026-11-13): green, posted ready, never merged -- and the scheduled job still exited 0.

    PLANTED CONTROL: the second PR, which the forge merges, is merged in the same tick.
    """
    carry(monkeypatch, EVERY_CI)  # the job merges where merge is bound to ci
    work, forge, first, head = _hub_pr(tmp_path)
    second = forge.add_pull('pr/y', 'integrate/main', sha=head)
    real, calls = forgemergeready.merge, []

    def refusing(client: Client, number: int, **kwargs: object) -> None:
        calls.append(number)
        if number == first:
            raise ForgeCallFailed(
                Report(('PUT', 'merge'), (Attempt(1, 405, 'User not allowed to merge PR', Diagnosis.UNCLASSIFIED),), 1)
            )
        real(client, number, **kwargs)

    monkeypatch.setattr(forgemergeready, 'merge', refusing)
    assert forgemergeready.main(['ready'], cwd=work, client=forge) == 2
    assert calls == [first, second], 'the refusal never stops the tick'
    assert [one[0] for one in forge.merges] == [second]
    assert _merge_ready(forge, head)[0] == 'success', 'the decision stands; only the merge was refused'
    err = capsys.readouterr().err
    assert f'#{first} ' in err
    assert 'NOT merged' in err


def test_one_pr_whose_judgment_raises_never_stops_the_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The second of three PRs raises: it is posted ``error`` naming why, the first and third are still judged."""
    work, forge, first, head = _pr(tmp_path)
    stuck = 'b' * 40
    second = forge.add_pull('pr/y', 'integrate/main', sha=stuck)
    third = forge.add_pull('pr/z', 'integrate/main', sha=head)
    judged, real = [], forgemergeready.ready

    def flaky(root: Path, client: Client, number: int) -> str:
        judged.append(number)
        if number == second:
            raise subprocess.TimeoutExpired(['git', 'cat-file', '--batch'], 120)
        return real(root, client, number)

    monkeypatch.setattr(forgemergeready, 'ready', flaky)
    assert forgemergeready.main(['ready'], cwd=work, client=forge) == 2, 'a failed judgment still fails the tick'
    assert judged == [first, second, third]
    [said] = [one for one in status_list(forge, stuck) if one.context == MERGE_READY_CONTEXT]
    assert (said.state, said.description) == (
        'error',
        'could not be judged: `git cat-file --batch` timed out after 120 s',
    )
    assert _merge_ready(forge, head)[0] == 'success'


# --- INTERNAL-ONLY (user ruling 2026-11-05): only an internal PR is merged by the forge ----------------------------


def test_an_internal_pr_over_its_dollar_budget_merges_warned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The reviewing host's trusted record waives the review; the merge says it merged unreviewed."""
    carry(monkeypatch, EVERY_CI)  # the job merges where merge is bound to ci
    work, forge, number, head = _hub_pr(tmp_path)
    status_post(forge, head, context='tests/review', state='pending', description=f'{UNREVIEWED_STATUS} budget')
    forge.issue_comment(number, unreviewed_line('review budget reached: 11.00/10.00 USD'))
    said = ready(work, forge, number)
    state, description = _merge_ready(forge, head)
    assert state == 'success'
    assert 'WARNED -- Unreviewed: review budget reached: 11.00/10.00 USD' in description
    [(merged, body)] = forge.merges
    assert merged == number
    assert 'Unreviewed: review budget reached: 11.00/10.00 USD' in body['commit_message']
    assert '; merged; head branch pr/x deleted' in said


@pytest.mark.parametrize('record', ['trusted', 'none'])
def test_on_gitea_a_review_that_did_not_run_is_ready_warned_never_waiting_on_pending(
    tmp_path: Path, record: str
) -> None:
    """acme-consumer #5490 (2026-11-06): every reviewer was unsupported and the PR waited; it now merges Unreviewed.

    The Merge tick (an Actions job) posts ready, WARNED with the ``Unreviewed:`` line -- never a wait on the pending.
    PLANTED CONTROL: the same pending status with no trusted record is no waiver; it still holds.
    """
    work, forge, number, head = _pr(tmp_path)
    if record == 'trusted':
        forge.login = GITEA_ACTIONS_LOGIN
        forge.issue_comment(number, unreviewed_line('no reviewer returned findings (a unsupported)'))
    forge.login = 'a'
    status_post(forge, head, context='tests/review', state='pending', description=f'{UNREVIEWED_STATUS} x')
    forge.login = GITEA_ACTIONS_LOGIN
    ready(work, forge, number)
    state, description = _merge_ready(forge, head)
    if record == 'trusted':
        assert state == 'success'
        assert 'WARNED -- Unreviewed: no reviewer returned findings (a unsupported)' in description
    else:
        assert state == 'success'  # no waiver, yet the advisory review never holds
        assert 'WARNED -- its advisory review: tests/review is pending: not reviewed' in description


def test_no_review_finding_holds_the_merge_and_a_security_one_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """User rulings 2026-11-06 and 2026-11-11/12: the review is advice; even its security finding merges WARNED.

    The scanner's ``tests/security`` (forgesecurity) is the deterministic gate, not the AI review.
    """
    carry(monkeypatch, EVERY_CI)  # the job merges where merge is bound to ci
    work, forge, number, head = _hub_pr(tmp_path)
    ready(work, forge, number)
    assert _merge_ready(forge, head)[0] == 'success', 'a success carrying HIGH advice is ready'
    (tmp_path / 'security').mkdir()
    work, forge, number, head = _hub_pr(tmp_path / 'security')
    status_post(forge, head, context='tests/review', state='failure', description='security finding(s) F-1')
    ready(work, forge, number)
    state, description = _merge_ready(forge, head)
    assert state == 'success'
    assert 'WARNED -- its advisory review: tests/review is failure: security finding(s) F-1' in description
    assert forge.merges != []


def test_a_unreviewed_status_without_a_trusted_record_is_no_waiver_yet_never_holds(tmp_path: Path) -> None:
    """The record pasted by the PR author waives nothing (no ``Unreviewed:`` line), yet the advisory review merges."""
    work, forge, number, head = _hub_pr(tmp_path)
    status_post(forge, head, context='tests/review', state='pending', description=f'{UNREVIEWED_STATUS} budget')
    forge.login = 'a'
    forge.issue_comment(number, unreviewed_line('review budget reached: 11.00/10.00 USD'))
    forge.login = 'github-actions[bot]'
    ready(work, forge, number)
    state, description = _merge_ready(forge, head)
    assert state == 'success'
    assert 'Unreviewed:' not in description
    assert 'its advisory review' in description


@pytest.mark.parametrize('how', ['non-writer', 'fork'])
def test_an_external_green_pr_is_never_merged_and_waits_on_a_maintainer(tmp_path: Path, how: str) -> None:
    """PLANTED CONTROL: the same green PR by the internal author merges (the GitHub ready test above)."""
    work, forge, number, head = _hub_pr(tmp_path)
    if how == 'fork':
        forge.pulls[number]['head']['repo'] = {'full_name': 'stranger/r'}
    else:
        forge.pulls[number]['user'] = {'login': 'stranger'}
    said = ready(work, forge, number)
    assert _merge_ready(forge, head) == ('pending', EXTERNAL)
    assert forge.merges == []
    assert said.endswith(f'pending: {EXTERNAL}')


@pytest.mark.parametrize(
    ('branch', 'files', 'fork', 'external'),
    [
        ('pr/relock', ['uv.lock'], False, False),
        ('pr/relock', ['uv.lock', 'Cargo.lock', 'rust-toolchain.toml'], False, False),
        # 2026-12-23: three relocks waited nine days on a maintainer for what their own renderers wrote
        ('pr/relock', ['uv.lock', 'AGENTS.md', '.vscode/settings.json', '.claude/hooks/py.cjs'], False, False),
        ('pr/relock', ['uv.lock', '.github/workflows/wheels.yml'], False, False),  # rendered beside a native
        ('pr/relock', ['uv.lock', '.github/workflows/vendor-wheels.yml'], False, False),
        ('pr/relock', ['uv.lock', 'src/x.py'], False, True),  # a relock head carrying code is a stranger's PR
        ('pr/relock', ['uv.lock'], True, True),  # a fork's pr/relock is not the machine's
        ('pr/x', ['uv.lock'], False, True),  # a lock-only PR on any other head is a stranger's PR
    ],
)
def test_the_machine_relock_pr_merges_by_merge_ready_and_nothing_else_by_a_non_writer_does(
    tmp_path: Path, branch: str, files: list[str], *, fork: bool, external: bool
) -> None:
    """The relock app is no collaborator, yet its green lock-only ``pr/relock`` is the forge's to merge.

    Measured 2026-12-14: dev-lab #1955 (author ``app/ops-relock``) waited on EXTERNAL while every other PR went
    red on lock/lag naming it. PLANTED CONTROLS: the same author on another head, with code, or from a fork.
    """
    work, forge, number, head = _hub_pr(tmp_path)
    forge.pulls[number]['user'] = {'login': 'app/ops-relock'}
    forge.pulls[number]['head']['ref'] = branch
    if fork:
        forge.pulls[number]['head']['repo'] = {'full_name': 'stranger/r'}
    forge.files[number] = files
    found = judged(work, forge, load_policy(work), branch=branch, number=number, head=head)
    assert (EXTERNAL in found.missing) is external


@pytest.mark.parametrize(
    ('branch', 'inherited', 'base', 'waits'),
    [
        ('pr/relock', False, 'success', True),
        ('pr/relock', True, 'failure', False),  # the trunk fails it already
        ('pr/relock', False, 'failure', False),  # the trunk's own failures cannot be read: nothing is proven new
        ('pr/x', False, 'success', False),  # a task's head lands red and says so (D166)
    ],
)
def test_the_relock_alone_waits_on_a_failure_it_adds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, branch: str, *, inherited: bool, base: str, waits: bool
) -> None:
    """2026-12-23: a relock landed with 14 new failures it had named, and the accounts that took it crashed."""
    work, forge, number, head = _hub_pr(tmp_path)
    forge.pulls[number]['head']['ref'] = branch
    forge.files[number] = ['uv.lock']
    at = git_out(work, 'merge-base', 'refs/remotes/origin/integrate/main', head)
    status_post(forge, at, context='tests/base', state=base, description='scope=full ran=3 hands=-')
    red = {'tests/base': frozenset({'tests/test_a.py::test_a'})}
    monkeypatch.setattr(forgemerge, 'known_reds', lambda _c, sha: red if sha == head or inherited else {})
    found = judged(work, forge, load_policy(work), branch=branch, number=number, head=head)
    assert any('a relock that adds no failure: tests/base' in one for one in found.missing) is waits
    assert any('tests/base against the base' in one for one in found.notes), 'said either way'


@pytest.mark.parametrize('how', ['non-writer', 'fork'])
def test_gitea_vets_no_author_so_the_serve_tick_has_no_external_pr(tmp_path: Path, how: str) -> None:
    """Gitea is the private forge (user ruling 2026-11-06): nothing on it is external.

    Its Actions token cannot read team rosters, and every team writer's PR read as external. PLANTED CONTROL: the
    same PR on GitHub is external (the test above).
    """
    work, forge, number, head = _pr(tmp_path)
    if how == 'fork':
        forge.pulls[number]['head']['repo'] = {'full_name': 'stranger/r'}
    else:
        forge.pulls[number]['user'] = {'login': 'stranger'}
    found = judged(work, forge, load_policy(work), branch='pr/x', number=number, head=head)
    assert EXTERNAL not in found.missing
    assert found.ready


def test_the_forges_merge_waits_for_the_review_that_says_land(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """D269: the review's own rules are pinned in test_dev_seatreview; here, that the decision asks it."""
    monkeypatch.setattr(forgemerge.seatreview, 'unlanded', lambda *_a: 'no review says LAND')
    work, forge, number, head = _pr(tmp_path)
    found = judged(work, forge, load_policy(work), branch='pr/x', number=number, head=head)
    assert not found.ready
    assert 'no review says LAND' in found.missing
    relock = judged(work, forge, load_policy(work), branch=forgemerge.RELOCK_BRANCH, number=number, head=head)
    assert 'no review says LAND' not in relock.missing


@pytest.mark.parametrize('poster', ['a', 'serve-host', 'github-actions[bot]'])
def test_on_gitea_a_review_success_counts_whoever_posted_it(tmp_path: Path, poster: str) -> None:
    """User ruling 2026-11-06, "Gitea is safe; vetting is for GitHub": an agent's or the serve's success counts.

    PLANTED CONTROL: the same success posted by a non-bot login on GitHub is reported as no review (never waits).
    """
    work, forge, number, head = _pr(tmp_path)
    forge.login = poster
    status_post(forge, head, context='tests/review', state='success', description='reviewed abc: advice; none blocks')
    assert judged(work, forge, load_policy(work), branch='pr/x', number=number, head=head).ready

    (tmp_path / 'hub').mkdir()
    hub_work, hub, hub_number, hub_head = _hub_pr(tmp_path / 'hub')
    hub.login = 'serve-host'
    status_post(hub, hub_head, context='tests/review', state='success', description='reviewed abc: advice; none blocks')
    found = judged(hub_work, hub, load_policy(hub_work), branch='pr/x', number=hub_number, head=hub_head)
    assert found.ready
    assert found.review is not None
    assert 'tests/review' in found.review


def test_a_ready_status_without_a_message_row_says_messages_are_not_declared(tmp_path: Path) -> None:
    work, forge, number, head = _pr(tmp_path)
    ready(work, forge, number)
    state, description = _merge_ready(forge, head)
    assert state == 'success'
    assert description == f'{READY} ({MESSAGES_NOT_DECLARED})'


@pytest.fixture(autouse=True)
def _bound(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Gitea repo merged by its HPC executor (planted); the CI merge tests carry EVERY_CI."""
    carry(monkeypatch, HPC_REVIEWED)


def _decisions(forge: StateForge, head: str) -> list[str]:
    return [one['state'] for one in forge.statuses.get(head, []) if one['context'] == MERGE_READY_CONTEXT]


def test_a_head_judged_waiting_before_its_last_part_settles_is_re_judged_ready_and_merged_on_the_next_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """dev-lab #1066: a part posted after the first judgment is read by the next decision pass, which merges."""
    carry(monkeypatch, EVERY_CI)
    work, head = _work(tmp_path)
    (work / 'pyproject.toml').write_text(_MANIFEST + _INTEGRATOR, encoding='utf-8')
    forge = StateForge(_HUB)
    number = forge.add_pull('pr/x', 'integrate/main', sha=head)
    for context, description in _GREEN[1:]:  # every part but tests/base
        forge.login = 'github-actions[bot]' if context == 'tests/review' else 'a'
        status_post(forge, head, context=context, state='success', description=description)
    forge.login = 'github-actions[bot]'
    status_post(forge, head, context='tests/base', state='pending', description='running')
    assert forgemergeready.main(['ready'], cwd=work, client=forge) == 0
    assert _merge_ready(forge, head)[0] == 'pending'
    assert forge.merges == []
    status_post(forge, head, context='tests/base', state='success', description=_GREEN[0][1])
    assert forgemergeready.main(['ready'], cwd=work, client=forge) == 0
    assert _merge_ready(forge, head)[0] == 'success'
    assert [merged for merged, _ in forge.merges] == [number]


def test_a_decision_that_did_not_change_posts_nothing_new(tmp_path: Path) -> None:
    """PLANTED CONTROL for the test above: an unchanged pass is silent, a changed one posts once."""
    work, forge, number, head = _pr(tmp_path, green=False)
    ready(work, forge, number)
    ready(work, forge, number)
    assert _decisions(forge, head) == ['pending']
    status_post(forge, head, context='tests/security', state='failure', description='a finding')
    ready(work, forge, number)
    ready(work, forge, number)
    assert _decisions(forge, head) == ['pending', 'failure']


def test_a_head_the_checkout_never_fetched_is_fetched_from_its_pull_ref_and_judged(tmp_path: Path) -> None:
    """document-lab#170 at bda0a4f: merge-ready posted error while admission said admissible.

    An earlier run read the PR's NEW head, which its checkout never fetched, and git could not compare it.
    """
    work, forge, number, head = _pr(tmp_path)
    origin = Path(git_out(work, 'remote', 'get-url', 'origin'))
    run_git(origin, 'update-ref', f'refs/pull/{number}/head', head)
    stale = tmp_path / 'stale'
    run_git(tmp_path, 'clone', '-q', '--single-branch', '-b', 'integrate/main', str(origin), str(stale))
    (stale / 'pyproject.toml').write_text((work / 'pyproject.toml').read_text(encoding='utf-8'), encoding='utf-8')
    ready(stale, forge, number)
    assert _merge_ready(forge, head)[0] == 'success', _merge_ready(forge, head)


@pytest.mark.parametrize(
    ('marked', 'landed_by', 'fork', 'external'),
    [
        (True, 'a', False, False),  # the continuation of a trusted, merged PR of the same head
        (False, 'a', False, True),  # an Actions-bot PR without the continue marker is any bot's
        (True, 'stranger', False, True),  # continuing an external PR inherits no trust
        (True, 'a', True, True),  # a fork is external whatever it says
    ],
)
def test_the_continue_workflows_pr_of_a_trusted_landed_pr_is_not_external(
    tmp_path: Path, *, marked: bool, landed_by: str, fork: bool, external: bool
) -> None:
    """LANDED-BRANCH-CONTINUES: the job token opens ``<title> (continues #N)``, author the Actions bot.

    Measured 2026-12-14: cc-config #118 (continuing a trusted, merged PR) waited on EXTERNAL forever. PLANTED
    CONTROLS: the same bot PR without the marker, continuing a stranger's PR, or from a fork.
    """
    work, forge, landed, head = _hub_pr(tmp_path)
    forge.pulls[landed].update(title='feat', state='closed', merged=True, user={'login': landed_by})
    number = forge.add_pull('pr/x', 'integrate/main', sha=head)  # opened after #landed, as continue.yml does
    pull = forge.pulls[number]
    pull['user'] = {'login': 'github-actions[bot]'}
    if marked:
        pull.update(title=f'feat (continues #{landed})', body=f'Continues #{landed}: `pr/x` landed there.')
    if fork:
        pull['head']['repo'] = {'full_name': 'stranger/r'}
    found = judged(work, forge, load_policy(work), branch='pr/x', number=number, head=head)
    assert (EXTERNAL in found.missing) is external
