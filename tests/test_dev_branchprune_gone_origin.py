"""A landed local head whose origin copy is already gone is still reclaimed -- and nothing else is.

v1 issue #1 (2026-11-30): ``branchprune delete <branch>`` answered "not on origin (gone already)" and kept the
local branch, and ``git branch -d`` refuses in a checkout whose HEAD is the trunk. Real git; the evidence is what
the clone holds afterwards. PLANTED CONTROLS: a head one commit ahead and a head checked out in a worktree stay,
each named with why.
"""

from __future__ import annotations

from pathlib import Path

from _branch_repos import advance, clone_pair, commit
from _forge_fake import git_out, run_git
from _forge_state import StateForge

from dev_lab.dev._branch_sweep import sweep
from dev_lab.dev.branchdelete import delete
from dev_lab.dev.forge import fetch_origin

_MANIFEST = """[project]
name = "planted"
version = "0"

[tool.dev_lab.branchset]
trunk = "main"
ephemeral = ["pr/*"]

[tool.dev_lab.integrator]
integration = "integrate/main"
"""


def _local(work: Path, branch: str) -> bool:
    return bool(git_out(work, 'branch', '--list', branch))


def _planted(tmp_path: Path) -> tuple[Path, Path]:
    """A clone holding three local heads none of which is on origin: landed, one ahead, landed-but-busy."""
    _, work = clone_pair(tmp_path)
    (work / 'pyproject.toml').write_text(_MANIFEST, encoding='utf-8')
    tip = advance(work, 'integrate/main', 'i.txt', 'i\n')
    run_git(work, 'branch', 'pr/landed', tip)
    run_git(work, 'branch', 'pr/busy', tip)
    run_git(work, 'checkout', '-q', '-b', 'pr/ahead', tip)
    commit(work, 'a.txt', 'a\n')
    run_git(work, 'checkout', '-q', '--detach', 'origin/main')
    tree = tmp_path / 'busy-tree'
    run_git(work, 'worktree', 'add', '-q', str(tree), 'pr/busy')
    return work, tree


def test_delete_reclaims_a_landed_local_head_whose_origin_copy_is_gone(tmp_path: Path) -> None:
    work, tree = _planted(tmp_path)
    said: list[str] = []
    code = delete(
        work,
        ['pr/landed', 'pr/ahead', 'pr/busy'],
        client=StateForge(),
        session='s',
        fetch=fetch_origin,
        say=said.append,
        alarm=lambda _a: None,
    )
    assert not _local(work, 'pr/landed'), said
    assert any('pr/landed' in line and 'deleted' in line and 'integrate/main' in line for line in said), said
    assert _local(work, 'pr/ahead'), 'its commit is on no other ref'
    assert any('pr/ahead' in line and '1 commit(s) not on integrate/main' in line for line in said), said
    assert _local(work, 'pr/busy'), 'checked out in a worktree'
    assert any('pr/busy' in line and tree.name in line for line in said), said
    assert code == 1, 'a kept branch is not a clean delete'


def test_sweep_local_reclaims_it_and_names_every_branch_it_keeps(tmp_path: Path) -> None:
    work, tree = _planted(tmp_path)
    said: list[str] = []
    sweep(work, client=StateForge(), session='s', fetch=fetch_origin, say=said.append, local=True)
    assert not _local(work, 'pr/landed'), said
    assert _local(work, 'pr/ahead'), said
    assert any('pr/ahead' in line and 'kept' in line for line in said), said
    assert _local(work, 'pr/busy'), said
    assert any('pr/busy' in line and 'checked out in a worktree' in line for line in said), said
    assert tree.is_dir()
