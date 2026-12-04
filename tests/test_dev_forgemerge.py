"""INTEGRATION-TAKES-ONLY-FORGE-MERGES: the forge merges a green, clean, audit-passing PR -- and nothing else.

Real git repositories (a bare ``origin`` and a clone) and the stateful fake forge; the evidence is the merge the
forge was asked for (or not) and the one integration comment on the PR. Every refusal has its planted control:
the same PR, with the one missing condition supplied, is merged.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from _branch_repos import advance, clone_pair, commit
from _forge_fake import git_out, run_git
from _forge_state import StateForge
from _roles_fixtures import EVERY_CI, HPC_REPO, carry
from test_dev_githook_scripts import _plant_checker

from dev_lab.dev import forgecandidate, forgeintegration, forgemessages
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgeintegration import Ticked, tick
from dev_lab.dev.forgemerge import FORGE_PULL, Decision, decide, merge_message
from dev_lab.dev.forgemergecall import merge
from dev_lab.dev.forgepulls import Marker, marker
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.forgework import ACTIONS_BOT
from dev_lab.dev.lanepolicy import FAMILY_MERGE_SYSTEMS, Policy, policy_from
from dev_lab.dev.reviewgate import github_posted, status_gate
from dev_lab.dev.sessionbranch import MERGED_BRANCH, merged_branch
from dev_lab.dev.trialmerge import trial

_DECLARED = Policy(integration='integrate/main')  # every repo declares its integration branch (D83)

POLICY = dataclasses.replace(_DECLARED, pr_merges_since='0' * 40)
_MANIFEST = "[tool.dev_lab.branchset]\ntrunk = 'main'\nsessions = ['integrate/main']\nephemeral = ['pr/*']\n"


def _green() -> list[dict[str, object]]:
    """Every part PASS and the review posted with no blocking finding open (the family declares a review)."""
    return [
        {'id': 1, 'context': 'tests/base', 'status': 'success', 'description': 'scope=full ran=3 hands=-'},
        {
            'id': 2,
            'context': 'tests/review',
            'status': 'success',
            'description': 'reviewed abc: advice 0 HIGH, 0 MEDIUM, 0 LOW; none blocks',
            'creator': None,
        },  # the review job: a null creator, which Gitea counts as it counts every poster
        {'id': 3, 'context': 'tests/security', 'status': 'success', 'description': 'nothing found'},
        {'id': 4, 'context': 'session-branch', 'status': 'success', 'description': 'pr/x is declared'},
        {'id': 5, 'context': 'pr-current', 'status': 'success', 'description': 'pr/x holds origin/integrate/main'},
    ]


def _statuses(raw: list[dict[str, object]]) -> tuple[CommitStatus, ...]:
    return tuple(
        CommitStatus(str(r['context']), str(r['status']), str(r['description']), '', 1, ACTIONS_BOT) for r in raw
    )


def _tested(tmp_path: Path) -> Path:
    """A clone whose ``integrate/main`` carries a test, so the merge audit has something to audit."""
    _, work = clone_pair(tmp_path)
    (work / 'tests').mkdir()
    advance(work, 'integrate/main', 'tests/test_a.py', 'def test_a():\n    assert True\n')
    (work / 'pyproject.toml').write_text(_MANIFEST, encoding='utf-8')  # the serving checkout's producer
    return work


def _work(tmp_path: Path) -> tuple[Path, str]:
    """A clone whose ``pr/x`` is one commit off main, ``integrate/main`` two ahead of it, and the PR head."""
    work = _tested(tmp_path)
    advance(work, 'integrate/main', 'i.txt', 'i\n', 'feat: i')
    head = advance(work, 'pr/x', 'x.txt', 'x\n', 'feat: x')
    (work / 'pyproject.toml').write_text(_MANIFEST, encoding='utf-8')
    return work, head


def candidate_of(work: Path, number: int, head: str, branch: str = 'pr/x') -> str:
    """The merge candidate the tick builds for PR *number* at *head* (D125 (b)), held locally as the tick would."""
    tip = git_out(work, 'rev-parse', 'origin/integrate/main')
    message = merge_message(branch, number, _DECLARED)
    sha = forgecandidate.build(work, tip, head, trial(work, tip, head).tree, message)
    run_git(work, 'update-ref', forgecandidate.ref(number), sha)
    return sha


def _parts(raw: list[dict[str, object]]) -> list[dict[str, object]]:
    """The test parts of *raw*: what the candidate carries (the head keeps every other status)."""
    return [r for r in raw if forgecandidate.is_part(str(r['context']))]


# --- the decision ---------------------------------------------------------------------------------


def test_a_green_clean_pr_is_ready_and_its_message_names_branch_and_pull(tmp_path: Path) -> None:
    work, head = _work(tmp_path)
    found = decide(
        work,
        POLICY,
        branch='pr/x',
        number=4,
        head=head,
        statuses=_statuses(_green()),
        reviewed=status_gate(github_posted),
    )
    assert found.ready, found.missing
    assert merged_branch(found.message) == 'pr/x'
    assert f'{FORGE_PULL}: 4' in found.message
    assert found.message.startswith('chore(merge): pr/x into integrate/main (#4)')


def test_a_pr_whose_base_failed_is_not_ready_though_review_and_security_pass(tmp_path: Path) -> None:
    """dev-lab#78 (head f661172d): review and security pass, ``tests/base`` and ``tests/base@windows`` FAILED.

    User ruling 2026-11-04: a PR merges only when every part it needs stands green at its head; #78 merged.
    PLANTED CONTROL: the same PR with its parts PASS is ready (``test_a_green_clean_pr_is_ready...``).
    """
    work, head = _work(tmp_path)
    gates = [r for r in _green() if r['context'] != 'tests/base']
    red = 'scope=full ran=5882 hands=workstation:5'
    raw = [
        *gates,
        {'id': 7, 'context': 'tests/base', 'status': 'failure', 'description': red},
        {'id': 8, 'context': 'tests/base@windows', 'status': 'failure', 'description': red},
        {'id': 9, 'context': 'tests/workstation', 'status': 'success', 'description': 'scope=full ran=5 hands=-'},
    ]
    found = decide(
        work, POLICY, branch='pr/x', number=78, head=head, statuses=_statuses(raw), reviewed=status_gate(github_posted)
    )
    assert not found.ready
    assert any(one.startswith('its test parts: ') and 'FAIL' in one for one in found.missing), found.missing


def test_a_pr_whose_every_red_part_is_on_record_merges_into_integration(tmp_path: Path) -> None:
    """RED-INTEGRATION-MERGES (user ruling, repeated; last 2026-11-06): integration MAY be red.

    A head whose parts all RAN merges once every FAIL is on record: one ``Red-On-Record: <part> -- <residual>``
    line in the PR names it. PLANTED CONTROLS: a red part left off the record, a line with no residual, and a
    pending part each still wait.
    """
    work, head = _work(tmp_path)
    gates = [r for r in _green() if r['context'] != 'tests/base']
    red = 'scope=full ran=5882 hands=-'
    raw = [
        *gates,
        {'id': 7, 'context': 'tests/base', 'status': 'failure', 'description': red},
        {'id': 8, 'context': 'tests/base@windows', 'status': 'failure', 'description': red},
    ]

    def judge(record: str, statuses: list[dict[str, object]] = raw) -> Decision:
        return decide(
            work,
            POLICY,
            branch='pr/x',
            number=78,
            head=head,
            statuses=_statuses(statuses),
            reviewed=status_gate(github_posted),
            record=record,
        )

    both = 'Red-On-Record: tests/base -- test_x: 3 subjects\nRed-On-Record: tests/base@windows -- test_x: same\n'
    assert judge(both).ready, judge(both).missing
    one = judge('Red-On-Record: tests/base -- test_x: 3 subjects\n')
    assert any('tests/base@windows' in why for why in one.missing), one.missing
    assert not judge('Red-On-Record: tests/base --\nRed-On-Record: tests/base@windows --\n').ready, 'no residual'
    pending = [*gates, {'id': 7, 'context': 'tests/base', 'status': 'pending', 'description': 'scope=full'}]
    assert not judge('Red-On-Record: tests/base -- a residual\n', pending).ready, 'an unrun part still waits'


def test_a_pr_whose_parts_are_absent_or_pending_waits(tmp_path: Path) -> None:
    """An unsettled part is no green: the PR waits, naming its parts, until every one stands PASS."""
    work, head = _work(tmp_path)
    gates = [r for r in _green() if r['context'] != 'tests/base']
    for part in ('pending', None):
        raw = gates + (
            [{'id': 9, 'context': 'tests/base', 'status': part, 'description': 'scope=full'}] if part else []
        )
        found = decide(
            work,
            POLICY,
            branch='pr/x',
            number=4,
            head=head,
            statuses=_statuses(raw),
            reviewed=status_gate(github_posted),
        )
        assert any(one.startswith('its test parts: ') for one in found.missing), (part, found.missing)


_CHECK = 'check / check (pull_request)'
_CHECKED = dataclasses.replace(POLICY, merge_checks=(_CHECK,))


def _checked(work: Path, head: str, raw: list[dict[str, object]]) -> Decision:
    return decide(
        work, _CHECKED, branch='pr/x', number=4, head=head, statuses=_statuses(raw), reviewed=status_gate(github_posted)
    )


def test_a_repo_declaring_its_merge_check_merges_on_that_check_alone(tmp_path: Path) -> None:
    """User ruling 2026-11-12: a repo with no serve host declares the forge check its merge waits on.

    Its head carries no ``tests/base``, no ``tests/security`` and no head gates -- nothing posts them -- and it is
    ready on the declared check's ``success``. PLANTED CONTROL: the same head with that check red or missing waits.
    """
    work, head = _work(tmp_path)
    review = [r for r in _green() if r['context'] == 'tests/review']
    check = {'id': 9, 'context': _CHECK, 'status': 'success', 'description': 'Successful in 22s'}
    assert _checked(work, head, [*review, check]).ready, _checked(work, head, [*review, check]).missing
    red = _checked(work, head, [*review, {**check, 'status': 'failure', 'description': 'Failure'}])
    assert not red.ready, 'PLANTED CONTROL: a red declared check holds the merge'
    assert not red.waiting
    assert any(one.startswith(f'its merge checks: {_CHECK} FAILED (failure)') for one in red.missing), red.missing
    absent = _checked(work, head, review)
    assert not absent.ready, 'PLANTED CONTROL: a missing declared check holds the merge'
    assert absent.waiting
    assert any(f'{_CHECK} is not yet posted' in one for one in absent.missing), absent.missing


def test_a_declared_check_whose_job_failed_reads_failed_and_a_running_one_reads_pending(tmp_path: Path) -> None:
    """claude-code-config #6 (2026-11-13): a job that ended with no record read "is pending", so everyone waited.

    PLANTED CONTROL both ways: the ``error`` a failed job posts says FAILED and is not waiting; a ``pending`` says
    pending and waits.
    """
    work, head = _work(tmp_path)
    review = [r for r in _green() if r['context'] == 'tests/review']
    error = {'id': 9, 'context': _CHECK, 'status': 'error', 'description': "unreachable: cannot run 'npm'"}
    failed = _checked(work, head, [*review, error])
    assert not failed.waiting
    assert any(f"{_CHECK} FAILED (error): unreachable: cannot run 'npm'" in one for one in failed.missing)
    running = _checked(work, head, [*review, {**error, 'status': 'pending', 'description': 'running'}])
    assert running.waiting
    assert any(f'{_CHECK} is pending: running' in one for one in running.missing), running.missing
    assert not any('FAILED' in one for one in running.missing)


def test_a_declared_merge_check_is_not_satisfied_by_the_serve_parts(tmp_path: Path) -> None:
    """Every serve-posted status green is no stand-in for the declared check: it still waits on it."""
    work, head = _work(tmp_path)
    found = _checked(work, head, _green())
    assert not found.ready
    assert any(one.startswith('its merge checks: ') for one in found.missing), found.missing


def test_a_conflicting_pr_waits_and_says_merge_integration_into_the_branch(tmp_path: Path) -> None:
    """PLANTED control: once integration is merged into the branch, the same PR is ready."""
    work = _tested(tmp_path)
    advance(work, 'integrate/main', 'c.txt', 'ours\n')
    run_git(work, 'checkout', '-q', '-B', 'pr/x', 'origin/main')
    head = commit(work, 'c.txt', 'theirs\n')
    found = decide(
        work,
        POLICY,
        branch='pr/x',
        number=4,
        head=head,
        statuses=_statuses(_green()),
        reviewed=status_gate(github_posted),
    )
    assert not found.ready
    (why,) = found.missing
    assert '`c.txt`' in why
    assert 'merge `integrate/main` into the branch' in why
    declared = 'merge integration\n\nc.txt: simpler-side -- the branch holds the live value\n'
    run_git(work, 'merge', '-q', '-X', 'ours', '-m', declared, 'origin/integrate/main')
    synced = git_out(work, 'rev-parse', 'HEAD')
    assert decide(
        work,
        POLICY,
        branch='pr/x',
        number=4,
        head=synced,
        statuses=_statuses(_green()),
        reviewed=status_gate(github_posted),
    ).ready


def test_a_pr_whose_head_holds_an_undeclared_conflicted_merge_waits_naming_it(tmp_path: Path) -> None:
    """MERGE-RESOLUTION-DECLARED on the forge: a merge no client hook met is refused by sha, file and remedy.

    PLANTED control: the declared redo of the same merge is ready (the test above).
    """
    work = _tested(tmp_path)
    advance(work, 'integrate/main', 'c.txt', 'ours\n')
    run_git(work, 'checkout', '-q', '-B', 'pr/x', 'origin/main')
    commit(work, 'c.txt', 'theirs\n')
    run_git(work, 'merge', '-q', '-X', 'ours', '--no-edit', 'origin/integrate/main')
    synced = git_out(work, 'rev-parse', 'HEAD')
    found = decide(
        work,
        POLICY,
        branch='pr/x',
        number=4,
        head=synced,
        statuses=_statuses(_green()),
        reviewed=status_gate(github_posted),
    )
    (why,) = found.missing
    assert f'merge {synced[:12]}' in why
    assert 'c.txt: not declared' in why
    assert 'redo that merge' in why


def test_the_merge_door_is_a_merge_commit_pinned_to_the_judged_head() -> None:
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', sha='a' * 40)
    merge(forge, number, head='a' * 40, message=merge_message('pr/x', number, POLICY), delete_branch=True)
    ((merged, body),) = forge.merges
    assert merged == number
    assert body['Do'] == 'merge'
    assert body['head_commit_id'] == 'a' * 40
    assert forge.deleted_refs == ['pr/x'], 'merged at its tip: the head is deleted losslessly'
    assert f'{MERGED_BRANCH}: pr/x' in body['MergeMessageField']


def test_on_github_the_merge_door_puts_a_merge_commit_pinned_to_the_head() -> None:
    github = StateForge(Forge('github.com', 'o', 'r'))
    number = github.add_pull('pr/x', 'integrate/main', sha='a' * 40)
    merge(github, number, head='a' * 40, message='subject\n\nbody', delete_branch=False)
    assert github.merges == [
        (number, {'commit_title': 'subject', 'commit_message': 'body', 'sha': 'a' * 40, 'merge_method': 'merge'})
    ]
    assert github.deleted_refs == []


def test_only_a_forced_merge_overrides_a_gitea_required_check() -> None:
    """PLANTED: the ordinary door never forces -- a required check still holds every merge but break-glass's."""
    forge = StateForge()
    plain, forced = (forge.add_pull(name, 'integrate/main', sha='a' * 40) for name in ('pr/x', 'pr/y'))
    merge(forge, plain, head='a' * 40, message='subject\n\nbody', delete_branch=False)
    merge(forge, forced, head='a' * 40, message='subject\n\nbody', delete_branch=False, force=True)
    (_, unforced), (_, overriding) = forge.merges
    assert 'force_merge' not in unforced
    assert overriding['force_merge'] is True


