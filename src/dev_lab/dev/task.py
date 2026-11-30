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
  regenerated standing-orders body of the task's broadcast issue in the same step (:mod:`._task_broadcast`);
  Every decision names its subjects of the task's closed table and passes the prior-rulings gates
  (:mod:`._task_subjects`); ``TASK.md`` carries the generated summary of the active rulings;
* :func:`rulings` ``(slug, words) -> str`` -- the decisions on a topic, the live one first, a superseded one marked;
  with no words (or a *subject*) the ACTIVE rulings, user first;
* :func:`migrate_subjects` -- the one-time tagging of a journal written before subjects: propose, then apply.

Every refusal is a :class:`TaskRefused` (or a ``LookupError`` from the ledger resolver) naming its cause and door.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import sys
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from lab_commons.log import emit

from dev_lab.dev import _task_broadcast, _task_subjects, taskauthority, taskclaim, taskjournal, taskpublish
from dev_lab.dev._task_distill import undistilled, undistilled_door
from dev_lab.dev._task_io import (
    Branches,
    Forge,
    ForgeIssues,
    TaskRefused,
    checkout_branches,
    commit,
    git,
    locked,
    today,
)
from dev_lab.dev._task_read import bound, listing, shown
from dev_lab.dev._task_record import (
    ARCHIVE,
    append_line,
    one_line,
    open_record,
    slug_of,
    task_head,
)
from dev_lab.dev.taskjournal import LINE
from dev_lab.dev.taskledger import ledger
from dev_lab.dev.taskmigrate import migrate

__all__ = [
    'JOURNAL_VERBS',
    'VERBS',
    'amend',
    'append',
    'close',
    'decide',
    'ledger',
    'main',
    'migrate_subjects',
    'open_task',
    'rebroadcast',
    'rulings',
]

#: ``open <slug> <goal>`` and ``request open|close <slug>`` both need at least two words.
_SLUG_AND_GOAL: Final = 2
#: The append verbs and the tag each writes.
JOURNAL_VERBS: Final = {
    'log': 'progress',
    'decide': 'D',
    'open-item': 'O',
    'close-item': 'closed',
    'handoff': 'handoff',
}
#: Every verb: ``(verb, who, arguments, what it does)``; ``help`` prints it.
VERBS: Final = (
    ('open', 'user', '<slug> "<goal>"', "open a task and its task:<slug> issue (spends the user's /task open grant)"),
    (
        'close',
        'user',
        '<slug> ["<reason>"] [--journal-only D<n>,...]',
        'refused while a pr/<slug>/* head is unmerged; close its issue, archive, commit, prune its merged heads',
    ),
    ('start', 'agent', '[--take] <slug>/<feature>', 'claim pr/<slug>/<feature>: a new ref, a worktree, a draft PR'),
    ('request', 'agent', '<open|close> <slug> ["<goal>"]', 'ask the user: they reply `approve <code>`'),
    ('log', 'branch', '"<progress>"', 'a progress line'),
    (
        'decide',
        'branch',
        (
            '"<decision>" --subject <key>... [--new-subject] [--authority integrator|user --user-words "<quote>"] '
            '[--supersedes D<n>[:<item>]]... [--cites D<n>]... [--standing] [--broadcast [--replace-hand-edit]]'
        ),
        (
            'a decision, numbered D<n>; every active ruling of its subjects is superseded or cited first; '
            '--broadcast also regenerates the broadcast issue body and comments there'
        ),
    ),
    (
        'rulings',
        'agent',
        '[--subject <key>] | [<topic words>...] [--live-only] | [--broadcast]',
        (
            'the ACTIVE rulings (of a subject), user first; with words the decisions on a topic, superseded '
            'marked; --broadcast regenerates the body from the journal'
        ),
    ),
    (
        'migrate-subjects',
        'agent',
        '--propose | --apply <proposal>',
        'tag a journal written before subjects: propose a mapping by keyword (writes nothing else), then apply it',
    ),
    ('open-item', 'branch', '"<text>"', 'an open item, numbered O<n>'),
    ('close-item', 'branch', 'O<n> ["<how>"]', 'close an open item'),
    ('handoff', 'branch', '"<text>"', 'what the next session picks up'),
    ('amend', 'branch', '--line <n> "<line>" --reason "<why>"', 'correct a wrong line; renumber a repeated id'),
    ('status', 'agent', '[<slug>]', 'the task in <= 2 KB'),
    ('list', 'agent', '', 'every open task: slug, open items, decisions, goal'),
    ('show', 'agent', '[<slug>]', 'TASK.md and the whole journal (an archived task too)'),
    ('migrate', 'owner', '<checkout>... [--dry-run]', 'the one-time move of retired stores; open tasks get issues'),
)


