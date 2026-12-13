"""MAIN-CHECKOUT-STAYS-ON-INTEGRATION (user ruling D344): a repo's main checkout never leaves its integration branch.

A family repo's MAIN checkout (not a linked worktree) is the box's view of its declared integration branch
(``[tool.dev_lab.integrator] integration``): every session reads it, and :mod:`dev_lab.dev.checkoutfollow`
fast-forwards it. A session that switches it to a feature branch, or commits, merges, rebases or resets on it,
moves the tree under every other session and forks the box's integration from origin's. The work belongs in a task
worktree under :data:`~dev_lab.dev.worktreeplace.WORKTREES_REL`; the main checkout moves only by a fast-forward
(``git pull --ff-only``, ``git merge --ff-only origin/<integration>``).

This is the judge the agent guard's row (:mod:`dev_lab.dev._deny_mainstays_row`) asks through ``python -m
dev_lab.dev.mainstays --admit`` once its pattern matched; the tree is the one the git call runs in
(:func:`dev_lab.dev._hook_admit.git_calls`: a ``cd`` chain, ``-C``, netverb's ``--cwd``). A tree git cannot read, a
linked worktree, or a repo declaring no integration branch is never refused. A shape PROBE
(:data:`dev_lab.dev._hook_admit.ASSUME_WIRED`) judges the shape, never the probing box's checkout, and is admitted.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from dev_lab.dev._hook_admit import ASSUME_WIRED, git_calls
from dev_lab.dev.checkout import git_out
from dev_lab.dev.worktreeplace import WORKTREES_REL

if TYPE_CHECKING:
    from typing import BinaryIO

__all__ = ['JUDGED_VERBS', 'RULE_ID', 'judge', 'main', 'payload_refusal']

RULE_ID: Final = 'MAIN-CHECKOUT-STAYS-ON-INTEGRATION'
#: Verbs that commit on the current branch whenever they run on it.
_COMMITTING: Final = ('commit', 'cherry-pick', 'revert', 'am', 'rebase')
#: Every verb the judge reads; the row's prefilter names exactly these.
JUDGED_VERBS: Final = ('switch', 'checkout', 'merge', 'pull', 'reset', *_COMMITTING)
#: Options of ``switch``/``checkout`` that make or detach a branch: leaving, whatever else is named.
_LEAVING_OPTIONS: Final = frozenset({'-c', '-C', '-b', '-B', '--create', '--force-create', '--detach', '--orphan'})
#: Options that end an in-progress operation rather than write a new commit.
_ENDING: Final = frozenset({'--abort', '--quit', '--skip'})


def _positionals(args: list[str]) -> list[str]:
    """The non-option words of *args* before ``--``."""
    head = args[: args.index('--')] if '--' in args else args
    return [one for one in head if not one.startswith('-')]


def _commit(tree: Path, name: str) -> str | None:
    """The commit *name* resolves to in *tree* (a local or a DWIM ``origin/<name>`` branch); ``None`` for a path."""
    for spelled in (name, f'refs/remotes/origin/{name}'):
        found = git_out(tree, 'rev-parse', '--verify', '--quiet', f'{spelled}^{{commit}}')
        if found:
            return found.strip()
    return None


def _leaves(verb: str, args: list[str], tree: Path, integration: str) -> bool:
    """Whether ``switch``/``checkout`` *args* move the checkout off *integration* (a file restore does not)."""
    if _LEAVING_OPTIONS.intersection(args):
        return True
    names = _positionals(args)
    if not names or names[0] == integration:
        return False
    return verb == 'switch' or _commit(tree, names[0]) is not None


def _moves(verb: str, args: list[str], tree: Path, integration: str, *, on_it: bool) -> str | None:
    """What *verb* would do to the integration branch -- ``'leave it'`` or ``'commit on it'`` -- else ``None``."""
    if verb in {'switch', 'checkout'}:
        return 'leave it' if _leaves(verb, args, tree, integration) else None
    if not on_it or _ENDING.intersection(args) or (verb in {'merge', 'pull'} and '--ff-only' in args):
        return None
    if verb == 'reset':
        head = _commit(tree, 'HEAD')
        moved = {_commit(tree, one) for one in _positionals(args)} - {None, head}
        return 'leave it' if moved else None
    return 'commit on it'


def judge(verb_and_args: list[str], tree: Path) -> str | None:
    """The refusal of one git call (*verb_and_args*) run in *tree*; ``None`` admits."""
    # The checkout and policy readers reach the hook registry (liverun) this module's row sits in: read at call.
    from dev_lab.dev.checkoutfollow import primary  # noqa: PLC0415
    from dev_lab.dev.lanepolicy import load_policy  # noqa: PLC0415

    verb, args = verb_and_args[0], verb_and_args[1:]
    if verb not in JUDGED_VERBS or not tree.is_dir():
        return None
    top = git_out(tree, 'rev-parse', '--show-toplevel')
    if top is None or not primary(root := Path(top.strip())):
        return None
    try:
        integration = load_policy(root).integration
    except OSError:
        return None
    except ValueError:  # no integration declared (IntegrationNotDeclared) or an unreadable manifest
        return None
    branch = (git_out(root, 'symbolic-ref', '--quiet', '--short', 'HEAD') or '').strip()
    harm = _moves(verb, args, root, integration, on_it=branch == integration)
    if harm is None:
        return None
    where = root.resolve().as_posix()
    return (
        f'{RULE_ID}: {where} is the main checkout of a repo whose integration branch is {integration}; '
        f'`git {verb}` here would {harm} (D344). Work in a task worktree: git worktree add -b pr/<task>/<feature> '
        f'{WORKTREES_REL}/<feature> origin/{integration}; this checkout moves only by git pull --ff-only.\n'
        'details: docs-src/dev/refusals.md#main-checkout-stays-on-integration (dev-lab)'
    )


def payload_refusal(payload: object) -> str | None:
    """The refusal of a shell hook *payload* with a git call that would move a main checkout off integration."""
    if not isinstance(payload, dict):
        return None
    fields = cast('dict[str, object]', payload)
    tool_input = fields.get('tool_input')
    if fields.get(ASSUME_WIRED) is True or not isinstance(tool_input, dict):
        return None
    command = str(cast('dict[str, object]', tool_input).get('command', ''))
    cwd = Path(str(fields.get('cwd') or Path.cwd()))
    for call, tree in git_calls(command, cwd):
        reason = judge(call, tree)
        if reason is not None:
            return reason
    return None


def main(argv: list[str] | None = None, *, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> int:
    """``--admit``: judge the hook payload on stdin; exit 1 with the refusal on stdout, else 0."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.mainstays', description=main.__doc__)
    parser.add_argument('--admit', action='store_true', required=True)
    parser.parse_args(argv)
    try:
        reason = payload_refusal(json.loads((stdin or sys.stdin.buffer).read().decode('utf-8')))
    except ValueError:  # not JSON
        return 0
    except OSError:
        return 0
    except RuntimeError:  # git could not be started
        return 0
    if reason is None:
        return 0
    out = stdout or sys.stdout.buffer
    out.write(reason.encode('utf-8') + b'\n')
    out.flush()
    return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
