"""REVIEW-WAIVED-FOR-TEST-OR-FORMAT and the side-head refusal of break-glass (user ruling D219)."""

from __future__ import annotations

from pathlib import Path

from _forge_state import StateForge
from _ops_fixtures import git

from dev_lab.dev._review_waiver import beyond
from dev_lab.dev.forgegates import BREAKGLASS, breakglass_walls
from dev_lab.dev.forgelanding import SIDE_HEAD, side_head_walls
from dev_lab.dev.forgestatus import status_post

_COMMIT = ('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--no-verify', '-m')
_CONTRACT = 'src/pkg/contracts/schema/mesh.toml'
_INTEGRATOR = '[tool.dev_lab.integrator]\nintegration = "integrate/main"\n'


def _repo(root: Path) -> str:
    git(root, 'init', '-q', '-b', 'integrate/main')
    (root / 'tests').mkdir()
    (root / 'tests' / 'test_a.py').write_text('x = 1\n', encoding='utf-8')
    (root / 'a.py').write_text('y=2\n', encoding='utf-8')
    git(root, 'add', '-A')
    git(root, *_COMMIT, 'base')
    base = git(root, 'rev-parse', 'HEAD')
    git(root, 'checkout', '-q', '-b', 'pr/toolchain/integration')
    return base


def _change(root: Path, path: str, text: str) -> str:
    (root / path).write_text(text, encoding='utf-8')
    git(root, 'add', '-A')
    git(root, *_COMMIT, f'change {path}')
    return git(root, 'rev-parse', 'HEAD')


def _fake_format(_root: Path, path: str, text: str) -> str | None:
    return text.replace('=', ' = ') if path.endswith('.py') else None


def test_a_test_only_change_is_nothing_beyond(tmp_path: Path) -> None:
    base = _repo(tmp_path)
    assert beyond(tmp_path, base, _change(tmp_path, 'tests/test_a.py', 'x = 3\n'), formatter=_fake_format) == ()


def test_a_change_the_formatter_reproduces_is_nothing_beyond(tmp_path: Path) -> None:
    base = _repo(tmp_path)
    assert beyond(tmp_path, base, _change(tmp_path, 'a.py', 'y = 2\n'), formatter=_fake_format) == ()


def test_real_ruff_format_output_is_reproduced(tmp_path: Path) -> None:
    base = _repo(tmp_path)
    assert beyond(tmp_path, base, _change(tmp_path, 'a.py', 'y = 2\n')) == ()


def test_a_source_change_is_named(tmp_path: Path) -> None:
    base = _repo(tmp_path)
    assert beyond(tmp_path, base, _change(tmp_path, 'a.py', 'y = 5\n'), formatter=_fake_format) == ('a.py',)


def test_a_source_commit_under_a_test_only_tip_is_named(tmp_path: Path) -> None:
    """What lands is merge-base..sha: a test-only tip never carries a source change below it."""
    base = _repo(tmp_path)
    _change(tmp_path, 'a.py', 'y = 9\n')
    sha = _change(tmp_path, 'tests/test_a.py', 'x = 4\n')
    assert beyond(tmp_path, base, sha, formatter=_fake_format) == ('a.py',)


def test_a_new_file_outside_tests_is_never_format_only(tmp_path: Path) -> None:
    base = _repo(tmp_path)
    assert beyond(tmp_path, base, _change(tmp_path, 'b.py', 'z = 1\n'), formatter=_fake_format) == ('b.py',)


def _published(tmp_path: Path) -> Path:
    """A checkout opted in to break-glass evidence whose origin holds integrate/main at its base."""
    work = tmp_path / 'work'
    work.mkdir()
    (work / 'pyproject.toml').write_text('[tool.dev_lab.ready]\nbreakglass_evidence = true\n', encoding='utf-8')
    _repo(work)
    git(tmp_path, 'clone', '-q', '--bare', str(work), str(tmp_path / 'origin.git'))
    git(work, 'remote', 'add', 'origin', str(tmp_path / 'origin.git'))
    return work


def _contracts_pr(forge: StateForge, sha: str) -> int:
    number = forge.add_pull('pr/toolchain/integration', 'integrate/main', title='fix', body='Refs #1', sha=sha)
    forge.files[number] = [_CONTRACT]  # the review the gate asks for, absent a waiver
    status_post(forge, sha, context='evidence/verify', state='success', description='green')
    return number


def test_a_test_only_landing_needs_no_non_author_review(tmp_path: Path) -> None:
    work = _published(tmp_path)
    forge = StateForge()
    number = _contracts_pr(forge, _change(work, 'tests/test_a.py', 'x = 5\n'))
    assert breakglass_walls(work, forge, forge.pr_view(number)) == []


def test_a_source_landing_still_needs_the_non_author_review(tmp_path: Path) -> None:
    work = _published(tmp_path)
    forge = StateForge()
    number = _contracts_pr(forge, _change(work, 'a.py', 'y = 5\n'))
    assert [wall.rule for wall in breakglass_walls(work, forge, forge.pr_view(number))] == [BREAKGLASS]


def _pull(forge: StateForge, head: str) -> int:
    return forge.add_pull(head, 'integrate/main', title='fix', body='Refs #1', sha='b' * 40)


def test_breakglass_refuses_a_side_head_where_pr_heads_is_integration(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text(_INTEGRATOR + 'pr_heads = "integration"\n', encoding='utf-8')
    forge = StateForge()
    (wall,) = side_head_walls(tmp_path, forge.pr_view(_pull(forge, 'pr/toolchain/small-fix')))
    assert wall.rule == SIDE_HEAD
    assert 'pr/toolchain/small-fix' in wall.cause
    assert 'pr/<task>/integration' in wall.door
    assert side_head_walls(tmp_path, forge.pr_view(_pull(forge, 'pr/toolchain/integration'))) == []


def test_a_repo_without_pr_heads_refuses_a_side_head_and_only_any_lands_one(tmp_path: Path) -> None:
    """D103: integration-only is the family default; a repo lands any head only declaring ``pr_heads = "any"``."""
    (tmp_path / 'pyproject.toml').write_text(_INTEGRATOR, encoding='utf-8')
    forge = StateForge()
    (wall,) = side_head_walls(tmp_path, forge.pr_view(_pull(forge, 'pr/toolchain/small-fix')))
    assert wall.rule == SIDE_HEAD
    (tmp_path / 'pyproject.toml').write_text(_INTEGRATOR + 'pr_heads = "any"\n', encoding='utf-8')
    assert side_head_walls(tmp_path, forge.pr_view(_pull(forge, 'pr/toolchain/small-fix'))) == [], 'PLANTED'
