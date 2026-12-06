"""NO-PUSH-ONTO-A-CLOSED-PR: a push to a branch whose PR the forge closed UNMERGED is refused.

A branch whose PR MERGED takes the push: the forge opens its continuation PR (LANDED-BRANCH-CONTINUES,
:mod:`dev_lab.dev.prcontinue`), so the push is carried. A PR closed unmerged was refused work, and nothing
reopens it: the push would reach no integration branch.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _forge_state import StateForge

from dev_lab.dev.closedpush import RULE, refusals
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import ListingIncomplete, pr_by_head
from dev_lab.dev.netverb import Attempt, Diagnosis, Report

_BASE = 'integrate/main'
_SHA = 'a' * 40
_OLD = 'b' * 40
_PARTIAL = 'closed listing still full at its page bound'


def _line(branch: str) -> str:
    return f'refs/heads/{branch} {_SHA} refs/heads/{branch} {_OLD}\n'


def _judged(forge: StateForge, branch: str) -> list[str]:
    return refusals(Path(), _line(branch), integration=_BASE, client=lambda: forge)


def _close(forge: StateForge, number: int) -> None:
    forge._edit_pull(number, {'state': 'closed'})


def test_a_merged_prs_branch_passes_its_continuation_is_the_forges() -> None:
    forge = StateForge()
    forge._merge(forge.add_pull('pr/x', _BASE), {})
    assert _judged(forge, 'pr/x') == []


def test_a_closed_unmerged_prs_branch_is_refused_naming_the_remedy() -> None:
    """PLANTED CONTROL for the pass above: the same branch, its PR closed unmerged, is refused."""
    forge = StateForge()
    _close(forge, forge.add_pull('pr/x', _BASE))
    found = _judged(forge, 'pr/x')
    assert len(found) == 1
    assert found[0].startswith(f'{RULE}:')
    assert 'closed' in found[0]
    assert 'forge pr create --head pr/x ' not in found[0], 'never a new PR or a push onto the closed head (#1116)'
    assert 'reopen' not in found[0].replace('never reopen', ''), found[0]
    assert 'git merge pr/x' in found[0], "the door merges the work into the task's one branch (D558, #1264)"
    assert 'pr/<task>/integration' in found[0], found[0]
    assert f'merge-base --is-ancestor pr/x origin/{_BASE}' in found[0], 'a folded head names its ancestry check'
    assert 'git branch -d pr/x' in found[0], 'and is deleted once folded (D558)'


def test_an_open_prs_branch_passes() -> None:
    forge = StateForge()
    forge.add_pull('pr/x', _BASE)
    assert _judged(forge, 'pr/x') == []


def test_a_branch_with_no_pr_passes() -> None:
    forge = StateForge()
    _close(forge, forge.add_pull('pr/other', _BASE))
    assert _judged(forge, 'pr/x') == []


_HOSTS = pytest.mark.parametrize('host', ['forge.example.org', 'github.com'])


@_HOSTS
def test_a_closed_old_pr_and_a_new_open_one_pass(host: str) -> None:
    forge = StateForge(Forge(host, 'o', 'r'))
    _close(forge, forge.add_pull('pr/x', _BASE))
    forge.add_pull('pr/x', _BASE)
    assert _judged(forge, 'pr/x') == []


@_HOSTS
def test_an_open_draft_wins_over_an_older_closed_pr_of_the_same_pair(host: str) -> None:
    """The 2026-11-10 defect: closed #6078 and open draft #6151 of one pair, were refused."""
    forge = StateForge(Forge(host, 'o', 'r'))
    _close(forge, forge.add_pull('pr/x', _BASE))
    draft = forge.add_pull('pr/x', _BASE, draft=True)
    assert _judged(forge, 'pr/x') == []
    found = pr_by_head(forge, 'pr/x', _BASE)
    assert found is not None
    assert found.number == draft


@_HOSTS
def test_an_open_pr_wins_over_a_newer_closed_one(host: str) -> None:
    forge = StateForge(Forge(host, 'o', 'r'))
    kept = forge.add_pull('pr/x', _BASE)
    _close(forge, forge.add_pull('pr/x', _BASE))
    found = pr_by_head(forge, 'pr/x', _BASE)
    assert found is not None
    assert found.number == kept


