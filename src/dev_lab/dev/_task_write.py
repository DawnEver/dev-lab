"""THE JOURNAL WRITES of the task door (:mod:`dev_lab.dev.task`, which re-exports each verb as its stable API).

Split out of :mod:`dev_lab.dev.task` (2026-11-30, MODULE-SIZE-ALARM) along its own seam: that module opens and
closes tasks and runs the CLI; this one writes ONE task's journal -- :func:`append`, :func:`decide` (judged by
:mod:`._task_gate`), :func:`amend`, the layered-journal migration (:func:`migrate_propose`, :func:`migrate_apply`,
:mod:`._task_layering`) -- and reads it back by topic (:func:`rulings`, :func:`rebroadcast`). Every write re-renders
the views (:mod:`._task_views`) in the same commit.
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from typing import TYPE_CHECKING, Final

from dev_lab.dev import _task_broadcast, _task_gate, _task_layering, taskauthority, taskjournal
from dev_lab.dev._task_io import TaskRefused, commit, locked
from dev_lab.dev._task_record import append_line, one_line, open_record
from dev_lab.dev._task_views import write_views
from dev_lab.dev.taskjournal import LINE
from dev_lab.dev.taskledger import ledger

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

__all__ = [
    'JOURNAL_VERBS',
    'amend',
    'append',
    'decide',
    'migrate_apply',
    'migrate_propose',
    'rebroadcast',
    'rulings',
]

#: The append verbs and the tag each writes.
JOURNAL_VERBS: Final = {
    'log': 'progress',
    'decide': 'D',
    'open-item': 'O',
    'close-item': 'closed',
    'handoff': 'handoff',
}


def append(
    slug: str, verb: str, text: str, *, item: int | None = None, date: str | None = None, dry_run: bool = False,
    mark: str = '', seat: tuple[str, str] | None = None,
    check: Callable[[taskjournal.Record], tuple[str, ...]] | None = None,
) -> str:  # fmt: skip
    """Append ONE line of *verb* (:data:`JOURNAL_VERBS`) to *slug*'s journal and commit it; the line.

    A decision carries *mark* (``standing; supersedes D78:5``) in its bracket and is refused from a *seat*
    (default :func:`~dev_lab.dev.taskauthority.seat`) the task's ``deciders`` omits. *dry_run* validates and returns
    the line it would write, writing nothing. *check* judges a decision under the lock and returns the subjects it
    adds to the closed table (:func:`dev_lab.dev._task_gate.gate`). The views are re-rendered in the same commit.
    """
    if verb not in JOURNAL_VERBS:
        msg = f'{verb!r} is no journal verb; the verbs: {", ".join(JOURNAL_VERBS)}'
        raise TaskRefused(msg)
    root = ledger()
    one_line(text, 'a journal line')
    with locked(root):
        found = open_record(root, slug)
        journal, added = found.journal, ()
        if verb == 'decide':
            if check is None:
                msg = 'a decision is written by decide(), which judges its subjects and authority.\nDoor: task decide'
                raise TaskRefused(msg)
            if found.fields.get('deciders'):
                taskauthority.refuse_undeclared_decider(slug, found.fields, seat or taskauthority.seat())
            added = check(found)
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
            if verb == 'decide' and added:
                _task_gate.write_subjects(found.dir, (*_task_gate.subjects(found.dir), *added))
            write_views(open_record(root, slug))
            commit(root, f'chore(tasks): {slug} {label.split()[0]}', slug)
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
    slug: str, text: str, *, subjects: Sequence[str] = (), authority: str = 'integrator', new_subject: bool = False,
    supersedes: Sequence[str] = (), cites: Sequence[str] = (), retracts: Sequence[str] = (), standing: bool = False,
    broadcast: _task_broadcast.Broadcast | None = None, replace_hand_edit: bool = False,
    seat: tuple[str, str] | None = None, date: str | None = None, dry_run: bool = False,
) -> str:  # fmt: skip
    """Journal decision *text* of *slug*, its subjects, authority, links and standing mark as DATA; the line written.

    The row passes :func:`dev_lab.dev._task_gate.gate` first: declared subjects (*new_subject* declares them), every
    active row of each cited, and no *authority* ``integrator`` row over a user row.

    With *broadcast* the ONE step continues: the broadcast issue's body (``TASK.md`` ``broadcast:``) is read first
    and a hand edit refuses before anything is written (unless *replace_hand_edit*); then the row is journaled and
    committed, the body regenerated from the journal and one comment ``D<n>: <text> (supersedes ...)`` posted. No
    path broadcasts without the row. *dry_run* validates the row and reaches no forge.
    """
    found = open_record(ledger(), slug)
    cited = tuple(_cited(found, c) for c in supersedes)
    links = [(k, tuple(_cited(found, c) for c in v)) for k, v in (('supersedes', cited), ('cites', cites),
             ('retracts', retracts))]  # fmt: skip
    mark = '; '.join([
        f'subject {", ".join(subjects)}', f'authority {authority}',
        *(f'{k} {", ".join(v)}' for k, v in links if v), *(['standing'] if standing else []),
    ])  # fmt: skip

    def check(record: taskjournal.Record) -> tuple[str, ...]:
        return _task_gate.gate(record, subjects, authority, supersedes=cited, cites=cites, retracts=retracts,
                               new_subject=new_subject)  # fmt: skip

    number = _task_broadcast.issue_of(found) if broadcast is not None else 0
    if broadcast is not None and not dry_run and not replace_hand_edit:
        _task_broadcast.refuse_hand_edit(number, broadcast.view(number))
    line = append(slug, 'decide', text, date=date, dry_run=dry_run, mark=mark, seat=seat, check=check)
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


def migrate_propose(slug: str, out: Path) -> str:
    """Write the reviewable layered-journal proposal of *slug* to *out*; what to do next."""
    found = open_record(ledger(), slug, strict=False)
    out.write_text(_task_layering.propose(found), encoding='utf-8', newline='\n')
    return (
        f'[task] proposal for {slug} ({len(found.journal.decisions)} rows) at {out.as_posix()}: review it, then '
        f'python -m dev_lab.dev.task migrate --apply {out.as_posix()} --task {slug}'
    )


def migrate_apply(slug: str, file: Path) -> str:
    """Rewrite *slug*'s journal as the reviewed proposal *file* tags it, render the views and commit."""
    root = ledger()
    with locked(root):
        found = open_record(root, slug, strict=False)
        rows = _task_layering.apply(found, file)
        digest = hashlib.sha256(file.read_bytes()).hexdigest()[:12]
        append_line(found, 'progress', f'journal migrated to the layered shape: {rows} rows (sha256:{digest})', None)
        write_views(open_record(root, slug))
        commit(root, f'chore(tasks): {slug} journal layered', slug)
    return f'[task] {slug}: {rows} decision rows migrated; views at {(root / slug).as_posix()}'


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
        write_views(open_record(root, slug, strict=False))
        commit(root, f'chore(tasks): {slug} amend line {number}', slug)
    return line