def test_on_github_a_forced_merge_sends_no_flag_since_the_bypass_actor_is_the_ruleset_s() -> None:
    github = StateForge(Forge('github.com', 'o', 'r'))
    number = github.add_pull('pr/x', 'integrate/main', sha='a' * 40)
    merge(github, number, head='a' * 40, message='subject\n\nbody', delete_branch=False, force=True)
    ((_, body),) = github.merges
    assert set(body) == {'commit_title', 'commit_message', 'sha', 'merge_method'}


# --- the tick -------------------------------------------------------------------------------------


def _tick(work: Path, forge: StateForge, head: str, policy: Policy) -> tuple[str, ...]:
    return tick(work, forge, policy, fetch_pull=lambda _r, _m, _n: head).lines


def test_the_tick_merges_a_green_pr_once_declared_and_never_without(tmp_path: Path) -> None:
    """PLANTED control: the same green PR is only REPORTED where ``pr_merges_since`` is not declared."""
    work, head = _work(tmp_path)
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', sha=head)
    forge.statuses[head] = _green()
    forge.statuses[candidate_of(work, number, head)] = _parts(_green())
    _tick(work, forge, head, _DECLARED)
    assert forge.merges == []
    _tick(work, forge, head, POLICY)
    ((merged, _),) = forge.merges
    assert merged == number
    assert forge.deleted_refs == ['pr/x'], 'a pr/* head is ephemeral: deleted losslessly after the merge'
    (comment,) = forge.comments[number]
    assert marker(Marker.INTEGRATION) in comment['body']
    assert 'merged by the forge' in comment['body']


