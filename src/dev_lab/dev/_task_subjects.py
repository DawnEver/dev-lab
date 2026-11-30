"""PRIOR RULINGS FIRST, AS A GATE: every decision names its subjects, and a subject's active rulings are read first.

Split out of :mod:`dev_lab.dev.task` along its own seam: that module writes the journal; this one owns the task's
CLOSED SUBJECT TABLE (``subjects.toml`` beside ``TASK.md``: one ``[<key>]`` table per subject with ``title`` and the
``keywords`` the migration matches) and the gates a decision passes before its row is written (:func:`check`):

* ``SUBJECT-TABLE-MISSING`` / ``SUBJECT-UNTAGGED`` -- no table, or a decision row carrying no ``subject`` mark: the
  table and the tags arrive once, through ``migrate-subjects`` (FORMATS-MIGRATE-ONCE);
* ``SUBJECT-REQUIRED`` / ``SUBJECT-UNDECLARED`` / ``SUBJECT-NOT-NEW`` -- (c): no ``--subject``, or one outside the
  table; ``--new-subject`` declares it in the same step and is refused for a key already declared;
* ``USER-WORDS-MISSING`` / ``USER-RULING-SUPERSEDED`` -- (b): a ``user`` row quotes the user; an ``integrator`` row
  never supersedes a ``user`` one (a row with no ``authority`` mark counts as the user's);
* ``PRIOR-RULINGS-UNREAD`` -- (a): every ACTIVE row (not wholly superseded) of each subject is superseded or cited.

:func:`view` is the active rulings, user first; :func:`summarize` writes the generated summary into ``TASK.md``;
:func:`propose` and :func:`apply` are the one-time migration of a journal written before subjects.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Final, NoReturn, cast

from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev.taskjournal import CITED, LINE, scan, stems, superseded

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_lab.dev.taskjournal import Journal, Record

__all__ = [
    'AUTHORITIES',
    'PROPOSAL',
    'TABLE',
    'apply',
    'check',
    'declare',
    'mark',
    'propose',
    'summarize',
    'table',
    'view',
]

#: The closed subject table, beside ``TASK.md``.
TABLE: Final = 'subjects.toml'
#: The migration's proposal, beside ``TASK.md``; never committed, removed when applied.
PROPOSAL: Final = 'subjects-proposal.toml'
#: Who may rule: the user (quoted) or the integrator.
AUTHORITIES: Final = ('user', 'integrator')
#: A subject key: kebab-case, as a task slug.
_KEY: Final = re.compile(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)*')
_MIGRATE: Final = 'python -m dev_lab.dev.task migrate-subjects --propose, review the file, then --apply <file>'
_BEGIN: Final = '<!-- BEGIN generated rulings: python -m dev_lab.dev.task rulings; never edit by hand -->'
_END: Final = '<!-- END generated rulings -->'
#: Prose that names a supersession, for the migration's proposal only.
_PROSE_SUPERSEDES: Final = re.compile(
    r'\b(?:supersedes?|superseding|replaces?|overrides?|reverses?|retires?)\s+((?:D\d+(?::\d+)?(?:\s*(?:,|and)\s*)?)+)',
    re.IGNORECASE,
)
_CLIP: Final = 100


def table(folder: Path) -> dict[str, dict[str, object]] | None:
    """The subject table of the task at *folder*, ``None`` when it declares none."""
    file = folder / TABLE
    return tomllib.loads(file.read_text(encoding='utf-8')) if file.is_file() else None


def declare(folder: Path, key: str) -> None:
    """Append subject *key* to *folder*'s table (``--new-subject``)."""
    with (folder / TABLE).open('a', encoding='utf-8', newline='\n') as out:
        out.write(f'\n[{key}]\ntitle = "{key}"\nkeywords = []\n')


def mark(
    subjects: Sequence[str], authority: str, *, standing: bool = False, supersedes: Sequence[str] = (),
    cites: Sequence[str] = (),
) -> str:  # fmt: skip
    """The bracket of a decision row: ``subject a, b; authority user; standing; supersedes D1; cites D2``."""
    parts = [f'subject {", ".join(subjects)}', f'authority {authority}', *(['standing'] if standing else [])]
    parts += [f'{name} {", ".join(ids)}' for name, ids in (('supersedes', supersedes), ('cites', cites)) if ids]
    return '; '.join(parts)


def _active(journal: Journal) -> list[int]:
    """The decisions not wholly superseded."""
    replaced = superseded(journal)
    return [n for n, _, _ in journal.decisions if f'D{n}' not in replaced]


def _authority(journal: Journal, n: int) -> str:
    """Who ruled D*n*; a row with no mark counts as the user's (the conservative reading)."""
    return journal.authority.get(n, 'user')


def _line(journal: Journal, n: int) -> str:
    text = next(t for m, _, t in journal.decisions if m == n)
    return f'D{n} [{_authority(journal, n)}]: {text if len(text) <= _CLIP else text[: _CLIP - 3] + "..."}'


def _user_first(journal: Journal, rows: Sequence[int]) -> list[int]:
    return sorted(rows, key=lambda n: (_authority(journal, n) != 'user', n))


