"""The gates on ``forge pr ready`` and ``forge pr breakglass``: one PR per task, evidence and a D323 review at head."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from _forge_state import StateForge
from _ops_fixtures import git

from dev_lab.dev import forgedraft, forgemergecall, walls
from dev_lab.dev._catchup_lineage import verified_heads
from dev_lab.dev.forgebreakglass import carry_catch_up, merge_main
from dev_lab.dev.forgedraft import NotReady, mark_ready
from dev_lab.dev.forgegates import (
    BREAKGLASS,
    EVIDENCE,
    ONE_PR,
    REVIEWER,
    breakglass_walls,
    declares,
    merge_walls,
    ready_walls,
)
from dev_lab.dev.forgestatus import status_list, status_post
from dev_lab.dev.forgework import Client

HEAD = 'b' * 40
CONTRACT = 'src/pkg/contracts/schema/mesh.toml'


def _current(_root: object, _client: object, _pull: object) -> tuple[str, ...]:
    return ()


def _declaring(root: Path, *keys: str) -> Path:
    lines = '\n'.join(f'{key} = true' for key in keys)
    (root / 'pyproject.toml').write_text(f'[tool.dev_lab.ready]\n{lines}\n', encoding='utf-8')
    return root


def _draft(forge: StateForge, *, body: str = 'Refs #432', head: str = 'pr/v1/x', sha: str = HEAD) -> int:
    return forge.add_pull(head, 'integrate/main', title='WIP: x', body=body, sha=sha)


def test_second_pr_for_task_refused(tmp_path: Path) -> None:
    """PLANTED CONTROLS: another open PR on the same task refuses; another task, or undeclared, passes."""
    forge = StateForge()
    root = _declaring(tmp_path, 'one_pr_per_task')
    first = _draft(forge, head='pr/v1/first', sha='a' * 40)
    second = _draft(forge, body='what\n\nRefs #432', head='pr/v1/second')
    (wall,) = ready_walls(root, forge, forge.pr_view(second))
    assert wall.rule == ONE_PR
    assert f'#432 already has PR #{first} open' in wall.cause
    assert 'pr/v1/first' in wall.door
    with pytest.raises(NotReady, match=ONE_PR):
        mark_ready(forge, second, root=root, judge=_current, gates=ready_walls)
    assert forge.pr_view(second).draft, 'a refused ready writes nothing'
    other = _draft(forge, body='Refs #433', head='pr/v1/other', sha='c' * 40)
    assert ready_walls(root, forge, forge.pr_view(other)) == []
    assert ready_walls(tmp_path / 'undeclared', forge, forge.pr_view(second)) == []


def test_ready_without_evidence_at_head_refused(tmp_path: Path) -> None:
    """PLANTED CONTROLS: evidence at an older head, or a failed one, refuses; a success at the head passes."""
    forge = StateForge()
    root = _declaring(tmp_path, 'evidence_at_head')
    number = _draft(forge)
    status_post(forge, 'a' * 40, context='evidence/verify', state='success', description='old head')
    status_post(forge, HEAD, context='evidence/verify', state='failure', description='red')
    (wall,) = ready_walls(root, forge, forge.pr_view(number))
    assert wall.rule == EVIDENCE
    assert 'head bbbbbbbbbbbb' in wall.cause
    assert 'evidence/verify=failure' in wall.cause
    status_post(forge, HEAD, context='evidence/verify', state='success', description='green')
    assert not mark_ready(forge, number, root=root, judge=_current, gates=ready_walls).draft


def test_contracts_tier_ready_without_reviewer_approval_refused(tmp_path: Path) -> None:
    """PLANTED CONTROLS: a review at an older head refuses; one at the head passes; a non-contracts head is free."""
    forge = StateForge()
    root = _declaring(tmp_path, 'reviewer_at_head')
    number = _draft(forge)
    forge.files[number] = [CONTRACT, 'docs-src/x.md']
    forge.add_review(number, login='reviewer', state='APPROVED', commit='a' * 40)
    forge.add_review(number, login='reviewer', state='COMMENT', commit=HEAD)
    (wall,) = ready_walls(root, forge, forge.pr_view(number))
    assert wall.rule == REVIEWER
    assert CONTRACT in wall.cause
    assert 'docs-src/x.md' not in wall.cause
    assert merge_walls(root, forge, forge.pr_view(number)) != [], 'the merge decision reads the same gate'
    forge.add_review(number, login='reviewer', state='APPROVED', commit=HEAD)
    assert not mark_ready(forge, number, root=root, judge=_current, gates=ready_walls).draft
    plain = _draft(forge, body='', head='pr/v1/plain', sha='c' * 40)
    forge.files[plain] = ['docs-src/x.md']
    assert ready_walls(root, forge, forge.pr_view(plain)) == []


def test_a_gate_key_that_is_not_a_boolean_is_refused(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.ready]\nevidence_at_head = "yes"\n', encoding='utf-8')
    with pytest.raises(ValueError, match='evidence_at_head'):
        declares(tmp_path, EVIDENCE)


def test_a_refused_ready_shows_and_records_each_wall_with_its_door(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded: list[tuple[str, str]] = []
    monkeypatch.setattr(walls, 'refused_text', lambda _root, text, **kw: recorded.append((kw['rule'], text)))
    forge = StateForge()
    number = _draft(forge)
    root = _declaring(tmp_path, 'evidence_at_head')
    assert forgedraft.main(['ready', str(number)], judge=_current, gates=ready_walls, cwd=root, client=forge) == 1
    said = capsys.readouterr()
    assert said.out.count('\n') == 1, 'the verdict stays one stdout line'
    assert f'details: docs-src/dev/refusals.md#{EVIDENCE.lower()} (dev-lab)' in said.err
    ((rule, text),) = recorded
    assert rule == EVIDENCE
    assert walls.has_remedy(text)


class _Send:
    """The break-glass server: it merges the PR on *forge* as break-glass does, then answers ``ok``."""

    def __init__(self, forge: Client) -> None:
        self.forge = forge
        self.sent: list[dict[str, Any]] = []

    def __call__(self, table: Mapping[str, Any], request: dict[str, Any]) -> tuple[int, str]:
        del table
        self.sent.append(request)
        forgemergecall.merge(
            self.forge, request['pr'], head=request['head'], message='break-glass', delete_branch=False, force=True
        )
        return 0, 'merged'


def test_breakglass_without_a_verdict_at_head_is_refused_and_sends_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'remote', 'add', 'origin', 'https://forge.example/owner/alpha.git')
    _opt_in(tmp_path)
    recorded: list[str] = []
    monkeypatch.setattr(walls, 'refused_text', lambda _root, _text, **kw: recorded.append(kw['rule']))
    forge = StateForge()
    number = _draft(forge)
    status_post(forge, HEAD, context='tests/review', state='success', description='a review is no verdict')
    send = _Send(forge)
    argv = [str(number), '--reason', 'forge down']
    assert merge_main(argv, cwd=tmp_path, client=forge, table={'endpoint': 'bg@h'}, send=send) == 2
    assert send.sent == []
    assert recorded == [BREAKGLASS]
    assert f'refusals.md#{BREAKGLASS.lower()}' in capsys.readouterr().err
    status_post(forge, HEAD, context='tests/unit', state='success', description='a part passed')
    assert breakglass_walls(tmp_path, forge, forge.pr_view(number)) == []


def _opt_in(root: Path) -> None:
    (root / 'pyproject.toml').write_text('[tool.dev_lab.ready]\nbreakglass_evidence = true\n', encoding='utf-8')


def test_breakglass_bypasses_tests_in_a_repo_that_does_not_opt_in(tmp_path: Path) -> None:
    """User ruling 2026-11-30: break-glass is the door past tests; an undeclared repo asks no verdict, no review."""
    forge = StateForge()
    number = _draft(forge)
    forge.files[number] = [CONTRACT]
    assert breakglass_walls(tmp_path, forge, forge.pr_view(number)) == []


def test_breakglass_on_a_contracts_tier_head_needs_a_review_at_it(tmp_path: Path) -> None:
    """Opted in: the evidence alone does not carry a contracts-tier head past break-glass."""
    _opt_in(tmp_path)
    forge = StateForge()
    number = _draft(forge)
    forge.files[number] = [CONTRACT]
    status_post(forge, HEAD, context='evidence/verify', state='success', description='green')
    (wall,) = breakglass_walls(tmp_path, forge, forge.pr_view(number))
    assert wall.rule == BREAKGLASS
    assert CONTRACT in wall.cause
    forge.add_review(number, login='reviewer', state='APPROVED', commit=HEAD)
    assert breakglass_walls(tmp_path, forge, forge.pr_view(number)) == []


def test_breakglass_lifts_a_draft_the_ready_judge_would_refuse(tmp_path: Path) -> None:
    """User ruling 2026-12-01: break-glass lands a draft whose head is behind; the forge cannot merge a draft."""
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'remote', 'add', 'origin', 'https://forge.example/owner/alpha.git')
    forge = StateForge()
    number = _draft(forge)
    send = _Send(forge)
    assert (
        merge_main(
            [str(number), '--reason', 'lag window'], cwd=tmp_path, client=forge, table={'endpoint': 'bg@h'}, send=send
        )
        == 0
    )
    assert not forge.pr_view(number).draft
    assert [request['pr'] for request in send.sent] == [number]


def _catch_up(root: Path, integration: dict[str, str]) -> tuple[str, str]:
    """A verified PR head, then integration (moved by *integration*) merged into it: ``(head, caught_up)``."""
    who = ('-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'commit.gpgsign=false')

    def commit(files: dict[str, str], message: str) -> str:
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding='utf-8')
        git(root, 'add', '-A')
        git(root, *who, 'commit', '-q', '-m', message)
        return git(root, 'rev-parse', 'HEAD')

    git(root, 'init', '-q', '-b', 'integrate/main')
    git(root, 'remote', 'add', 'origin', 'https://forge.example/owner/alpha.git')
    pyproject = '[tool.dev_lab.ready]\nbreakglass_evidence = true\n\n[tool.dev_lab.parts]\noutput = "output/logs"\n'
    test = 'from a import x\n\n\ndef test_x():\n    assert x == 1\n'
    commit({'pyproject.toml': pyproject, 'src/a.py': 'x = 1\n', 'tests/test_a.py': test}, 'base')
    git(root, 'switch', '-q', '-c', 'pr/v1/x')
    head = commit({'docs-src/f.txt': 'f\n'}, 'author change')
    git(root, 'switch', '-q', 'integrate/main')
    commit(integration, 'integration moved')
    git(root, 'update-ref', 'refs/remotes/origin/integrate/main', 'HEAD')
    git(root, 'switch', '-q', 'pr/v1/x')
    git(root, *who, 'merge', '-q', '--no-edit', 'integrate/main')
    return head, git(root, 'rev-parse', 'HEAD')


@pytest.mark.parametrize(
    ('integration', 'carries'),
    [({'docs-src/b.txt': 'b\n'}, True), ({'src/a.py': 'x = 2\n'}, False)],
    ids=['unreached-carries', 'reached-refuses'],
)
def test_a_catch_up_carries_the_verdict_only_when_forgecarry_judges_it_carries(
    tmp_path: Path, integration: dict[str, str], *, carries: bool
) -> None:
    """#1372 item 5 through REACH-CARRY: a catch-up head stands on its old head's verdict only when it carries.

    PLANTED CONTROL: integration changes ``src/a.py``, which the PR's test imports -- forgecarry posts nothing on the
    new head. COVERAGE EVIDENCE beside it: the lineage walk (:func:`verified_heads`) admits BOTH catch-ups, so on the
    reached one it keeps a verdict forgecarry refuses (pending a user ruling on retiring the walk).
    """
    head, caught_up = _catch_up(tmp_path, integration)
    assert verified_heads(tmp_path, caught_up, 'integrate/main')[-1] == head, 'the walk covers either catch-up'
    forge = StateForge()
    status_post(forge, head, context='tests/unit', state='success', description='measured before the catch-up')
    assert carry_catch_up(tmp_path, forge, head, caught_up) == (('tests/unit',) if carries else ())
    at_new_head = [one.context for one in status_list(forge, caught_up) if one.state == 'success']
    assert at_new_head == (['tests/unit'] if carries else [])
    number = _draft(forge, sha=caught_up)
    assert breakglass_walls(tmp_path, forge, forge.pr_view(number)) == [], 'the gate still reads the walk too'


def test_a_catch_up_merge_keeps_the_verdict_of_the_head_before_it(tmp_path: Path) -> None:
    """#1372 item 5 (D452): merging integration into a verified head needs no fresh per-head verdict.

    PLANTED: a success at the author's head F, then integration merged into it (M). CONTROL: an author commit on top
    of M is not covered, and is refused.
    """
    who = ('-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'commit.gpgsign=false')
    git(tmp_path, 'init', '-q', '-b', 'integrate/main')
    git(tmp_path, 'remote', 'add', 'origin', 'https://forge.example/owner/alpha.git')
    _opt_in(tmp_path)
    (tmp_path / 'a.txt').write_text('a', encoding='utf-8')
    git(tmp_path, 'add', '-A')
    git(tmp_path, *who, 'commit', '-q', '-m', 'base')
    git(tmp_path, 'switch', '-q', '-c', 'pr/v1/x')
    (tmp_path / 'f.txt').write_text('f', encoding='utf-8')
    git(tmp_path, 'add', 'f.txt')
    git(tmp_path, *who, 'commit', '-q', '-m', 'author change')
    verified = git(tmp_path, 'rev-parse', 'HEAD')
    git(tmp_path, 'switch', '-q', 'integrate/main')
    (tmp_path / 'b.txt').write_text('b', encoding='utf-8')
    git(tmp_path, 'add', 'b.txt')
    git(tmp_path, *who, 'commit', '-q', '-m', 'integration moved')
    git(tmp_path, 'update-ref', 'refs/remotes/origin/integrate/main', 'HEAD')
    git(tmp_path, 'switch', '-q', 'pr/v1/x')
    git(tmp_path, *who, 'merge', '-q', '--no-edit', 'integrate/main')
    caught_up = git(tmp_path, 'rev-parse', 'HEAD')
    forge = StateForge()
    status_post(forge, verified, context='tests/unit', state='success', description='measured before the catch-up')
    number = _draft(forge, sha=caught_up)
    assert breakglass_walls(tmp_path, forge, forge.pr_view(number)) == []
    (tmp_path / 'g.txt').write_text('g', encoding='utf-8')
    git(tmp_path, 'add', 'g.txt')
    git(tmp_path, *who, 'commit', '-q', '-m', 'a new author change')
    later = _draft(forge, head='pr/v1/later', sha=git(tmp_path, 'rev-parse', 'HEAD'))
    (wall,) = breakglass_walls(tmp_path, forge, forge.pr_view(later))
    assert wall.rule == BREAKGLASS
