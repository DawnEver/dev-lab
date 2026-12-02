"""A REVIEW TREE LAYERS ON ITS BASE'S ENVIRONMENT when the lock and the Python match (D279, 2026-11-29).

Incident: every fresh review tree bootstrapped its own ~4 GiB environment and a workstation fell under verify's
50 GiB disk floor. Planted on a real repository with real (pip-less) venvs: a ``--scratch`` review tree bootstraps
a thin layer that judges the TREE's own code and reuses the base's packages, building nothing. Refused (it builds
its own, saying why): a lane, a review tree moved off its sha, a lock that differs. Verify refuses a layer whose
base environment is gone, naming the bootstrap that re-decides it.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from dev_lab.dev import dep, reviewenv, venvcurrent
from dev_lab.dev.famtests.visibility import plant_checkout
from dev_lab.dev.scratchtree import scratch
from dev_lab.dev.venvpointer import current

_GIT = shutil.which('git') or 'git'
_PROJECT = '[project]\nname="pkg"\nversion="0"\nrequires-python=">=3.12"\n'


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run([_GIT, *args], cwd=cwd, check=True, capture_output=True, text=True, timeout=60)
    return done.stdout


def _python(env: Path) -> Path:
    return env / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')


def _purelib(env: Path) -> Path:
    code = 'import sysconfig; print(sysconfig.get_path("purelib"))'
    return Path(_git_free_run([str(_python(env)), '-c', code]).strip())


def _git_free_run(argv: list[str]) -> str:
    return subprocess.run(argv, check=True, capture_output=True, text=True, timeout=120).stdout


def _base(tmp_path: Path) -> tuple[Path, Path]:
    """A repo whose source says ``base``, with a published environment installing it editable, plus a base-only pkg."""
    work = plant_checkout(tmp_path, trunk='main').work
    (work / '.gitignore').write_text('.claude/\n.venv\n.venvs/\n', encoding='utf-8')
    (work / 'pyproject.toml').write_text(_PROJECT, encoding='utf-8')
    (work / 'uv.lock').write_text('version = 1\n', encoding='utf-8')
    (work / 'src' / 'pkg').mkdir(parents=True)
    (work / 'src' / 'pkg' / '__init__.py').write_text("WHO = 'base'\n", encoding='utf-8')
    _git(work, 'add', '.')
    _git(work, 'commit', '-q', '-m', 'project')
    env = work / '.venvs' / f'{venvcurrent.lock_digest(work)}-built'
    _git_free_run([sys.executable, '-m', 'venv', '--without-pip', str(env)])
    lib = _purelib(env)
    (lib / '_editable_impl_pkg.pth').write_text(f'{work / "src"}\n', encoding='utf-8')
    (lib / 'reused.py').write_text("WHO = 'reused'\n", encoding='utf-8')
    venvcurrent.publish(work, env, census=list)
    return work, env


def _review(work: Path) -> Path:
    assert scratch(work, 'review', 'HEAD').startswith('made')
    tree = work / '.claude' / 'worktrees' / 'review'
    (tree / 'src' / 'pkg' / '__init__.py').write_text("WHO = 'tree'\n", encoding='utf-8')  # the code under review
    return tree


def test_a_review_tree_layers_on_its_base_and_judges_its_own_code(tmp_path: Path) -> None:
    work, env = _base(tmp_path)
    tree = _review(work)
    assert reviewenv.bootstrap(tree, (), census=list) == 0
    layered = current(tree).resolve()
    assert layered.is_relative_to(tree.resolve()), 'the layer is the tree own environment: every own-env guard holds'
    said = _git_free_run([str(_python(layered)), '-c', 'import pkg, reused; print(pkg.WHO, reused.WHO)']).split()
    assert said == ['tree', 'reused'], "the tree's code is judged; the base's packages are reused"
    assert reviewenv.refusal(tree, layered) is None
    assert not list(_purelib(layered).glob('reused*')), 'nothing of the base was copied'
    assert env.is_dir()


def test_planted_control_a_lane_builds_its_own(tmp_path: Path) -> None:
    work, _env = _base(tmp_path)
    lane = work / '.claude' / 'worktrees' / 'lane'
    _git(work, 'worktree', 'add', '-q', '-b', 'pr/x/lane', str(lane), 'HEAD')
    assert reviewenv.review_base(lane) is None
    assert reviewenv.bootstrap(lane, (), census=list) is None


def test_a_review_tree_moved_off_its_sha_is_mutating_and_builds_its_own(tmp_path: Path) -> None:
    work, _env = _base(tmp_path)
    tree = _review(work)
    _git(tree, 'config', 'user.email', 'a@b.invalid')
    _git(tree, 'config', 'user.name', 'Test')
    _git(tree, 'commit', '-q', '-am', 'moved')
    assert reviewenv.review_base(tree) is None
    assert reviewenv.bootstrap(tree, (), census=list) is None


@pytest.mark.parametrize(
    ('change', 'why'),
    [
        (lambda tree: (tree / 'uv.lock').write_text('version = 2\n', encoding='utf-8'), 'uv.lock differs'),
        (lambda tree: (tree / '.python-version').write_text('3.99\n', encoding='utf-8'), '.python-version differs'),
    ],
)
def test_a_review_tree_whose_lock_or_python_differs_builds_its_own_saying_why(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], change, why: str
) -> None:
    work, _env = _base(tmp_path)
    tree = _review(work)
    change(tree)
    assert reviewenv.bootstrap(tree, (), census=list) is None
    out = capsys.readouterr().out
    assert f'review tree {tree} builds its own environment: ' in out
    assert why in out


def test_extras_the_base_lacks_build_their_own(tmp_path: Path) -> None:
    work, env = _base(tmp_path)
    tree = _review(work)
    assert 'extras the base environment lacks' in reviewenv.differs(work, tree, env, extras=((), ('gpu',)))
    assert reviewenv.differs(work, tree, env, extras=(('gpu',), ('gpu',))) == ''


def test_verify_refuses_a_layer_whose_base_is_gone_naming_the_bootstrap(tmp_path: Path) -> None:
    work, env = _base(tmp_path)
    tree = _review(work)
    assert reviewenv.bootstrap(tree, (), census=list) == 0
    layered = current(tree).resolve()
    shutil.rmtree(env)
    said = reviewenv.refusal(tree, layered) or ''
    assert 'is gone' in said
    assert f'-m dev_lab.dev.dep --bootstrap {tree}' in said


def test_planted_control_an_own_environment_is_never_refused(tmp_path: Path) -> None:
    assert reviewenv.refusal(tmp_path, tmp_path) is None


def test_dep_bootstrap_of_a_layered_review_tree_runs_no_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / 'pyproject.toml').write_text(_PROJECT, encoding='utf-8')
    calls: list[tuple[str, ...]] = []

    def run(argv, **_kwargs: object) -> SimpleNamespace:
        calls.append(tuple(argv))
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    monkeypatch.setattr(reviewenv, 'bootstrap', lambda *_a, **_k: 0)
    assert dep.main(['--bootstrap', str(tmp_path)], cwd=tmp_path, run=run) == 0
    assert not [call for call in calls if 'sync' in call], 'a layered review tree builds nothing'