def _refuse(rule: str, said: str) -> NoReturn:
    msg = f'task decide refused ({rule}): {said}'
    raise TaskRefused(msg)


def _require_table(found: Record) -> dict[str, dict[str, object]]:
    declared = table(found.dir)
    if declared is None:
        _refuse(
            'SUBJECT-TABLE-MISSING',
            f'{found.slug} declares no closed subject table, so no prior ruling can be found by subject.\nDoor: '
            f'write {(found.dir / TABLE).as_posix()} (one [<key>] per subject: title = "...", keywords = [...]); a '
            f'journal holding decisions tags them with {_MIGRATE}',
        )
    untagged = [f'D{n}' for n, _, _ in found.journal.decisions if n not in found.journal.subjects]
    if untagged:
        _refuse(
            'SUBJECT-UNTAGGED',
            f'{found.slug} holds decisions with no subject mark ({", ".join(untagged)}), so the gate cannot see '
            f'them.\nDoor: {_MIGRATE}',
        )
    return declared


def _check_keys(slug: str, declared: dict[str, dict[str, object]], subjects: Sequence[str], *,
                new_subject: bool) -> None:  # fmt: skip
    """Gate (c): *subjects* named, each declared (or, with *new_subject*, each new)."""
    keys = ', '.join(sorted(declared))
    if not subjects:
        _refuse('SUBJECT-REQUIRED', f'a decision names its subjects.\nDoor: --subject <key>, one of: {keys}')
    for key in subjects:
        if new_subject and key in declared:
            _refuse(
                'SUBJECT-NOT-NEW',
                f'{key!r} is declared already, so its prior rulings stand.\nDoor: drop --new-subject; '
                f'python -m dev_lab.dev.task rulings --subject {key}',
            )
        if not new_subject and key not in declared:
            _refuse(
                'SUBJECT-UNDECLARED',
                f'{key!r} is no subject of {slug} (declared: {keys}).\nDoor: one of those, or --new-subject '
                'to declare it with this decision',
            )
        if not _KEY.fullmatch(key):
            _refuse('SUBJECT-UNDECLARED', f'{key!r} is no kebab-case subject key.\nDoor: --subject <a-key>')


def check(
    found: Record, *, subjects: Sequence[str], authority: str, user_words: str, supersedes: Sequence[str],
    cites: Sequence[str], new_subject: bool,
) -> None:  # fmt: skip
    """Refuse decision of *found* by the rule it breaks (module doc); return when every gate passes."""
    declared, journal = _require_table(found), found.journal
    _check_keys(found.slug, declared, subjects, new_subject=new_subject)
    if authority not in AUTHORITIES:
        _refuse('AUTHORITY', f'{authority!r} is no authority.\nDoor: --authority {" or ".join(AUTHORITIES)}')
    if authority == 'user' and not user_words.strip():
        _refuse(
            'USER-WORDS-MISSING',
            'a user ruling quotes the user.\nDoor: --user-words "<the user\'s words>", or --authority integrator',
        )
    numbers = {int(m[1]) for c in (*supersedes, *cites) if (m := CITED.fullmatch(c))}
    if authority == 'integrator':
        users = [c for c in supersedes if (m := CITED.fullmatch(c)) and _authority(journal, int(m[1])) == 'user']
        if users:
            _refuse(
                'USER-RULING-SUPERSEDED',
                f"an integrator ruling may not supersede the user's {', '.join(users)}:\n"
                + '\n'.join(f'  {_line(journal, int(c.split(":")[0][1:]))}' for c in users)
                + '\nDoor: ask the user; record their answer with --authority user --user-words "<their words>"',
            )
    unread = [n for n in _active(journal) if n not in numbers and set(journal.subjects.get(n, ())) & set(subjects)]
    if unread:
        _refuse(
            'PRIOR-RULINGS-UNREAD',
            f'{", ".join(subjects)} hold active rulings this decision neither supersedes nor cites:\n'
            + '\n'.join(f'  {_line(journal, n)}' for n in _user_first(journal, unread))
            + '\nDoor: read them, then name each with --cites D<n> (it stands) or --supersedes D<n> (it is replaced)',
        )


def view(found: Record, subject: str | None) -> list[str]:
    """The ACTIVE rulings of *found* (of *subject* when given), user rows first, one line each."""
    declared, journal = _require_table(found), found.journal
    if subject is not None and subject not in declared:
        msg = f'{subject!r} is no subject of {found.slug} (declared: {", ".join(sorted(declared))})'
        raise TaskRefused(msg)
    rows = [n for n in _active(journal) if subject is None or subject in journal.subjects.get(n, ())]
    return [_line(journal, n) for n in _user_first(journal, rows)]