def test_the_tick_leaves_the_merge_to_a_repo_s_merge_job_and_still_says_the_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P3: merge bound to ci -- its Gitea job merges; PLANTED CONTROL: the test above (merge on hpc) merges."""
    work, head = _work(tmp_path)
    carry(monkeypatch, EVERY_CI)
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', sha=head)
    forge.statuses[head] = _green()
    _tick(work, forge, head, POLICY)
    assert forge.merges == []
    (comment,) = forge.comments[number]
    assert 'ready: its CI merge job merges it' in comment['body']


def test_a_pr_with_a_failed_part_stays_open(tmp_path: Path) -> None:
    """A red ``tests/<part>`` holds the merge into integration (user ruling 2026-11-04)."""
    work, head = _work(tmp_path)
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', sha=head)
    red = {'id': 1, 'context': 'tests/base', 'status': 'failure', 'description': 'scope=full ran=3 hands=-'}
    forge.statuses[head] = _green()  # green at its head: the candidate's red part holds it (D125 (b))
    forge.statuses[candidate_of(work, number, head)] = [red]
    _tick(work, forge, head, POLICY)
    assert forge.merges == []
    assert forge.pulls[number]['state'] == 'open'


def test_an_unsafe_pr_stays_open_with_what_is_missing_in_its_one_comment(tmp_path: Path) -> None:
    work, head = _work(tmp_path)
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', sha=head)
    unsafe = {'id': 3, 'context': 'tests/security', 'status': 'failure', 'description': 'B602 shell=True'}
    forge.statuses[head] = [*(r for r in _green() if r['context'] != 'tests/security'), unsafe]
    forge.statuses[candidate_of(work, number, head)] = _parts(_green())
    _tick(work, forge, head, POLICY)
    _tick(work, forge, head, POLICY)
    assert forge.merges == []
    assert forge.pulls[number]['state'] == 'open'
    (comment,) = forge.comments[number]
    assert 'the forge merges it once it has: its security check' in comment['body']


# --- the verb -------------------------------------------------------------------------------------


def test_the_integration_verb_prints_the_tick_lines_before_the_branch_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``forge integration`` is the integrator's whole loop, so its rendering is part of the flow.

    PLANTED control: the same tick with no child prints the one placeholder line instead.
    """
    root = tmp_path

    class Row:
        def line(self) -> str:
            return 'deletable  local  pr/gone  landed'

    monkeypatch.setattr(forgeintegration, 'client_for', lambda _root: object())
    monkeypatch.setattr(forgeintegration, 'load_policy', lambda _root: POLICY)
    monkeypatch.setattr(forgeintegration, 'tick', lambda *_a, **_k: Ticked(('pr/x #4: merged by the forge',), ()))
    monkeypatch.setattr(forgeintegration, 'listing', lambda *_a, **_k: (Row(),))
    assert forgeintegration.main([], cwd=root, fetch=lambda _root: None) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == [
        '[integration] pr/x #4: merged by the forge',
        '[integration] branch: deletable  local  pr/gone  landed',
    ]

    monkeypatch.setattr(forgeintegration, 'tick', lambda *_a, **_k: Ticked((), ()))
    monkeypatch.setattr(forgeintegration, 'listing', lambda *_a, **_k: ())
    assert forgeintegration.main([], cwd=root, fetch=lambda _root: None) == 0
    assert capsys.readouterr().out.strip() == '[integration] no open child branch'


