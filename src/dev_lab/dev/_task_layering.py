"""THE JOURNAL'S ONE-TIME MOVE TO THE LAYERED SHAPE (FORMATS-MIGRATE-ONCE, #442 extension item 3).

:func:`propose` reads a task's retired-shape decision rows and PROPOSES, per row, its subjects, its authority and its
supersession links into a reviewable TOML file; nothing in the ledger changes. The guesses are deliberately plain:

* subject -- each ``topics.toml`` key whose stems or synonyms the row holds, else the row's lead phrase before its
  first ``:`` (at most three words, snake_case), else ``general``;
* authority -- ``user`` when the row says the user ruled, directed, decided, approved or asked; else ``integrator``;
* supersedes -- the row's existing ``supersedes`` data plus every EARLIER id a prose verb (supersedes, replaces,
  overrides, reverses, retires) names.

The integrator edits the file, then :func:`apply` rewrites every decision row in the new bracket (date, id, text and
``standing`` kept byte-identical), writes the closed subject table and refuses a stale or incomplete proposal, an
already layered journal, or an integrator row superseding a user row -- all before the first write. The task door
(:mod:`dev_lab.dev.task`) commits and renders the views.
"""

from __future__ import annotations

import re
import tomllib
from typing import TYPE_CHECKING, Any, Final, cast

from dev_lab.dev import taskjournal
from dev_lab.dev._task_gate import AUTHORITIES, authority_wall, write_subjects
from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev.taskjournal import LINE

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.taskjournal import Record

__all__ = ['apply', 'propose']

_USER: Final = re.compile(r'\b(?:user|owner)\b[^.;]{0,20}?\b(?:rul|direct|decid|approv|ask)', re.IGNORECASE)
_PROSE: Final = re.compile(
    r'\b(?:supersed|replac|overrid|revers|retir)\w*\s+((?:D\d+(?::\d+)?(?:\s*(?:,|and)\s*)?)+)', re.IGNORECASE
)
_LEAD_WORDS: Final = 3


def _subjects(text: str, topics: dict[str, list[str]]) -> list[str]:
    have = taskjournal.stems(text)
    hits = [k for k, syn in topics.items() if any(taskjournal.stems(t) <= have for t in (k, *syn))]
    lead, colon, _ = text.partition(':')
    words = re.findall(r'[a-z0-9]+', lead.lower())
    if not hits and colon and 0 < len(words) <= _LEAD_WORDS:
        hits = ['_'.join(words)]
    return [re.sub(r'[^a-z0-9_]', '_', h.lower()) for h in hits] or ['general']


def _quoted(text: str) -> str:
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"') + '"'


def propose(found: Record) -> str:
    """The reviewable proposal (TOML) tagging every decision row of *found*; refused when nothing is to migrate."""
    journal = found.journal
    if not journal.unshaped:
        msg = f'{found.slug} is already in the layered shape: the journal migrates once'
        raise TaskRefused(msg)
    table = found.dir / 'topics.toml'
    topics = tomllib.loads(table.read_text(encoding='utf-8')) if table.is_file() else {}
    rows: list[str] = []
    keys: set[str] = set()
    for n, _, text in journal.decisions:
        named = [c.strip() for m in _PROSE.finditer(text) for c in re.findall(r'D\d+(?::\d+)?', m[1])]
        links = [c for c in dict.fromkeys([*journal.supersedes.get(n, ()), *named]) if int(c.split(':')[0][1:]) < n]
        tags = journal.subjects.get(n) or _subjects(text, topics)
        keys.update(tags)
        authority = journal.authority.get(n) or ('user' if _USER.search(text) else 'integrator')
        rows += [
            f'[D{n}]', f'subject = [{", ".join(map(_quoted, tags))}]', f'authority = "{authority}"',
            f'supersedes = [{", ".join(map(_quoted, links))}]', f'text = {_quoted(text)}', '',
        ]  # fmt: skip
    head = [
        f'# The layered-journal migration PROPOSED for task {found.slug}: review every row, edit subject, authority',
        '# and supersedes, then: python -m dev_lab.dev.task migrate --apply <this file> --task ' + found.slug,
        f'task = "{found.slug}"', f'subjects = [{", ".join(map(_quoted, sorted(keys)))}]', '',
    ]  # fmt: skip
    return '\n'.join([*head, *rows])


