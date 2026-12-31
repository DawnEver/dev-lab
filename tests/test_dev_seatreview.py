"""D188: another seat's security review meets the review wait until the judge has spoken, and never longer."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from _forge_state import StateForge

from dev_lab.dev import forgelanding, seatreview
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgelanding import JUDGE_SECURITY, REVIEW, breakglass_landing, landing_walls
from dev_lab.dev.reviewgate import DeclarationUnread
from dev_lab.dev.roles import HPC, Roles
from dev_lab.dev.seatreview import unlanded

HEAD = 'b' * 40
SCHEMA = 'src/pkg/contracts/schema/mesh.toml'
OTHER = '[BOX · claude · pr/other/integration]'
AUTHOR = '[BOX · claude · pr/t/integration]'


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / 'pyproject.toml').write_text(
        "[tool.dev_lab.integrator]\nintegration = 'integrate/main'\n\n"
        "[tool.dev_lab.ready]\nsubstantive = ['src/pkg/contracts/schema/**']\n",
        encoding='utf-8',
    )
    monkeypatch.setattr(seatreview, 'review_at', lambda *_a: SimpleNamespace(judge_login='judge'))
    kinds = dict.fromkeys(('tests', 'review', 'merge', 'promote', 'prune'), 'ci') | {'tests': HPC}
    monkeypatch.setattr(forgelanding, 'roles_at', lambda _root: Roles.of_kinds(**kinds))
    return tmp_path


def _pull(forge: StateForge, *said: str) -> int:
    body = 'VERDICT result=PASS tree=sha256:ab env=k log=sha256:cd@12 selector=tests/unit'
    number = forge.add_pull('pr/t/integration', 'integrate/main', sha=HEAD, body=body)
    forge.files[number] = [SCHEMA]
    for one in said:
        forge.issue_comment(number, one)
    return number


def _walls(root: Path, forge: StateForge, number: int) -> list[str]:
    return [wall.rule for wall in breakglass_landing(root, forge, forge.pr_view(number))]


def _said(stamp: str, word: str = 'clean', head: str = HEAD) -> str:
    return f'{stamp}\n\nI read the diff for security problems.\n\nSECURITY-REVIEW: {word} at {head}\n'


def test_a_clean_review_by_another_seat_meets_the_wait_at_both_doors(root: Path) -> None:
    forge = StateForge()
    number = _pull(forge)
    assert _walls(root, forge, number) == [REVIEW], 'PLANTED CONTROL: without it the head waits for the judge'
    forge.issue_comment(number, _said(OTHER))
    assert _walls(root, forge, number) == []
    assert landing_walls(root, forge, forge.pr_view(number), breakglass=False) == []


@pytest.mark.parametrize(
    'said',
    [
        _said(AUTHOR),
        _said(OTHER, head='c' * 40),
        _said(OTHER, head=HEAD[:12]),
        _said('a comment no door stamped'),
        _said('[BOX · claude · integrate/main]'),
        f'{OTHER}\n\nquoting `SECURITY-REVIEW: clean at {HEAD}` in a sentence\n',
    ],
    ids=['the-author', 'another-head', 'a-short-head', 'no-stamp', 'no-task', 'quoted'],
)
def test_what_is_no_review_of_this_head_by_another_seat_meets_nothing(root: Path, said: str) -> None:
    forge = StateForge()
    assert _walls(root, forge, _pull(forge, said)) == [REVIEW]


@pytest.mark.parametrize(
    ('stamp', 'named'),
    [('[BOX · claude · integrate/main]', 'a stamp that names no task'), (AUTHOR, 'the author task t')],
)
def test_a_review_that_does_not_count_is_named_in_the_refusal(root: Path, stamp: str, named: str) -> None:
    """2026-12-24: the refusal said "not reviewed" of a head whose review stood there, stamped by the main checkout."""
    forge = StateForge()
    number = _pull(forge, _said(stamp))
    (wall,) = breakglass_landing(root, forge, forge.pr_view(number))
    assert named in wall.cause


def test_a_review_line_is_posted_only_from_a_tasks_branch() -> None:
    line = f'SECURITY-REVIEW: clean at {HEAD}\n'
    assert 'Nothing was posted' in seatreview.unstamped(line, 'integrate/main')
    assert 'no branch' in seatreview.unstamped(line, '')
    assert seatreview.unstamped(line, 'pr/other/integration') == ''
    assert seatreview.unstamped('an ordinary comment', 'integrate/main') == '', 'PLANTED CONTROL'


def test_a_problem_anyone_named_at_the_head_outweighs_every_clean(root: Path) -> None:
    forge = StateForge()
    number = _pull(forge, _said(OTHER, 'problem'), _said(OTHER))
    assert _walls(root, forge, number) == [REVIEW]


@pytest.mark.parametrize('state', ['APPROVED', 'REQUEST_CHANGES'])
def test_the_rule_ends_with_the_judges_first_verdict_on_any_head_of_the_repository(root: Path, state: str) -> None:
    forge = StateForge()
    elsewhere = forge.add_pull('pr/x/integration', 'integrate/main', sha='d' * 40)
    number = _pull(forge, _said(OTHER))
    forge.add_review(elsewhere, login='someone', state=state, commit='d' * 40)
    assert _walls(root, forge, number) == [], 'PLANTED CONTROL: another login is not the judge'
    forge.add_review(elsewhere, login='judge', state=state, commit='d' * 40)
    assert _walls(root, forge, number) == [REVIEW]


def test_the_judges_changes_at_the_head_hold_whatever_a_seat_said(root: Path) -> None:
    forge = StateForge()
    number = _pull(forge, _said(OTHER))
    forge.add_review(number, login='judge', state='REQUEST_CHANGES', commit=HEAD)
    assert _walls(root, forge, number) == [JUDGE_SECURITY]


def test_an_unread_declaration_meets_nothing(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unread(*_a: object) -> None:
        msg = 'the base declaration could not be read'
        raise DeclarationUnread(msg)

    forge = StateForge()
    number = _pull(forge, _said(OTHER))
    monkeypatch.setattr(seatreview, 'review_at', unread)
    assert _walls(root, forge, number) == [REVIEW]


def test_a_base_that_declares_no_judge_has_none_that_spoke(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    forge = StateForge()
    number = _pull(forge, _said(OTHER))
    monkeypatch.setattr(seatreview, 'review_at', lambda *_a: SimpleNamespace(judge_login=''))
    assert _walls(root, forge, number) == []


def test_on_github_no_comment_stands_in(root: Path) -> None:
    forge = StateForge(Forge('github.com', 'o', 'r'))
    pull = forge.pr_view(_pull(forge, _said(OTHER)))
    assert not seatreview.stands(root, forge, pull), 'any account may comment there'


@pytest.mark.parametrize(
    ('said', 'lands'),
    [
        ([f'{OTHER}\n\nREVIEW: LAND at {HEAD}\n'], True),
        ([], False),
        ([f'{AUTHOR}\n\nREVIEW: LAND at {HEAD}\n'], False),
        ([f'{OTHER}\n\nREVIEW: LAND at {"c" * 40}\n'], False),
        ([f'{OTHER}\n\nREVIEW: LAND at {HEAD}\n', f'{AUTHOR}\n\nREVIEW: FIX at {HEAD}\n'], False),
        ([_said(OTHER)], False),
    ],
    ids=['another-seat', 'nobody', 'the-author', 'another-head', 'a-fix-holds', 'security-alone'],
)
def test_the_forge_merges_only_a_head_another_seat_said_land_at(said: list[str], *, lands: bool) -> None:
    """D269: the review is a condition of the forge's own merge, for this head and by another task's seat."""
    forge = StateForge()
    why = unlanded(forge, forge.pr_view(_pull(forge, *said)))
    assert (why == '') is lands, why
    assert lands or f'REVIEW: LAND at {HEAD}' in why