def test_the_pair_lookup_alone_answered_the_closed_pr_planted_control() -> None:
    """PLANTED CONTROL: gitea's pair route, read alone, answers the closed PR: the refusal."""
    forge = StateForge()
    closed = forge.add_pull('pr/x', _BASE)
    _close(forge, closed)
    forge.add_pull('pr/x', _BASE, draft=True)
    assert forge.call('GET', f'{forge.repo}/pulls/integrate%2Fmain/pr/x')['number'] == closed


def test_a_closed_pr_whose_head_branch_was_deleted_is_judged_on_the_pair_routes_answer() -> None:
    """v1 #1116: gitea rewrote #995's head.ref to refs/pull/995/head (label kept the branch); no listing matched."""
    forge = StateForge()
    number = forge.add_pull('pr/x', _BASE)
    _close(forge, number)
    forge.pulls[number]['head'] |= {'ref': f'refs/pull/{number}/head', 'label': 'pr/x'}
    found = _judged(forge, 'pr/x')
    assert len(found) == 1
    assert f'PR #{number}' in found[0]
    assert 'closed unmerged' in found[0]


def test_a_landed_pr_whose_head_was_deleted_and_recreated_passes_on_the_pair_routes_answer() -> None:
    """v1 #3342: a landed PR's deleted then re-created head (D558) is carried on the pair route's MERGED answer.

    Gitea rewrote head.ref, so no listing matches; the pair route answers the merged PR and the push passes.
    """
    forge = StateForge()
    number = forge.add_pull('pr/t/integration', _BASE)
    forge._edit_pull(number, {'state': 'closed', 'merged': True})
    forge.pulls[number]['head'] |= {'ref': f'refs/pull/{number}/head', 'label': 'pr/t/integration'}
    landed = pr_by_head(forge, 'pr/t/integration', _BASE)
    assert landed is not None
    assert landed.merged
    assert _judged(forge, 'pr/t/integration') == []


def test_an_unknown_close_names_the_explicit_read_and_the_stale_venv_door() -> None:
    """A refusal no current code words is a stale checkout venv: the door says how to tell and how to refresh."""

    def partial() -> StateForge:
        raise ListingIncomplete(_PARTIAL)

    found = refusals(Path(), _line('pr/x'), integration=_BASE, client=partial)
    assert 'python -m dev_lab.dev.forge pr list' in found[0], found[0]
    assert 'dev_lab.dev.dep --bootstrap' in found[0], found[0]


def test_an_unreadable_forge_refusal_pushes_nothing_and_names_the_retry_door() -> None:
    """v1 #1116: an incomplete lookup is no confirmed close -- nothing is pushed, the push retries through netverb."""

    def down() -> StateForge:
        raise ForgeCallFailed(Report(('GET', 'pulls'), (Attempt(1, 503, 'down', Diagnosis.FORGE_REFUSED),), 1))

    found = refusals(Path(), _line('pr/x'), integration=_BASE, client=down)
    assert 'pr/task/new-feature' not in found[0], 'an unknown answer never sends the work elsewhere'
    assert 'python -m dev_lab.dev.netverb git push origin pr/x' in found[0], found[0]


def test_an_incomplete_listing_is_the_retry_refusal_not_a_crash() -> None:
    def partial() -> StateForge:
        raise ListingIncomplete(_PARTIAL)

    found = refusals(Path(), _line('pr/x'), integration=_BASE, client=partial)
    assert len(found) == 1
    assert 'ListingIncomplete' in found[0]
    assert 'netverb git push origin pr/x' in found[0], found[0]


def test_a_closed_pr_into_another_base_does_not_judge_the_branch() -> None:
    forge = StateForge()
    _close(forge, forge.add_pull('pr/x', 'elsewhere'))
    assert _judged(forge, 'pr/x') == []


