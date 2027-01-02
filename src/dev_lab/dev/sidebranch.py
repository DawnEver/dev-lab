"""ONE SIDE BRANCH A TASK, NAMED FOR ITS TOPIC, FOR TWO DAYS: what origin takes beside ``pr/<task>/integration``.

User ruling 2027-01-02 (integrator D304): a task pushes its one integration branch freely. Beside it stands at most ONE
side branch at a time, ``pr/<task>/<topic>``: no number, no staging, no ``-on-<batch>``; no pull request and no round;
for 48 hours. It goes as soon as its commits stand in the task's branch. Origin held over forty branches of other
shapes, each made by hand or by an older hook, and a cleaning by hand held for hours.

The push hook refuses what the rule refuses (:func:`refusal`, :mod:`dev_lab.dev.sessionbranch`); the sweep deletes what
has joined (:func:`joined`, :mod:`dev_lab.dev._branch_sweep`) and the lanes the machine keeps for unfinished work once
theirs has (:func:`sweep_lanes`; :mod:`dev_lab.dev.pushnow`). A branch is deleted only when another holds its every
commit, so nothing is lost.
"""

from __future__ import annotations

import re
import time
import tomllib
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Final, cast

from dev_lab.dev import taskhead
from dev_lab.dev._task_io import GIT
from dev_lab.dev.checkout import git_out
from dev_lab.dev.deletejudge import ORIGIN, Verdict, landed
from dev_lab.dev.family import declared_table
from dev_lab.dev.familymanifest import manifest_text
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.pushnow import LANES

__all__ = ['LIFE_S', 'joined', 'kept', 'refusal', 'sweep_lanes', 'untouched']

#: How long a side branch may stand on origin before a push to it is refused.
LIFE_S: Final = 48 * 3600.0
_HEADS: Final = 'refs/heads/'
#: A name that says when or where a branch was cut, never what it is about.
_NO_TOPIC: Final = re.compile(r'(?:^|-)(?:\d+|staging|v\d+|b\d+)(?:-|$)|(?:^|-)on-|^(?:integration|after|before)-')


def _tip(root: Path, ref: str) -> str:
    return (git_out(root, 'rev-parse', '--verify', '--quiet', ref) or '').strip()


def _holds(root: Path, holder: str, sha: str) -> bool:
    """Whether *holder* holds *sha* with its content (:func:`~dev_lab.dev.deletejudge.landed`), never by a discard."""
    return bool(_tip(root, holder)) and landed(root, sha, (holder,))


def joined(root: Path, name: str) -> tuple[str, str, Verdict] | None:
    """The sweep's verdict on origin's side branch *name* once its task's branch holds its every commit, else ``None``.

    The task's branch stands for the task, so the side branch goes before that one has landed.
    """
    if (task := taskhead.side_task(name)) is None or not (sha := _tip(root, f'{ORIGIN}{name}')):
        return None
    home = taskhead.default_head(task)
    if not _holds(root, f'{ORIGIN}{home}', sha):
        return None
    return 'landed (joined)', '', Verdict(name, sha, container=home)


def _first_seen(root: Path, name: str) -> float | None:
    """When this clone first saw origin's *name*, by the log of its tracking ref; ``None`` when it kept none."""
    log = git_out(root, 'reflog', 'show', '--format=%ct', f'{ORIGIN}{name}', '--')
    stamps = [line for line in (log or '').split() if line.isdigit()]
    return float(stamps[-1]) if stamps else None


def refusal(root: Path, name: str, *, clock: Callable[[], float] = time.time) -> list[str]:
    """Why origin takes no push of side branch *name*: its name, another of its task, its age; ``[]``: it does."""
    if (task := taskhead.side_task(name)) is None:
        return []
    home = taskhead.default_head(task)
    door = taskhead.fold_door(name, home)
    topic = name.rpartition('/')[2]
    rule = 'a task has one side branch on origin, named for its topic, for 48 hours (D304)'
    if _NO_TOPIC.search(topic):
        return [f'{rule}; `{topic}` names a number, a batch or a stage, not a topic\n    {door}']
    listed = (git_out(root, 'for-each-ref', '--format=%(refname)', f'{ORIGIN}pr/{task}/') or '').split()
    others = [one for ref in listed if (one := ref.removeprefix(ORIGIN)) != name and taskhead.side_task(one)]
    if others:
        return [f'{rule}; {others[0]} stands there already\n    {taskhead.fold_door(others[0], home)}, first']
    seen = _first_seen(root, name)
    if seen is not None and clock() - seen > LIFE_S:
        return [f'{rule}; {name} has stood for {(clock() - seen) / 3600:.0f} h\n    {door}']
    return []


def _push_delete(root: Path, ref: str, sha: str) -> str:
    """Delete origin's *ref* if it is still at *sha*, through the network door; ``''``, or why not."""
    from dev_lab.dev.netverb import run_network_verb  # noqa: PLC0415 -- the push hook reads this module, and only asks

    argv = [GIT, 'push', f'--force-with-lease={ref}:{sha}', 'origin', '--delete', ref]
    report = run_network_verb(argv, cwd=root, timeout=300)
    return '' if report.ok else report.remedy


def untouched(root: Path) -> frozenset[str]:
    """The tasks *root* keeps every sweep and policy away from: ``[tool.dev_lab.branchset] untouched_tasks``."""
    text, origin = manifest_text(root)
    table = declared_table(tomllib.loads(text), 'branchset')
    rows: Mapping[str, Any] = cast('Mapping[str, Any]', table) if isinstance(table, dict) else {}
    named: Any = rows.get('untouched_tasks', [])
    if not isinstance(named, list) or not all(isinstance(task, str) and task for task in named):
        msg = f'[tool.dev_lab.branchset] untouched_tasks in {origin} is {named!r}; it must be a list of task names'
        raise ValueError(msg)
    return frozenset(cast('list[str]', named))


def kept(root: Path, names: Iterable[str]) -> frozenset[str]:
    """The branches among *names* of an untouched task, landed or not: a campaign the user keeps as it is."""
    ours = tuple(f'pr/{task}/' for task in untouched(root))
    return frozenset(name for name in names if name.startswith(ours))


def sweep_lanes(
    root: Path, *, say: Callable[[str], None], push: Callable[[Path, str, str], str] = _push_delete
) -> list[str]:
    """Delete origin's every lane (``refs/lanes/<task>/<name>``) whose commits its task's branch or integration holds.

    *push* deletes one ref at a sha it must still have, and answers why it could not. A lane whose commit this clone
    never fetched is left: nothing here can say who holds it.
    """
    policy = load_policy(root)
    gone: list[str] = []
    alone = untouched(root)
    for line in (git_out(root, 'ls-remote', 'origin', f'{LANES}*') or '').splitlines():
        sha, _, ref = line.partition('\t')
        task = ref.removeprefix(LANES).partition('/')[0]
        homes = (taskhead.default_head(task), policy.integration, policy.trunk)
        if task in alone or not any(_holds(root, f'{ORIGIN}{home}', sha) for home in homes):
            continue
        why = push(root, ref, sha)
        say(f'lane {ref}: {f"the delete failed: {why}" if why else "its commits have joined; deleted"}')
        gone += [] if why else [ref]
    return gone


# ORIGINAL: 2027-01-02, over forty branches beside the one a task has
__provenance__ = ('original',)
