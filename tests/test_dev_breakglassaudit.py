"""``forge breakglass audit``: every ``merged`` claim whose head its target does not hold, read-only.

Against a real bare origin and clone: a claim the integration branch holds is silent, one it never took is listed
(PLANTED both ways), a ``NOT MERGED`` comment is no claim, and a target that cannot be fetched is named.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from _branch_repos import advance, clone_pair
from _forge_fake import git_out

from dev_lab.dev import breakglassaudit, forgebreakglass
from dev_lab.dev.breakglassaudit import audit
from dev_lab.dev.issuecomments import IssueComment


def _claim(number: int, head: str, *, label: str = 'merged', target: str = 'integrate/main') -> IssueComment:
    body = f'BREAK-GLASS merge (wave 20261202T114858Z) of {head[:12]} into {target}, {label}. Reason: r. Tests: t'
    return IssueComment(number, 1000 + number, 'glass', body, '2026-12-02T13:51:00Z')


@pytest.fixture
def repos(tmp_path: Path) -> tuple[Path, str, str]:
    """``(clone, landed, lost)``: *landed* is on origin's integrate/main, *lost* only on a pushed side branch."""
    _bare, work = clone_pair(tmp_path)
    landed = advance(work, 'integrate/main', 'landed.txt', 'l\n')
    lost = advance(work, 'pr/lost', 'lost.txt', 'x\n')
    advance(work, 'integrate/main', 'later.txt', 'later\n')
    return work, landed, lost


def test_a_claim_the_target_holds_is_silent_and_one_it_never_took_is_listed(repos: tuple[Path, str, str]) -> None:
    work, landed, lost = repos
    found = audit(work, [_claim(1, landed), _claim(2, lost, label='merged untested')])
    assert found.claims == 2
    [one] = found.unheld
    assert (one.comment.issue, one.head, one.target, one.wave) == (2, lost[:12], 'integrate/main', '20261202T114858Z')
    tip = git_out(work, 'rev-parse', 'origin/integrate/main')
    assert f'origin/integrate/main at {tip[:12]} does not hold it' in one.why
    assert found.unread == []


def test_a_not_merged_comment_is_no_claim(repos: tuple[Path, str, str]) -> None:
    work, _landed, lost = repos
    said = IssueComment(
        3, 9, 'glass', f'BREAK-GLASS merge (wave W) of {lost[:12]} into integrate/main NOT MERGED: x', ''
    )
    assert audit(work, [said]).claims == 0


def test_a_head_this_clone_never_saw_is_not_held(repos: tuple[Path, str, str]) -> None:
    work, _landed, _lost = repos
    [one] = audit(work, [_claim(4, 'f' * 40)]).unheld
    assert 'names no single commit of this clone' in one.why


def test_a_target_that_cannot_be_fetched_is_named_and_judges_nothing(repos: tuple[Path, str, str]) -> None:
    work, _landed, lost = repos
    found = audit(work, [_claim(5, lost, target='gone/branch'), _claim(6, lost, target='gone/branch')])
    assert found.unheld == []
    [why] = found.unread  # fetched once per target
    assert 'origin/gone/branch could not be fetched' in why


def test_the_verb_lists_each_unheld_claim_with_its_pr_state_and_exits_2(
    repos: tuple[Path, str, str], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    work, landed, lost = repos
    threads = {1: [_claim(1, landed)], 2: [_claim(2, lost)]}
    monkeypatch.setattr(breakglassaudit, 'issue_comments', lambda _client, number: threads[number])
    client = SimpleNamespace(pr_view=lambda _n: SimpleNamespace(merged=False, state='open'))
    code = breakglassaudit.main(['--pr', '1', '--pr', '2'], cwd=work, client=cast('Any', client))
    out = capsys.readouterr().out
    assert code == 2
    assert f'#2 comment 1002 (2026-12-02T13:51:00Z) wave 20261202T114858Z: {lost[:12]} NOT on integrate/main' in out
    assert 'the PR is open' in out
    assert '2 merged claim(s) in the threads of #1, #2: 1 not on their target' in out
    assert f'{landed[:12]} NOT' not in out


def test_forge_breakglass_audit_routes_to_the_audit_and_asks_no_server(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(breakglassaudit, 'main', lambda argv: seen.append(list(argv)) or 0)
    assert forgebreakglass.wave_main(['audit', '--pr', '7'], table=None) == 0
    assert seen == [['--pr', '7']]