def append(
    slug: str, verb: str, text: str, *, item: int | None = None, date: str | None = None, dry_run: bool = False,
    mark: str = '', seat: tuple[str, str] | None = None, check: Callable[[taskjournal.Record], None] | None = None,
    after: Callable[[taskjournal.Record], Sequence[str]] | None = None,
) -> str:  # fmt: skip
    """Append ONE line of *verb* (:data:`JOURNAL_VERBS`) to *slug*'s journal and commit it; the line.

    A decision carries *mark* (``standing; supersedes D78:5``) in its bracket and is refused from a *seat*
    (default :func:`~dev_lab.dev.taskauthority.seat`) the task's ``deciders`` omits. *dry_run* validates and returns
    the line it would write, writing nothing. Under the ledger lock, *check* refuses before the line is written and
    *after* writes the files it returns (relative to the ledger), committed with the line.
    """
    if verb not in JOURNAL_VERBS:
        msg = f'{verb!r} is no journal verb; the verbs: {", ".join(JOURNAL_VERBS)}'
        raise TaskRefused(msg)
    root = ledger()
    one_line(text, 'a journal line')
    with locked(root):
        found = open_record(root, slug)
        journal = found.journal
        if verb == 'decide':
            if found.fields.get('deciders'):
                taskauthority.refuse_undeclared_decider(slug, found.fields, seat or taskauthority.seat())
            if check is not None:
                check(found)
            label = journal.next_free('D') + (f' [{mark}]' if mark else '')
        elif verb == 'open-item':
            label = f'{journal.next_free("O")} open'
        elif verb == 'close-item':
            if item is None or not any(i.n == item for i in found.open_items):
                msg = f'O{item} is not an open item of {slug} (open: {[f"O{i.n}" for i in found.open_items]})'
                raise TaskRefused(msg)
            label = f'O{item} closed'
        else:
            label = JOURNAL_VERBS[verb]
        line = append_line(found, label, text, date, dry_run=dry_run)
        if not dry_run:
            more = after(found) if after is not None else ()
            commit(root, f'chore(tasks): {slug} {label.split()[0]}', f'{slug}/JOURNAL.md', *more)
    return line


def _cited(found: taskjournal.Record, cited: str) -> str:
    """*cited* (``D<n>`` or ``D<n>:<item>``) when *found*'s journal holds it; refused naming the door."""
    if (m := taskjournal.CITED.fullmatch(cited)) is None:
        msg = f'decide refused: {cited!r} is no decision id. Door: cite D<n> or D<n>:<item>'
        raise TaskRefused(msg)
    row = next((t for n, _, t in found.journal.decisions if n == int(m[1])), None)
    if row is None:
        msg = f'decide refused: D{m[1]} is no decision of {found.slug}. Door: python -m dev_lab.dev.task rulings'
        raise TaskRefused(msg)
    items = re.findall(r'\((\d+)\)', row)
    if m[2] is not None and m[2] not in items:
        msg = (
            f'decide refused: {cited} has no item {m[2]}. Door: cite D{m[1]} or one of its items '
            f'{", ".join(f"({i})" for i in items) or "(it numbers none)"}'
        )
        raise TaskRefused(msg)
    return cited


def decide(
    slug: str, text: str, *, subjects: Sequence[str] = (), authority: str = 'integrator', user_words: str = '',
    cites: Sequence[str] = (), new_subject: bool = False, supersedes: Sequence[str] = (), standing: bool = False,
    broadcast: _task_broadcast.Broadcast | None = None, replace_hand_edit: bool = False,
    seat: tuple[str, str] | None = None, date: str | None = None, dry_run: bool = False,
) -> str:  # fmt: skip
    """Journal decision *text* of *slug*, its subjects, authority, links and standing mark as DATA; the line written.

    The row passes the prior-rulings gates first (:func:`._task_subjects.check`); a user ruling ends in the user's
    quoted *user_words*; *new_subject* declares its subjects in the table; ``TASK.md``'s summary is regenerated.

    With *broadcast* the ONE step continues: the broadcast issue's body (``TASK.md`` ``broadcast:``) is read first
    and a hand edit refuses before anything is written (unless *replace_hand_edit*); then the row is journaled and
    committed, the body regenerated from the journal and one comment ``D<n>: <text> (supersedes ...)`` posted. No
    path broadcasts without the row. *dry_run* validates the row and reaches no forge.
    """
    found = open_record(ledger(), slug)
    cited = tuple(_cited(found, c) for c in supersedes)
    kept = tuple(_cited(found, c) for c in cites)
    mark = _task_subjects.mark(subjects, authority, standing=standing, supersedes=cited, cites=kept)
    quoted = authority == 'user' and user_words.strip()
    said = f'{text} (user: "{one_line(user_words, "the user words")}")' if quoted else text

    def gate(now: taskjournal.Record) -> None:
        _task_subjects.check(now, subjects=subjects, authority=authority, user_words=user_words, supersedes=cited,
                             cites=kept, new_subject=new_subject)  # fmt: skip

    def summary(now: taskjournal.Record) -> Sequence[str]:
        if new_subject:
            for key in subjects:
                _task_subjects.declare(now.dir, key)
        _task_subjects.summarize(now)
        return (f'{slug}/TASK.md', f'{slug}/{_task_subjects.TABLE}')

    number = _task_broadcast.issue_of(found) if broadcast is not None else 0
    if broadcast is not None and not dry_run and not replace_hand_edit:
        _task_broadcast.refuse_hand_edit(number, broadcast.view(number))
    line = append(slug, 'decide', said, date=date, dry_run=dry_run, mark=mark, seat=seat, check=gate, after=summary)
    if broadcast is not None and not dry_run:
        after = open_record(ledger(), slug)
        minted = max(n for n, _, _ in after.journal.decisions)
        comment = f'D{minted}: {said}' + (f' (supersedes {", ".join(cited)})' if cited else '')
        _task_broadcast.publish(after, broadcast, comment=comment)
    return line


