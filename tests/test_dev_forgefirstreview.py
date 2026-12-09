"""SEAT FIRST REVIEW (D441/D442/D445): any seat posts a verdict; a standing changes verdict blocks landing."""

from __future__ import annotations

from pathlib import Path

import pytest
from _forge_state import StateForge

from dev_lab.dev import forgefirstreview, forgefirstreview_cli, forgelanding
from dev_lab.dev.forgecontexts import FIRST_REVIEW_CONTEXT
from dev_lab.dev.forgefirstreview import FirstReviewRefused, first_review_walls, override, post_verdict
from dev_lab.dev.forgelanding import FIRST_REVIEW
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.reviewlenses import lenses
from dev_lab.dev.roles import HPC, Roles

HEAD = 'b' * 40
VERDICT = 'VERDICT result=PASS tree=sha256:ab env=k log=sha256:cd@12 selector=tests/unit'
LATER = 'c' * 40
LENS = 'existing-mechanism-first'


@pytest.fixture(autouse=True)
def _change(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forgefirstreview, 'own_change', lambda _client, _number: 'same')


def _pull(forge: StateForge, *, body: str = '[seat-1 · claude · pr/t/x]\nwhat') -> int:
    return forge.add_pull('pr/t/x', 'integrate/main', sha=HEAD, body=body)


def _push(forge: StateForge, number: int, sha: str = LATER) -> None:
    forge.pulls[number]['head']['sha'] = sha


def _verdict(forge: StateForge, number: int, seat: str, *, approve: bool, missed: str = LENS) -> str:
    return post_verdict(forge, forge.pr_view(number), seat=seat, approve=approve,
                        findings='' if approve else 'the door is a second path', missed=missed)  # fmt: skip


def _status(forge: StateForge, sha: str) -> tuple[str, str]:
    (one,) = (s for s in status_list(forge, sha) if s.context == FIRST_REVIEW_CONTEXT)
    return one.state, one.description


def test_no_verdict_asks_nothing() -> None:
    forge = StateForge()
    assert first_review_walls(forge, forge.pr_view(_pull(forge))) == []


def test_a_verdict_is_one_structured_comment_and_the_aggregate_status() -> None:
    forge = StateForge()
    number = _pull(forge)
    _verdict(forge, number, 'seat-2', approve=False)
    (body,) = [c['body'] for c in forge.comments[number]]
    for field in ('seat: seat-2', 'verdict: changes', f'head: {HEAD}', f'missed lens: {LENS}', 'second path'):
        assert field in body
    state, said = _status(forge, HEAD)
    assert state == 'failure'
    assert 'seat-2' in said


def test_the_author_seat_may_not_review_its_own_pr() -> None:
    forge = StateForge()
    number = _pull(forge)
    with pytest.raises(FirstReviewRefused, match='seat-1 authored'):
        _verdict(forge, number, 'seat-1', approve=True)


def test_the_missed_lens_is_a_table_lens_or_a_new_lens_line() -> None:
    forge = StateForge()
    number = _pull(forge)
    with pytest.raises(FirstReviewRefused, match='forge review lenses'):
        _verdict(forge, number, 'seat-2', approve=True, missed='vibes')
    _verdict(forge, number, 'seat-2', approve=True, missed='NEW LENS: does it read the journal? -- taught by #12')


def test_a_standing_changes_verdict_blocks_landing_naming_the_seat_and_its_doors() -> None:
    forge = StateForge()
    number = _pull(forge)
    _verdict(forge, number, 'seat-2', approve=False)
    _push(forge, number)  # a push never voids a changes verdict: only the seat's approval does
    (wall,) = first_review_walls(forge, forge.pr_view(number))
    assert wall.rule == FIRST_REVIEW
    assert 'seat-2' in wall.cause
    assert f'forge review verdict {number} --approve' in wall.door
    assert f'forge review override {number} --seat seat-2' in wall.door


def test_the_same_seat_approving_a_later_head_answers_it() -> None:
    forge = StateForge()
    number = _pull(forge)
    _verdict(forge, number, 'seat-2', approve=False)
    _push(forge, number)
    _verdict(forge, number, 'seat-2', approve=True)
    assert first_review_walls(forge, forge.pr_view(number)) == []
    assert _status(forge, LATER)[0] == 'success'


def test_another_seat_approving_does_not_answer_a_changes_verdict() -> None:
    forge = StateForge()
    number = _pull(forge)
    _verdict(forge, number, 'seat-2', approve=False)
    _verdict(forge, number, 'seat-3', approve=True)
    assert [w.rule for w in first_review_walls(forge, forge.pr_view(number))] == [FIRST_REVIEW]


def test_the_integrator_override_by_name_with_a_reason_answers_it() -> None:
    forge = StateForge()
    number = _pull(forge)
    _verdict(forge, number, 'seat-2', approve=False)
    override(forge, forge.pr_view(number), seat='seat-2', reason='finding is out of scope', by='task t@a1')
    assert first_review_walls(forge, forge.pr_view(number)) == []
    assert any('finding is out of scope' in c['body'] for c in forge.comments[number])
    assert _status(forge, HEAD)[0] == 'success'


