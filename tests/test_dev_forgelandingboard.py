"""``forge landing board`` (D452, #1372): each ready PR's age and its current gate; past 24 h named on the thread."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from _forge_state import StateForge

from dev_lab.dev import forgeadmission, forgelanding, forgelandingboard
from dev_lab.dev.forgelandingboard import AWAITING, CONFLICT, EVIDENCE, FINAL, HELD, SECURITY, board, main
from dev_lab.dev.forgepulls import Marker, marker
from dev_lab.dev.forgestatus import status_post
from dev_lab.dev.relock import TITLE as RELOCK_TITLE
from dev_lab.dev.roles import HPC, Roles

NOW = datetime(2026, 12, 3, 12, tzinfo=UTC)
VERDICT = 'VERDICT result=PASS tree=sha256:ab env=k log=sha256:cd@12 selector=tests/unit'
SCHEMA = 'src/pkg/contracts/schema/mesh.toml'


@pytest.fixture(autouse=True)
def _repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / 'pyproject.toml').write_text(
        "[tool.dev_lab.integrator]\nintegration = 'integrate/main'\n\n"
        "[tool.dev_lab.ready]\nsubstantive = ['src/pkg/contracts/schema/**']\n",
        encoding='utf-8',
    )
    kinds = dict.fromkeys(('tests', 'review', 'merge', 'promote', 'prune'), 'ci') | {'tests': HPC}
    monkeypatch.setattr(forgelanding, 'roles_at', lambda _root: Roles.of_kinds(**kinds))
    monkeypatch.setattr(forgeadmission, 'git_merge', lambda *_a: (True, 'a textual merge conflict in a.py: sync it'))


def _pull(forge: StateForge, title: str, *, hours: float = 1, body: str = VERDICT, path: str = 'src/pkg/x.py',
          part: str = 'success', **raw: object) -> int:  # fmt: skip
    sha = f'{len(forge.pulls) + 1:x}' * 40
    number = forge.add_pull(f'pr/t/{title}', 'integrate/main', title=title, sha=sha[:40], body=body)
    forge.files[number] = [path]
    stamp = datetime.fromtimestamp(NOW.timestamp() - hours * 3600, UTC).isoformat().replace('+00:00', 'Z')
    forge.pulls[number] |= {'created_at': stamp, **raw}
    if part:
        status_post(forge, sha[:40], context='tests/unit', state=part, description='d')
    return number


def _approved(forge: StateForge, number: int) -> int:
    """*number* with the judge's approving verdict at its head: no security hold, the final review still due."""
    forge.add_review(number, login='judge', state='APPROVED', commit=forge.pr_view(number).head_sha)
    return number


def _planted(forge: StateForge) -> dict[str, int]:
    """One PR per gate, the awaiting one past 24 h, plus a draft the board never lists."""
    first = _pull(forge, 'first')
    head = forge.pr_view(first).head_sha
    forge.add_review(first, login='judge', state='REQUEST_CHANGES', commit=head)
    forge.reviews[first][-1]['body'] = (
        '### Security (holds the merge)\n- `F-1` **HIGH** src/pkg/x.py:3 [injection] a shell string built from input'
    )
    return {
        HELD: _pull(forge, 'held', labels=[{'name': 'hold'}], mergeable=False),
        CONFLICT: _pull(forge, 'conflict', mergeable=False),
        SECURITY: first,
        FINAL: _approved(forge, _pull(forge, 'final', path=SCHEMA)),
        EVIDENCE: _pull(forge, 'evidence', body='trust me'),
        'parts': _pull(forge, 'parts', part='failure'),
        AWAITING: _pull(forge, 'awaiting', hours=30),
        'draft': _pull(forge, 'draft', draft=True),
    }


def test_each_ready_pr_shows_its_current_gate_and_age(tmp_path: Path) -> None:
    forge = StateForge()
    planted = _planted(forge)
    rows = {row.number: row for row in board(tmp_path, forge, now=NOW)}
    assert planted['draft'] not in rows
    for name in (HELD, CONFLICT, SECURITY, FINAL, EVIDENCE, AWAITING):
        assert rows[planted[name]].gate == name, rows[planted[name]]
    assert rows[planted['parts']].gate == EVIDENCE
    assert 'tests/unit=failure' in rows[planted['parts']].detail
    assert [n for n, row in rows.items() if row.overdue] == [planted[AWAITING]]
    assert rows[planted[AWAITING]].since == 'opened'


def test_post_keeps_one_comment_on_the_thread_naming_the_overdue(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    forge = StateForge()
    planted = _planted(forge)
    thread = forge.add_issue('integration')
    assert main(['board', '--post', str(thread)], cwd=tmp_path, client=forge, now=NOW) == 0
    assert 'created' in capsys.readouterr().out
    assert main(['board', '--post', str(thread), '--json'], cwd=tmp_path, client=forge, now=NOW) == 0
    (comment,) = forge.comments[thread]
    assert marker(Marker.LANDING_BOARD) in comment['body']
    assert f'#{planted[AWAITING]}' in comment['body']
    assert f'#{planted[SECURITY]}' not in comment['body']
    out = capsys.readouterr().out
    assert 'unchanged' in out
    rows = json.loads(out[: out.rindex(']') + 1])
    assert {row['number'] for row in rows if row['overdue']} == {planted[AWAITING]}


def test_no_overdue_pr_is_said_plainly() -> None:
    assert 'no ready PR has waited' in forgelandingboard.notice([])
    assert forgelandingboard.text([]) == 'landing board: no ready pull request'


def test_the_relock_pr_ranks_first_while_the_lock_lags(tmp_path: Path) -> None:
    """2026-12-11: landing the relock PR is the one fix of every PR's red ``lock/lag``, so it leads the board.

    PLANTED CONTROL: a current lock ranks it by age like any PR.
    """
    forge = StateForge()
    old = _pull(forge, 'old', hours=30)
    relock = forge.add_pull('pr/relock', 'integrate/main', title=RELOCK_TITLE, sha='9' * 40, body=VERDICT)
    forge.files[relock] = ['uv.lock']
    forge.pulls[relock] |= {'created_at': '2026-12-03T11:00:00Z'}
    assert [row.number for row in board(tmp_path, forge, now=NOW, lagging=lambda _r: True)] == [relock, old]
    assert [row.number for row in board(tmp_path, forge, now=NOW, lagging=lambda _r: False)] == [old, relock]