# --- the commit messages, judged at the merge by the repo's own declared row ----------------------

_CZ_ROW = (
    '[tool.dev_lab.hooks]\npre-push = [{ id = "message-range", run = ["python", "-m", "dev_lab.dev.githooks", '
    '"script", "cz-push-range"], always_run = true, refs = "^refs/heads/", env = { LAB_CZ_BASE_REF = '
    '"origin/integrate/main" } }]\n'
)


@pytest.mark.parametrize(('message', 'mergeable'), [('data(x): y', False), ('feat(x): y', True)])
def test_a_pr_whose_commit_message_is_off_format_is_NOT_mergeable(
    tmp_path: Path, message: str, *, mergeable: bool
) -> None:
    """A worktree without hooks (no venv: the hooks never ran) cannot land ``data(x): y``.

    PLANTED CONTROL: the same PR with a conventional subject is ready.
    """
    work, _ = _work(tmp_path)
    (work / 'pyproject.toml').write_text(_MANIFEST + _CZ_ROW, encoding='utf-8')
    head = advance(work, 'pr/x', 'y.txt', 'y\n', message)
    _plant_checker(work)
    found = decide(
        work,
        POLICY,
        branch='pr/x',
        number=4,
        head=head,
        statuses=_statuses(_green()),
        reviewed=status_gate(github_posted),
    )
    assert found.ready is mergeable, found.missing
    if not mergeable:
        assert any(one.startswith('conventional commit messages') and "'data(x): y'" in one for one in found.missing), (
            found.missing
        )