def test_an_override_needs_a_standing_changes_verdict_and_a_reason() -> None:
    forge = StateForge()
    number = _pull(forge)
    with pytest.raises(FirstReviewRefused, match='no standing changes'):
        override(forge, forge.pr_view(number), seat='seat-2', reason='x', by='task t@a1')
    _verdict(forge, number, 'seat-2', approve=False)
    with pytest.raises(FirstReviewRefused, match='reason'):
        override(forge, forge.pr_view(number), seat='seat-2', reason=' ', by='task t@a1')


def test_landing_asks_it_and_break_glass_waives_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / 'pyproject.toml').write_text("[tool.dev_lab.integrator]\nintegration = 'integrate/main'\n", 'utf-8')
    kinds = dict.fromkeys(('tests', 'review', 'merge', 'promote', 'prune'), 'ci') | {'tests': HPC}
    monkeypatch.setattr(forgelanding, 'roles_at', lambda _root: Roles.of_kinds(**kinds))
    forge = StateForge()
    number = _pull(forge, body=f'[seat-1 · claude · pr/t/x]\n{VERDICT}')
    forge.files[number] = ['src/pkg/x.py']
    _verdict(forge, number, 'seat-2', approve=False)
    pull = forge.pr_view(number)
    assert [w.rule for w in forgelanding.landing_walls(tmp_path, forge, pull, breakglass=False)] == [FIRST_REVIEW]
    assert forgelanding.breakglass_landing(tmp_path, forge, pull) == []


def test_a_sync_keeps_an_approval_and_a_push_voids_it(monkeypatch: pytest.MonkeyPatch) -> None:
    forge = StateForge()
    number = _pull(forge)
    _verdict(forge, number, 'seat-2', approve=True)
    _push(forge, number)  # a sync: the own change is the same
    assert forgefirstreview.approvals(forge, forge.pr_view(number)) == ['seat-2']
    monkeypatch.setattr(forgefirstreview, 'own_change', lambda _client, _number: 'grown')
    assert forgefirstreview.approvals(forge, forge.pr_view(number)) == []


def test_the_queue_lists_open_prs_with_their_count_and_standing_changes(capsys: pytest.CaptureFixture[str]) -> None:
    forge = StateForge()
    number = _pull(forge)
    _verdict(forge, number, 'seat-2', approve=False)
    _verdict(forge, number, 'seat-3', approve=True)
    assert forgefirstreview_cli.main(['queue'], client=forge) == 0
    out = capsys.readouterr().out
    assert f'#{number}' in out
    assert '1 approve' in out
    assert 'changes stand: seat-2' in out


def test_the_lens_table_holds_the_five_family_lenses(capsys: pytest.CaptureFixture[str]) -> None:
    assert len(lenses()) == 5
    assert forgefirstreview_cli.main(['lenses'], client=StateForge()) == 0
    assert LENS in capsys.readouterr().out


def test_lenses_new_collects_the_new_lens_lines(capsys: pytest.CaptureFixture[str]) -> None:
    forge = StateForge()
    number = _pull(forge)
    _verdict(forge, number, 'seat-2', approve=True, missed='NEW LENS: does it read the journal? -- taught by #12')
    assert forgefirstreview_cli.main(['lenses', '--new'], client=forge) == 0
    out = capsys.readouterr().out
    assert 'does it read the journal?' in out
    assert f'#{number}' in out


def test_the_verdict_verb_uses_the_session_seat(monkeypatch: pytest.MonkeyPatch) -> None:
    forge = StateForge()
    number = _pull(forge)
    monkeypatch.setattr(forgefirstreview_cli, 'seat', lambda: ('seat-4', 'u@seat-4'))
    argv = ['verdict', str(number), '--changes', 'two paths', '--missed-lens', LENS]
    assert forgefirstreview_cli.main(argv, client=forge) == 0
    assert 'seat: seat-4' in forge.comments[number][0]['body']
    assert forgefirstreview_cli.main(['verdict', str(number), '--approve', '--missed-lens', 'x'], client=forge) == 2


def test_an_override_without_the_integrator_role_is_refused_naming_the_grant_door() -> None:
    forge = StateForge()
    number = _pull(forge)
    _verdict(forge, number, 'seat-2', approve=False)
    with pytest.raises(FirstReviewRefused, match='integrator role') as refused:
        override(forge, forge.pr_view(number), seat='seat-2', reason='out of scope', by=None)
    assert 'hpcaccount.session request' in str(refused.value)
    assert first_review_walls(forge, forge.pr_view(number)) != []


def test_the_override_verb_records_the_integrator_holder(monkeypatch: pytest.MonkeyPatch) -> None:
    forge = StateForge()
    number = _pull(forge)
    _verdict(forge, number, 'seat-2', approve=False)
    argv = ['override', str(number), '--seat', 'seat-2', '--reason', 'out of scope']
    monkeypatch.setattr(forgefirstreview_cli, 'holder', lambda: None)
    assert forgefirstreview_cli.main(argv, client=forge) == 2
    monkeypatch.setattr(forgefirstreview_cli, 'holder', lambda: 'task t@a1')
    assert forgefirstreview_cli.main(argv, client=forge) == 0
    assert any('overridden by integrator task t@a1' in c['body'] for c in forge.comments[number])
