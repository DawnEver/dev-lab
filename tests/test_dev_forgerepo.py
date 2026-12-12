"""EMPTY-REPO-BOOTSTRAP: ``forge repo bootstrap --at <sha>`` against a REAL empty bare origin.

The door opens once: an empty origin and a declaring sha create trunk, integration and the marker in one push the
pre-push runner admits; a second run, a non-empty origin and a non-declaring sha are refused by name. The walls an
empty origin meets (session-branch, pushgate, NO-MERGE-BASE) name the door.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_lab.dev import forgerepo, rangebase
from dev_lab.dev.forgerepo import ENV, MARKER, RULE_ID, admitted, bootstrap, door_line
from dev_lab.dev.githooks._gitread import ZERO_SHA, PushLine
from dev_lab.dev.githooks.runner import run_stage
from dev_lab.dev.githooks.table import Hook
from dev_lab.dev.sessionbranch import refusals

if TYPE_CHECKING:
    from pathlib import Path

_GIT = shutil.which('git') or 'git'
_DECL = (
    "[tool.dev_lab.branchset]\ntrunk = 'stable'\nsessions = ['int/line']\n\n"
    "[tool.dev_lab.integrator]\nintegration = 'int/line'\ntrunk = 'stable'\nmerges_only_since = 'declaration'\n"
)


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        [_GIT, '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'core.hooksPath=', *args],
        cwd=cwd, capture_output=True, text=True, encoding='utf-8', check=True, timeout=60,
    )  # fmt: skip
    return done.stdout.strip()


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """A checkout whose origin is an EMPTY bare repo; HEAD's parent declares nothing, HEAD declares the integrator."""
    origin = tmp_path / 'origin.git'
    _git(tmp_path, 'init', '--bare', str(origin))
    root = tmp_path / 'work'
    _git(tmp_path, 'init', '-b', 'stable', str(root))
    _git(root, 'remote', 'add', 'origin', str(origin))
    _git(root, 'config', 'core.hooksPath', str(tmp_path / 'no-hooks'))
    (root / 'README').write_text('x\n', encoding='utf-8')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-m', 'bare')
    (root / 'pyproject.toml').write_text(_DECL, encoding='utf-8')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-m', 'declare')
    return root


def _lines(sha: str) -> tuple[PushLine, ...]:
    refs = ('refs/heads/stable', 'refs/heads/int/line', MARKER)
    return tuple(PushLine(ref if ref == MARKER else 'HEAD', sha, ref, ZERO_SHA) for ref in refs)


def _origin_refs(root: Path) -> set[str]:
    return {line.split()[1] for line in _git(root, 'ls-remote', 'origin').splitlines()}


def test_bootstrap_creates_both_branches_and_the_marker_once(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sha = _git(work, 'rev-parse', 'HEAD')
    assert bootstrap(work, sha) == 0
    assert _origin_refs(work) == {'refs/heads/stable', 'refs/heads/int/line', MARKER}
    assert f'{RULE_ID}: origin bootstrapped at {sha[:12]}' in capsys.readouterr().out
    assert bootstrap(work, sha) == 1  # once only: the marker shuts the door
    assert 'runs once only' in capsys.readouterr().err


def test_marker_alone_keeps_the_door_shut(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sha = _git(work, 'rev-parse', 'HEAD')
    assert bootstrap(work, sha) == 0
    _git(work, 'push', 'origin', ':refs/heads/stable', ':refs/heads/int/line')
    assert bootstrap(work, sha) == 1
    assert 'runs once only' in capsys.readouterr().err


def test_a_non_empty_origin_names_the_normal_doors(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _git(work, 'push', 'origin', 'stable')
    assert bootstrap(work, 'HEAD') == 1
    assert 'origin is not empty' in (err := capsys.readouterr().err)
    assert 'integrate promote' in err


def test_a_sha_declaring_no_integrator_is_refused(work: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert bootstrap(work, 'HEAD~1') == 1
    assert 'declares no [tool.dev_lab.integrator]' in capsys.readouterr().err
    assert _origin_refs(work) == set()


def test_admitted_only_for_the_exact_bootstrap_push(work: Path) -> None:
    sha = _git(work, 'rev-parse', 'HEAD')
    env = {ENV: sha}
    assert admitted(work, _lines(sha), 'origin', env) is not None
    assert admitted(work, _lines(sha), 'origin', {}) is None  # no intent
    assert admitted(work, _lines(sha)[:2], 'origin', env) is None  # the marker missing
    old = _git(work, 'rev-parse', 'HEAD~1')
    assert admitted(work, _lines(old), 'origin', {ENV: old}) is None  # not a declaring sha
    assert admitted(work, _lines(sha), 'origin', env, read=lambda _r, _o: ['refs/heads/x']) is None


def test_the_runner_admits_the_bootstrap_push_without_running_a_row(work: Path) -> None:
    sha = _git(work, 'rev-parse', 'HEAD')
    stdin = ''.join(f'{line.line}\n' for line in _lines(sha))
    wall = Hook(stage='pre-push', id='wall', run=('tool',), always_run=True)

    def refuse(*_args: object, **_kw: object) -> tuple[int, str]:
        return 1, 'refused'

    monkey = pytest.MonkeyPatch()
    with monkey.context() as patch:
        patch.setenv(ENV, sha)
        assert run_stage('pre-push', ['origin', 'origin'], root=work, stdin=stdin, hooks=(wall,), runner=refuse) == 0
        patch.delenv(ENV)
        assert run_stage('pre-push', ['origin', 'origin'], root=work, stdin=stdin, hooks=(wall,), runner=refuse) == 1


def test_the_walls_on_an_empty_origin_name_the_door(work: Path) -> None:
    sha = _git(work, 'rev-parse', 'HEAD')
    found = refusals(work, f'HEAD {sha} refs/heads/int/line {ZERO_SHA}\n', env={})
    assert any(forgerepo.DOOR in line for line in found), found
    assert forgerepo.DOOR in rangebase.DOOR
    assert forgerepo.DOOR in door_line(created=True)
    assert door_line(created=False) == ''
