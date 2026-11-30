"""THE JOURNAL'S LAYERS, RENDERED (#442 extension item 3, progressive disclosure): every view derives from the rows.

* Layer 1, ``TASK.md``: its frontmatter stays the source of the task's fields; the body below it is regenerated as
  ONE screen -- goal, state (the latest handoff or progress line), blockers (open items), user decisions pending
  (open items whose text starts ``user:``), next trains (the active rows on subject ``trains``) and the subjects;
* Layer 2, ``subjects/<key>.md``: one page per declared subject holding only its ACTIVE rows, user rows first;
* Layer 3, ``JOURNAL.md``: the full history, which IS the single source and is never rendered.

:func:`write_views` runs after every journal write, so a hand edit of a view is overwritten by the next one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from dev_lab.dev import taskjournal
from dev_lab.dev._task_gate import subjects
from dev_lab.dev.taskjournal import LINE

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.taskjournal import Record

__all__ = ['GENERATED', 'write_views']

#: The mark every generated view carries.
GENERATED: Final = '<!-- generated from JOURNAL.md by python -m dev_lab.dev.task; a hand edit is overwritten -->'
#: Rows listed per section of the one-screen layer 1, and the width of each.
_ROWS: Final = 8
_WIDTH: Final = 160


def _clip(text: str) -> str:
    return text if len(text) <= _WIDTH else f'{text[: _WIDTH - 3]}...'


def _section(title: str, rows: list[str]) -> list[str]:
    more = [f'- +{len(rows) - _ROWS} more'] if len(rows) > _ROWS else []
    return [f'## {title}', '', *(_clip(r) for r in rows[:_ROWS]), *more, *([] if rows else ['- none']), '']


def _state(text: str) -> str:
    """The latest handoff, else the latest progress or opened line of the journal *text*."""
    lines = [m for line in text.splitlines() if (m := LINE.match(line)) and m[2] in {'handoff', 'progress', 'opened'}]
    handoffs = [m for m in lines if m[2] == 'handoff']
    last = (handoffs or lines or [None])[-1]
    return f'{last[1]} {last[2]}: {last[7]}' if last else 'nothing journaled yet'


def _rows(found: Record, numbers: list[int]) -> list[str]:
    journal = found.journal
    texts = {n: (d, t) for n, d, t in journal.decisions}
    order = sorted(numbers, key=lambda n: (journal.authority.get(n) != 'user', n))
    return [f'- D{n} ({texts[n][0]}) [{journal.authority.get(n, "?")}] {texts[n][1]}' for n in order]


def _head(found: Record, text: str, keys: tuple[str, ...]) -> str:
    items = found.open_items
    trains = taskjournal.active_on(found.journal, 'trains')
    texts = {n: t for n, _, t in found.journal.decisions}
    body = [
        f'# {found.slug}', '', f'Goal: {found.goal}', '', GENERATED, '',
        *_section('State', [f'- {_state(text)}']),
        *_section('Blockers', [f'- O{i.n} {i.text}' for i in items if not i.text.startswith('user:')]),
        *_section('User decisions pending', [f'- O{i.n} {i.text}' for i in items if i.text.startswith('user:')]),
        *_section('Next trains', [f'- D{n} {texts[n]}' for n in reversed(trains)]),
        *_section('Subjects', [
            f'- {k} ({len(taskjournal.active_on(found.journal, k))} active): subjects/{k}.md' for k in keys
        ]),
        'Full history: JOURNAL.md', '',
    ]  # fmt: skip
    return '\n'.join(body)


def write_views(found: Record) -> list[Path]:
    """Regenerate layers 1 and 2 of *found* from its journal; the files written."""
    folder, keys = found.dir, subjects(found.dir)
    journal_file = folder / 'JOURNAL.md'
    text = journal_file.read_text(encoding='utf-8') if journal_file.is_file() else ''
    head_file = folder / 'TASK.md'
    parts = head_file.read_text(encoding='utf-8').split('---', 2)
    head_file.write_text(f'---{parts[1]}---\n\n{_head(found, text, keys)}', encoding='utf-8', newline='\n')
    pages = folder / 'subjects'
    pages.mkdir(exist_ok=True)
    for stale in pages.glob('*.md'):
        if stale.stem not in keys:
            stale.unlink()
    written = [head_file]
    for key in keys:
        rows = _rows(found, taskjournal.active_on(found.journal, key)) or ['- no active row']
        page = pages / f'{key}.md'
        page.write_text('\n'.join([f'# {found.slug}: {key}', '', GENERATED, '', *rows, '']), 'utf-8', newline='\n')
        written.append(page)
    return written
