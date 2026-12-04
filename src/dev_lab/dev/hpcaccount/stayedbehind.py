"""A DEPLOY THAT LEAVES A DECLARED REPO BEHIND ITS TARGET FAILS: the last word of every fleet deploy line.

Measured 2026-12-03 (ezxmw9): ``deploy-fleet --at-integration`` of dev-lab a78b983a reported success while the
account's ``<root>/repos/dev-lab`` stayed at eaa49481, so its serve kept importing the old code. Nothing after the
deploy compared a checkout with its target, and several steps can leave one unadvanced with only a printed line: the
kit's move skipped while a live tick holds ``<root>/serve/tick.lock`` (its status discarded by the line's ``;``), a
checkout refused for a commit or change of its own, a checkout whose ``origin`` is not the declared url (the fetch
succeeds against a stale remote), or an account still running OLD deploy code that has none of the newer checks.

So the check runs in the WORKSTATION's code, composed into the line the account runs, after its deploy: for each
repo of the layer's ``[deploy] repos`` it compares ``git rev-parse HEAD`` with ``git ls-remote <declared url>
refs/heads/<ref>`` -- the declared url, never a remote-tracking ref -- and a repo not AT that tip, or whose tip cannot
be read, makes the account's deploy fail, naming the repo, its HEAD, the target, why it may have stayed and the door.
"""

from __future__ import annotations

import shlex
from typing import TYPE_CHECKING

from dev_lab.dev.hpcaccount.spec import TICK_LOCK, paths_of_root

if TYPE_CHECKING:
    from collections.abc import Sequence

    from lab_commons.hpc.grants import Grant

__all__ = ['Row', 'left_behind', 'settled']

#: One declared repo as the account holds it: ``(name, its checkout there, declared url, ref)``.
Row = tuple[str, str, str, str]


def _one(user: str, root: str, row: Row) -> str:
    name, where, url, ref = row
    lock = f'{paths_of_root(root).root}/serve/{TICK_LOCK}'
    door = f'python -m dev_lab.dev.hpcaccount deploy-fleet --account {user}'
    why = (
        f'the deploy did not advance it: its [checkouts] line above (refused for a commit or change of its own, '
        f'a failed fetch), its origin $o when that is not {url}, or for the kit the [deploy-fleet] kit line '
        f'({lock} held by a live tick)'
    )
    git = f'git -C {shlex.quote(where)}'
    return (
        f'h=$({git} rev-parse -q --verify HEAD 2>/dev/null); o=$({git} remote get-url origin 2>/dev/null); '
        f't=$(git ls-remote {shlex.quote(url)} {shlex.quote(f"refs/heads/{ref}")} 2>/dev/null | cut -f1); '
        f'if [ -z "$t" ]; then echo "[deploy-fleet] UNVERIFIED -- {name} at {where}: git ls-remote {url} '
        f'refs/heads/{ref} named no tip, so HEAD ${{h:-none}} cannot be judged current; fix the credential or url, '
        f'then rerun {door}"; b=1; '
        f'elif [ "$h" != "$t" ]; then echo "[deploy-fleet] BEHIND -- {name} at {where}: HEAD ${{h:-none}}, '
        f'target {ref} $t. Why: {why}. Door: remove that cause, then rerun {door}"; b=1; '
        f'else echo "[deploy-fleet] {name}: at {ref} $t"; fi'
    )


def left_behind(grant: Grant, root: str, rows: Sequence[Row]) -> str:
    """The shell line exiting non-zero when any of *rows* is not at its declared ref's tip, each named.

    *root* is the account's declared root, whose tick lock is named as a cause.
    """
    checks = [_one(grant.user, root, row) for row in rows]
    return f'( export GIT_TERMINAL_PROMPT=0; b=0; {"; ".join(checks)}; [ "$b" = 0 ] )'


def settled(deployed: str, grant: Grant, root: str, rows: Sequence[Row]) -> str:
    """*deployed*, then :func:`left_behind`: the deploy's own failure stands, a 0 leaving a repo behind becomes 3."""
    if not rows:
        return deployed
    return f'{{ {deployed} ; }} ; rc=$? ; {left_behind(grant, root, rows)} || [ $rc -ne 0 ] || rc=3 ; ( exit $rc )'


__provenance__ = ('original',)
