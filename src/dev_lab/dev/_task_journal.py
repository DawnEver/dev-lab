"""The journal verbs of :mod:`dev_lab.dev.task`: append a line, decide with its supersede links, amend a line.

Split from :mod:`dev_lab.dev.task` (MODULE-SIZE-ALARM): every verb that writes ONE journal line of an open task, and
the decision reads (rulings, the broadcast regenerated from the journal).

THE USER MARKER IS THE USER'S CONSENT (the D487-D503 gap, 2026-12-04), so no agent types it: a decision or amendment
whose text carries :data:`~dev_lab.dev.taskjournal.USER_RULING` is refused. :func:`decide` with *reason* writes it
when :func:`~dev_lab.dev.taskproof.user_said` finds those words typed by the user in this session's transcript, and
otherwise journals an agent decision and says why; :func:`ratify` marks a row already journaled the same way,
against a named session.

EVERY READ HERE ANSWERS FROM A FRESH LEDGER (:func:`~dev_lab.dev.taskpublish.refresh`): :func:`decide` refuses to
number from a clone it cannot make fresh (its D<n> would collide with origin's), and :func:`rulings` and
:func:`ratify` never answer "not found" from one -- that answer becomes a refusal naming how far behind it is.
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from collections.abc import Callable, Sequence
from functools import partial
from typing import Final

from lab_commons.log import emit

from dev_lab.dev import licenseclaim, taskasks, taskdecider, taskjournal, taskproof, taskpublish, taskroute
from dev_lab.dev._task_io import TaskRefused, commit, locked
from dev_lab.dev._task_record import append_line, one_line, open_record
from dev_lab.dev.lazymodule import lazy
from dev_lab.dev.taskjournal import LINE
from dev_lab.dev.taskledger import ledger

# The forge broadcast loads only when a journal write publishes (VERBS-IN-SECONDS budget).
_task_broadcast = lazy('dev_lab.dev._task_broadcast')

__all__ = ['JOURNAL_VERBS', 'amend', 'append', 'decide', 'ratify', 'rebroadcast', 'rulings']

#: The append verbs and the tag each writes.
JOURNAL_VERBS: Final = {
    'log': 'progress',
    'decide': 'D',
    'open-item': 'O',
    'close-item': 'closed',
    'handoff': 'handoff',
}
#: A decision text pasted with its own id in front (``D505: (user ...``): the id is the journal's to mint, and left in
#: place it hides a hand-typed ``(user`` marker from the refusal. :func:`decide` strips it FIRST, before the marker
#: check and before the marker is composed from proven words.
_OWN_ID: Final = re.compile(r'^\s*D\d+\s*:\s*')
#: How a user ruling is journaled: from the user's words, proven typed, never by hand.
_DOORS: Final = (
    'the user states it in this session, then `python -m dev_lab.dev.task decide "<ruling>" --reason "<their '
    'words>"`; words they typed in another session: `python -m dev_lab.dev.task ratify D<n> --reason "<their '
    'words>" --session <that session id>`'
)
#: An item a decision may hold back (``--blocks``).
_BLOCKED: Final = re.compile(r'(?:[a-z0-9][a-z0-9-]*:)?B\d+')
_HAND_MARKER: Final = (
    "the text carries the user-ruling marker, which is the user's consent and is never typed by an agent. Door: "
    + _DOORS
)
#: Where :func:`decide` says a reason did not verify.
_STDERR: Final = partial(emit, err=True)


def append(
    slug: str, verb: str, text: str, *, item: int | None = None, date: str | None = None, dry_run: bool = False,
    mark: str = '', seat: tuple[str, str] | None = None, said: taskproof.Said | None = None,
) -> str:  # fmt: skip
    """Append ONE line of *verb* (:data:`JOURNAL_VERBS`) to *slug*'s journal and commit it; the line.

    A decision carries *mark* (``standing; supersedes D78:5``) in its bracket and is refused from a *seat*
    (default :func:`~dev_lab.dev.taskdecider.seat`) the task's ``deciders`` omits; its text never carries the user
    marker, which only *said* (the user's words proven typed) writes. *dry_run* validates and returns the line it
    would write, writing nothing.
    """
    if verb not in JOURNAL_VERBS:
        msg = f'{verb!r} is no journal verb; the verbs: {", ".join(JOURNAL_VERBS)}'
        raise TaskRefused(msg)
    root = ledger()
    one_line(text, 'a journal line')
    if verb == 'decide' and taskjournal.USER_RULING.match(text):
        msg = f'decide refused: {_HAND_MARKER}'
        raise TaskRefused(msg)
    if verb == 'decide' and said is not None:
        text = taskjournal.ruled(text, said.words, said.session, said.day)
    with locked(root):
        found = open_record(root, slug)
        journal = found.journal
        if verb == 'decide':
            if found.fields.get('deciders'):
                taskdecider.refuse_undeclared_decider(slug, found.fields, seat or taskdecider.seat())
            label = journal.next_free('D') + (f' [{mark}]' if mark else '')
        elif verb == 'open-item':
            licenseclaim.refuse(text, 'the open item')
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
            commit(root, f'chore(tasks): {slug} {label.split()[0]}', f'{slug}/JOURNAL.md')
    return line


def _cited(found: taskjournal.Record, cited: str) -> str:
    """*cited* (``D<n>``, ``D<n>:<item>`` or ``D<n>:<slug>:Q<n>``) when *found*'s journal holds it; else refused."""
    if (m := taskjournal.CITED.fullmatch(cited)) is None:
        msg = f'decide refused: {cited!r} is no decision id. Door: cite D<n>, D<n>:<item> or D<n>:<slug>:Q<n>'
        raise TaskRefused(msg)
    row = next((t for n, _, t in found.journal.decisions if n == int(m[1])), None)
    if row is None:
        msg = f'decide refused: D{m[1]} is no decision of {found.slug}. Door: python -m dev_lab.dev.task rulings'
        raise TaskRefused(msg)
    if m[2] is not None and ':' in m[2]:
        topic, question = m[2].split(':')
        if not re.search(rf'\b{re.escape(topic)}\b[^;]*?\b{question}\b', row):
            msg = (
                f'decide refused: D{m[1]} names no question {question} of {topic}, so {cited} cites nothing. '
                f'Door: cite D{m[1]} whole, or D{m[1]}:<slug>:Q<n> as the row writes it ("<slug> Q<n> ...")'
            )
            raise TaskRefused(msg)
        return cited
    items = re.findall(r'\((\d+)\)', row)
    if m[2] is not None and m[2] not in items:
        msg = (
            f'decide refused: {cited} has no item {m[2]}. Door: cite D{m[1]} or one of its items '
            f'{", ".join(f"({i})" for i in items) or "(it numbers none)"}'
        )
        raise TaskRefused(msg)
    return cited


def _say_left_open(slug: str, text: str, answers: Sequence[str], say: Callable[[str], None]) -> None:
    """Say each open question that decision *text* of *slug* names and *answers* does not close."""
    named = taskroute.names(text, slug, ledger())
    for where, one in taskroute.open_questions(ledger()) if named else ():
        if (where, one.n) in named and f'{where}:Q{one.n}' not in answers:
            say(f'[task] this decision names the open question {where}:Q{one.n} and does not close it: when it is the '
                f'answer, --answers {where}:Q{one.n} closes it in the same step, else {taskroute.CLOSE}')  # fmt: skip


def decide(
    slug: str, text: str, *, supersedes: Sequence[str] = (), standing: bool = False,
    broadcast: _task_broadcast.Broadcast | None = None, replace_hand_edit: bool = False,
    seat: tuple[str, str] | None = None, date: str | None = None, dry_run: bool = False, reason: str = '',
    say: Callable[[str], None] = _STDERR, answers: Sequence[str] = (), blocks: Sequence[str] = (),
) -> str:  # fmt: skip
    """Journal decision *text* of *slug*, its supersede links and standing mark as DATA; the line written.

    *blocks* (``B<n>`` or ``<slug>:B<n>``) names the backlog items the decision holds back: ``task next`` offers none
    of them to any session while the decision is live, and again once another supersedes it (user, 2026-12-30).

    *reason*, the user's words, makes the row a user ruling when this session's transcript shows the user typed
    them (:func:`~dev_lab.dev.taskproof.user_said`); otherwise the row is an agent decision and *say* (stderr)
    names why.

    *answers* (``<slug>:Q<n>``, PROPOSED) closes each open question as ``ruled`` by the new ``<slug>:D<n>``
    (:mod:`dev_lab.dev.taskasks`). A user ruling closes any question, so *answers* refuses, writing nothing,
    unless *reason* is proven the user's words -- or *text* is the forum's (it opens ``(forum)``, integrator D105)
    and every question it answers routes forum-first.

    With *broadcast* the ONE step continues: the body of the ONE issue playing the ``TASK.md`` ``broadcast:`` role
    (found by its label, zero or two refused) is read first and a hand edit refuses before anything is written (unless
    *replace_hand_edit*); then the row is journaled and committed, the body regenerated from the journal and one comment
    ``D<n>: <text> (supersedes ...)`` posted. No path broadcasts without the row. *dry_run* validates the row and
    reaches no forge. A leading ``D<n>:`` in *text* is stripped: the journal mints the id, and the user's words start
    after it.
    """
    text = _OWN_ID.sub('', text, count=1)
    if stale := taskpublish.refresh(ledger()):
        msg = f"decide refused: a decision is numbered from a fresh ledger, or its D<n> collides with origin's. {stale}"
        raise TaskRefused(msg)
    found = open_record(ledger(), slug)
    cited = tuple(_cited(found, c) for c in supersedes)
    if bad := [b for b in blocks if not _BLOCKED.fullmatch(b)]:
        msg = (
            f'decide refused: {", ".join(bad)} is no backlog item. Door: --blocks B<n>, or <slug>:B<n> of another task'
        )
        raise TaskRefused(msg)
    questions = taskasks.answered(answers, slug) if answers else ()
    forum = taskasks.closes_by_forum(questions, text, reason=reason) if questions else False
    links = (('supersedes', cited), ('blocks', blocks))
    mark = '; '.join([*(['standing'] if standing else []), *(f'{k} {", ".join(ids)}' for k, ids in links if ids)])
    number = _task_broadcast.issue_of(found, broadcast) if broadcast is not None else 0
    if broadcast is not None and not dry_run and not replace_hand_edit:
        _task_broadcast.refuse_hand_edit(number, broadcast.view(number))
    said = None
    if reason:
        try:
            said = taskproof.user_said(reason)
        except taskproof.Mangled as why:
            msg = f'decide refused, nothing written: {why}'
            raise TaskRefused(msg) from why
        except taskproof.Unsaid as why:
            if questions and not forum:
                msg = (
                    f'decide refused, nothing written: a question is closed only by a user ruling ({why}). '
                    f'Door: {_DOORS}'
                )
                raise TaskRefused(msg) from why
            say(f'[task] recorded as an AGENT decision, without the user marker: {why}. Door: {_DOORS}')
    _say_left_open(slug, text, questions, say)
    line = append(slug, 'decide', text, date=date, dry_run=dry_run, mark=mark, seat=seat, said=said)
    if questions and not dry_run and (minted := LINE.match(line)) is not None:
        taskasks.rule(questions, f'{slug}:D{minted[3]}', text, date=date)
    if broadcast is not None and not dry_run:
        after = open_record(ledger(), slug)
        minted = max(n for n, _, _ in after.journal.decisions)
        said = f'D{minted}: {text}' + (f' (supersedes {", ".join(cited)})' if cited else '')
        _task_broadcast.publish(after, broadcast, number, comment=said)
    return line


def rulings(slug: str, words: Sequence[str], *, live_only: bool = False, say: Callable[[str], None] = _STDERR) -> str:
    """The decisions of *slug* on the topic *words* (``topics.toml`` in the task folder declares synonyms).

    Read from a fresh ledger: one that cannot be made fresh refuses where it would match nothing, and *say* (stderr)
    names it beside what it does match.
    """
    stale = taskpublish.refresh(ledger())
    found = open_record(ledger(), slug, strict=False)
    table = found.dir / 'topics.toml'
    synonyms = tomllib.loads(table.read_text(encoding='utf-8')) if table.is_file() else {}
    lines = taskjournal.rulings(found.journal, words, synonyms, live_only=live_only)
    none = f'no ruling of {slug} matches {" ".join(words) or "(any)"}'
    if stale and not lines:
        msg = f'{none} in a ledger that may lack it: {stale}'
        raise TaskRefused(msg)
    if stale:
        say(stale)
    return '\n'.join(lines) if lines else none


def rebroadcast(slug: str, *, broadcast: _task_broadcast.Broadcast) -> str:
    """Regenerate *slug*'s broadcast body from the journal alone (the door after a failed broadcast)."""
    found = open_record(ledger(), slug)
    number = _task_broadcast.issue_of(found, broadcast)
    _task_broadcast.publish(found, broadcast, number)
    return f'[task] #{number} regenerated from the {slug} journal'


def amend(
    slug: str, number: int, replacement: str, *, reason: str, date: str | None = None, dry_run: bool = False
) -> str:
    """Rewrite journal line *number* of *slug*: same prefix, or a REPEATED id renumbered to the next free one.

    One audit line records the reason and the old line's digest. A changed mind is a new decision, never an amend;
    a user marker is neither stamped nor reworded here (:func:`ratify` is its door).
    """
    if not reason or re.search(r'[\r\n"]', reason):
        msg = 'an amendment names its reason (--reason), one line without "'
        raise TaskRefused(msg)
    one_line(replacement, 'the amended line')
    return _rewrite(slug, number, replacement, reason, date=date, dry_run=dry_run, ratified=False)


def ratify(
    slug: str, number: int, *, reason: str = '', session: str | None = None, date: str | None = None,
    dry_run: bool = False,
) -> str:  # fmt: skip
    """Mark decision D*number* of *slug* the user's ruling when *session*'s transcript shows the user typed its words.

    The words are *reason*, else the ones the row keeps (:func:`~dev_lab.dev.taskjournal.words_of`); *session*
    defaults to this process's. Anything unproven refuses and the row stays unchanged; the audit line is returned.
    """
    stale = taskpublish.refresh(ledger())
    found = open_record(ledger(), slug, strict=False)
    rows = [
        (at, line, m)
        for at, line in enumerate(found.dir.joinpath('JOURNAL.md').read_text(encoding='utf-8').split('\n'), 1)
        if (m := LINE.match(line.rstrip('\r'))) and m[3] == str(number)
    ]
    if len(rows) != 1:
        door = 'python -m dev_lab.dev.task rulings'
        if rows:
            door = taskjournal.amend_door(rows[1][0], found.journal.next_free('D'), f'D{number}')
        msg = f'ratify refused: {slug} holds {len(rows)} rows minting D{number}. Door: {door}'
        raise TaskRefused(f'{msg}\n{stale}' if stale else msg)
    ((at, old, m),) = rows
    old, text = old.rstrip('\r'), m[7]
    if taskjournal.USER_RULING.match(text):
        msg = f'ratify refused: D{number} of {slug} is already a user ruling'
        raise TaskRefused(msg)
    words = reason or taskjournal.words_of(text)
    if not words:
        msg = f'ratify refused: D{number} stores no user words. Door: --reason "<the user\'s words>" --session <id>'
        raise TaskRefused(msg)
    try:
        said = taskproof.user_said(words, session)
    except taskproof.Unsaid as why:
        msg = f'ratify refused, D{number} unchanged: {why}. Door: {_DOORS}'
        raise TaskRefused(msg) from why
    replacement = old[: len(old) - len(text)] + taskjournal.ruled(text, said.words, said.session, said.day)
    audit = f'D{number} ratified: the user typed its words in session {said.session}'
    return _rewrite(slug, at, replacement, audit, date=date, dry_run=dry_run, ratified=True)


def _rewrite(
    slug: str, number: int, replacement: str, reason: str, *, date: str | None, dry_run: bool, ratified: bool
) -> str:
    """Rewrite line *number* (:func:`amend`'s rules); only *ratified* may stamp or reword a user marker."""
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
        renumbered = repeat and re.sub(r'[DOQ]\d+', found.journal.next_free(repeat[0]), prefix, count=1)
        keeps = replacement.startswith(prefix) or (renumbered and replacement.startswith(renumbered))
        if not keeps or not (new := LINE.match(replacement)) or replacement == old:
            also = f' or renumber it to the next free id ("{renumbered}")' if renumbered else ''
            msg = f'the amendment must keep the prefix byte-identical ("{prefix}"){also} and change the line'
            raise TaskRefused(msg)
        if not ratified and new[3] and taskjournal.USER_RULING.match(new[7]) and new[7] != m[7]:
            msg = f'amend refused: {_HAND_MARKER}'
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
