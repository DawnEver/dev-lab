"""WHICH STRUCTURAL TESTS JUDGE A CHANGE -- the tests a targeted ``verify`` adds by itself.

A targeted run selects only the tests it names, so the architecture and ratchet tests that scan the tree by PATH --
the size alarm, the public surface, the suppression and encoding scans, the supersede provenance, the dev inventory,
the reports shape ratchet -- never ran locally, and every miss cost one forge CI cycle (2026-12-14: #1981, #1982,
#1985, #1986, #1988 all went red on them). Their footprint cannot say so: they read the repo by path, not by import.

:data:`JUDGES` is the ONE declaration of that relation: a judging test and the path globs whose change it judges.
:func:`judging` reads it against the paths changed since the merge base with the integration branch
(``origin/pr/<task>/integration`` when the branch names a task that has one, else the registered integration
branch) plus the uncommitted and untracked ones. ``verify --only`` adds nothing.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Final

from lab_commons.log import emit

from dev_lab.dev.branchlocal import integration_ref
from dev_lab.dev.changeselect import changed_paths, work_since
from dev_lab.dev.checkout import git_out
from dev_lab.dev.rangebase import NoMergeBaseError, range_base

__all__ = ['JUDGES', 'change_of', 'judged_by', 'judging', 'widened']

#: ``pr/<task>/<feature>``: a branch with at least this many slashes names its task.
_TASK_DEPTH: Final = 2

_SRC: Final = ('src/**/*.py',)
_TESTS: Final = ('tests/**/*.py',)

#: A judging test file, and the repo-relative path globs whose change it judges.
JUDGES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ('tests/test_arch_module_size_alarm.py', _SRC),
    ('tests/test_arch_public_surface.py', _SRC),
    ('tests/test_arch_code_placement.py', _SRC),
    ('tests/test_dev_supersede.py', _SRC),
    ('tests/test_arch_the_dev_inventory_lists_every_module.py', ('src/dev_lab/dev/*.py',)),
    ('tests/test_arch_suppressions_are_a_named_set.py', (*_SRC, *_TESTS, 'pyproject.toml')),
    ('tests/test_arch_text_subprocess_declares_encoding.py', (*_SRC, *_TESTS)),
    ('tests/test_dev_logdistil.py', ('src/dev_lab/dev/reports.py', 'src/dev_lab/dev/pytestout.py')),
)


def judged_by(root: Path, changed: list[str]) -> tuple[str, ...]:
    """The declared judging tests present in *root* whose globs meet *changed* (repo-relative POSIX paths)."""
    paths = [PurePosixPath(path) for path in changed]
    return tuple(
        test
        for test, globs in JUDGES
        if (root / test).is_file() and any(path.full_match(glob) for path in paths for glob in globs)
    )


def _base(root: Path) -> str | None:
    """HEAD's range base (:func:`~dev_lab.dev.rangebase.range_base`) against its task's integration branch."""
    branch = git_out(root, 'rev-parse', '--abbrev-ref', 'HEAD') or ''
    task = branch.split('/')[1] if branch.startswith('pr/') and branch.count('/') >= _TASK_DEPTH else ''
    refs = (f'refs/remotes/origin/pr/{task}/integration' if task else None, integration_ref(root))
    ref = next((ref for ref in refs if ref and git_out(root, 'rev-parse', '--verify', '--quiet', ref)), None)
    return range_base(root, ref, 'HEAD') if ref else None


def change_of(root: Path) -> tuple[str, tuple[str, ...]] | None:
    """``(its base, the repo-relative paths)`` of the branch's change, uncommitted work included; ``None``: no base."""
    try:
        base = _base(root)
        if base is None:
            return None
        return base, tuple(work_since(root, base))
    except ValueError, NoMergeBaseError:
        return None


def judging(root: Path, asked: tuple[str, ...]) -> tuple[str, ...]:
    """The judging tests the branch's change reaches that *asked* does not already name."""
    try:
        base = _base(root)
        changed = set(changed_paths(root, ''))
        changed.update(changed_paths(root, base) if base else ())
    except ValueError, NoMergeBaseError:
        return ()
    named = {arg.split('::')[0].replace('\\', '/') for arg in asked}
    return tuple(test for test in judged_by(root, sorted(changed)) if test not in named)


def widened(root: Path, asked: tuple[str, ...]) -> tuple[str, ...]:
    """*asked* with the judging tests of the change prepended, each named on one line (``--only`` skips this)."""
    added = judging(root, asked)
    if added:
        emit(f'verify: + judges your change: {" ".join(added)} (--only runs only what is named)')
    return (*added, *asked)