def rulings(slug: str, words: Sequence[str], *, live_only: bool = False, subject: str | None = None) -> str:
    """The ACTIVE rulings of *slug* (of *subject*), user first; with *words*, the decisions on that topic instead.

    ``topics.toml`` in the task folder declares a topic word's synonyms.
    """
    found = open_record(ledger(), slug, strict=False)
    if subject is not None or not words:
        active = _task_subjects.view(found, subject)
        return '\n'.join(active) if active else f'no active ruling of {slug}' + (f' on {subject}' if subject else '')
    table = found.dir / 'topics.toml'
    synonyms = tomllib.loads(table.read_text(encoding='utf-8')) if table.is_file() else {}
    lines = taskjournal.rulings(found.journal, words, synonyms, live_only=live_only)
    return '\n'.join(lines) if lines else f'no ruling of {slug} matches {" ".join(words) or "(any)"}'


def migrate_subjects(slug: str, *, propose: bool = False, apply: Path | None = None) -> str:
    """Tag *slug*'s decisions with subjects ONCE: *propose* writes the reviewable mapping; *apply* rewrites the rows."""
    if propose == (apply is not None):
        verb = 'migrate-subjects'
        raise _usage(verb)
    root = ledger()
    with locked(root):
        found = open_record(root, slug)
        if apply is None:
            where = _task_subjects.propose(found).as_posix()
            return f'[task] proposal written, nothing else: {where}\nReview it, then: migrate-subjects --apply {where}'
        _task_subjects.apply(found, apply)
        commit(root, f'chore(tasks): {slug} migrate-subjects', f'{slug}/JOURNAL.md', f'{slug}/TASK.md')
    return f'[task] {slug}: every decision tagged with its subjects; python -m dev_lab.dev.task rulings'


def rebroadcast(slug: str, *, broadcast: _task_broadcast.Broadcast) -> str:
    """Regenerate *slug*'s broadcast body from the journal alone (the door after a failed broadcast)."""
    found = open_record(ledger(), slug)
    _task_broadcast.publish(found, broadcast)
    return f'[task] #{_task_broadcast.issue_of(found)} regenerated from the {slug} journal'


def amend(
    slug: str, number: int, replacement: str, *, reason: str, date: str | None = None, dry_run: bool = False
) -> str:
    """Rewrite journal line *number* of *slug*: same prefix, or a REPEATED id renumbered to the next free one.

    One audit line records the reason and the old line's digest. A changed mind is a new decision, never an amend.
    """
    if not reason or re.search(r'[\r\n"]', reason):
        msg = 'an amendment names its reason (--reason), one line without "'
        raise TaskRefused(msg)
    one_line(replacement, 'the amended line')
    root = ledger()
    with locked(root):
        found = open_record(root, slug, strict=False)
        file = found.dir / 'JOURNAL.md'
        lines = file.read_text(encoding='utf-8').split('\n')
        if not 1 <= number <= len(lines) or (m := LINE.match(old := lines[number - 1].rstrip('\r'))) is None:
            msg = f'line {number} is not a journal line of {slug}'
            raise TaskRefused(msg)
        prefix = old[: len(old) - len(m[7])]
        repeat = next((rid for rid, at in found.journal.repeats if at == number), None)
        renumbered = repeat and re.sub(r'[DO]\d+', found.journal.next_free(repeat[0]), prefix, count=1)
        keeps = replacement.startswith(prefix) or (renumbered and replacement.startswith(renumbered))
        if not keeps or not LINE.match(replacement) or replacement == old:
            also = f' or renumber it to the next free id ("{renumbered}")' if renumbered else ''
            msg = f'the amendment must keep the prefix byte-identical ("{prefix}"){also} and change the line'
            raise TaskRefused(msg)
        digest = hashlib.sha256(old.encode('utf-8')).hexdigest()[:12]
        audit = f'line {number} amended: {reason} (was sha256:{digest})'
        if dry_run:
            return f'{replacement}\n' + append_line(found, 'progress', audit, date, dry_run=True)
        lines[number - 1] = replacement
        file.write_text('\n'.join(lines), encoding='utf-8', newline='\n')
        line = append_line(found, 'progress', audit, date)
        commit(root, f'chore(tasks): {slug} amend line {number}', f'{slug}/JOURNAL.md')
    return line