def test_a_repo_declaring_no_message_row_is_not_judged_on_messages(tmp_path: Path) -> None:
    work, _ = _work(tmp_path)
    head = advance(work, 'pr/x', 'y.txt', 'y\n', 'data(x): y')
    found = decide(
        work,
        POLICY,
        branch='pr/x',
        number=4,
        head=head,
        statuses=_statuses(_green()),
        reviewed=status_gate(github_posted),
    )
    assert found.ready, found.missing


# --- a review that did not run warns and merges (user rulings 2026-11-05, 2026-11-06) ----------------

_UNREVIEWED = 'Unreviewed: no reviewer returned findings (a unsupported)'


def _unreviewed_review(raw: list[dict[str, object]]) -> list[dict[str, object]]:
    """*raw* with ``tests/review`` the pending the serve posts for a review that did not run: never a success."""
    review = {
        'id': 2,
        'context': 'tests/review',
        'status': 'pending',
        'description': 'not reviewed, merges unreviewed: x',
    }
    return [review if r['context'] == 'tests/review' else r for r in raw]


def test_a_unreviewed_review_with_green_tests_merges_warned_in_its_message(tmp_path: Path) -> None:
    work, head = _work(tmp_path)
    found = decide(
        work, POLICY, branch='pr/x', number=4, head=head, statuses=_statuses(_unreviewed_review(_green())),
        reviewed=status_gate(github_posted), waiver=_UNREVIEWED,
    )  # fmt: skip
    assert found.ready, found.missing
    assert found.unreviewed == _UNREVIEWED
    assert _UNREVIEWED in found.message
    assert merged_branch(found.message) == 'pr/x'


