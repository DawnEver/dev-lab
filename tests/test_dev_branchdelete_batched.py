"""THE ORIGIN DELETER batches: one leased push per batch, a progress line each, a time budget, per-ref refusals.

Measured 2026-12-06: a push per ref ran about a minute each and printed nothing, so a 40-branch run sat 20 silent
minutes. Real git (a bare ``origin`` with many branches, a clone, the real leased ``push --delete``); the evidence is
the number of pushes counted at the door and what ``origin`` holds afterwards. PLANTED CONTROL: a branch moved after
its judgment survives and is named, while the rest of its batch goes.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from _branch_repos import advance, clone_pair
from _forge_fake import git_out, run_git
from _forge_state import StateForge

from dev_lab.dev._branch_sweep import sweep
from dev_lab.dev.branchdelete import delete, push_batch
from dev_lab.dev.forge import fetch_origin

_MANIFEST = """[project]
name = "planted"
version = "0"

[tool.dev_lab.branchset]
trunk = "main"
ephemeral = ["feat/*"]

[tool.dev_lab.integrator]
integration = "integrate/main"
"""


class _Counted:
    """The real batched push, counting each call; *before* runs ahead of the first push (a racing writer)."""

    def __init__(self, before: object = None) -> None:
        self.pushes: list[int] = []
        self.before = before

    def __call__(self, root: Path, leases: Sequence[tuple[str, str]]) -> tuple[str, str]:
        if self.before is not None and not self.pushes:
            self.before()  # type: ignore[operator]
        self.pushes.append(len(leases))
        return push_batch(root, leases)


def _many(tmp_path: Path, count: int) -> tuple[Path, list[str]]:
    _, work = clone_pair(tmp_path)
    (work / 'pyproject.toml').write_text(_MANIFEST, encoding='utf-8')
    tip = advance(work, 'integrate/main', 'i.txt', 'i\n')
    names = [f'feat/b{index:03d}' for index in range(count)]
    run_git(work, 'push', '-q', '--no-verify', 'origin', *(f'{tip}:refs/heads/{name}' for name in names))
    return work, names


def _origin(work: Path) -> set[str]:
    out = git_out(work, 'ls-remote', '--heads', 'origin') or ''
    return {line.split('refs/heads/', 1)[1] for line in out.splitlines()}


def test_120_branches_go_in_three_pushes_with_a_progress_line_each(tmp_path: Path) -> None:
    work, names = _many(tmp_path, 120)
    push, said = _Counted(), []
    code = delete(work, names, client=StateForge(), session='s', fetch=fetch_origin, say=said.append, push=push,
                  alarm=lambda _a: None)  # fmt: skip
    assert code == 0
    assert push.pushes == [50, 50, 20]
    assert not _origin(work) & set(names)
    progress = [line for line in said if line.startswith('deleted ')]
    assert [line.split(' (')[0] for line in progress] == ['deleted 50/120', 'deleted 100/120', 'deleted 120/120']
    assert '(batch 3/3, ' in progress[-1]


def test_a_branch_moved_since_its_judgment_is_skipped_and_named_while_its_batch_goes(tmp_path: Path) -> None:
    work, names = _many(tmp_path, 5)
    moved = advance(work, 'integrate/main', 'j.txt', 'j\n')

    def race() -> None:
        run_git(work, 'push', '-q', '--no-verify', '--force', 'origin', f'{moved}:refs/heads/{names[2]}')

    push, said = _Counted(race), []
    code = delete(work, names, client=StateForge(), session='s', fetch=fetch_origin, say=said.append, push=push,
                  alarm=lambda _a: None)  # fmt: skip
    assert code == 1
    assert push.pushes == [5]
    assert _origin(work) & set(names) == {names[2]}
    failed = [line for line in said if 'the delete failed' in line]
    assert len(failed) == 1
    assert failed[0].startswith(f'{names[2]}: the delete failed: ')
    assert 'stale info' in failed[0], failed[0]


def test_past_the_budget_no_batch_starts_and_the_rest_is_named_with_its_door(tmp_path: Path) -> None:
    work, names = _many(tmp_path, 120)
    ticks = iter(range(0, 10_000, 100))
    push, said = _Counted(), []
    code = delete(work, names, client=StateForge(), session='s', fetch=fetch_origin, say=said.append, push=push,
                  alarm=lambda _a: None, budget_s=150, clock=lambda: next(ticks))  # fmt: skip
    assert code == 1
    assert push.pushes == [50]
    assert len(_origin(work) & set(names)) == 70
    stop = next(line for line in said if 'time budget' in line)
    assert '50/120: 70 left' in stop
    assert 'resume: python -m dev_lab.dev.branchprune delete' in stop


def test_the_sweep_deletes_through_the_same_batched_pushes(tmp_path: Path) -> None:
    work, names = _many(tmp_path, 60)
    push, said = _Counted(), []
    code = sweep(work, client=StateForge(), session='s', fetch=fetch_origin, say=said.append, push=push,
                 alarm=lambda _a: None)  # fmt: skip
    assert code == 0, said
    assert push.pushes == [50, 10]
    assert not _origin(work) & set(names)
    assert any(line.startswith('deleted 60/60 (batch 2/2, ') for line in said)
