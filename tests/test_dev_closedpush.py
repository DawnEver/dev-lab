"""NO-PUSH-ONTO-A-CLOSED-PR: a push to a branch whose PR the forge closed UNMERGED is refused.

A branch whose PR MERGED takes the push: the forge opens its continuation PR (LANDED-BRANCH-CONTINUES,
:mod:`dev_lab.dev.prcontinue`), so the push is carried. A PR closed unmerged was refused work, and nothing
reopens it: the push would reach no integration branch.
"""

from __future__ import annotations

import io
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from _forge_state import StateForge

from dev_lab.dev import closedpush
from dev_lab.dev._walls_text import names_its_door
from dev_lab.dev.closedpush import RULE, refusals
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgefailure import ForgeCallFailed, RateLimit
from dev_lab.dev.forgepulls import ListingIncomplete, pr_by_head
from dev_lab.dev.lanepolicy import IntegrationNotDeclared, KitOlderThanDeclaration, policy_from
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
    """A refusal no current code words is a stale checkout venv: the door says how to tell and how to refresh.

    An unreadable forge that is no rate limit still refuses (an incomplete listing fails open, below).
    """

    def unreadable() -> StateForge:
        raise ForgeCallFailed(Report(('GET', 'pulls'), (Attempt(1, 502, 'bad gateway', Diagnosis.FORGE_REFUSED),), 1))

    found = refusals(Path(), _line('pr/x'), integration=_BASE, client=unreadable)
    assert 'python -m dev_lab.dev.forge pr list' in found[0], found[0]
    assert 'dev_lab.dev.dep --bootstrap' in found[0], found[0]


def test_an_unreadable_forge_refusal_pushes_nothing_and_names_the_retry_door() -> None:
    """v1 #1116: an incomplete lookup is no confirmed close -- nothing is pushed, the push retries through netverb."""

    def down() -> StateForge:
        raise ForgeCallFailed(Report(('GET', 'pulls'), (Attempt(1, 503, 'down', Diagnosis.FORGE_REFUSED),), 1))

    found = refusals(Path(), _line('pr/x'), integration=_BASE, client=down)
    assert 'pr/task/new-feature' not in found[0], 'an unknown answer never sends the work elsewhere'
    assert 'python -m dev_lab.dev.netverb git push origin pr/x' in found[0], found[0]


