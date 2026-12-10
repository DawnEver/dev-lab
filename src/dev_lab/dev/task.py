"""THE TASK DOOR: the one writer of the machine's task ledger (user rulings 2026-11-23; rem's task CLI is retired).

``python -m dev_lab.dev.task <verb>`` -- ``help`` prints the verbs (:data:`VERBS`). The ledger is
:func:`dev_lab.dev.taskledger.ledger`, ``<machine home>/repos/tasks``, a git clone; EVERY write commits there (local
only; publishing the clone is ``git -C <ledger> push``). A task is ``<ledger>/<slug>/{TASK.md,JOURNAL.md}`` and its
identity the forge issue labeled ``task:<slug>`` in the clone's origin. The task a checkout works on is its branch's,
``pr/<slug>/<feature>`` (``--task <slug>`` names another). The journal grammar is :mod:`dev_lab.dev.taskjournal`;
opening and closing spend the user's authority (:mod:`dev_lab.dev.taskauthority`). Writing the ledger any other way
is refused by ``LEDGER-WRITES-THROUGH-ITS-DOOR`` (:mod:`dev_lab.dev.ledgerguard`).

THE STABLE PYTHON API (other tools rely on exactly these):

* :func:`ledger` -- the ledger directory (re-exported from :mod:`dev_lab.dev.taskledger`);
* :func:`current` ``(cwd) -> str | None`` -- the slug of the OPEN task *cwd*'s branch names (a tolerant read, so a
  journal holding a union-merge duplicate still resolves and its ``amend`` can run);
* :func:`read` ``(slug) -> Record | None`` -- the open task *slug* (:class:`~dev_lab.dev.taskjournal.Record`), its
  journal read STRICTLY (a duplicated id raises :class:`~dev_lab.dev.taskjournal.RepeatedId` naming its door);
* :func:`append` ``(slug, verb, text, *, item=None) -> str`` -- append ONE journal line and commit; *verb* is one of
  :data:`JOURNAL_VERBS` (``close-item`` takes *item*, the ``O<n>`` number); the line written is returned. A decision
  of a task declaring ``deciders`` is refused from any other seat (TASK-DECIDER-DECLARED, :mod:`taskauthority`);
* :func:`decide` -- a decision with its DATA (``--supersedes``, ``--standing``) and, with ``--broadcast``, the
  regenerated standing-orders body of the task's broadcast issue in the same step (:mod:`._task_broadcast`); with
  ``--reason "<the user's words>"`` it is a USER RULING when this session's transcript shows the user typed them
  (:func:`ratify` marks a row already journaled, against a named session);
* :func:`rulings` ``(slug, words) -> str`` -- the decisions on a topic, the live one first, a superseded one marked.

A question awaiting the user's ruling is ONE journal record ``Q<n>`` (PROPOSED): ``ask``, ``asks``, ``present``,
``withdraw`` and ``decide --answers`` are :mod:`dev_lab.dev.taskasks`.

Every refusal is a :class:`TaskRefused` (or a ``LookupError`` from the ledger resolver) naming its cause and door.
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import re
import shutil
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, NoReturn

from lab_commons.log import emit
from lab_commons.quantity import QuantityRefused, parse

from dev_lab.dev import (
    hoststrength,
    native_session,
    openfix,
    taskauthority,
    taskbatch,
    taskjournal,
    taskmodules,
    taskpublish,
)
from dev_lab.dev._task_distill import undistilled, undistilled_door
from dev_lab.dev._task_io import (
    Branches,
    Forge,
    ForgeIssues,
    TaskRefused,
    checkout_branches,
    commit,
    dry_run,
    git,
    locked,
    today,
)
from dev_lab.dev._task_journal import JOURNAL_VERBS, amend, append, decide, ratify, rebroadcast, rulings
from dev_lab.dev._task_read import bound, listing, shown
from dev_lab.dev._task_record import (
    ARCHIVE,
    append_line,
    check_seat,
    check_text,
    one_line,
    open_record,
    slug_of,
    task_head,
)
from dev_lab.dev.lazymodule import lazy
from dev_lab.dev.taskledger import ledger
from dev_lab.dev.taskmigrate import migrate

# The verbs that reach the forge (issue broadcast, claim's checkout follow) or ask the user load on first use: a
# verb that never touches them never imports the forge or consent clients (VERBS-IN-SECONDS budget).
_task_broadcast = lazy('dev_lab.dev._task_broadcast')
taskasks = lazy('dev_lab.dev.taskasks')
taskbacklog = lazy('dev_lab.dev.taskbacklog')
_task_ready = lazy('dev_lab.dev._task_ready')
taskclaim = lazy('dev_lab.dev.taskclaim')

__all__ = [
    'VERBS',
    'close',
    'ledger',
    'main',
    'open_task',
]

#: ``open <slug> <goal>`` and ``request open|close <slug>`` both need at least two words.
_SLUG_AND_GOAL: Final = 2
#: ``withdraw <slug>:Q<n> <why>`` needs the question and at least one word of why.
_REF_AND_WHY: Final = 2
#: Every verb: ``(verb, who, arguments, what it does)``; ``help`` prints it.
VERBS: Final = (
    (
        'open',
        'user',
        '<slug> "<goal>" [--seat <seat>]',
        "open a task and its task:<slug> issue (spends the user's /task open grant)",
    ),
    ('seat', 'user', '<slug> <seat>', "change the task's seat (spends the user's /task seat grant)"),
    (
        'close',
        'user',
        '<slug> ["<reason>"] [--journal-only D<n>,...]',
        'refused while a pr/<slug>/* head is unmerged; close its issue, archive, commit, prune its merged heads',
    ),
    (
        'start',
        'agent',
        '[--take | --source-only] <slug>/<feature>',
        'claim pr/<slug>/<feature>: a new ref, a worktree, a draft PR; no slug: refused listing the module tasks',
    ),
    (
        'request',
        'agent',
        (
            'open <slug> "<goal>" [--seat <seat>] | close <slug>... | seat <slug> <seat> | modules <slug> <module>... '
            '| allocate <slug> <host> <what> | batch <file.toml>'
        ),
        (
            'ask the user: ONE `approve <code>` grants every item '
            '(hooks off: `! python -m dev_lab.dev.taskauthority approve <code>`)'
        ),
    ),
    (
        'modules',
        'agent',
        '<slug> <module path>...',
        "set the task's TASK.md modules (D506) under the user's `modules` grant; a module another task claims refuses",
    ),
    (
        'allocate',
        'agent',
        '<slug> <host> <account|software>',
        (
            "add host:what to the task's TASK.md allocations under the user's `allocate` grant; hosts-config must "
            'record the reach (CONFIG-IS-ACCESS-TASK-IS-ALLOCATION)'
        ),
    ),
    ('apply', 'agent', '<code>', 'apply an approved request: every item checked first, then each in order'),
    ('log', 'branch', '"<progress>"', 'a progress line'),
    (
        'decide',
        'branch',
        (
            '"<decision>" [--reason "<the user words>"] [--supersedes D<n>[:<item>|:<slug>:Q<n>]]... [--standing] '
            '[--broadcast [--replace-hand-edit]] [--answers <slug>:Q<n>]...'
        ),
        (
            "a decision, numbered D<n>; --reason marks it the user's ruling when the session transcript shows the "
            'user typed those words; --broadcast also regenerates the broadcast issue body and comments there; '
            '--answers closes each question as ruled by it, a user ruling only (PROPOSED)'
        ),
    ),
    (
        'ratify',
        'branch',
        'D<n> [--reason "<the user words>"] [--session <id>]',
        "mark D<n> the user's ruling when that session's transcript (default this one) shows the user typed its words",
    ),
    (
        'rulings',
        'agent',
        '[<topic words>...] [--live-only] [--broadcast]',
        'the decisions on a topic, live first, superseded marked; --broadcast regenerates the body from the journal',
    ),
    (
        'ask',
        'agent',
        (
            '"<question>" --option "<a>" [--option "<b>"]... --recommend <letter> [--blocks <#pr|#issue|row>]... '
            '[--frozen <path>]... [--why "<one line>"]'
        ),
        "a question awaiting the user's ruling, numbered Q<n> (state asked); one tap answers it (PROPOSED)",
    ),
    (
        'asks',
        'agent',
        '[--older <age>] [<slug>]',
        'every open question of the ledger, oldest first: age, state, recommendation, what it blocks (PROPOSED)',
    ),
    (
        'present',
        'agent',
        '',
        'every asked question as ONE numbered batch for the user, each marked presented (PROPOSED)',
    ),
    (
        'withdraw',
        'agent',
        '<slug>:Q<n> "<why>"',
        'withdraw a question: a duplicate, moot, or answered by the D<n> it names (PROPOSED)',
    ),
    ('open-item', 'branch', '"<text>"', 'an open item, numbered O<n>'),
    ('close-item', 'branch', 'O<n> ["<how>"]', 'close an open item'),
    ('handoff', 'branch', '"<text>"', 'what the next session picks up'),
    ('amend', 'branch', '--line <n> "<line>" --reason "<why>"', 'correct a wrong line; renumber a repeated id'),
    (
        'backlog',
        'agent',
        (
            '[add "<title>" --source <#issue|D<n>> --estimate <n>d | done B<n> | reopen B<n> --reason "<why>" '
            '| claim B<n> --seat <seat> | assign B<n> --seat <seat> '
            '| --check | --migrate-claims [--dry-run]] [--module <path>]'
        ),
        (
            "the task's work queue; claim: the integrator re-keys one claimed row to a known seat (D164); "
            'assign (PROPOSED): the integrator directs one open row to a seat, served first by its next; '
            '--check names every open task under a week; --migrate-claims moves pre-D164 '
            "session-keyed claims to their seat; --module: the task carrying a row's owner"
        ),
    ),
    (
        'next',
        'agent',
        '[--module <path>] [--seat <seat>] [--defer B<n>]... [--reason "<why>"]',
        (
            "this seat's claimed item (any of its sessions'), else the first open one it may take, claimed; "
            '--task X serves only X, in its own order (PROPOSED); '
            '--defer skips items '
            'this session cannot take, journaled with --reason, while the item is unchanged (PROPOSED)'
        ),
    ),
    ('status', 'agent', '[<slug>]', 'the task in <= 2 KB'),
    ('list', 'agent', '', 'every open task: slug, open items, decisions, goal'),
    ('show', 'agent', '[<slug>]', 'TASK.md and the whole journal (an archived task too)'),
    ('migrate', 'owner', '<checkout>... [--dry-run]', 'the one-time move of retired stores; open tasks get issues'),
)


def open_task(
    slug: str, goal: str, *, seat: str = '', modules: Sequence[str] = (), forge: Forge | None = None,
    date: str | None = None, dry_run: bool = False,
) -> Path:  # fmt: skip
    """Open task *slug*: spend the user's grant, open its issue, write TASK.md and the opened line, commit.

    *seat*, when given, is the TASK.md ``seat:`` field and *modules* its ``modules:`` (:mod:`dev_lab.dev.taskbatch`).
    *dry_run* checks the slug, the goal, the seat, the modules and the grant, and reaches neither the forge nor the
    ledger.
    """
    root, day = ledger(), date or today()
    slug_of(slug)
    check_text(goal, 'the task goal')
    if seat:
        check_seat(seat)
    if modules:
        taskmodules.check_modules(root, slug, modules)
    with locked(root):
        if (root / slug).exists():
            msg = f'task {slug} exists in the ledger {root.as_posix()}; a closed one is under {ARCHIVE}/'
            raise TaskRefused(msg)
        if dry_run:
            taskauthority.consume(root, 'open', slug, dry_run=True)
            return root / slug
        identity = forge or ForgeIssues(root)  # the forge is reached BEFORE the grant is spent
        authority = taskauthority.consume(root, 'open', slug)
        issue = identity.open(slug, goal)
        (root / slug).mkdir()
        field = taskbatch.modules_field(modules) if modules else ''
        head = task_head(slug, goal, authority, issue, day, seat=seat, modules=field)
        (root / slug / 'TASK.md').write_text(head, encoding='utf-8')
        found = open_record(root, slug)
        append_line(found, 'opened', f'{goal} (authority {authority})', day)
        commit(root, f'chore(tasks): open {slug}', slug)
    return root / slug


def close(
    slug: str, reason: str = '', *, cwd: Path, journal_only: Sequence[int] = (), forge: Forge | None = None,
    date: str | None = None, branches: Branches | None = None, say: Callable[[str], None] = emit, dry_run: bool = False,
) -> Path:  # fmt: skip
    """Close task *slug*: EVERYTHING is validated before the first write, then archive it, commit, prune its branches.

    An unmerged ``pr/<slug>/*`` head (local or on origin) refuses the close, each named with its doors (user ruling
    2026-11-24); once closed, every merged head is deleted through LOSSLESS-DELETE, each deletion *say*-ed.
    *dry_run* runs every check (the grant included) and returns the archive path, writing and pruning nothing.
    """
    root, day = ledger(), date or today()
    with locked(root):
        found = open_record(root, slug)
        if found.open_items:
            msg = f'{", ".join(f"O{i.n}" for i in found.open_items)} still open: close or carry each item first'
            raise TaskRefused(msg)
        heads = branches or checkout_branches(cwd)
        if unmerged := heads.unmerged(slug):
            from dev_lab.dev.branchdelete import DOOR, TASK_HEAD_DOORS  # noqa: PLC0415

            listed = '\n'.join(f'  {line}' for line in unmerged)
            msg = f'{len(unmerged)} pr/{slug}/* branch(es) not merged:\n{listed}\n{TASK_HEAD_DOORS.format(door=DOOR)}'
            raise TaskRefused(msg)
        if missing := undistilled(cwd, slug, (n for n, _, _ in found.journal.decisions), journal_only):
            raise TaskRefused(undistilled_door(slug, missing))
        kept = (
            f' (kept in the journal only: {", ".join(f"D{n}" for n in sorted(journal_only))})' if journal_only else ''
        )
        line = one_line(f'{reason or "closed by the user"}{kept}', 'the close reason')
        rel = f'{ARCHIVE}/{day}/{slug}'
        if (root / rel).exists():
            msg = f'{(root / rel).as_posix()} exists: the task stays open'
            raise TaskRefused(msg)
        if dry_run:
            taskauthority.consume(root, 'close', slug, dry_run=True)
            return root / rel
        issue = found.fields.get('issue', '')
        identity = (forge or ForgeIssues(root)) if issue else None
        authority = taskauthority.consume(root, 'close', slug)
        if identity is not None:
            identity.close(issue)
        append_line(found, 'closed', f'{line} (authority {authority})', day)
        head = found.dir / 'TASK.md'
        head.write_text(re.sub(r'(?m)^status: .*$', 'status: closed', head.read_text(encoding='utf-8')), 'utf-8')
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        if git(root, 'mv', slug, rel)[0] != 0:
            shutil.move(found.dir, root / rel)
        commit(root, f'chore(tasks): close {slug}', slug, rel)
    for line in heads.prune(slug):
        say(line)
    return root / rel


def _usage(verb: str) -> TaskRefused:
    args = next(a for v, _, a, _ in VERBS if v == verb)
    return TaskRefused(f'usage: python -m dev_lab.dev.task {verb} {args}')


def _help() -> str:
    width = max(len(f'{v} {a}'.strip()) for v, _, a, _ in VERBS)
    rows = [f'  {f"{v} {a}".strip():<{width}}  [{who}] {does}' for v, who, a, does in VERBS]
    head = (
        'python -m dev_lab.dev.task <verb> [--dry-run: a writing verb validates and writes nothing] -- branch: the '
        'task pr/<slug>/<feature> names'
    )
    return '\n'.join([head, *rows])


def _dry(said: str, *, dry: bool) -> str:
    """*said*, marked as a dry run when nothing was written."""
    return f'[task] dry-run, nothing written:\n{said}' if dry else said


def _run(args: argparse.Namespace, cwd: Path) -> str:  # noqa: C901, PLR0911, PLR0912 -- one branch per verb
    verb, words, dry = args.verb, args.words, args.dry_run
    if verb == 'decide':
        slug = bound(cwd, args.task)
        if args.broadcast and dry:
            _task_broadcast.role_of(open_record(ledger(), slug))
        sent = _task_broadcast.ForgeBroadcast(cwd) if args.broadcast and not dry else None
        line = decide(slug, ' '.join(words), supersedes=args.supersedes or (), standing=args.standing,
                      broadcast=sent, replace_hand_edit=args.replace_hand_edit, dry_run=dry,
                      reason=args.reason or '', answers=args.answers or ())  # fmt: skip
        return _dry(line, dry=dry)
    if verb in {'ratify', 'rulings'}:
        return _ruling_verbs(args, cwd)
    if verb in {'ask', 'asks', 'present', 'withdraw'}:
        return _ask_verbs(args, cwd)
    if verb in JOURNAL_VERBS:
        slug = bound(cwd, args.task)
        if verb == 'close-item':
            if not words or not re.fullmatch(r'O?\d+', words[0]):
                raise _usage(verb)
            line = append(slug, verb, ' '.join(words[1:]) or 'done', item=int(words[0].lstrip('O')), dry_run=dry)
            return _dry(line, dry=dry)
        return _dry(append(slug, verb, ' '.join(words), dry_run=dry), dry=dry)
    if verb == 'amend':
        if args.line is None or len(words) != 1 or not args.reason:
            raise _usage(verb)
        return _dry(amend(bound(cwd, args.task), args.line, words[0], reason=args.reason, dry_run=dry), dry=dry)
    if verb == 'open':
        if len(words) < _SLUG_AND_GOAL:
            raise _usage(verb)
        where = open_task(words[0], ' '.join(words[1:]), seat=args.seat or '', dry_run=dry)
        if dry:
            return _dry(f'[task] would open {words[0]} at {where.as_posix()} (the grant is live)', dry=dry)
        return f'[task] opened {words[0]} at {where.as_posix()}; work on it on a branch pr/{words[0]}/<feature>'
    if verb == 'close':
        if not words:
            raise _usage(verb)
        only = [int(n.strip().lstrip('D')) for n in (args.journal_only or '').split(',') if n.strip()]
        where = close(words[0], ' '.join(words[1:]), cwd=cwd, journal_only=only, dry_run=dry)
        if dry:
            return _dry(f'[task] would close {words[0]} and archive it to {where.as_posix()}', dry=dry)
        return f'[task] closed {words[0]}; archived to {where.as_posix()}'
    if verb in {'request', 'apply', 'seat', 'modules', 'allocate'}:
        try:
            return _dry(taskbatch.run(verb, words, cwd=cwd, seat=args.seat or '', dry_run=dry), dry=dry)
        except taskbatch.UsageError:
            raise _usage(verb) from None
    if verb == 'start':
        if len(words) != 1:
            raise _usage(verb)
        if '/' not in words[0]:
            raise TaskRefused(taskmodules.unnamed(ledger(), words[0]))
        return _dry(taskclaim.claim(cwd, words[0], take=args.take, dry_run=dry, source_only=args.source_only), dry=dry)
    if verb in {'backlog', 'next'}:
        return _backlog(args, cwd)
    if verb == 'list':
        return listing()
    if verb in {'status', 'show'}:
        return shown(verb, slug_of(words[0]) if words else bound(cwd, args.task))
    if verb == 'migrate':
        if not words:
            raise _usage(verb)
        return migrate(*map(Path, words), dry_run=args.dry_run)
    return _help()


def _ruling_verbs(args: argparse.Namespace, cwd: Path) -> str:
    """``ratify`` and ``rulings``: the verbs that read or ratify the task journal's rulings."""
    verb, words, dry = args.verb, args.words, args.dry_run
    if verb == 'ratify':
        if len(words) != 1 or not re.fullmatch(r'D?\d+', words[0]):
            raise _usage(verb)
        number = int(words[0].lstrip('D'))
        return _dry(ratify(bound(cwd, args.task), number, reason=args.reason or '', session=args.session,
                           dry_run=dry), dry=dry)  # fmt: skip
    slug = bound(cwd, args.task)
    if args.broadcast and dry:
        role = _task_broadcast.role_of(open_record(ledger(), slug))
        return _dry(f'[task] would regenerate the {role} issue from the {slug} journal', dry=dry)
    if args.broadcast:
        return rebroadcast(slug, broadcast=_task_broadcast.ForgeBroadcast(cwd))
    return rulings(slug, words, live_only=args.live_only)


def _ask_verbs(args: argparse.Namespace, cwd: Path) -> str:
    """The ruling-requests register (:mod:`dev_lab.dev.taskasks`, PROPOSED)."""
    verb, words, dry = args.verb, args.words, args.dry_run
    if verb == 'ask':
        if not words:
            raise _usage(verb)
        line = taskasks.ask(bound(cwd, args.task), ' '.join(words), options=args.option or (),
                            recommend=args.recommend or '', blocks=args.blocks or (), frozen=args.frozen or (),
                            why=args.why or '', dry_run=dry)  # fmt: skip
        return _dry(line, dry=dry)
    if verb == 'asks':
        older = dt.timedelta(seconds=parse('--older', args.older, 'duration', positive=True)) if args.older else None
        slug = slug_of(words[0]) if words else None
        return taskasks.listed(ledger(), older=older, slug=slug) or '[task] no open question awaits the user'
    if verb == 'present':
        return taskasks.present(ledger(), dry_run=dry)
    if len(words) < _REF_AND_WHY:
        raise _usage(verb)
    here = None if ':' in words[0] else bound(cwd, args.task)
    return _dry(taskasks.withdraw(words[0], ' '.join(words[1:]), here=here, dry_run=dry), dry=dry)


def _backlog(args: argparse.Namespace, cwd: Path) -> str:
    """The work-queue verbs (:mod:`dev_lab.dev.taskbacklog`)."""
    root = ledger()
    if args.verb == 'backlog' and args.check:
        return taskbacklog.check(root) or '[task] every open task holds a week of work'
    if args.verb == 'backlog' and args.migrate_claims:
        return taskbacklog.migrate_claims(root, dry_run=args.dry_run)
    said = ''
    if args.module:
        owner = taskmodules.module_owner(root, args.module)
        if owner is None:
            msg = (
                f'no open task carries {args.module}: no TASK.md modules: is a prefix of it (D506).\n'
                f'Door: {taskmodules.MODULES_DOOR}'
            )
            raise TaskRefused(msg)
        slug = owner.task
        said = f'[task] {args.module} -> module {owner.module} -> task {owner.task} -> seat {_seat_shown(owner.seat)}\n'
    else:
        slug = bound(cwd, args.task)
    stale = taskpublish.refresh(root) if args.verb == 'next' or not args.words else None
    try:
        answer = _queue(args, root, slug, cwd)
    except TaskRefused as refused:
        if stale:  # a queue read off a copy behind origin is no answer: say that first
            msg = f'{stale}\n{refused}'
            raise TaskRefused(msg) from None
        raise
    return said + (f'{stale}\n' if stale else '') + answer


def _seat_shown(seat: str) -> str:
    """*seat* with its host's strength (:mod:`dev_lab.dev.hoststrength`), or ``(none)``."""
    return f'{seat} [{hoststrength.strength(seat)}]' if seat else '(none)'


def _weak_skip(root: Path, fields: dict[str, str]) -> tuple[Callable[[taskbacklog.Item], bool] | None, str]:
    """On a weak host, ``task next``'s skip of native-heavy items (goal or title, :mod:`hoststrength`) and its door."""
    if not hoststrength.weak_here(machine := native_session.machine_name()):
        return None, ''
    goal = hoststrength.heavy_work(fields.get('description', ''))
    skipped = (
        f'weak host: {machine} ({hoststrength.strength(machine)}) takes no native-heavy item (a goal or title naming '
        f'{hoststrength.HEAVY_WORK.pattern}).\nDoor: reassign to a strong host -- strong seats: '
        f'{hoststrength.strong_seats(taskmodules.seats(root))}'
    )
    return (lambda item: goal or hoststrength.heavy_work(item.title)), skipped


def _queue(args: argparse.Namespace, root: Path, slug: str, cwd: Path) -> str:
    """The work-queue verb on task *slug*; ``next`` also names an open FIX on the task's PR (D442)."""
    words, dry = args.words, args.dry_run
    if args.verb == 'next':
        fields = taskmodules.fields_of(root, slug)
        served, waits = _task_ready.claim(root, slug, cwd, _weak_skip(root, fields), seat=args.seat or '',
                                          defer=tuple(args.defer or ()), reason=args.reason or '',
                                          dry_run=dry, scoped=bool(args.task))  # fmt: skip
        item = served.item
        seat = _seat_shown(args.seat or fields.get('seat', '').strip())
        passed = _task_ready.passed(waits, served.skipped)
        if dry:
            return _dry(f'{passed}[task] next for {slug} (seat {seat}) would claim (from {served.task} {item.source}): '
                        f'{item.line}', dry=dry)  # fmt: skip
        said = (
            f'{passed}[task] next for {slug} (seat {seat}) (from {served.task} {item.source}): {item.line}\n'
            f'when done: python -m dev_lab.dev.task backlog done {item.id} --task {served.task}'
        )
        return _task_ready.joined(said, _task_ready.alarm(root, slug, args.seat or ''), openfix.task_line(cwd, slug))
    if words[:1] == ['add'] and len(words) > 1 and args.source and args.estimate:
        item = taskbacklog.add(root, slug, ' '.join(words[1:]), source=args.source, estimate=args.estimate,
                               dry_run=dry)  # fmt: skip
        return _dry(f'[task] {slug} backlog: {item.line}', dry=dry)
    if words[:1] in (['done'], ['reopen'], ['claim'], ['assign']) and len(words) == 2:  # noqa: PLR2004 -- the verb and its item
        return _row(args, root, slug)
    if not words:
        return taskbacklog.listed(root, slug)
    raise _usage(args.verb)


def _row(args: argparse.Namespace, root: Path, slug: str) -> str:
    """One backlog row's verb: ``done``, ``reopen``, or the integrator's ``claim`` (D164) and ``assign`` (PROPOSED)."""
    (verb, ref), dry = args.words, args.dry_run
    if verb == 'done':
        return _dry(f'[task] {slug} backlog: {taskbacklog.done(root, slug, ref, dry_run=dry).line}', dry=dry)
    if verb == 'reopen':
        item = taskbacklog.reopen(root, slug, ref, reason=args.reason or '', dry_run=dry)
        return _dry(f'[task] {slug} backlog: {item.line}', dry=dry)
    if not args.seat:
        raise _usage(args.verb)
    if verb == 'assign':
        item = taskbacklog.assign(root, slug, ref, args.seat, dry_run=dry)
        return _dry(f'{slug} {item.id} open -> {item.state}', dry=dry)
    old, item = taskbacklog.rekey(root, slug, ref, args.seat, dry_run=dry)
    return _dry(f'{slug} {item.id} {old} -> {item.state}', dry=dry)


class _Parser(argparse.ArgumentParser):
    """An unknown verb names its door: a verb the checkout knows but this install does not means a stale venv."""

    def __init__(self, *args: object, root: Path, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._root = root

    def error(self, message: str) -> NoReturn:
        if 'invalid choice' in message:
            message += (
                f'\nthis dev_lab ({Path(__file__).parent.as_posix()}) does not know that verb; when the checkout '
                f'does, this venv is behind it -- follow the checkout: {sys.executable} -m dev_lab.dev.venvfollow '
                f'--root {self._root.as_posix()}'
            )
        super().error(message)


def main(argv: Sequence[str] | None = None, *, cwd: Path | None = None) -> int:
    """The CLI: one verb (:data:`VERBS`); a refusal is one stderr block naming its door, exit 1."""
    parser = _Parser(prog='python -m dev_lab.dev.task', add_help=False, root=cwd or Path.cwd())
    parser.add_argument('verb', choices=[*(v for v, _, _, _ in VERBS), 'help'])
    parser.add_argument('words', nargs='*')
    parser.add_argument('--task')
    parser.add_argument('--line', type=int)
    reasons = parser.add_mutually_exclusive_group()
    reasons.add_argument('--reason')
    reasons.add_argument('--reason-file', help="the reason read as UTF-8 from a file ('-': stdin); argv can lose it")
    parser.add_argument('--journal-only')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--take', action='store_true')
    parser.add_argument('--source-only', action='store_true')
    parser.add_argument('--seat')
    parser.add_argument('--session')
    parser.add_argument('--supersedes', action='append')
    parser.add_argument('--standing', action='store_true')
    parser.add_argument('--broadcast', action='store_true')
    parser.add_argument('--replace-hand-edit', action='store_true')
    parser.add_argument('--live-only', action='store_true')
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--migrate-claims', action='store_true')
    parser.add_argument('--source')
    parser.add_argument('--estimate')
    parser.add_argument('--option', action='append')
    parser.add_argument('--recommend')
    parser.add_argument('--blocks', action='append')
    parser.add_argument('--frozen', action='append')
    parser.add_argument('--why')
    parser.add_argument('--older')
    parser.add_argument('--answers', action='append')
    parser.add_argument('--module')
    parser.add_argument('--defer', action='append')
    args = parser.parse_args(argv)
    if args.source_only and args.verb != 'start':
        parser.error('--source-only applies only to task start; omit it for an existing task or worktree')
    if args.reason_file:
        args.reason = _read_reason(args.reason_file)
    try:
        with dry_run(on=args.dry_run):
            said = _run(args, cwd or Path.cwd())
    except (
        TaskRefused,
        taskjournal.RepeatedId,
        taskauthority.AuthorityRefused,
        LookupError,
        QuantityRefused,
    ) as refused:
        emit(f'[task] {refused}', err=True)
        _warn_ahead()
        return 1
    if said:
        emit(said)
    _warn_ahead()
    return 0


def _read_reason(path: str) -> str:
    """The reason in file *path* ('-': stdin), read as UTF-8 so no code page crosses it (argv on Windows can)."""
    if path == '-':
        return sys.stdin.buffer.read().decode('utf-8') if isinstance(sys.stdin, io.TextIOWrapper) else sys.stdin.read()
    return Path(path).read_text(encoding='utf-8')


def _warn_ahead() -> None:
    """Name a ledger clone ahead of its origin (v1 FAM-15); silent when in sync or when no ledger resolves."""
    try:
        root = ledger()
    except LookupError:
        return
    if said := taskpublish.ahead_warning(root):
        emit(said, err=True)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
