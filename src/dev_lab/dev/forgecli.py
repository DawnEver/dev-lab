"""``python -m dev_lab.dev.forge <noun> <verb>`` -- the one noun dispatch over the ``forge*`` doors.

``status`` for commit statuses, ``issue claim|status|comments|comments-since|comment-view|view --comments``
for derived issue state and comment reads (a bare ``issue view N`` prints the thread too), ``auth`` for the token,
``protect plan|check|apply`` for the declared branch protection,
``publish`` for the status outbox, ``records`` for
run records, ``run show <sha>`` for what a cluster run published (each round's losses, the final
failing ids), ``run supersede|withdraw --ref <ref>`` to settle or withdraw a ref's claims,
``tick`` for requests and claims, ``queue`` for the read-only status view, ``route <record>``
for failure routing and ``serve`` for the whole harness sequence, ``sync`` / ``integration``
for the branch flow, ``land N...`` (PROPOSED) to land PRs one at a time -- gated, checked, merged, re-checked,
``tidy`` for declared issue hygiene,
``repo bootstrap --at <sha>`` (PROPOSED) for an empty origin's first branches,
``hosts retire HOST`` to drop a host card,
``request <producer> --sha <sha>`` to publish a request,
``pr close-landed [N...]`` to close landed PRs, ``pr close-superseded N... --by <M|sha>``
to close salvaged ones (neither deletes a branch),
``cancel-stuck <sha>`` for the forge's own stuck tasks, ``watch <sha>`` to follow a verdict read-only,
``ci logs|artifact <sha|pr:N|run:ID>`` to read a CI run's job logs and artifacts (read-only),
``notices`` for a session's PR notices, ``asks [--older-than N]`` for the open-asks queue,
``review again <pr>`` to have a PR reviewed again,
``review takeover|plan <sha>`` for a session's advisory review, ``review verdict|override|queue|lenses`` for
the seat first review, ``security release <pr> --why`` for a head's new
security exemptions, ``headgate run --pr <N>`` for a PR head's gate statuses, ``secrets sync --task <task>`` for
a task's key bundle on every declared repo; anything else is the issue/PR door (:mod:`forgeissuepr`). The verbs
live in the sibling modules, which import :mod:`forge`, so :mod:`forge` reaches this module only from its
entry point.

A VERB STARTS IN UNDER A SECOND: each door is a :class:`Door` imported only when its verb runs, so the dispatch
itself imports nothing heavier than the deadline and the retired-verb table. MEASURED 2026-12-05: importing every
door at the top cost 20-60 s before ``argparse`` saw a word (the doors' graph reaches storage, the consent client,
the hook table); that is NO-LAZY-IMPORT's heavy exception, written down here and pinned by
``tests/test_dev_forge_starts_light.py``.
"""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.hpc.declared import RetiredTable
from lab_commons.hpc.retired import refusal
from lab_commons.log import emit

from dev_lab.dev import ephemeralbox, forgedeadline, forgegittimeout
from dev_lab.dev.typedrefusal import TypedRefusal

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from types import ModuleType

    from dev_lab.dev.forgework import Client, PullRequest

__all__ = ['ISSUE_VERBS', 'NOUNS', 'PR_VERBS', 'Door', 'main']


def _main(module: ModuleType) -> Callable[[list[str]], int]:
    return module.main


class Door:
    """The door *pick* takes from ``dev_lab.dev.<module>`` (``main`` by default), imported only when its verb runs.

    A plain class: :mod:`dataclasses` alone cost 0.35-0.7 s to import on the measured box.
    """

    __slots__ = ('module', 'pick')

    def __init__(self, module: str, pick: Callable[[ModuleType], Callable[[list[str]], int]] | None = None) -> None:
        """*module* under ``dev_lab.dev`` and *pick*, which names its door (``main`` when none)."""
        self.module = module
        self.pick = pick or _main

    def target(self) -> Callable[[list[str]], int]:
        """The door itself, its module imported now."""
        return self.pick(import_module(f'dev_lab.dev.{self.module}'))

    def __call__(self, argv: list[str]) -> int:
        """Run the door on *argv*; its exit code."""
        return self.target()(argv)


def _serve(argv: list[str]) -> int:
    from dev_lab.dev import forgeserve, servelock  # noqa: PLC0415 -- a door, imported when its verb runs

    return servelock.locked(argv, forgeserve.main)


def _review(argv: list[str]) -> int:
    """``forge review``'s doors by verb; every other verb is :mod:`~dev_lab.dev.forgetakeover`'s."""
    from dev_lab.dev import forgefirstreview_cli, forgereview_bundle, forgetakeover  # noqa: PLC0415 -- a door

    doors = {'judge': forgereview_bundle.main} | dict.fromkeys(forgefirstreview_cli.VERBS, forgefirstreview_cli.main)
    return doors.get(argv[0] if argv else '', forgetakeover.main)(argv)


def _landing(argv: list[str]) -> int:
    """``forge landing pause|resume|status`` is :mod:`~dev_lab.dev.forgepause`'s; ``board`` the landing board's."""
    from dev_lab.dev import forgelandingboard, forgepause  # noqa: PLC0415 -- a door, imported when its verb runs

    return (forgepause.main if argv and argv[0] in forgepause.VERBS else forgelandingboard.main)(argv)