def test_an_incomplete_listing_fails_open_with_a_warning_naming_the_disagreement(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A reachable forge whose listing and pair route disagree can never decide: the wall opens, loudly."""

    def partial() -> StateForge:
        raise ListingIncomplete(_PARTIAL)

    assert refusals(Path(), _line('pr/x'), integration=_BASE, client=partial) == []
    warned = capsys.readouterr().err
    assert 'WARNING' in warned
    assert 'ListingIncomplete' in warned
    assert 'pr list --state all --head pr/x' in warned, warned


_PRIOR = 'c' * 40


def _incarnation(ancestors: set[tuple[str, str]]) -> Callable[[str, str], bool | None]:
    return lambda old, new: (old, new) in ancestors


def test_a_recreated_branch_whose_old_closed_pr_head_is_no_ancestor_passes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """D620/D598: the head was deleted then recreated; the old closed PR governs a previous incarnation only."""
    forge = StateForge()
    number = forge.add_pull('pr/t/integration', _BASE, sha=_PRIOR)
    _close(forge, number)
    forge.pulls[number]['head'] |= {'ref': f'refs/pull/{number}/head', 'label': 'pr/t/integration'}
    found = refusals(
        Path(), _line('pr/t/integration'), integration=_BASE, client=lambda: forge, is_ancestor=_incarnation(set())
    )
    assert found == []
    assert f'#{number}' in capsys.readouterr().err


def test_a_closed_pr_whose_head_is_an_ancestor_of_the_push_still_refuses() -> None:
    """PLANTED CONTROL: the same closed PR, its head in the pushed history, still governs."""
    forge = StateForge()
    _close(forge, forge.add_pull('pr/x', _BASE, sha=_PRIOR))
    found = refusals(
        Path(), _line('pr/x'), integration=_BASE, client=lambda: forge, is_ancestor=_incarnation({(_PRIOR, _SHA)})
    )
    assert len(found) == 1
    assert 'Door:' in found[0]


def test_an_unknown_ancestry_still_refuses() -> None:
    forge = StateForge()
    _close(forge, forge.add_pull('pr/x', _BASE, sha=_PRIOR))
    found = refusals(Path(), _line('pr/x'), integration=_BASE, client=lambda: forge, is_ancestor=lambda _o, _n: None)
    assert len(found) == 1


def test_the_closed_listing_is_read_past_a_short_page_a_forge_capped_below_the_asked_size() -> None:
    """A gitea serving fewer than asked per page (MAX_RESPONSE_ITEMS) ended the read on page 1: read to empty."""
    forge = StateForge()
    _close(forge, forge.add_pull('pr/x', _BASE))  # the pair route's answer: the pair's OLDEST PR
    target = forge.add_pull('pr/x', _BASE, sha=_PRIOR)
    _close(forge, target)
    for n in range(40):
        _close(forge, forge.add_pull(f'pr/later{n}', _BASE))
    capped = forge._page

    def page(items: list[dict[str, Any]], query: dict[str, str]) -> list[dict[str, Any]]:
        return capped(items, query | {'limit': '30', 'page': query.get('page', '1')})

    forge._page = page  # type: ignore[method-assign]
    found = pr_by_head(forge, 'pr/x', _BASE)
    assert found is not None
    assert found.number == target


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


def test_a_closed_feature_head_folds_into_the_task_branch_and_pushes_no_new_name() -> None:
    """D103: the work is merged into the task's integration branch, the only branch pushed; no rescue head."""
    forge = StateForge()
    _close(forge, forge.add_pull('pr/t/feat', _BASE))
    found = _judged(forge, 'pr/t/feat')
    assert len(found) == 1
    assert 'fold it into pr/t/integration' in found[0], found[0]
    assert '`git merge pr/t/feat`' in found[0], found[0]
    assert 'git push origin pr/t/integration' in found[0], found[0]
    assert 'feat-2' not in found[0], found[0]


def _down() -> StateForge:
    raise ForgeCallFailed(Report(('GET', 'pulls'), (Attempt(1, 503, 'down', Diagnosis.FORGE_REFUSED),), 1))


def _closed() -> StateForge:
    forge = StateForge()
    _close(forge, forge.add_pull('pr/x', _BASE))
    return forge


@pytest.mark.parametrize('client', [_closed, _down], ids=['confirmed-close', 'unreadable-forge'])
def test_the_printed_refusal_names_its_door_on_a_line_the_wall_ledger_reads(
    client: Callable[[], StateForge], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """MEASURED on a consumer: the Door folded onto the REFUSED line was recorded as a doorless wall."""
    import io  # noqa: PLC0415

    from dev_lab.dev import closedpush  # noqa: PLC0415
    from dev_lab.dev._walls_text import names_its_door  # noqa: PLC0415

    forge = client
    monkeypatch.setattr(
        closedpush, 'refusals', lambda root, stdin, **_: refusals(root, stdin, integration=_BASE, client=forge)
    )
    monkeypatch.setattr('sys.stdin', io.StringIO(_line('pr/x')))
    assert closedpush.main([]) == 1
    printed = capsys.readouterr().err
    assert f'REFUSED: {RULE}:' in printed
    assert names_its_door(printed), printed


def _spent(resets_at: float | None = 1_900_000_000.0) -> Callable[[], StateForge]:
    def spent() -> StateForge:
        attempt = Attempt(1, 403, 'API rate limit exceeded', Diagnosis.RATE_LIMITED)
        raise ForgeCallFailed(Report(('GET', 'pulls'), (attempt,), 1), rate=RateLimit(resets_at))

    return spent


def test_a_spent_quota_with_no_local_answer_lets_the_push_through_naming_the_reset(tmp_path, capsys) -> None:
    """SHARED-CHECKOUT: pushing is an obligation, so a spent API quota alone never refuses a push."""
    found = refusals(
        tmp_path,
        _line('pr/x'),
        integration=_BASE,
        record=tmp_path / 'closed.json',
        client=_spent(),
        is_ancestor=lambda *_: True,
    )
    assert found == []
    warned = capsys.readouterr().err
    assert 'rate limit' in warned
    assert '2030-03-17T17:46:40Z' in warned, warned


def test_a_spent_quota_still_refuses_a_close_the_forge_confirmed_before(tmp_path, capsys) -> None:
    """PLANTED CONTROL: a close the forge answered is recorded, and judges the push while the quota is spent."""
    forge = StateForge()
    _close(forge, forge.add_pull('pr/x', _BASE))
    assert refusals(
        tmp_path,
        _line('pr/x'),
        integration=_BASE,
        record=tmp_path / 'closed.json',
        client=lambda: forge,
        is_ancestor=lambda *_: True,
    )
    found = refusals(
        tmp_path,
        _line('pr/x'),
        integration=_BASE,
        record=tmp_path / 'closed.json',
        client=_spent(),
        is_ancestor=lambda *_: True,
    )
    assert len(found) == 1
    assert found[0].startswith(f'{RULE}:')
    assert 'last answered' in found[0], found[0]
    assert (
        refusals(
            tmp_path,
            _line('pr/y'),
            integration=_BASE,
            record=tmp_path / 'closed.json',
            client=_spent(),
            is_ancestor=lambda *_: True,
        )
        == []
    )
    capsys.readouterr()


def test_a_recorded_close_is_forgotten_once_the_forge_answers_otherwise(tmp_path) -> None:
    forge = StateForge()
    number = forge.add_pull('pr/x', _BASE)
    _close(forge, number)
    assert refusals(
        tmp_path,
        _line('pr/x'),
        integration=_BASE,
        record=tmp_path / 'closed.json',
        client=lambda: forge,
        is_ancestor=lambda *_: True,
    )
    forge.add_pull('pr/x', _BASE)  # a newer open PR of the pair carries the push
    assert (
        refusals(
            tmp_path,
            _line('pr/x'),
            integration=_BASE,
            record=tmp_path / 'closed.json',
            client=lambda: forge,
            is_ancestor=lambda *_: True,
        )
        == []
    )
    assert (
        refusals(
            tmp_path,
            _line('pr/x'),
            integration=_BASE,
            record=tmp_path / 'closed.json',
            client=_spent(),
            is_ancestor=lambda *_: True,
        )
        == []
    )


def test_another_unreadable_forge_still_refuses_and_records_nothing(tmp_path) -> None:
    def down() -> StateForge:
        raise ForgeCallFailed(Report(('GET', 'pulls'), (Attempt(1, 503, 'down', Diagnosis.FORGE_REFUSED),), 1))

    assert refusals(tmp_path, _line('pr/x'), integration=_BASE, record=tmp_path / 'closed.json', client=down)


def test_a_closed_task_integration_head_names_a_new_pr_on_the_same_head() -> None:
    """D103: a closed task PR never strands pr/<task>/integration: a new PR on the SAME head (or a reopen) carries it.

    PLANTED CONTROL: with no new open PR the push is refused naming that door; once one heads it, it passes.
    """
    forge = StateForge()
    number = forge.add_pull('pr/t/integration', _BASE)
    _close(forge, number)
    [found] = _judged(forge, 'pr/t/integration')
    assert f'forge pr create --head pr/t/integration --base {_BASE}' in found, found
    assert f'reopen #{number}' in found, found
    assert 'integration-2' not in found, found
    forge.add_pull('pr/t/integration', _BASE)
    assert _judged(forge, 'pr/t/integration') == []


_LANDED = 'origin/integrate/main'


def _landing(branch: str, *, landed: bool) -> tuple[list[str], int]:
    """A break-glass landing closed *branch*'s PR outside the PR button; its head on integration when *landed*."""
    forge = StateForge()
    number = forge.add_pull(branch, _BASE, sha=_PRIOR)
    _close(forge, number)
    ancestors = {(_PRIOR, _SHA)} | ({(_PRIOR, _LANDED)} if landed else set())
    found = refusals(
        Path(), _line(branch), integration=_BASE, client=lambda: forge, is_ancestor=_incarnation(ancestors)
    )
    return found, number


def test_a_landed_task_head_whose_pr_closed_continues_on_the_same_branch(capsys: pytest.CaptureFixture[str]) -> None:
    """D103/D104/D558: break-glass closed the PR, its head is on integration: the push passes, never integration-2."""
    found, number = _landing('pr/t/integration', landed=True)
    assert found == []
    said = capsys.readouterr().err
    assert f'#{number}' in said
    assert 'LANDED' in said
    assert f'forge pr create --head pr/t/integration --base {_BASE}' in said, said
    assert 'integration-2' not in said


def test_an_unlanded_closed_task_head_keeps_its_refusal() -> None:
    """PLANTED CONTROL: the same close, its head on no integration or trunk: that work never landed."""
    found, _ = _landing('pr/t/integration', landed=False)
    assert len(found) == 1
    assert 'Door:' in found[0]


def test_a_landed_feature_head_is_not_a_task_head_and_keeps_its_folded_door() -> None:
    """Only a task integration head continues; a folded feature head is spent (its door names the task branch)."""
    found, _ = _landing('pr/t/feature', landed=True)
    assert len(found) == 1
    assert 'git branch -d pr/t/feature' in found[0]


def _unreadable_policy_exc(kind: str) -> Exception:
    if kind == 'kit-older':
        try:
            policy_from('[tool.dev_lab.integrator]\nfuture_key = 1\n', 'pyproject.toml')
        except KitOlderThanDeclaration as exc:
            return exc
    if kind == 'kit-older-bare':
        return KitOlderThanDeclaration('unknown key')
    if kind == 'undeclared':
        try:
            policy_from('', 'pyproject.toml')
        except IntegrationNotDeclared as exc:
            return exc
    return OSError('permission denied')


@pytest.mark.parametrize('kind', ['kit-older', 'kit-older-bare', 'undeclared', 'os-error'])
def test_an_unreadable_integrator_refusal_names_one_door(
    kind: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """O97: every unreadable-integrator refusal names its door once (no missing or duplicate ``Door:``)."""
    raised = _unreadable_policy_exc(kind)

    def broken(_root: Path) -> object:
        raise raised

    monkeypatch.setattr(closedpush, 'load_policy', broken)
    monkeypatch.setattr(closedpush, 'closed_record', lambda _root: None)
    monkeypatch.setattr('sys.stdin', io.StringIO(_line('pr/x')))
    assert closedpush.main([]) == 1
    err = capsys.readouterr().err
    assert f'REFUSED: {RULE}:' in err
    assert 'declares no readable integrator' in err
    assert names_its_door(err), err
    assert err.count('Door:') == 1, err
    if kind.startswith('kit-older'):
        assert 'dev_lab.dev.venvfollow' in err
        assert 'worktree' in err
    elif kind == 'undeclared':
        assert '[tool.dev_lab.integrator]' in err
    else:
        assert 'dev_lab.dev.netverb' in err