def test_a_unreviewed_review_with_red_tests_does_not_merge(tmp_path: Path) -> None:
    work, head = _work(tmp_path)
    raw = [r for r in _unreviewed_review(_green()) if r['context'] != 'tests/base']
    raw.append({'id': 7, 'context': 'tests/base', 'status': 'failure', 'description': 'scope=full ran=3 hands=-'})
    found = decide(
        work, POLICY, branch='pr/x', number=4, head=head, statuses=_statuses(raw),
        reviewed=status_gate(github_posted), waiver=_UNREVIEWED,
    )  # fmt: skip
    assert not found.ready
    assert any(one.startswith('its test parts: ') for one in found.missing), found.missing
    assert not any(one.startswith('its review: ') for one in found.missing), found.missing


def test_a_review_finding_with_no_waiver_never_blocks_and_is_reported(tmp_path: Path) -> None:
    """The review is ADVISORY (user rulings 2026-11-11/12): no waiver needed; the decision reports it, unwaived."""
    work, head = _work(tmp_path)
    raw = [
        {**r, 'status': 'failure', 'description': 'security finding(s) F-1'} if r['context'] == 'tests/review' else r
        for r in _green()
    ]
    for statuses in (raw, _unreviewed_review(_green())):  # a status saying "unreviewed" is no waiver: the record is
        found = decide(
            work, POLICY, branch='pr/x', number=4, head=head, statuses=_statuses(statuses),
            reviewed=status_gate(github_posted),
        )  # fmt: skip
        assert found.ready, found.missing
        assert found.review is not None
        assert not found.unreviewed
        assert 'Unreviewed' not in found.message


def test_a_missing_integration_ref_is_a_NAMED_reason_never_a_crash(tmp_path: Path) -> None:
    work, head = _work(tmp_path)
    (work / 'pyproject.toml').write_text(_MANIFEST + _CZ_ROW, encoding='utf-8')
    said = forgemessages.message_wait(work, 'refs/remotes/origin/no-such-branch', head)
    assert said is not None
    assert 'no-such-branch' in said
    assert 'does not resolve' in said


def test_a_message_check_past_its_timeout_is_a_NAMED_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    work, head = _work(tmp_path)
    (work / 'pyproject.toml').write_text(_MANIFEST + _CZ_ROW, encoding='utf-8')
    monkeypatch.setattr(forgemessages, 'MESSAGE_TIMEOUT_S', 0.001)
    said = forgemessages.message_wait(work, 'refs/remotes/origin/integrate/main', head)
    assert said is not None
    assert 'timed out' in said


def test_a_ready_decision_with_no_message_row_SAYS_messages_are_not_declared(tmp_path: Path) -> None:
    work, head = _work(tmp_path)
    found = decide(
        work,
        POLICY,
        branch='pr/x',
        number=4,
        head=head,
        statuses=_statuses(_green()),
        reviewed=status_gate(github_posted),
    )
    assert found.ready, found.missing
    assert 'messages: not declared' in found.notes


def test_a_failed_head_gate_holds_the_merge(tmp_path: Path) -> None:
    """User ruling 2026-11-07: the push rows' forge statuses gate the merge, so a consumer's stale hook disarms nothing.

    PLANTED CONTROL: the same PR with every gate ``success`` merges (the green tests above).
    """
    work, head = _work(tmp_path)
    forge = StateForge()
    number = forge.add_pull('pr/x', 'integrate/main', sha=head)
    red = {'id': 9, 'context': 'session-branch', 'status': 'failure', 'description': 'session-branch refused'}
    forge.statuses[head] = [*(r for r in _green() if r['context'] != 'session-branch'), red]
    _tick(work, forge, head, POLICY)
    assert forge.merges == []
    (comment,) = forge.comments[number]
    assert 'its head gates: session-branch is failure: session-branch refused' in comment['body']


