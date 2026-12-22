"""THE JUDGE'S FINDINGS AT LANDING (user ruling D173): security holds the merge; design and correctness become work.

The judge's verdict body is rendered and read back by one grammar; a security finding is a landing wall at every
door; every other finding is filed ONCE as a backlog row of the PR's task, naming the PR and head it came from.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _forge_state import StateForge

from dev_lab.dev import judgefindings, taskbacklog
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgereview_findings import Finding
from dev_lab.dev.judgefindings import (
    ADVICE_HEADING,
    JUDGE_SECURITY,
    NOT_REVIEWED,
    SECURITY_HEADING,
    file_findings,
    file_pull,
    finding_line,
    parsed,
    security_walls,
)

HEAD = 'c' * 40
SLUG = 'toolchain'


def _finding(fid: str, *, security: bool) -> Finding:
    return Finding(fid, 'HIGH', security, 'rule-x', 'src/a.py', '12', f'summary of {fid}', 'design')


def _body(*findings: Finding) -> str:
    security = [finding_line(one) for one in findings if one.security]
    rest = [finding_line(one) for one in findings if not one.security]
    parts = ['**Review** of `cccc`']
    if security:
        parts.append(f'### {SECURITY_HEADING}\n' + '\n'.join(security))
    if rest:
        parts.append(f'### {ADVICE_HEADING}\n' + '\n'.join(rest))
    return '\n\n'.join(parts)


def _judged(forge: StateForge, *findings: Finding, state: str = 'APPROVED') -> int:
    number = forge.add_pull(f'pr/{SLUG}/integration', 'integrate/main', sha=HEAD)
    forge.add_review(number, login='judge', state=state, commit=HEAD)
    forge.reviews[number][-1]['body'] = _body(*findings)
    return number


def _add(ledger: Path, slug: str, title: str, *, source: str, estimate: str, dry_run: bool) -> taskbacklog.Item:
    """``taskbacklog.add`` without the ledger's git: the row appended to the task's BACKLOG.md."""
    queue = taskbacklog.items(ledger, slug)
    item = taskbacklog.Item(f'B{len(queue) + 1}', 'open', float(estimate.removesuffix('d')), source, title)
    if not dry_run:
        path = ledger / slug / taskbacklog.FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(one.line + '\n' for one in [*queue, item]), encoding='utf-8')
    return item


def test_the_rendered_body_reads_back_each_finding_marked_by_its_section() -> None:
    found = parsed(_body(_finding('F-sec', security=True), _finding('F-design', security=False)))
    assert [(one.id, one.security) for one in found] == [('F-sec', True), ('F-design', False)]
    assert found[1].where == 'src/a.py:12'
    assert found[1].rule == 'rule-x'


def test_a_security_finding_is_a_landing_wall_and_a_correctness_finding_is_not() -> None:
    forge = StateForge()
    held = _judged(forge, _finding('F-sec', security=True), state='REQUEST_CHANGES')
    (wall,) = security_walls(forge, forge.pr_view(held), needs_review=False)
    assert wall.rule == JUDGE_SECURITY
    assert 'F-sec' in wall.cause
    assert 'D172' in wall.door
    forge = StateForge()  # PLANTED CONTROL: the same finding as design advice holds nothing
    free = _judged(forge, _finding('F-design', security=False))
    assert security_walls(forge, forge.pr_view(free), needs_review=True) == []


def test_a_verdict_on_an_older_head_holds_nothing() -> None:
    forge = StateForge()
    number = _judged(forge, _finding('F-sec', security=True), state='REQUEST_CHANGES')
    forge.reviews[number][-1]['commit_id'] = 'd' * 40
    assert security_walls(forge, forge.pr_view(number), needs_review=False) == []


def test_each_correctness_finding_files_one_backlog_row_naming_the_pr_and_head(tmp_path: Path) -> None:
    forge = StateForge()
    number = _judged(forge, _finding('F-1', security=False), _finding('F-2', security=False),
                     _finding('F-sec', security=True))  # fmt: skip
    pull = forge.pr_view(number)
    said = file_pull(forge, pull, tmp_path, add=_add)
    assert said == [
        f'#{number}: judge finding F-1 filed as {SLUG} B1',
        f'#{number}: judge finding F-2 filed as {SLUG} B2',
    ]
    rows = taskbacklog.items(tmp_path, SLUG)
    assert [row.source for row in rows] == [f'#{number}@{HEAD[:12]}'] * 2
    assert all(row.state == 'open' for row in rows)
    assert '[judge F-1]' in rows[0].title
    assert not any('F-sec' in row.title for row in rows)  # the security finding holds; it is no backlog row


def test_filing_is_idempotent_per_finding_across_heads(tmp_path: Path) -> None:
    forge = StateForge()
    number = _judged(forge, _finding('F-1', security=False))
    pull = forge.pr_view(number)
    assert len(file_pull(forge, pull, tmp_path, add=_add)) == 1
    assert file_pull(forge, pull, tmp_path, add=_add) == []
    moved = forge.pr_view(number)
    forge.pulls[number]['head']['sha'] = 'e' * 40
    forge.add_review(number, login='judge', state='APPROVED', commit='e' * 40)
    forge.reviews[number][-1]['body'] = _body(_finding('F-1', security=False), _finding('F-3', security=False))
    assert [line.split()[3] for line in file_pull(forge, forge.pr_view(number), tmp_path, add=_add)] == ['F-3']
    assert moved.head_sha == HEAD
    assert [row.id for row in taskbacklog.items(tmp_path, SLUG)] == ['B1', 'B2']


def test_a_dry_run_numbers_the_rows_and_writes_none(tmp_path: Path) -> None:
    forge = StateForge()
    pull = forge.pr_view(_judged(forge, _finding('F-1', security=False)))
    assert file_findings(tmp_path, SLUG, pull, parsed(_body(_finding('F-1', security=False))),
                         add=_add, dry_run=True)  # fmt: skip
    assert taskbacklog.items(tmp_path, SLUG) == []


def test_a_head_of_no_task_files_nothing_and_names_the_door(tmp_path: Path) -> None:
    forge = StateForge()
    number = forge.add_pull('feature/x', 'integrate/main', sha=HEAD)
    forge.add_review(number, login='judge', state='APPROVED', commit=HEAD)
    forge.reviews[number][-1]['body'] = _body(_finding('F-1', security=False))
    (line,) = file_pull(forge, forge.pr_view(number), tmp_path, add=_add)
    assert 'task backlog add' in line


# ---- the hold keys on the verdict STATE and fails closed (first review of #2116) -----------------------------------


def test_a_changes_verdict_whose_body_no_parser_reads_still_holds() -> None:
    forge = StateForge()
    number = forge.add_pull(f'pr/{SLUG}/integration', 'integrate/main', sha=HEAD)
    forge.add_review(number, login='judge', state='REQUEST_CHANGES', commit=HEAD)
    forge.reviews[number][-1]['body'] = 'a body in a shape the grammar does not know'
    (wall,) = security_walls(forge, forge.pr_view(number), needs_review=False)
    assert wall.rule == JUDGE_SECURITY
    assert 'the state holds' in wall.cause


def test_no_verdict_holds_where_the_landing_needs_a_review_and_only_there() -> None:
    forge = StateForge()
    number = forge.add_pull(f'pr/{SLUG}/integration', 'integrate/main', sha=HEAD)
    (wall,) = security_walls(forge, forge.pr_view(number), needs_review=True)
    assert 'no judge verdict at this head' in wall.cause
    assert wall.rule == NOT_REVIEWED
    assert security_walls(forge, forge.pr_view(number), needs_review=False) == []  # PLANTED CONTROL


def test_an_unreadable_verdict_holds_open(monkeypatch: pytest.MonkeyPatch) -> None:
    forge = StateForge()
    number = forge.add_pull(f'pr/{SLUG}/integration', 'integrate/main', sha=HEAD)

    def down(*_a: object) -> list[object]:
        msg = 'forge down'
        raise OSError(msg)

    monkeypatch.setattr(judgefindings, 'standing', down)
    (wall,) = security_walls(forge, forge.pr_view(number), needs_review=False)
    assert 'held open' in wall.cause


def test_on_github_a_review_approval_never_clears_and_its_changes_still_hold() -> None:
    forge = StateForge(Forge('github.com', 'o', 'r'))
    number = forge.add_pull(f'pr/{SLUG}/integration', 'integrate/main', sha=HEAD)
    forge.add_review(number, login='anyone', state='APPROVED', commit=HEAD)
    (wall,) = security_walls(forge, forge.pr_view(number), needs_review=True)
    assert 'no judge verdict' in wall.cause
    forge.add_review(number, login='anyone', state='REQUEST_CHANGES', commit=HEAD)
    (wall,) = security_walls(forge, forge.pr_view(number), needs_review=False)
    assert 'requests changes' in wall.cause


def test_a_pr_another_door_landed_is_filed_by_the_catch_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every landing door files, and catches up the newest merged PRs: a wave-swept PR's finding is never lost."""
    forge = StateForge()
    number = _judged(forge, _finding('F-9', security=False))
    forge.pulls[number] |= {'state': 'closed', 'merged': True}
    monkeypatch.setattr(judgefindings.taskledger, 'ledger', lambda: tmp_path)
    monkeypatch.setattr(judgefindings.taskbacklog, 'add', _add)
    assert judgefindings.file_recent(forge) == [f'#{number}: judge finding F-9 filed as {SLUG} B1']
    assert judgefindings.file_recent(forge) == []  # PLANTED CONTROL: idempotent per finding


def test_an_unreachable_ledger_is_said_never_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    forge = StateForge()
    number = _judged(forge, _finding('F-9', security=False))

    def gone() -> Path:
        msg = 'no ledger on this host'
        raise judgefindings.taskledger.LedgerUnresolvedError(msg)

    monkeypatch.setattr(judgefindings.taskledger, 'ledger', gone)
    (line,) = judgefindings.file_landed(forge, forge.pr_view(number))
    assert 'a later landing pass files them' in line
