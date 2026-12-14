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
refused for it says the same. A workflow absent from the forge (not landed yet) is not drift.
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

__all__ = ['ACTIVE', 'MERGE_TICK', 'disabled', 'main', 'rejudge']

#: The workflow the rendered base declares as GitHub's merge tick (``ci_base.toml``).
MERGE_TICK: Final = 'merge-tick.yml'

#: The one workflow state that runs anything (GitHub: ``active``; ``disabled_manually``, ``disabled_inactivity``...).
ACTIVE: Final = 'active'

_ENABLE_DOOR: Final = 'gh workflow enable {name} --repo {owner}/{repo} (a main-session door)'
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


def rejudge(client: Client) -> tuple[bool, str]:
    """Dispatch :data:`MERGE_TICK` on the default branch; whether it is asked (or nothing asks it), and the line said.

    Not GitHub: the serve tick re-judges (Gitea's own merge workflow), so nothing is dispatched. A disabled tick is
    the drift wall, never a silent success.
    """
    if client.backend is not GITHUB:
        return True, 'the serve tick judges it again'
    state = _state(client, MERGE_TICK)
    if state is None:
        return True, f'no {MERGE_TICK} on the forge: the next PR run judges it again'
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


# GitHub's merge tick asked by event, and its disabled state a wall (user ruling 2026-12-14), new here
__provenance__ = ('original',)