def test_a_stale_head_is_an_alarm_never_a_merge_wait(tmp_path: Path) -> None:
    """W5 (dev-lab#644): a red ``pr-current`` is NAMED in the decision's notes and holds nothing.

    PLANTED CONTROL: a red ``session-branch`` beside it still holds the merge (above).
    """
    work, head = _work(tmp_path)
    red = {'id': 9, 'context': 'pr-current', 'status': 'failure', 'description': 'lacks integrate/main'}
    statuses = [*(r for r in _green() if r['context'] != 'pr-current'), red]
    found = decide(
        work, POLICY, branch='pr/x', number=8, head=head, statuses=_statuses(statuses),
        reviewed=status_gate(github_posted),
    )  # fmt: skip
    assert found.ready, found.missing
    assert 'alarms, never a merge condition: pr-current is failure: lacks integrate/main' in found.notes


#: document-lab#8's head: ``tests/base`` and ``tests/base@windows`` PASS, handing ``gpu ocr vendor windows``.
_HANDS = 'scope=full ran=339 hands=gpu:1,ocr:1,vendor:3,windows:14'
_BASE_ROWS = (
    {'id': 7, 'context': 'tests/base', 'status': 'success', 'description': _HANDS},
    {'id': 8, 'context': 'tests/base@windows', 'status': 'success', 'description': _HANDS},
)
_WINDOWS_ABSENT = {'id': 9, 'context': 'tests/windows', 'status': 'pending', 'description': 'absent: no job settled'}
_WINDOWS_RED = {'id': 9, 'context': 'tests/windows', 'status': 'failure', 'description': 'scope=full ran=14 hands=-'}
_WINDOWS_PASS = {**_WINDOWS_RED, 'status': 'success'}


def _judge_parts(work: Path, head: str, raw: list[dict[str, object]], policy: Policy = POLICY) -> Decision:
    """*raw* (every gate green but the parts it names) judged under *policy*."""
    gates = [r for r in _green() if r['context'] != 'tests/base']
    return decide(
        work, policy, branch='pr/x', number=8, head=head, statuses=_statuses([*gates, *raw]),
        reviewed=status_gate(github_posted),
    )  # fmt: skip


def test_the_merge_systems_default_to_the_family_declaration_and_an_unknown_os_is_refused() -> None:
    table = '[tool.dev_lab.integrator]\nintegration = "integrate/main"\n'
    assert policy_from(table, 'here').merge_systems == FAMILY_MERGE_SYSTEMS == ('windows',)
    assert policy_from(f'{table}merge_systems = []\n', 'here').merge_systems == ()
    with pytest.raises(ValueError, match=r"merge_systems in here names \['solaris'\].*\['linux', 'macos', 'windows'\]"):
        policy_from(f'{table}merge_systems = ["solaris"]\n', 'here')


def test_windows_gates_the_merge_as_base_does(tmp_path: Path) -> None:
    """USER RULING 2026-11-27 (dev-lab #1045): under the family's merge systems, Windows is a merge condition.

    ``tests/windows`` RED or absent holds the merge as a red or absent ``tests/base`` does; a resource's part (``gpu``)
    is still a hand part, named and never waited on. PLANTED CONTROL: the same head with ``tests/windows`` PASS merges.
    """
    work, head = _work(tmp_path)
    red = _judge_parts(work, head, [*_BASE_ROWS, _WINDOWS_RED])
    assert not red.ready, 'a PR whose tests/windows FAILs is not merge-ready'
    assert any('tests/windows' in one for one in red.missing), red.missing
    assert not _judge_parts(work, head, [*_BASE_ROWS, _WINDOWS_ABSENT]).ready, 'an absent tests/windows waits'
    hosted_red = [_BASE_ROWS[0], {**_BASE_ROWS[1], 'status': 'failure'}, _WINDOWS_PASS]
    assert not _judge_parts(work, head, hosted_red).ready, 'a red tests/base@windows holds the merge'
    passed = _judge_parts(work, head, [*_BASE_ROWS, _WINDOWS_PASS])
    assert passed.ready, passed.missing
    (note,) = [one for one in passed.notes if one.startswith('hand parts, tested later')]
    assert 'tests/gpu not posted' in note, note
    assert 'tests/windows' not in note, note


