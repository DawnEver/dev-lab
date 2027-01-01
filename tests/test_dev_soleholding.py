"""A tree that alone holds a locked original is kept, by name and by the sweep, until its reader says otherwise."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from test_dev_worktree_remove import _idle, _run, _tree

from dev_lab.dev import soleholding
from dev_lab.dev._worktree_remove import remove
from dev_lab.dev.famtests.visibility import plant_checkout
from dev_lab.dev.reclaim import _taken
from dev_lab.dev.soleholding import declared_reader, sole_holding

if TYPE_CHECKING:
    from pathlib import Path

_HELD = '"door": "this host holds it: app data upload motor_a",'


def _declare(root: Path, program: str) -> None:
    """*root* declares a reader: a Python program run by this suite's interpreter."""
    ask = json.dumps([sys.executable, '-c', program])
    (root / 'pyproject.toml').write_text(
        f'[tool.dev_lab.worktrees]\nsole_holding = {{ ask = {ask}, names = "this host holds it" }}\n', encoding='utf-8'
    )


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """A main checkout ignoring ``output/``, with one clean linked tree, ``lane``."""
    root = plant_checkout(tmp_path, trunk='main').work
    (root / '.gitignore').write_text('output/\n.claude/\n', encoding='utf-8')
    _run(root, 'add', '.gitignore')
    _run(root, 'commit', '-q', '-m', 'ignore')
    _run(root, 'worktree', 'add', '-q', '-b', 'lane', str(_tree(root, 'lane')))
    return root


@pytest.fixture
def lane(work: Path) -> Path:
    """A clean lane with run output in it."""
    tree = _tree(work, 'lane')
    (tree / 'output').mkdir()
    return tree


def test_a_tree_that_alone_holds_a_file_is_kept_with_the_files_own_door(work: Path, lane: Path) -> None:
    _declare(work, f'print("{{"); print({_HELD!r}); print("other row")')
    ok, line = remove(work, 'lane', census=_idle, quiet_s=0)
    assert not ok
    assert 'the only holder of a file -- 1: ' in line
    assert 'app data upload motor_a' in line
    assert 'other row' not in line
    swept, kind = _taken(work, lane, 'lane')
    assert swept.startswith('kept')
    assert kind == 'the only holder of a file'
    assert lane.is_dir()


@pytest.mark.parametrize('program', ['raise SystemExit("the store did not answer")', 'import time; time.sleep(30)'])
def test_a_reader_that_does_not_answer_keeps_the_tree(
    work: Path,
    lane: Path,
    program: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(soleholding, 'ASK_S', 3.0 if 'sleep' in program else 60.0)
    _declare(work, program)
    said = sole_holding(work, lane)
    assert said.startswith('what only this tree holds is unknown')
    assert 'Door: ' in said


def test_what_holds_nothing_alone_goes_as_before(work: Path, lane: Path) -> None:
    """PLANTED CONTROLS: no reader declared, one that names nothing, and a tree with no output, which is not asked."""
    assert declared_reader(work) is None
    assert sole_holding(work, lane) == ''
    _declare(work, 'print("every row is held")')
    assert sole_holding(work, lane) == ''
    shutil.rmtree(lane / 'output')
    _declare(work, 'raise SystemExit(1)')
    assert sole_holding(work, lane) == ''


def test_the_users_words_still_remove_it(work: Path, lane: Path) -> None:
    _declare(work, f'print({_HELD!r})')
    ok, line = remove(work, 'lane', approved='drop the drawing', census=_idle, quiet_s=0)
    assert ok, line
    assert not lane.exists()


def test_a_reader_without_its_words_is_refused_by_name(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.worktrees]\nsole_holding = { ask = ["a"] }\n')
    with pytest.raises(ValueError, match='needs ask = '):
        declared_reader(tmp_path)


def test_python_is_the_trees_own_interpreter_else_the_main_checkouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main, tree = tmp_path / 'main', tmp_path / 'tree'
    (tree / 'output').mkdir(parents=True)
    main.mkdir()
    (main / 'pyproject.toml').write_text(
        '[tool.dev_lab.worktrees]\nsole_holding = { ask = ["python", "-m", "app"], names = "x" }\n', encoding='utf-8'
    )

    def own(root: Path, *, os_name: str) -> Path:
        assert os_name
        if root == tree:
            raise FileNotFoundError(root)
        return root / 'python'

    ran: list[tuple[list[str], object]] = []
    monkeypatch.setattr(soleholding, 'checkout_interpreter', own)
    monkeypatch.setattr(
        soleholding._door,
        'run',
        lambda argv, **kw: ran.append((argv, kw['cwd'])) or subprocess.CompletedProcess(argv, 0, '', ''),
    )
    assert sole_holding(main, tree) == ''
    assert ran == [([str(main / 'python'), '-m', 'app'], tree)]