def test_a_deletion_and_the_integration_branch_ask_no_forge() -> None:
    forge = StateForge()
    lines = f'(delete) {"0" * 40} refs/heads/pr/x {_OLD}\n' + _line(_BASE) + 'refs/tags/v1 c refs/tags/v1 d\n'
    assert refusals(Path(), lines, integration=_BASE, client=lambda: forge) == []
    assert forge.asked == []


def test_an_unreadable_forge_refuses_naming_it() -> None:
    def down() -> StateForge:
        raise ForgeCallFailed(Report(('GET', 'pulls'), (Attempt(1, 503, 'down', Diagnosis.FORGE_REFUSED),), 1))

    found = refusals(Path(), _line('pr/x'), integration=_BASE, client=down)
    assert len(found) == 1
    assert 'the forge cannot be read' in found[0]


def test_the_guard_asks_a_bounded_question_per_branch_however_many_prs_closed() -> None:
    """The pair route; for a pair with a PR, one open page and the first recently-updated closed page."""
    forge = StateForge()
    for n in range(120):
        _close(forge, forge.add_pull(f'pr/old{n}', _BASE))
    _close(forge, forge.add_pull('pr/x', _BASE))
    lines = _line('pr/x') + _line('pr/y')
    assert len(refusals(Path(), lines, integration=_BASE, client=lambda: forge)) == 1
    assert len(forge.asked) == 4


@pytest.mark.parametrize('host', ['forge.example.org', 'github.com'])
def test_pr_by_head_answers_the_newest_pr_of_a_head_into_a_base_on_both_forges(host: str) -> None:
    forge = StateForge(Forge(host, 'o', 'r'))
    forge._merge(forge.add_pull('pr/x', _BASE), {})
    newest = forge.add_pull('pr/x', _BASE)
    forge.add_pull('pr/x', 'elsewhere')
    found = pr_by_head(forge, 'pr/x', _BASE)
    assert found is not None
    assert found.number == newest
    assert pr_by_head(forge, 'pr/none', _BASE) is None


def test_a_rate_limited_read_is_retry_after_unknown_naming_the_reset_and_the_door() -> None:
    """v1 #705: a rate-limited PR read is an UNKNOWN state, refused as RETRY-AFTER (never read as closed)."""

    def limited() -> StateForge:
        failed = ForgeCallFailed(
            Report(('GET', 'pulls'), (Attempt(1, 403, 'API rate limit exceeded', Diagnosis.RATE_LIMITED),), 1)
        )
        failed.retry_at = 1_800_000_000.0
        raise failed

    found = refusals(Path(), _line('pr/x'), integration=_BASE, client=limited)
    assert len(found) == 1
    assert found[0].startswith(f'{RULE}: RETRY-AFTER'), found[0]
    assert 'is UNKNOWN (not closed)' in found[0], found[0]
    assert 'rate-limited' in found[0], found[0]
    assert '2027-01-15T08:00:00Z' in found[0], 'the reset time the forge named'
    assert 'python -m dev_lab.dev.netverb git push origin pr/x' in found[0], found[0]
    assert 'closed unmerged' not in found[0], 'unknown is never read as closed'


def test_a_rate_limit_naming_no_reset_says_so() -> None:
    def limited() -> StateForge:
        raise ForgeCallFailed(Report(('GET', 'pulls'), (Attempt(1, 429, 'slow down', Diagnosis.RATE_LIMITED),), 1))

    found = refusals(Path(), _line('pr/x'), integration=_BASE, client=limited)
    assert found[0].startswith(f'{RULE}: RETRY-AFTER'), found[0]
    assert 'named no reset time' in found[0], found[0]


def test_a_closed_task_head_names_the_rescue_push_and_its_fold_into_the_task_branch() -> None:
    """The rescue door: the work goes up under a NEW name and folds into the task's integration branch (D558)."""
    forge = StateForge()
    _close(forge, forge.add_pull('pr/t/feat', _BASE))
    found = _judged(forge, 'pr/t/feat')
    assert len(found) == 1
    assert '`git branch pr/t/feat-2 pr/t/feat` then `git push origin pr/t/feat-2`' in found[0], found[0]
    assert 'fold it into pr/t/integration' in found[0], found[0]
