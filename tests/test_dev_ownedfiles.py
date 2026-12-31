"""EVERY SOURCE FILE HAS ONE OWNING TASK (dev_lab.dev.ownedfiles; ASSIGN-BY-MODULE, user ruling integrator D178)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from _task_ledger import open_task

from dev_lab.dev import ownedfiles
from dev_lab.dev._walls_text import names_its_door
from dev_lab.dev.ownedfiles import assert_unowned_may_only_fall, unit_of, unowned

_GIT = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> None:
    subprocess.run([_GIT, *args], cwd=root, check=True, capture_output=True)


def _tasks(tmp_path: Path) -> Path:
    tasks = tmp_path / 'ledger'
    open_task(tasks, 'models', extra='modules: ["src/pkg/models", "data/cases/motor"]\n')
    return tasks


def _repo(tmp_path: Path, files: list[str]) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    _git(root, 'init', '-q')
    _git(root, 'config', 'user.email', 't@example.invalid')
    _git(root, 'config', 'user.name', 't')
    for rel in files:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text('x\n', encoding='utf-8')
    _git(root, 'add', '-A')
    _git(root, '-c', 'core.hooksPath=/dev/null', 'commit', '-q', '-m', 'chore: seed')
    return root


def test_a_unit_is_a_source_file_or_a_case_directory() -> None:
    assert unit_of('src/pkg/a.py') == 'src/pkg/a.py'
    assert unit_of('rust/crates/x/src/lib.rs') == 'rust/crates/x/src/lib.rs'
    assert unit_of('data/cases/motor/case.toml') == 'data/cases/motor'
    assert unit_of('docs-src/a.md') is None


def test_unowned_names_each_uncovered_unit_and_spares_a_repo_no_task_claims(tmp_path: Path) -> None:
    """PLANTED CONTROL: covered units pass, uncovered ones are named; a repo with no claimed unit is not judged."""
    tasks = _tasks(tmp_path)
    paths = ['src/pkg/models/a.py', 'src/pkg/cli/b.py', 'data/cases/motor/c.toml', 'data/cases/pump/d.toml']
    assert unowned(tasks, paths) == ['data/cases/pump', 'src/pkg/cli/b.py']
    assert unowned(tasks, ['src/other/x.py']) == []


def test_the_commit_row_refuses_an_added_unowned_file_naming_the_door(tmp_path, monkeypatch, capsys) -> None:
    """PLANTED CONTROL: an added unowned file is refused; an owned one, and an old unowned one, pass."""
    tasks = _tasks(tmp_path)
    root = _repo(tmp_path, ['src/pkg/models/a.py', 'src/pkg/legacy.py'])
    monkeypatch.setattr(ownedfiles.taskledger, 'ledger', lambda: tasks)
    monkeypatch.chdir(root)
    (root / 'src/pkg/models/new.py').write_text('x\n', encoding='utf-8')
    (root / 'src/pkg/legacy.py').write_text('y\n', encoding='utf-8')
    _git(root, 'add', '-A')
    assert ownedfiles.main(['commit']) == 0
    (root / 'src/pkg/cli').mkdir()
    (root / 'src/pkg/cli/b.py').write_text('x\n', encoding='utf-8')
    _git(root, 'add', '-A')
    capsys.readouterr()
    assert ownedfiles.main(['commit']) == 1
    said = capsys.readouterr().out
    assert 'ASSIGN-BY-MODULE' in said
    assert 'src/pkg/cli/b.py' in said
    assert 'legacy' not in said
    assert 'written by this merge' not in said
    assert 'python -m dev_lab.dev.task own <slug> src/pkg/cli/b.py' in said
    _git(root, 'switch', '-q', '-c', 'pr/models/integration')
    assert ownedfiles.main(['commit']) == 1
    assert 'task own models src/pkg/cli/b.py' in capsys.readouterr().out  # the branch names the task


def _sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A task branch merging (uncommitted) a trunk that added the unowned ``src/pkg/cli/b.py``."""
    tasks = _tasks(tmp_path)
    root = _repo(tmp_path, ['src/pkg/models/a.py'])
    _git(root, 'branch', '-M', 'task')
    _git(root, 'switch', '-q', '-c', 'trunk')
    (root / 'src/pkg/cli').mkdir()
    (root / 'src/pkg/cli/b.py').write_text('trunk\n', encoding='utf-8')
    _git(root, 'add', '-A')
    _git(root, '-c', 'core.hooksPath=/dev/null', 'commit', '-q', '-m', 'feat: trunk adds b')
    _git(root, 'switch', '-q', 'task')
    (root / 'src/pkg/models/a.py').write_text('task\n', encoding='utf-8')
    _git(root, 'add', '-A')
    _git(root, '-c', 'core.hooksPath=/dev/null', 'commit', '-q', '-m', 'feat: task edits a')
    _git(root, 'merge', '--no-commit', '--no-ff', 'trunk')
    monkeypatch.setattr(ownedfiles.taskledger, 'ledger', lambda: tasks)
    monkeypatch.chdir(root)
    return root


