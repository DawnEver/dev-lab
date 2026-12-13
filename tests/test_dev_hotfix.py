"""The hotfix door's judgments (user ruling D218 (3)): the source branch and the landed scope."""

from __future__ import annotations

from pathlib import Path
from typing import cast

from _ops_fixtures import git

from dev_lab.dev._forge_records import PullRequest
from dev_lab.dev._hotfix import RULE, gated, scope_refusal, source_refusal
from dev_lab.dev.forgegates import Wall
from dev_lab.dev.forgework import Client

_COMMIT = ('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--no-verify', '-m')


def _repo(tmp_path: Path) -> str:
    git(tmp_path, 'init', '-q', '-b', 'integrate/main')
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'test_a.py').write_text('x = 1\n', encoding='utf-8')
    (tmp_path / 'a.py').write_text('y=2\n', encoding='utf-8')
    git(tmp_path, 'add', '-A')
    git(tmp_path, *_COMMIT, 'base')
    base = git(tmp_path, 'rev-parse', 'HEAD')
    git(tmp_path, 'checkout', '-q', '-b', 'pr/toolchain/integration')
    return base


def _change(tmp_path: Path, path: str, text: str) -> str:
    (tmp_path / path).write_text(text, encoding='utf-8')
    git(tmp_path, 'add', '-A')
    git(tmp_path, *_COMMIT, f'change {path}')
    return git(tmp_path, 'rev-parse', 'HEAD')


def _fake_format(_root: Path, path: str, text: str) -> str | None:
    return text.replace('=', ' = ') if path.endswith('.py') else None


def test_a_task_integration_head_is_the_one_source() -> None:
    assert source_refusal('pr/toolchain/integration') is None


def test_a_side_branch_is_refused_naming_it_and_the_door() -> None:
    said = source_refusal('pr/toolchain/small-fix')
    assert said is not None
    assert 'pr/toolchain/small-fix' in said
    assert 'pr/<task>/integration' in said


def test_a_test_only_commit_is_accepted(tmp_path: Path) -> None:
    base = _repo(tmp_path)
    sha = _change(tmp_path, 'tests/test_a.py', 'x = 3\n')
    assert scope_refusal(tmp_path, base, sha, formatter=_fake_format) is None


def test_a_change_the_formatter_reproduces_is_accepted(tmp_path: Path) -> None:
    base = _repo(tmp_path)
    sha = _change(tmp_path, 'a.py', 'y = 2\n')
    assert scope_refusal(tmp_path, base, sha, formatter=_fake_format) is None


def test_a_source_change_is_refused_naming_the_path_and_the_task_pr(tmp_path: Path) -> None:
    base = _repo(tmp_path)
    sha = _change(tmp_path, 'a.py', 'y = 5\n')
    said = scope_refusal(tmp_path, base, sha, formatter=_fake_format)
    assert said is not None
    assert 'a.py' in said


def test_an_earlier_source_commit_under_the_landed_sha_is_refused(tmp_path: Path) -> None:
    """What lands is merge-base..sha: a test-only tip cannot carry a source change below it."""
    base = _repo(tmp_path)
    _change(tmp_path, 'a.py', 'y = 9\n')
    sha = _change(tmp_path, 'tests/test_a.py', 'x = 4\n')
    assert scope_refusal(tmp_path, base, sha, formatter=_fake_format) is not None


def test_a_new_non_test_file_is_never_format_only(tmp_path: Path) -> None:
    base = _repo(tmp_path)
    sha = _change(tmp_path, 'b.py', 'z = 1\n')
    assert scope_refusal(tmp_path, base, sha, formatter=_fake_format) is not None


def test_ruff_format_output_is_reproduced(tmp_path: Path) -> None:
    """The real formatter: ruff re-run on the parent's text yields the committed text."""
    base = _repo(tmp_path)
    sha = _change(tmp_path, 'a.py', 'y = 2\n')
    assert scope_refusal(tmp_path, base, sha) is None


def _pull(head: str, sha: str) -> PullRequest:
    return PullRequest(7, 'fix', 'open', '', 'u', 'a', head, 'integrate/main', head_sha=sha)


def _published(tmp_path: Path) -> tuple[Path, str]:
    """A checkout whose origin holds integrate/main at its base, and its pr/toolchain/integration commit."""
    work = tmp_path / 'work'
    work.mkdir()
    _repo(work)
    git(tmp_path, 'clone', '-q', '--bare', str(work), str(tmp_path / 'origin.git'))
    git(work, 'remote', 'add', 'origin', str(tmp_path / 'origin.git'))
    return work, _change(work, 'a.py', 'y = 7\n')


class _Landing:
    """The landing gates behind the hotfix walls: records each PR it is asked about, walls none."""

    def __init__(self) -> None:
        self.asked: list[PullRequest] = []

    def __call__(self, _root: Path, _client: Client, pull: PullRequest) -> tuple[Wall, ...]:
        self.asked.append(pull)
        return ()


def test_the_gate_walls_an_out_of_scope_commit_before_the_landing_gates(tmp_path: Path) -> None:
    work, sha = _published(tmp_path)
    landing = _Landing()
    walls = gated(landing)(work, cast('Client', None), _pull('pr/toolchain/integration', sha))
    assert [wall.rule for wall in walls] == [RULE]
    assert 'a.py' in walls[0].cause
    assert 'task PR' in walls[0].door
    assert landing.asked == []


def test_the_gate_passes_an_in_scope_commit_on_to_the_landing_gates(tmp_path: Path) -> None:
    work, _sha = _published(tmp_path)
    git(work, 'reset', '-q', '--hard', 'HEAD~1')
    pull = _pull('pr/toolchain/integration', _change(work, 'tests/test_a.py', 'x = 5\n'))
    landing = _Landing()
    assert gated(landing)(work, cast('Client', None), pull) == ()
    assert landing.asked == [pull]