def summarize(found: Record) -> None:
    """Rewrite the generated rulings summary of *found*'s ``TASK.md`` (appended when it has none)."""
    declared = table(found.dir) or {}
    journal = scan((found.dir / 'JOURNAL.md').read_text(encoding='utf-8'))
    active = _active(journal)
    lines = [_BEGIN, '## Active rulings by subject (user first)', '']
    for key, row in declared.items():
        rows = _user_first(journal, [n for n in active if key in journal.subjects.get(n, ())])
        said = ', '.join(f'D{n} [{_authority(journal, n)}]' for n in rows) or 'none'
        lines.append(f'- {key} ({row.get("title", key)}): {said}')
    block = '\n'.join([*lines, _END])
    head = (found.dir / 'TASK.md').read_text(encoding='utf-8')
    if _BEGIN in head and _END in head:
        start, end = head.index(_BEGIN), head.index(_END) + len(_END)
        head = head[:start] + block + head[end:]
    else:
        head = head.rstrip('\n') + '\n\n' + block + '\n'
    (found.dir / 'TASK.md').write_text(head, encoding='utf-8', newline='\n')


def _keywords(row: dict[str, object]) -> list[str]:
    """The ``keywords`` of one subject table row, as strings."""
    words = row.get('keywords')
    return [str(w) for w in cast('list[object]', words)] if isinstance(words, list) else []


def _guess(journal: Journal, n: int, text: str, declared: dict[str, dict[str, object]]) -> dict[str, object]:
    """A proposal row for D*n*: its marks where it has them, else the keyword heuristics."""
    have = stems(text)
    subjects = journal.subjects.get(n) or [
        k for k, row in declared.items() if any(stems(str(w)) <= have for w in _keywords(row))
    ]
    prose = [c for m in _PROSE_SUPERSEDES.finditer(text) for c in re.findall(r'D\d+(?::\d+)?', m[1]) if c != f'D{n}']
    return {
        'id': f'D{n}',
        'first_line': text if len(text) <= _CLIP else text[: _CLIP - 3] + '...',
        'subjects': list(subjects),
        'authority': journal.authority.get(n)
        or ('user' if re.search(r'\buser\b', text, re.IGNORECASE) else 'integrator'),
        'supersedes': list(journal.supersedes.get(n) or prose),
    }


def propose(found: Record) -> Path:
    """Write the migration proposal of *found* (every decision to subjects, authority, supersedes); its path."""
    declared = table(found.dir)
    if declared is None:
        _refuse(
            'SUBJECT-TABLE-MISSING',
            f"the proposal matches each row against the subjects' keywords.\nDoor: write "
            f'{(found.dir / TABLE).as_posix()} first (one [<key>] per subject: title = "...", keywords = [...])',
        )
    out = [
        f'# The subject migration of {found.slug}: review each row, then',
        f'# python -m dev_lab.dev.task --task {found.slug} migrate-subjects --apply <this file>',
        '# Guessed by keyword and prose; a row with subjects = [] must be given one before it applies.',
    ]
    for n, _, text in found.journal.decisions:
        row = _guess(found.journal, n, text, declared)
        out += ['', '[[row]]', *(f'{k} = {json.dumps(v, ensure_ascii=False)}' for k, v in row.items())]
    file = found.dir / PROPOSAL
    file.write_text('\n'.join(out) + '\n', encoding='utf-8', newline='\n')
    return file


def apply(found: Record, proposal: Path) -> None:
    """Rewrite every decision row of *found* with the marks *proposal* gives it; refused whole on any bad row."""
    declared, journal = table(found.dir) or {}, found.journal
    rows = {str(r.get('id')): r for r in tomllib.loads(proposal.read_text(encoding='utf-8')).get('row', [])}
    numbers = {n for n, _, _ in journal.decisions}
    for n in sorted(numbers):
        row = rows.get(f'D{n}')
        where = f'proposal {proposal.as_posix()}: D{n}'
        if row is None:
            msg = f'{where} is missing; the migration tags every decision. Door: re-run --propose'
            raise TaskRefused(msg)
        if not row.get('subjects') or any(k not in declared for k in row['subjects']):
            msg = f'{where} has no subject, or one outside {", ".join(declared)}. Door: give it one, then --apply'
            raise TaskRefused(msg)
        if row.get('authority') not in AUTHORITIES:
            msg = f'{where} has no authority {" or ".join(AUTHORITIES)}. Door: set it, then --apply'
            raise TaskRefused(msg)
        if bad := [c for c in row.get('supersedes', []) if not ((m := CITED.fullmatch(c)) and int(m[1]) in numbers)]:
            msg = f'{where} supersedes {", ".join(bad)}, no decision of {found.slug}. Door: fix it, then --apply'
            raise TaskRefused(msg)
    lines = (found.dir / 'JOURNAL.md').read_text(encoding='utf-8').splitlines()
    for i, line in enumerate(lines):
        if (m := LINE.match(line)) is None or not m[3]:
            continue
        n, row = int(m[3]), rows[f'D{m[3]}']
        bracket = mark(row['subjects'], row['authority'], standing=n in journal.standing,
                       supersedes=row.get('supersedes', []), cites=journal.cites.get(n, ()))  # fmt: skip
        lines[i] = f'- {m[1]} D{n} [{bracket}]: {m[7]}'
    (found.dir / 'JOURNAL.md').write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
    summarize(found)
    proposal.unlink()