def test_a_repo_declaring_no_merge_system_tests_windows_later(tmp_path: Path) -> None:
    """A repo may declare its merge systems (``[tool.dev_lab.integrator] merge_systems``); ``[]`` gates on base alone.

    Then ``tests/windows`` and ``tests/base@windows`` are hand parts: absent or RED, NAMED in the notes, holding
    nothing.
    PLANTED CONTROL: a missing ``tests/base`` still holds it.
    """
    work, head = _work(tmp_path)
    alone = dataclasses.replace(POLICY, merge_systems=())
    for hand in (_WINDOWS_ABSENT, _WINDOWS_RED):
        found = _judge_parts(work, head, [_BASE_ROWS[0], {**_BASE_ROWS[1], 'status': 'failure'}, hand], alone)
        assert found.ready, found.missing
        (note,) = [one for one in found.notes if one.startswith('hand parts, tested later')]
        assert 'tests/windows' in note, note
        assert 'tests/base@windows FAIL' in note, note
    assert not _judge_parts(work, head, [_BASE_ROWS[1], _WINDOWS_ABSENT], alone).ready, 'CONTROL: base still gates'


def test_macos_is_tested_later_under_the_family_default(tmp_path: Path) -> None:
    """The family's merge systems name Windows alone: a red ``tests/base@macos`` is named, never waited on.

    PLANTED CONTROL: a repo declaring macOS among its merge systems is held by the same red row.
    """
    work, head = _work(tmp_path)
    macos_red = {'id': 10, 'context': 'tests/base@macos', 'status': 'failure', 'description': _HANDS}
    raw = [*_BASE_ROWS, _WINDOWS_PASS, macos_red]
    found = _judge_parts(work, head, raw)
    assert found.ready, found.missing
    assert any('tests/base@macos FAIL' in one for one in found.notes), found.notes
    gating = dataclasses.replace(POLICY, merge_systems=('macos', 'windows'))
    assert not _judge_parts(work, head, raw, gating).ready, 'CONTROL: a declared merge system gates'


def test_an_environment_or_scheduling_result_never_holds_the_merge(tmp_path: Path) -> None:
    """W5 (dev-lab#644): a part released ``error`` under a non-code class is requeued, and the merge never waits on it.

    PLANTED CONTROLS: the same part released ``class=code``, judged ``failure``, or ``error`` naming no class holds.
    """
    work, head = _work(tmp_path)

    def judge(state: str, description: str) -> Decision:
        part = {'id': 1, 'context': 'tests/base', 'status': state, 'description': description}
        raw = [part, *(r for r in _green() if r['context'] != 'tests/base')]
        return decide(
            work, POLICY, branch='pr/x', number=8, head=head, statuses=_statuses(raw),
            reviewed=status_gate(github_posted),
        )  # fmt: skip

    for owner in ('scheduling', 'environment', 'part-refusal', 'network'):
        found = judge('error', f'released: no grant had room class={owner}')
        assert found.ready, (owner, found.missing)
    assert not judge('error', 'released: a defect of the commit class=code').ready, 'CONTROL: the code'
    assert not judge('failure', 'scope=full ran=3 hands=-').ready, 'CONTROL: a judged FAIL'
    assert not judge('error', 'released: something').ready, 'CONTROL: an unowned error'


@pytest.fixture(autouse=True)
def _hpc_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    """These repos are served by an HPC executor: the family binds tests, merge and prune there (planted)."""
    carry(monkeypatch, HPC_REPO)


def test_a_head_adding_a_crate_waits_for_its_measured_port_record(tmp_path: Path) -> None:
    """MEASURE-BEFORE-PORTING: a new ``Cargo.toml`` with no measured ``Port-Measured:`` trailer holds the merge.

    PLANTED CONTROL: the same crate whose commit carries the measured trailer is ready.
    """
    work = _tested(tmp_path)
    (work / 'rust' / 'fast').mkdir(parents=True)
    head = advance(work, 'pr/x', 'rust/fast/Cargo.toml', '[package]\nname = "fast"\n', 'feat: fast')
    (work / 'pyproject.toml').write_text(_MANIFEST, encoding='utf-8')
    found = decide(
        work,
        POLICY,
        branch='pr/x',
        number=4,
        head=head,
        statuses=_statuses(_green()),
        reviewed=status_gate(github_posted),
    )
    assert any('MEASURE-BEFORE-PORTING' in one and 'rust/fast/Cargo.toml' in one for one in found.missing), (
        found.missing
    )
    head = advance(work, 'pr/x', 'n.txt', 'n\n', 'perf: fast\n\nPort-Measured: python 18.7 us -> rust 9.08 us, 2.1x')
    (work / 'pyproject.toml').write_text(_MANIFEST, encoding='utf-8')
    found = decide(
        work,
        POLICY,
        branch='pr/x',
        number=4,
        head=head,
        statuses=_statuses(_green()),
        reviewed=status_gate(github_posted),
    )
    assert found.ready, found.missing