def _records(argv: list[str]) -> int:
    """``forge records failures`` is :mod:`~dev_lab.dev.forgerecordfailures`'s; every other verb the records'."""
    return Door('forgerecordfailures' if argv[:1] == ['failures'] else 'forgerecords')(argv)


NOUNS: Final[dict[str, Callable[[list[str]], int]]] = {
    'admission': Door('forgeadmission'),
    'asks': Door('forgeasks'),
    'auth': Door('forgeauth'),
    'breakglass': Door('forgebreakglass', lambda module: module.wave_main),
    'ci': Door('forgeci'),
    'status': Door('forgestatus'),
    'protect': Door('forgeprotect'),
    'publish': Door('forgeoutbox'),
    'records': _records,
    'run': Door('forgerunshow'),
    'route': Door('forgeroute'),
    'serve': _serve,
    'tick': Door('forgetick'),
    'queue': Door('forgequeue'),
    'task': Door('forgetaskplan', lambda module: module.task_main),
    'sync': Door('forgesync'),
    'integration': Door('forgeintegration'),
    'land': Door('forgeland'),
    'landing': _landing,
    'merge': Door('forgemergeready'),
    'notices': Door('forgenotice'),
    'review': _review,
    'secrets': Door('forgesecrets'),
    'label': Door('forgelabel'),
    'headgate': Door('forgeheadgate'),
    'security': Door('forgesecurity'),
    'tidy': Door('forgetidy'),
    'hosts': Door('forgehosts'),
    'repo': Door('forgerepo'),
    'request': Door('forgepublish'),
    'cancel-stuck': Door('forgestuck'),
    'train': Door('forgetrain'),
    'try': Door('forgetry'),
    'watch': Door('forgewatch'),
}


def _ready_refusals(root: Path, client: Client, pull: PullRequest) -> list[str]:
    """The ready door's judgment: a declared head (:mod:`prheads`), current, in scope (TASK-SCOPE)."""
    from dev_lab.dev import forgetaskplan, prcurrent, prheads  # noqa: PLC0415 -- a door, imported when its verb runs

    heads = [said] if (said := prheads.head_refusal(root, pull.head)) else []
    return [*heads, *prcurrent.ready_refusals(root, client, pull), *forgetaskplan.scope_refusals(root, client, pull)]


def _drafted(verb: str, argv: list[str]) -> int:
    """``pr ready`` (judged by :func:`_ready_refusals`, gated by the ready walls) and ``pr draft``."""
    from dev_lab.dev import forgedraft, prcurrent  # noqa: PLC0415 -- a door, imported when its verb runs
    from dev_lab.dev.forgegates import ready_walls  # noqa: PLC0415

    if verb == 'ready':
        return forgedraft.main(['ready', *argv], judge=_ready_refusals, gates=ready_walls)
    return forgedraft.main(['draft', *argv], judge=prcurrent.ready_refusals)


#: The ``pr`` verbs owned by a door module of their own; every other ``pr`` verb is the issue/PR door's.
PR_VERBS: dict[str, Callable[[list[str]], int]] = {
    'breakglass': Door('forgebreakglass', lambda module: module.merge_main),
    'close-landed': Door('prlanded'),
    'close-superseded': Door('prsuperseded'),
    'continue': Door('prcontinue'),
    'ready': lambda argv: _drafted('ready', argv),
    'draft': lambda argv: _drafted('draft', argv),
    'hold': lambda argv: Door('forgehold')(['hold', *argv]),
    'release': lambda argv: Door('forgehold')(['release', *argv]),
}

#: The ``issue`` verbs :mod:`forgeissue` owns; every other ``issue`` verb is the issue/PR door's.
ISSUE_VERBS = frozenset({'claim', 'status', 'comments', 'comments-since', 'comment-view'})


def main(argv: Sequence[str], *, deadline_s: float = forgedeadline.DEADLINE_S) -> int:
    """Route *argv* to the door owning its noun; returns that door's exit code, a hand verb's success logged.

    The verb ends within *deadline_s* (:mod:`dev_lab.dev.forgedeadline`), naming the phase it was stopped in.
    """
    if rebuilding := ephemeralbox.refusal(Path.cwd()):  # an ephemeral box mid-rebuild: the ETA, not a half-built env
        emit(rebuilding, err=True)
        return 2
    if behind := env_behind_lock(argv, Path.cwd()):  # local and quick: said before the deadline clock starts
        emit(behind, err=True)
    code = forgedeadline.bounded(
        lambda: forgegittimeout.bounded(lambda: _walled(list(argv))),
        argv,
        deadline_s=deadline_s,
    )
    if code == 0:
        from dev_lab.dev import metrics  # noqa: PLC0415 -- read once the verb is done, never to start it

        metrics.hand_action(Path.cwd(), argv)
    return code