def _checked(found: Record, proposal: dict[str, Any]) -> taskjournal.Journal:
    """The journal *proposal* would produce, every row validated; refused naming the row."""
    journal = found.journal
    if not journal.unshaped:
        msg = f'{found.slug} is already in the layered shape: the journal migrates once'
        raise TaskRefused(msg)
    if journal.repeats:
        taskjournal.parse(found.dir.joinpath('JOURNAL.md').read_text(encoding='utf-8'))
    if proposal.get('task') != found.slug:
        msg = f'the proposal is for task {proposal.get("task")!r}, not {found.slug}'
        raise TaskRefused(msg)
    table = set(proposal.get('subjects', ()))
    tagged = taskjournal.Journal((), (), (), 1, 1, subjects={}, authority={})
    for n, _, text in journal.decisions:
        if not isinstance(raw := proposal.get(f'D{n}'), dict):
            msg = f'the proposal tags no D{n}.\nDoor: python -m dev_lab.dev.task migrate --propose (a fresh proposal)'
            raise TaskRefused(msg)
        row = cast('dict[str, Any]', raw)
        if row.get('text') != text:
            msg = f'the proposal is stale: D{n} text differs from the journal.\nDoor: migrate --propose again'
            raise TaskRefused(msg)
        subject = [str(s) for s in row.get('subject', ())]
        links = [str(c) for c in row.get('supersedes', ())]
        authority = str(row.get('authority'))
        if not subject or not set(subject) <= table or authority not in AUTHORITIES:
            msg = f'D{n}: subject must be non-empty keys of subjects {sorted(table)}; authority one of {AUTHORITIES}'
            raise TaskRefused(msg)
        if bad := [c for c in links if not taskjournal.CITED.fullmatch(c) or int(c.split(':')[0][1:]) >= n]:
            msg = f'D{n}: supersedes {bad} names no EARLIER decision'
            raise TaskRefused(msg)
        authority_wall(tagged, f'D{n}', authority, links)
        tagged.authority[n] = authority
        tagged.subjects[n] = tuple(subject)
        tagged.supersedes[n] = tuple(links)
    return tagged


def apply(found: Record, file: Path) -> int:
    """Rewrite *found*'s decision rows as the reviewed proposal *file* tags them; the rows rewritten."""
    tagged = _checked(found, tomllib.loads(file.read_text(encoding='utf-8')))
    journal_file = found.dir / 'JOURNAL.md'
    out: list[str] = []
    for line in journal_file.read_text(encoding='utf-8').splitlines():
        if (m := LINE.match(line)) and m[3]:
            n = int(m[3])
            marks = [f'subject {", ".join(tagged.subjects[n])}', f'authority {tagged.authority[n]}']
            marks += [f'supersedes {", ".join(tagged.supersedes[n])}'] if tagged.supersedes[n] else []
            marks += [f'{k} {", ".join(v[n])}' for k, v in (('cites', found.journal.cites),
                      ('retracts', found.journal.retracts)) if n in v]  # fmt: skip
            marks += ['standing'] if n in found.journal.standing else []
            out.append(f'- {m[1]} D{n} [{"; ".join(marks)}]: {m[7]}')
        else:
            out.append(line)
    text = '\n'.join(out) + '\n'
    taskjournal.parse(text)
    write_subjects(found.dir, {k for keys in tagged.subjects.values() for k in keys})
    journal_file.write_text(text, encoding='utf-8', newline='\n')
    return len(tagged.subjects)
