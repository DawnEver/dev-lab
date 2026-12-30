"""GITHOOKS-GIT-FAILED: a git query of the hook runner itself failed, said with its rule, git's words and the door.

The runner asks git what a stage changes; when that query fails (an unfinished merge, a missing object) the stage
would otherwise die on a bare traceback naming no rule (O21). PURE: formats one message.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import subprocess

__all__ = ['git_failed', 'git_timed_out']

#: Exit codes of a git killed by a signal (SIGTERM 143 / -15, SIGKILL 137 / -9): a wall, not git's own refusal.
_KILLED = frozenset({143, -15, 137, -9})


def _shown(cmd: object) -> str:
    argv = [str(word) for word in (cmd if isinstance(cmd, (list, tuple)) else [cmd])]
    return ' '.join(['git', *argv[argv.index('-C') + 2 :]] if '-C' in argv else argv)


def git_timed_out(stage: str, slow: subprocess.TimeoutExpired) -> str:
    """A git read of the runner outran its wall: the read, the wall, and the doors."""
    return (
        f'[githooks] {stage}: GITHOOKS-GIT-FAILED -- `{_shown(slow.cmd)}` outran its {slow.timeout:g}s wall and was '
        f'stopped. The hooks could not read what this {stage} changes (that range is what was being read). '
        f'Door: retry the {stage}; if it recurs, run `python -m dev_lab.dev.repomaint --apply` (a packed store '
        f'and its commit-graph make the walk cheap) and retry.'
    )


def git_failed(stage: str, failed: subprocess.CalledProcessError) -> str:
    """A git query of the runner itself failed (O21): the rule, git's command and its own words, and the door."""
    shown = _shown(failed.cmd)
    if failed.returncode in _KILLED:
        return (
            f'[githooks] {stage}: GITHOOKS-GIT-FAILED -- `{shown}` was killed (exit {failed.returncode}), most often '
            f'by a wall. The hooks could not read what this {stage} changes (that range is what was being read). '
            f'Door: retry the {stage}; if it recurs, run `python -m dev_lab.dev.repomaint --apply` and retry.'
        )
    said = (failed.stderr or '').strip() if isinstance(failed.stderr, str) else ''
    return (
        f'[githooks] {stage}: GITHOOKS-GIT-FAILED -- `{shown}` exited {failed.returncode}'
        f'{": " + said if said else ""}. The hooks could not read what this {stage} changes. '
        f'Door: make that git command succeed in this checkout (`git status` names an unfinished merge, '
        f'cherry-pick or a missing object), then re-run the {stage}.'
    )
