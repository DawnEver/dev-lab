"""THE ASKER LINE -- what a request status's description says: who asked, its paths, deadline and pins.

A request is one commit status (:mod:`dev_lab.dev.forgerequest`); its description is the line
:func:`request_line` writes and :func:`parse_line` reads back::

    asked by alice; paths tests/test_a.py,tests/test_b.py; until 2026-12-05T10:00:00+00:00

The line NEVER carries a command: only fields from a closed set, so an unknown field is no request.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ['MARK_LABEL', 'SEAT_LABEL', 'TASK_LABEL', 'Asked', 'parse_line', 'request_line']

#: The label a request pinned to a research seat's account carries on its job (``seat`` in its line).
SEAT_LABEL: Final = 'seat:'
#: The label a pinned request's task rides on its job (``task`` in its line).
TASK_LABEL: Final = 'task:'
#: The label the marker a test request selects by rides on its job (``mark`` in its line).
MARK_LABEL: Final = 'mark:'
#: The asker line's head and its field separator (:func:`request_line`).
_ASKED_BY: Final = 'asked by '
_FIELDS: Final = '; '
#: What a path in the line may not hold: the line's own separators.
_NOT_IN_LINE: Final = frozenset(',;')


@dataclass(frozen=True)
class Asked:
    """What an asker line says: who asked, the paths, the deadline, a research seat pin with its task, a host pin."""

    asker: str
    paths: tuple[str, ...] = ()
    deadline: datetime | None = None
    seat: str = ''
    task: str = ''
    host: str = ''
    mark: str = ''

    @property
    def labels(self) -> tuple[str, ...]:
        """The labels a request rides on: its seat and task (``forge request --seat``), and the marker it selects by."""
        named = ((SEAT_LABEL, self.seat), (TASK_LABEL, self.task), (MARK_LABEL, self.mark))
        return tuple(f'{label}{value}' for label, value in named if value)


def request_line(
    asker: str,
    paths: Sequence[str] = (),
    *,
    deadline: datetime | None = None,
    seat: str = '',
    task: str = '',
    host: str = '',
    mark: str = '',
) -> str:
    """The asker line a request status carries: ``asked by <user>; paths a,b; until <iso>; seat <s>; task <t>``.

    Each field but the asker is absent when empty; ``host <card>`` pins it to one host card, vouched by the forge
    login that posted it (:func:`dev_lab.dev.forgeorigin.vouched`). A path holding ``,`` or ``;`` cannot be said in
    it, nor a seat, task, host or mark holding a space or ``;``: refused. *mark* is the ONE pytest marker a test
    request runs of its files.
    """
    if bad := [one for one in (seat, task, host, mark) if set(one) & {' ', ';'}]:
        msg = f'a request seat, task, host or mark may not hold a space or ";": {bad}'
        raise ValueError(msg)
    if bad := [path for path in paths if _NOT_IN_LINE & set(path) or not path]:
        msg = f'a request path may not be empty nor hold "," or ";": {bad}'
        raise ValueError(msg)
    fields = [f'{_ASKED_BY}{asker or "-"}']
    fields += [f'paths {",".join(paths)}'] if paths else []
    fields += [f'until {deadline.isoformat(timespec="seconds")}'] if deadline is not None else []
    fields += [f'seat {seat}'] if seat else []
    fields += [f'task {task}'] if task else []
    fields += [f'host {host}'] if host else []
    fields += [f'mark {mark}'] if mark else []
    return _FIELDS.join(fields)


def parse_line(text: str) -> Asked | None:
    """The :class:`Asked` an asker line states; ``None`` for any other description (a claim, a verdict)."""
    if not text.startswith(_ASKED_BY):
        return None
    head, *rest = text.split(_FIELDS)
    found: dict[str, str] = {}
    for field in rest:
        key, _, value = field.partition(' ')
        if key not in {'paths', 'until', 'seat', 'task', 'host', 'mark'} or not value or key in found:
            return None
        found[key] = value
    asker = head.removeprefix(_ASKED_BY)
    deadline = None
    if 'until' in found:
        try:
            deadline = datetime.fromisoformat(found['until'])
        except ValueError:
            return None
        if deadline.tzinfo is None:
            return None
    paths = tuple(found['paths'].split(',')) if 'paths' in found else ()
    seat, task, host, mark = (found.get(key, '') for key in ('seat', 'task', 'host', 'mark'))
    if mark and not mark.isidentifier():  # one marker's name, never an expression: the line carries no option
        return None
    return Asked('' if asker == '-' else asker, paths, deadline, seat, task, host, mark)


# the asker line, split from forgerequest at the module-size band (2026-12-21)
__provenance__ = ('original',)
