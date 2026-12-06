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
``tidy`` for declared issue hygiene, ``hosts retire HOST`` to drop a host card,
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

from dev_lab.dev import forgedeadline, forgegittimeout

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_lab.dev.forgework import Client, PullRequest

__all__ = ['ISSUE_VERBS', 'NOUNS', 'PR_VERBS', 'Door', 'main']


class Door:
    """The door *attr* of ``dev_lab.dev.<module>``, imported only when its verb runs (see the module docstring).

    A plain class: :mod:`dataclasses` alone cost 0.35-0.7 s to import on the measured box.
    """

    __slots__ = ('attr', 'module')

    def __init__(self, module: str, attr: str = 'main') -> None:
        """*module* under ``dev_lab.dev`` and its door *attr*."""
        self.module = module
        self.attr = attr

    def target(self) -> Callable[[list[str]], int]:
        """The door itself, its module imported now."""
        return getattr(import_module(f'dev_lab.dev.{self.module}'), self.attr)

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


NOUNS: Final[dict[str, Callable[[list[str]], int]]] = {
    'admission': Door('forgeadmission'),
    'asks': Door('forgeasks'),
    'auth': Door('forgeauth'),
    'breakglass': Door('forgebreakglass', 'wave_main'),
    'ci': Door('forgeci'),
    'status': Door('forgestatus'),
    'protect': Door('forgeprotect'),
    'publish': Door('forgeoutbox'),
    'records': Door('forgerecords'),
    'run': Door('forgerunshow'),
    'route': Door('forgeroute'),
    'serve': _serve,
    'tick': Door('forgetick'),
    'queue': Door('forgequeue'),
    'task': Door('forgetaskplan', 'task_main'),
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
    'request': Door('forgepublish'),
    'cancel-stuck': Door('forgestuck'),
    'train': Door('forgetrain'),
    'try': Door('forgetry'),
    'watch': Door('forgewatch'),
}


def _ready_refusals(root: Path, client: Client, pull: PullRequest) -> list[str]:
    """The ready door's judgment: a current head (:mod:`prcurrent`) inside its task's scope (TASK-SCOPE)."""
    from dev_lab.dev import forgetaskplan, prcurrent  # noqa: PLC0415 -- a door, imported when its verb runs

    return [*prcurrent.ready_refusals(root, client, pull), *forgetaskplan.scope_refusals(root, client, pull)]


def _drafted(verb: str, argv: list[str]) -> int:
    """``pr ready`` (judged by :func:`_ready_refusals`, gated by the ready walls) and ``pr draft``."""
    from dev_lab.dev import forgedraft, prcurrent  # noqa: PLC0415 -- a door, imported when its verb runs
    from dev_lab.dev.forgegates import ready_walls  # noqa: PLC0415

    if verb == 'ready':
        return forgedraft.main(['ready', *argv], judge=_ready_refusals, gates=ready_walls)
    return forgedraft.main(['draft', *argv], judge=prcurrent.ready_refusals)


#: The ``pr`` verbs owned by a door module of their own; every other ``pr`` verb is the issue/PR door's.
PR_VERBS: dict[str, Callable[[list[str]], int]] = {
    'breakglass': Door('forgebreakglass', 'merge_main'),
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
    if _stopped_behind_lock(argv):  # local and quick: said before the deadline clock starts
        return 1
    code = forgedeadline.bounded(
        lambda: forgegittimeout.bounded(lambda: _walled(list(argv))),
        argv,
        deadline_s=deadline_s,
    )
    if code == 0:
        from dev_lab.dev import metrics  # noqa: PLC0415 -- read once the verb is done, never to start it

        metrics.hand_action(Path.cwd(), argv)
    return code


#: The verbs an environment behind its lock only WARNS: reads, and the host loops that follow their own lock.
_RUN_ON_BEHIND: Final = frozenset({'queue', 'watch', 'ci', 'notices', 'records', 'serve', 'tick'})
_READ_VERBS: Final = frozenset({('pr', 'view'), ('pr', 'list'), ('issue', 'view'), ('issue', 'list')})


def env_behind_lock(args: Sequence[str], cwd: Path) -> tuple[str, bool] | None:
    """ENV-BEHIND-LOCK: this interpreter's git-installed family deps against the uv.lock of *cwd*'s checkout.

    Consumer v1 #1480/#1923: a seat ran ``forge pr create`` from the main checkout's interpreter, older than its
    lane's lock, and old code ran to the deadline unheard. :func:`lockpins.lock_freshness` (verify's check) is
    asked at verb start -- local, no network; the line, and whether the verb stops (a write) or runs on (a read).
    """
    from dev_lab.dev import lockpins  # noqa: PLC0415 -- a verb's door, kept off the light start
    from dev_lab.dev.checkout import git_out  # noqa: PLC0415
    from dev_lab.dev.venvpath import current_os_name, remedy_interpreter  # noqa: PLC0415

    top = (git_out(cwd, 'rev-parse', '--show-toplevel') or '').strip()
    if not top or not (stale := lockpins.lock_freshness(Path(top))):
        return None
    root = Path(top)
    own = remedy_interpreter(root, os_name=current_os_name())
    said = (f'ENV-BEHIND-LOCK: forge {" ".join(args[:2])} would run older code than {root.as_posix()} locks: '
            f'{stale} Or follow the checkout: {own} -m dev_lab.dev.venvfollow --root {root.as_posix()}')  # fmt: skip
    return said, not ((args[:1] and args[0] in _RUN_ON_BEHIND) or tuple(args[:2]) in _READ_VERBS)


def _stopped_behind_lock(args: Sequence[str]) -> bool:
    """Say :func:`env_behind_lock` at verb start; whether the verb stops there (a write, its wall recorded)."""
    if (behind := env_behind_lock(args, Path.cwd())) is None:
        return False
    from dev_lab.dev import walls  # noqa: PLC0415 -- recorded only when the verb stops

    said, stops = behind
    emit(said if stops else f'{said} (a read: it runs on)', err=True)
    if stops:
        walls.refused_text(Path.cwd(), said, reason=f'forge {" ".join(args[:2])}')
    return stops


def _walled(args: list[str]) -> int:
    """:func:`_route`, a repo declaration every door refuses said as ONE named wall instead of a traceback.

    RETIRED-TABLE (numerics-lab, 2026-12-06): a pyproject keeping a retired ``[tool.lab_commons.<name>]`` table
    crashed ``forge pr view`` raw; whichever door read it, the line names the file and the rename door.
    """
    try:
        return _route(args)
    except RetiredTable as why:
        from dev_lab.dev.checkout import git_out  # noqa: PLC0415 -- only on the wall
        from dev_lab.dev.family import retired_table_wall  # noqa: PLC0415

        root = Path((git_out(Path.cwd(), 'rev-parse', '--show-toplevel') or '').strip() or Path.cwd()).resolve()
        emit(retired_table_wall(why, root), err=True)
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
    return Door('forgeissuepr', 'issue_and_pr')(args)


def _unknown_pr_verb(words: list[str]) -> str | None:
    from dev_lab.dev import _forgecli_args  # noqa: PLC0415 -- the pr verbs' table, read only for a pr verb

    return _forgecli_args.unknown_pr_verb(words)


def _threaded(args: Sequence[str]) -> bool:
    """``issue view N --comments``: the issue WITH its thread is :mod:`forgeissue`'s; the bare view stays here."""
    return args[1:2] == ['view'] and '--comments' in args


__provenance__ = ('original',)