def test_an_author_is_told_who_answers_for_another_tasks_file_and_is_not_stopped(tmp_path, monkeypatch, capsys) -> None:
    """D274: a hint, no gate. PLANTED CONTROL: the owner's own change, and one on no task's branch, are told nothing."""
    tasks = _tasks(tmp_path)
    root = _repo(tmp_path, ['src/pkg/models/a.py'])
    monkeypatch.setattr(ownedfiles.taskledger, 'ledger', lambda: tasks)
    monkeypatch.chdir(root)
    (root / 'src/pkg/models/a.py').write_text('y\n', encoding='utf-8')
    _git(root, 'add', '-A')
    for branch, told in (('pr/other/integration', True), ('pr/models/integration', False), ('spare', False)):
        _git(root, 'checkout', '-q', '-B', branch)
        assert ownedfiles.main(['commit']) == 0
        said = capsys.readouterr().err
        assert ('of task models' in said and 'dev_lab.dev.mail send' in said) is told, said


def test_a_sync_merge_admits_an_unowned_file_arriving_unchanged_from_its_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PLANTED CONTROL: the trunk's new unowned file is the trunk's; the merge that carries it is not refused."""
    _sync(tmp_path, monkeypatch)
    assert ownedfiles.main(['commit']) == 0


def test_a_merge_whose_resolution_writes_an_unowned_file_is_refused_naming_the_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """PLANTED CONTROL: content no parent holds is the merge's own, so its unowned file is refused with the door."""
    root = _sync(tmp_path, monkeypatch)
    (root / 'src/pkg/cli/b.py').write_text('resolved\n', encoding='utf-8')
    _git(root, 'add', '-A')
    capsys.readouterr()
    assert ownedfiles.main(['commit']) == 1
    said = capsys.readouterr().out
    assert 'src/pkg/cli/b.py' in said
    assert 'written by this merge itself' in said
    assert 'python -m dev_lab.dev.task own ' in said
    assert names_its_door(said), 'the way on stands on its own line, or the refusal is recorded as a wall'


def test_an_unreadable_ledger_passes_the_commit_said(tmp_path, monkeypatch, capsys) -> None:
    root = _repo(tmp_path, ['src/pkg/a.py'])

    def unresolved() -> Path:
        raise ownedfiles.taskledger.LedgerUnresolvedError

    monkeypatch.setattr(ownedfiles.taskledger, 'ledger', unresolved)
    monkeypatch.chdir(root)
    assert ownedfiles.main(['commit']) == 0
    assert 'not judged' in capsys.readouterr().err


def test_the_ratchet_holds_the_pinned_count_and_only_falls(tmp_path: Path) -> None:
    """PLANTED CONTROL: the pinned count passes; one more is named; one fewer asks to lower the pin."""
    tasks = _tasks(tmp_path)
    root = _repo(tmp_path, ['src/pkg/models/a.py', 'src/pkg/legacy.py'])
    assert_unowned_may_only_fall(root=root, tasks=tasks, pinned=1)
    with pytest.raises(AssertionError, match=r'src/pkg/legacy\.py'):
        assert_unowned_may_only_fall(root=root, tasks=tasks, pinned=0)
    with pytest.raises(AssertionError, match='lower the pin to 1'):
        assert_unowned_may_only_fall(root=root, tasks=tasks, pinned=2)
