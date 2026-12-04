"""The journal verbs of :mod:`dev_lab.dev.task`: append a line, decide with its supersede links, amend a line.

Split from :mod:`dev_lab.dev.task` (MODULE-SIZE-ALARM): every verb that writes ONE journal line of an open task, and
the decision reads (rulings, the broadcast regenerated from the journal).
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from collections.abc import Sequence
from typing import Final

from dev_lab.dev import _task_broadcast, taskdecider, taskjournal
from dev_lab.dev._task_io import TaskRefused, commit, locked
from dev_lab.dev._task_record import append_line, one_line, open_record
from dev_lab.dev.taskjournal import LINE
from dev_lab.dev.taskledger import ledger

__all__ = ['JOURNAL_VERBS', 'amend', 'append', 'decide', 'rebroadcast', 'rulings']

#: The append verbs and the tag each writes.
JOURNAL_VERBS: Final = {
    'log': 'progress',
    'decide': 'D',
    'open-item': 'O',
    'close-item': 'closed',
    'handoff': 'handoff',
}
#: A decision text pasted with its own id in front (``D505: (user ...``): the id is the journal's to mint, and left in
#: place it hides the ``(user`` marker that makes the row a user ruling.
_OWN_ID: Final = re.compile(r'^\s*D\d+\s*:\s*')


def append(
    slug: str, verb: str, text: str, *, item: int | None = None, date: str | None = None, dry_run: bool = False,
    mark: str = '', seat: tuple[str, str] | None = None,
) -> str:  # fmt: skip
    """Append ONE line of *verb* (:data:`JOURNAL_VERBS`) to *slug*'s journal and commit it; the line.

    A decision carries *mark* (``standing; supersedes D78:5``) in its bracket and is refused from a *seat*
    (default :func:`~dev_lab.dev.taskdecider.seat`) the task's ``deciders`` omits. *dry_run* validates and returns
    the line it would write, writing nothing.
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
                taskdecider.refuse_undeclared_decider(slug, found.fields, seat or taskdecider.seat())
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
            commit(root, f'chore(tasks): {slug} {label.split()[0]}', f'{slug}/JOURNAL.md')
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
    slug: str, text: str, *, supersedes: Sequence[str] = (), standing: bool = False,
    broadcast: _task_broadcast.Broadcast | None = None, replace_hand_edit: bool = False,
    seat: tuple[str, str] | None = None, date: str | None = None, dry_run: bool = False,
) -> str:  # fmt: skip
    """Journal decision *text* of *slug*, its supersede links and standing mark as DATA; the line written.

    With *broadcast* the ONE step continues: the broadcast issue's body (``TASK.md`` ``broadcast:``) is read first
    and a hand edit refuses before anything is written (unless *replace_hand_edit*); then the row is journaled and
    committed, the body regenerated from the journal and one comment ``D<n>: <text> (supersedes ...)`` posted. No
    path broadcasts without the row. *dry_run* validates the row and reaches no forge. A leading ``D<n>:`` in *text*
    is stripped: the journal mints the id, and the user's words start after it.
    """
    text = _OWN_ID.sub('', text, count=1)
    found = open_record(ledger(), slug)
    cited = tuple(_cited(found, c) for c in supersedes)
    mark = '; '.join([*(['standing'] if standing else []), *([f'supersedes {", ".join(cited)}'] if cited else [])])
    number = _task_broadcast.issue_of(found) if broadcast is not None else 0
    if broadcast is not None and not dry_run and not replace_hand_edit:
        _task_broadcast.refuse_hand_edit(number, broadcast.view(number))
    line = append(slug, 'decide', text, date=date, dry_run=dry_run, mark=mark, seat=seat)
    if broadcast is not None and not dry_run:
        after = open_record(ledger(), slug)
        minted = max(n for n, _, _ in after.journal.decisions)
        said = f'D{minted}: {text}' + (f' (supersedes {", ".join(cited)})' if cited else '')
        _task_broadcast.publish(after, broadcast, comment=said)
    return line


def rulings(slug: str, words: Sequence[str], *, live_only: bool = False) -> str:
    """The decisions of *slug* on the topic *words* (``topics.toml`` in the task folder declares synonyms)."""
    found = open_record(ledger(), slug, strict=False)
    table = found.dir / 'topics.toml'
    synonyms = tomllib.loads(table.read_text(encoding='utf-8')) if table.is_file() else {}
    lines = taskjournal.rulings(found.journal, words, synonyms, live_only=live_only)
    return '\n'.join(lines) if lines else f'no ruling of {slug} matches {" ".join(words) or "(any)"}'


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
