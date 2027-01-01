"""MAIN-CHECKOUT-STAYS-ON-INTEGRATION (D344): a main checkout never leaves, nor commits on, its integration branch.

Planted controls on both sides: the main checkout of a repo declaring ``integrate/main`` refuses each leaving or
committing verb and admits the fast-forward pull; a linked worktree, and a repo declaring no integration, admit all.
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import mainstays
from dev_lab.dev.hooks import DENY_RULES, denies, rules_by_id

_GIT = shutil.which('git') or 'git'
_DECLARED = '[tool.dev_lab.integrator]\nintegration = "integrate/main"\n'

_REFUSED = (
    'git switch pr/t/feature',
    'git switch -c pr/t/feature',
    'git checkout other',
    'git checkout -b pr/t/feature',
    'git checkout --detach',
    'git commit -m x',
    'git merge other',
    'git merge --no-ff other',
    'git rebase other',
    'git reset --hard other',
    'git pull',
    'git cherry-pick other',
    'python -m dev_lab.dev.netverb -- git pull origin integrate/main',
)
_ADMITTED = (
    'git pull --ff-only',
    'git merge --ff-only origin/integrate/main',
    'git switch integrate/main',
    'git checkout integrate/main',
    'git checkout -- a.txt',
    'git checkout a.txt',
    'git status',
    'git log -n 3',
    'git fetch origin',
    'echo git commit',
)


def _git(root: Path, *args: str) -> None:
    subprocess.run([_GIT, '-C', str(root), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    _git(root, 'init', '-q', '-b', 'integrate/main')
    _git(root, 'config', 'user.email', 'x@example.invalid')
    _git(root, 'config', 'user.name', 'x')
    (root / 'pyproject.toml').write_text(_DECLARED, encoding='utf-8')
    (root / 'a.txt').write_text('a\n', encoding='utf-8')
    _git(root, 'add', 'pyproject.toml', 'a.txt')
    _git(root, 'commit', '-q', '-m', 'base')
    _git(root, 'switch', '-q', '-c', 'other')
    (root / 'b.txt').write_text('b\n', encoding='utf-8')
    _git(root, 'add', 'b.txt')
    _git(root, 'commit', '-q', '-m', 'other')
    _git(root, 'switch', '-q', 'integrate/main')
    return root


def _payload(command: str, cwd: Path) -> dict[str, object]:
    return {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(cwd)}


@pytest.mark.parametrize('command', _REFUSED)
def test_the_main_checkout_refuses_each_leaving_or_committing_verb(repo: Path, command: str) -> None:
    said = mainstays.payload_refusal(_payload(command, repo))
    assert said is not None, command
    assert said.startswith(f'{mainstays.RULE_ID}: {repo.resolve().as_posix()}')
    assert '.claude/worktrees/' in said
    assert 'git pull --ff-only' in said
    assert 'refusals.md#main-checkout-stays-on-integration' in said
    assert '\nDoor: work in a task worktree: git worktree add -b ' in said


@pytest.mark.parametrize('command', _ADMITTED)
def test_the_main_checkout_admits_the_fast_forward_and_reads(repo: Path, command: str) -> None:
    assert mainstays.payload_refusal(_payload(command, repo)) is None, command


@pytest.mark.parametrize('command', _REFUSED)
def test_a_linked_worktree_admits_every_verb(repo: Path, command: str) -> None:
    lane = repo / '.claude' / 'worktrees' / 'lane'
    _git(repo, 'worktree', 'add', '-q', '-b', 'pr/t/lane', str(lane), 'integrate/main')
    assert mainstays.payload_refusal(_payload(command, lane)) is None, command


def test_a_repo_declaring_no_integration_admits(repo: Path) -> None:
    (repo / 'pyproject.toml').write_text('[project]\nname = "x"\n', encoding='utf-8')
    assert mainstays.payload_refusal(_payload('git commit -m x', repo)) is None


def test_a_main_checkout_already_off_integration_may_return_but_not_commit_on_it(repo: Path) -> None:
    """Off the branch, committing is not ON it; switching back is the exit and stays open."""
    _git(repo, 'switch', '-q', 'other')
    assert mainstays.payload_refusal(_payload('git commit -m x', repo)) is None
    assert mainstays.payload_refusal(_payload('git switch integrate/main', repo)) is None
    assert mainstays.payload_refusal(_payload('git switch pr/t/x', repo)) is not None


def test_the_tree_judged_is_the_one_a_cd_chain_reaches(repo: Path, tmp_path: Path) -> None:
    """#1202: a ``cd`` into the main checkout, or ``-C``, names the tree; the session's own cwd does not."""
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    for command in (f'cd {repo.as_posix()} && git commit -m x', f'git -C {repo.as_posix()} switch other'):
        assert mainstays.payload_refusal(_payload(command, elsewhere)) is not None, command
    assert mainstays.payload_refusal(_payload(f'cd {elsewhere.as_posix()} && git commit -m x', repo)) is None


def test_the_admit_door_exits_one_with_the_refusal(repo: Path) -> None:
    out = io.BytesIO()
    stdin = io.BytesIO(json.dumps(_payload('git commit -m x', repo)).encode())
    assert mainstays.main(['--admit'], stdin=stdin, stdout=out) == 1
    assert mainstays.RULE_ID in out.getvalue().decode()
    assert mainstays.main(['--admit'], stdin=io.BytesIO(b'not json'), stdout=io.BytesIO()) == 0


def test_the_row_prefilters_every_judged_verb_and_names_its_judge() -> None:
    row = rules_by_id(DENY_RULES)[mainstays.RULE_ID]
    assert row.asks == 'dev_lab.dev.mainstays'
    for command in ('git switch x', 'git checkout x', 'git pull', 'git -C t merge x', 'git reset --hard x'):
        assert denies((row,), command) == mainstays.RULE_ID, command
    for command in ('git status', 'git fetch origin', 'git switch-branch'):
        assert denies((row,), command) is None, command


def test_a_main_checkout_off_its_integration_is_told_the_way_back(repo: Path) -> None:
    """Live 2027-01-01: a checkout left on another branch was refused ``checkout -b <integration>`` and no more.

    PLANTED CONTROL: on its integration branch the refusal names no way back; the named way is itself admitted.
    """
    command = 'git checkout -b integrate/main --track origin/integrate/main'
    assert 'the way back' not in (mainstays.payload_refusal(_payload(command, repo)) or 'the way back')
    _git(repo, 'switch', '-q', 'other')
    said = mainstays.payload_refusal(_payload(command, repo)) or ''
    assert 'It stands on other now; the way back is git switch integrate/main' in said
    assert mainstays.payload_refusal(_payload('git switch integrate/main', repo)) is None
