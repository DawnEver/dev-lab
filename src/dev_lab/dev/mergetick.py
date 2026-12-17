"""GITHUB'S MERGE TICK, ASKED BY EVENT: every door that changes a merge decision outside a PR's own run dispatches it.

User ruling 2026-12-14 (option B): the tick is event-driven, never a cron. The merge decision (``forge merge
ready``) is taken at the end of every PR run of ``ci.yml``; what changes it LATER, and how the tick hears of it:

* a status a user or an App posts (``admission``, a ``tests/<part>`` posted by hand): its ``status`` event;
* a status the job token posts: none -- GitHub starts no workflow for it -- so every such producer runs inside the
  PR's own run, before its merge-ready (parts, security, head gates), or re-judges itself (``merge-rejudge``);
* a hold released (``forge pr release``) or the landing resumed (``forge landing resume``): no status at all, so
  each door calls :func:`rejudge` -- a ``workflow_dispatch`` of :data:`MERGE_TICK` on the default branch;
* the nightly ``ci.yml`` run dispatches it too (``mergetick rejudge``): the records prune and a review batch to
  resume are the two needs that are TIME, not an event.

A dispatch is idempotent: the tick judges every open PR again, a decision unchanged posts nothing
(:func:`dev_lab.dev.forgemergeready._decide`), and a merge is asked at the judged head only and never of a PR the
forge already holds merged (:func:`dev_lab.dev.forgemergeready._merged`).

DRIFT IS A WALL (:func:`disabled`): a declared workflow disabled on the forge runs nothing and says nothing -- the
merge tick sat ``disabled_manually`` from 2026-11-07 while every door still said "the merge tick judges it again".
``python -m dev_lab.dev.mergetick check`` names each such workflow and its door (``gh workflow enable``); a dispatch
refused for it says the same. A workflow absent from the forge (not landed yet) is not drift for ``check``.

A MISSING TICK IS A WALL TOO (:func:`rejudge`): where the family binds ``merge`` to ``ci`` the render places the tick
in every GitHub adopter, so a forge that holds none is an adopter that never landed its render -- a release there
dispatched nothing and still said "the next PR run judges it", and the released PR sat. The refusal names the repo
and the door (render and land the tick). Where ``merge`` is bound elsewhere no tick is rendered and its executor
re-judges; off GitHub, Gitea's rendered ``merge.yml`` re-judges on its own schedule.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, Final

from lab_commons.log import emit

from dev_lab.dev.ciworkflows import workflows
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgework import GITHUB, Client
from dev_lab.dev.roles import CI, MERGE, Roles, Unbound, roles_of

__all__ = ['ACTIVE', 'MERGE_TICK', 'disabled', 'main', 'rejudge']

#: The workflow the rendered base declares as GitHub's merge tick (``ci_base.toml``).
MERGE_TICK: Final = 'merge-tick.yml'

#: The one workflow state that runs anything (GitHub: ``active``; ``disabled_manually``, ``disabled_inactivity``...).
ACTIVE: Final = 'active'

_ENABLE_DOOR: Final = 'gh workflow enable {name} --repo {owner}/{repo} (a main-session door)'
_RENDER_DOOR: Final = (
    'in {owner}/{repo} run `python -m dev_lab.dev.ciworkflows render` and land the rendered '
    f'.github/workflows/{MERGE_TICK}'
)
_NOT_FOUND: Final = 404


def _state(client: Client, name: str) -> str | None:
    """Workflow *name*'s state on the forge; ``None`` when the forge holds no such workflow."""
    try:
        answer: Any = client.call('GET', f'{client.repo}/actions/workflows/{name}')
    except ForgeCallFailed as failed:
        if failed.final == _NOT_FOUND:
            return None
        raise
    return str(answer.get('state', ''))


def _wall(client: Client, name: str, state: str) -> str:
    door = _ENABLE_DOOR.format(name=name, owner=client.forge.owner, repo=client.forge.repo)
    return f'{name} is {state} on the forge: nothing runs it, nothing says so -- door: {door}'


def disabled(client: Client, names: Iterable[str]) -> list[str]:
    """One wall per workflow of *names* the forge holds in a state other than :data:`ACTIVE`."""
    return [
        _wall(client, name, state) for name in sorted(names) if (state := _state(client, name)) not in {None, ACTIVE}
    ]


def _missing(client: Client, roles: Roles | None) -> tuple[bool, str]:
    """No :data:`MERGE_TICK` on the forge: a wall where ``merge`` is on ``ci`` (the render places it), else nothing."""
    where = f'{client.forge.owner}/{client.forge.repo}'
    try:
        executor = (roles or roles_of(client.forge)).of(MERGE)
    except Unbound as unbound:
        return False, f'no {MERGE_TICK} on the forge and the merge role unreadable: {" ".join(str(unbound).split())}'
    if executor.kind != CI:
        return True, f'merge is bound to {executor} for {where}: no tick to dispatch, its executor judges it again'
    door = _RENDER_DOOR.format(owner=client.forge.owner, repo=client.forge.repo)
    return False, f'no {MERGE_TICK} on the forge for {where}: nothing re-judges it until a PR run -- door: {door}'


def rejudge(client: Client, *, roles: Roles | None = None) -> tuple[bool, str]:
    """Dispatch :data:`MERGE_TICK` on the default branch; whether it is asked (or nothing needs asking), and the line.

    Not GitHub: Gitea's rendered ``merge.yml`` re-judges on its schedule, so nothing is dispatched. A disabled tick is
    the drift wall, and a tick missing where *roles* (default: the family's) binds ``merge`` to ``ci`` the adoption
    wall -- never a silent success.
    """
    if client.backend is not GITHUB:
        return True, "Gitea's merge.yml judges it again on its schedule"
    state = _state(client, MERGE_TICK)
    if state is None:
        return _missing(client, roles)
    if state != ACTIVE:
        return False, _wall(client, MERGE_TICK, state)
    branch = str(client.call('GET', client.repo)['default_branch'])
    client.call('POST', f'{client.repo}/actions/workflows/{MERGE_TICK}/dispatches', {'ref': branch})
    return True, f'{MERGE_TICK} dispatched on {branch}: the merge tick judges it again'


def main(argv: Sequence[str] | None = None, *, client: Client | None = None) -> int:
    """``check`` (every declared workflow active) | ``rejudge`` (dispatch the tick); exit 1 on a wall."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.mergetick', description=__doc__.splitlines()[0])
    parser.add_argument('verb', choices=('check', 'rejudge'))
    parser.add_argument('--root', type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    try:
        client = client or client_for(args.root)
        if args.verb == 'check':
            walls = disabled(client, workflows(args.root)) if client.backend is GITHUB else []
            for wall in walls:
                emit(f'[mergetick] {wall}')
            return 1 if walls else 0
        asked, said = rejudge(client)
    except (ForgeCallFailed, LookupError, OSError) as refused:
        emit(
            f'[mergetick] {args.verb} refused by the forge: {" ".join(str(refused).split())} -- fix the cause and rerun'
        )
        return 1
    emit(f'[mergetick] {said}')
    return 0 if asked else 1


if __name__ == '__main__':
    raise SystemExit(main())


# GitHub's merge tick asked by event, its disabled state a wall (user ruling 2026-12-14) and a missing one, new here
__provenance__ = ('original',)