def env_behind_lock(args: Sequence[str], cwd: Path) -> str | None:
    """ENV-BEHIND-LOCK: this interpreter's git-installed family deps against the uv.lock of *cwd*'s checkout.

    Consumer v1 #1480/#1923: a seat ran ``forge pr create`` from the main checkout's interpreter, older than its
    lane's lock, and old code ran to the deadline unheard. :func:`lockpins.lock_freshness` (verify's check) is
    asked at verb start -- local, no network -- and the line is SAID, never a stop: a forge verb talks to the remote
    and runs none of the checkout's code, so a stale or refreshing env never blocks it (user ruling D605).
    """
    from dev_lab.dev import lockpins  # noqa: PLC0415 -- a verb's door, kept off the light start
    from dev_lab.dev.checkout import git_out  # noqa: PLC0415
    from dev_lab.dev.venvpath import current_os_name, remedy_interpreter  # noqa: PLC0415

    top = (git_out(cwd, 'rev-parse', '--show-toplevel') or '').strip()
    try:
        stale = lockpins.lock_freshness(Path(top)) if top else None
    except RetiredTable:  # the verb itself says RETIRED-TABLE as its wall; an advisory line never crashes first
        return None
    if not stale:
        return None
    root = Path(top)
    own = remedy_interpreter(root, os_name=current_os_name())
    return (f'ENV-BEHIND-LOCK: forge {" ".join(args[:2])} runs older code than {root.as_posix()} locks: '
            f'{stale} Or follow the checkout: {own} -m dev_lab.dev.venvfollow --root {root.as_posix()} '
            '(a forge verb runs on: the env blocks only verbs that run the checkout code)')  # fmt: skip


def _rate_limit_refused(args: list[str]) -> int:
    """*args* routed; a forge call that ended on a spent rate limit, from ANY verb, is refused by name with exit 1.

    MEASURED 2026-12-07: ``pr breakglass`` in a batch died with a raw traceback inside ``paused(client)`` on GitHub's
    403 rate limit; the refusal names the reset, the quota left and the door (``retry after HH:MM:SS UTC``).
    """
    from dev_lab.dev.forgefailure import ForgeCallFailed  # noqa: PLC0415 -- kept off the light start

    try:
        return _route(args)
    except ForgeCallFailed as failed:
        if failed.rate is None:
            raise
        emit(f'forge {" ".join(args[:2])}: {failed.rate.refusal()}', err=True)
        return 1


def _walled(args: list[str]) -> int:
    """:func:`_rate_limit_refused`, a repo declaration every door refuses said as ONE named wall, not a traceback.

    RETIRED-TABLE (numerics-lab, 2026-12-06): a pyproject keeping a retired ``[tool.lab_commons.<name>]`` table
    crashed ``forge pr view`` raw; whichever door read it, the line names the file and the rename door.
    UNREADABLE-REMOTE (2026-12-15): ``--repo numerics-lab`` died on a raw ``UnreadableRemote``; it is one line now.
    PLACEMENT-NOT-DECLARED (2026-12-15): ``forge land 202`` in hosts-config died on a raw ``PlacementNotDeclared``;
    every :class:`TypedRefusal` (remote, placement, layout) is now caught once as its own line and door.
    """
    try:
        return _rate_limit_refused(args)
    except RetiredTable as why:
        from dev_lab.dev.checkout import git_out  # noqa: PLC0415 -- only on the wall
        from dev_lab.dev.family import retired_table_wall  # noqa: PLC0415

        root = Path((git_out(Path.cwd(), 'rev-parse', '--show-toplevel') or '').strip() or Path.cwd()).resolve()
        emit(retired_table_wall(why, root), err=True)
        return 2
    except TypedRefusal as why:  # a reader refused a declaration by type: its one line and door, never a traceback
        emit(why.line(f'forge {" ".join(args[:2])}'), err=True)
        return 2


def _route(args: list[str]) -> int:
    unknown = _unknown_pr_verb(args[1:2]) if args[:1] == ['pr'] else None
    if args[:1] and (retired := refusal('forge', args[0]) or unknown):
        emit(retired, err=True)
        return 2
    if args[:1] and args[0] in NOUNS:
        if refused := next(filter(None, (refusal(f'forge {args[0]}', w.split('=', 1)[0]) for w in args[1:])), None):
            emit(refused, err=True)
            return 2
        return NOUNS[args[0]](args[1:])
    if args[:1] == ['pr'] and args[1:2] and args[1] in PR_VERBS:
        return PR_VERBS[args[1]](args[2:])
    if args[:1] == ['issue'] and ((args[1:2] and args[1] in ISSUE_VERBS) or _threaded(args)):
        return Door('forgeissue')(args[1:])
    return Door('forgeissuepr', lambda module: module.issue_and_pr)(args)


def _unknown_pr_verb(words: list[str]) -> str | None:
    from dev_lab.dev import _forgecli_args  # noqa: PLC0415 -- the pr verbs' table, read only for a pr verb

    return _forgecli_args.unknown_pr_verb(words)


def _threaded(args: Sequence[str]) -> bool:
    """``issue view N --comments``: the issue WITH its thread is :mod:`forgeissue`'s; the bare view stays here."""
    return args[1:2] == ['view'] and '--comments' in args


__provenance__ = ('original',)
