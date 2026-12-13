"""THE LANDING PAUSE (user ruling D132): one open issue labeled ``landing-paused`` stops every landing path.

Driven through the stateful fake forge and the real merge decision (:func:`dev_lab.dev.forgemergeready.ready`) and
the real trunk promotion (:func:`dev_lab.dev.integrate.promote`).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _forge_state import StateForge
from test_dev_forgemerge_ready import _hub_pr, _merge_ready

from dev_lab.dev import forgepause
from dev_lab.dev.forgemergeready import ready
from dev_lab.dev.forgepause import PAUSE_LABEL, RESUME_DOOR, pause, paused, refusal, resume
from dev_lab.dev.integrate import IntegrateRefused, promote

REASON = 'the merge job double-merged #12; inspecting'


def test_pause_is_one_open_labeled_issue_naming_who_why_and_since() -> None:
    forge = StateForge()
    assert paused(forge) is None
    held = pause(forge, REASON, by='alice@box')
    again = pause(forge, 'a second reason', by='bob@box')  # idempotent: the standing pause is kept, not doubled
    assert again == held
    assert paused(forge) == held
    assert (held.by, held.reason) == ('alice@box', REASON)
    assert held.since
    said = refusal(held)
    assert said.startswith('LANDING-PAUSED:')
    for part in ('alice@box', REASON, held.since, f'#{held.number}', RESUME_DOOR):
        assert part in said
    assert resume(forge) == [held.number]
    assert paused(forge) is None  # PLANTED CONTROL: resumed, nothing is paused
    assert resume(forge) == []


def test_a_closed_or_unlabeled_issue_pauses_nothing() -> None:
    forge = StateForge()
    forge.add_issue('Landing paused', 'reason: x')  # the title alone is not the switch: the label is
    assert paused(forge) is None


def test_a_green_pr_is_not_merged_while_paused_and_merges_once_resumed(tmp_path: Path) -> None:
    work, forge, number, head = _hub_pr(tmp_path)
    pause(forge, REASON, by='alice@box')
    said = ready(work, forge, number)
    assert forge.merges == [], 'a PR was merged while landing was paused'
    state, description = _merge_ready(forge, head)
    assert state == 'pending'
    assert 'LANDING-PAUSED' in description
    assert RESUME_DOOR in description
    assert '; merged' not in said  # the REASON itself says double-merged
    resume(forge)
    assert '; merged' in ready(work, forge, number)


def test_promote_is_refused_while_paused(tmp_path: Path) -> None:
    forge = StateForge()
    pause(forge, REASON, by='alice@box')
    with pytest.raises(IntegrateRefused, match='LANDING-PAUSED'):
        promote(tmp_path, forge, 'a' * 40)


def test_the_doors_say_the_state_and_the_resume_door(capsys: pytest.CaptureFixture[str]) -> None:
    forge = StateForge()
    assert forgepause.main(['status'], client=forge) == 0
    assert 'not paused' in capsys.readouterr().out
    assert forgepause.main(['pause'], client=forge) == 2  # a pause without a reason is refused
    assert '--reason' in capsys.readouterr().out
    assert forgepause.main(['pause', '--reason', REASON], client=forge) == 0
    out = capsys.readouterr().out
    assert 'LANDING-PAUSED' in out
    assert RESUME_DOOR in out
    assert [one['name'] for one in forge.labels] == [PAUSE_LABEL]
    assert forgepause.main(['status'], client=forge) == 0
    assert REASON in capsys.readouterr().out
    assert forgepause.main(['resume'], client=forge) == 0
    assert 'resumed' in capsys.readouterr().out
    assert paused(forge) is None


class _IssuesHidden:
    """A forge whose token cannot read the repository's issues: Gitea answers the issue list 404 (hosts-config #201)."""

    def issue_list(self, **_: object) -> tuple[()]:
        from dev_lab.dev.forgefailure import ForgeCallFailed  # noqa: PLC0415
        from dev_lab.dev.netverb import Attempt, Diagnosis, Report  # noqa: PLC0415

        hidden = Attempt(1, 404, '{"message":"not found"}', Diagnosis.FORGE_REFUSED)
        raise ForgeCallFailed(Report(('GET', 'issues'), (hidden,), 1))


def test_an_issue_list_the_token_cannot_read_names_the_issues_scope_and_still_refuses() -> None:
    from dev_lab.dev.forgefailure import ForgeCallFailed  # noqa: PLC0415

    with pytest.raises(ForgeCallFailed) as refused:  # fail closed: an unreadable pause is never "not paused"
        paused(_IssuesHidden())  # type: ignore[arg-type]
    said = str(refused.value)
    assert forgepause.ISSUES_UNREADABLE in said
    assert '404' in said  # the forge's own answer stays