def open_task(
    slug: str, goal: str, *, forge: Forge | None = None, date: str | None = None, dry_run: bool = False
) -> Path:
    """Open task *slug*: spend the user's grant, open its issue, write TASK.md and the opened line, commit.

    *dry_run* checks the slug, the goal and the grant, and reaches neither the forge nor the ledger.
    """
    root, day = ledger(), date or today()
    slug_of(slug)
    one_line(goal, 'the task goal')
    if '"' in goal:
        msg = 'the task goal holds no double quote'
        raise TaskRefused(msg)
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
        (root / slug / 'TASK.md').write_text(task_head(slug, goal, authority, issue, day), encoding='utf-8')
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
            _task_broadcast.issue_of(open_record(ledger(), slug))
        sent = _task_broadcast.ForgeBroadcast(cwd) if args.broadcast and not dry else None
        line = decide(slug, ' '.join(words), subjects=args.subject or (), authority=args.authority,
                      user_words=args.user_words or '', cites=args.cites or (), new_subject=args.new_subject,
                      supersedes=args.supersedes or (), standing=args.standing, broadcast=sent,
                      replace_hand_edit=args.replace_hand_edit, dry_run=dry)  # fmt: skip
        return _dry(line, dry=dry)
    if verb == 'rulings':
        slug = bound(cwd, args.task)
        if args.broadcast:
            return rebroadcast(slug, broadcast=_task_broadcast.ForgeBroadcast(cwd))
        return rulings(slug, words, live_only=args.live_only, subject=(args.subject or [None])[-1])
    if verb == 'migrate-subjects':
        return migrate_subjects(bound(cwd, args.task), propose=args.propose, apply=args.apply and Path(args.apply))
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
        where = open_task(words[0], ' '.join(words[1:]), dry_run=dry)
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
    if verb == 'request':
        if len(words) < _SLUG_AND_GOAL or words[0] not in {'open', 'close'}:
            raise _usage(verb)
        if dry:
            return _dry(f'[task] would record a request to {words[0]} {slug_of(words[1])}', dry=dry)
        code = taskauthority.request(ledger(), words[0], slug_of(words[1]), ' '.join(words[2:]))
        return (
            f'[task] ask the user to reply `approve {code}`; then run python -m dev_lab.dev.task {words[0]} {words[1]}'
        )
    if verb == 'start':
        if len(words) != 1:
            raise _usage(verb)
        return taskclaim.claim(cwd, words[0], take=args.take)
    if verb == 'list':
        return listing()
    if verb in {'status', 'show'}:
        return shown(verb, slug_of(words[0]) if words else bound(cwd, args.task))
    if verb == 'migrate':
        if not words:
            raise _usage(verb)
        return migrate(*map(Path, words), dry_run=args.dry_run)
    return _help()


def main(argv: Sequence[str] | None = None, *, cwd: Path | None = None) -> int:
    """The CLI: one verb (:data:`VERBS`); a refusal is one stderr block naming its door, exit 1."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.task', add_help=False)
    parser.add_argument('verb', choices=[*(v for v, _, _, _ in VERBS), 'help'])
    parser.add_argument('words', nargs='*')
    parser.add_argument('--task')
    parser.add_argument('--line', type=int)
    parser.add_argument('--reason')
    parser.add_argument('--journal-only')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--take', action='store_true')
    parser.add_argument('--supersedes', action='append')
    parser.add_argument('--standing', action='store_true')
    parser.add_argument('--broadcast', action='store_true')
    parser.add_argument('--replace-hand-edit', action='store_true')
    parser.add_argument('--live-only', action='store_true')
    parser.add_argument('--subject', action='append')
    parser.add_argument('--new-subject', action='store_true')
    parser.add_argument('--authority', default='integrator')
    parser.add_argument('--user-words')
    parser.add_argument('--cites', action='append')
    parser.add_argument('--propose', action='store_true')
    parser.add_argument('--apply')
    args = parser.parse_args(argv)
    try:
        said = _run(args, cwd or Path.cwd())
    except (TaskRefused, taskjournal.RepeatedId, taskauthority.AuthorityRefused, LookupError) as refused:
        emit(f'[task] {refused}', err=True)
        _warn_ahead()
        return 1
    if said:
        emit(said)
    _warn_ahead()
    return 0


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
