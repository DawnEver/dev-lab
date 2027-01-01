"""THE TREE STEPS AS TESTS: lint, format, spelling and types of the whole tree, judged where pytest is all that runs.

``verify`` runs them beside pytest (:data:`dev_lab.dev.verifysteps.LINT_STEPS`), and a hosted job runs ``verify``. A
cluster's array runs test ids alone, so a repo judged there was judged by none of them: a types record of 146 errors
stood for 3161 when a seat looked (2026-12-09 to 2027-01-01). Each step is one test of the repo, so a round runs it
once, learns its time and memory and names it red::

    from dev_lab.dev.famtests.treesteps import STEPS, assert_the_tree_step_passes

    @pytest.mark.timeout(1800)
    @pytest.mark.parametrize('step', STEPS)
    def test_the_tree_step_passes(step: str) -> None:
        assert_the_tree_step_passes(ROOT, step)

The types are those of the running platform alone: the other platforms' records are ``verify``'s to judge.
"""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

from dev_lab.dev.harness import child_env
from dev_lab.dev.typecheck import BOUND_S, platform_key
from dev_lab.dev.verifysteps import LINT_STEPS, lint_arguments

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['STEPS', 'TreeStepFailed', 'argv_of', 'assert_the_tree_step_passes']

_TYPES: Final = 'pyright'
#: The steps, by the name ``verify`` gives them. ``cargo lints`` is the cargo part's own.
STEPS: Final = tuple(name for name, _arguments in LINT_STEPS if name != 'cargo lints')
#: How many of a red step's lines its failure carries.
_TAIL: Final = 60


class TreeStepFailed(AssertionError):
    """A step that refuses the tree, or that could not judge it; its own last lines are the message."""


def argv_of(root: Path, step: str) -> list[str]:
    """The command of *step* on *root*: ``verify``'s own, the types for this platform alone."""
    arguments = lint_arguments(root, dict(LINT_STEPS)[step])
    return [sys.executable, '-m', *arguments, *(('--platform', platform_key()) if step == _TYPES else ())]


def assert_the_tree_step_passes(root: Path, step: str) -> None:
    """Run *step* of :data:`STEPS` over *root*; a red raises :class:`TreeStepFailed` with what it said last."""
    argv = argv_of(root, step)
    done = _door.run(
        argv,
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
        timeout=BOUND_S + 60,
        env=child_env({'PYTHONIOENCODING': 'utf-8'}),
    )
    if done.returncode:
        said = '\n'.join((done.stdout or '').strip().splitlines()[-_TAIL:]) or '(it printed nothing)'
        msg = f'{step} exited {done.returncode} on {root}; again: {" ".join(argv)}\n{said}'
        raise TreeStepFailed(msg)
