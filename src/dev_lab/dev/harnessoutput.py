"""HARNESS-OUTPUT-IS-NO-RECORD: a background command's result read from the harness temp dir gets the in-tree door.

A harness parks a background command's output at ``<temp>/claude/<project>/<session>/tasks/<id>.output`` and agents
read it there -- a file outside every checkout that no sweep, search or later session sees, and that the harness
deletes with the session. WRITES-STAY-IN-THE-TREE judges only the command text an agent writes, so the harness's own
write is no refusal; the READ is where the door can be named. A HINT, never a refusal: the file is the only place the
running command's output exists right now.

Two halves name the same door: the deny row :data:`dev_lab.dev._deny_harnessoutput_row.HARNESS_OUTPUT_IS_NO_RECORD`
(a shell ``cat``/``tail``/``grep`` of such a path) and this module's ``PreToolUse`` hook on the ``Read`` tool.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any, Final, TextIO, cast

from lab_commons.log import emit

__all__ = ['HAZARD', 'PATTERN', 'REMEDY', 'RULE_ID', 'main']

RULE_ID: Final = 'HARNESS-OUTPUT-IS-NO-RECORD'
#: A harness task's output file, in either separator and any case of ``Temp`` (JS and Python spell it alike).
PATTERN: Final = (
    r'(?:[Tt][Ee][Mm][Pp]|tmp)[\\/]+claude[\\/]+(?:[^\s"\'\\/]+[\\/]+)+tasks[\\/]+[^\s"\'\\/]+\.output(?![\w.])'
)
HAZARD: Final = (
    "a background command's result read from the harness temp dir is outside every checkout and gone with the "
    'session, so nothing after this turn can cite it.'
)
REMEDY: Final = (
    "Read it now if you must, then keep the record in the tree: tee the command's output into "
    'output/logs/<yy>/<mm>/<dd>/<action>/ (e.g. <command> 2>&1 | tee output/logs/<yy>/<mm>/<dd>/<action>/<name>.log) '
    'and read it there.'
)
_FOUND: Final = re.compile(PATTERN)


def hint(path: str) -> str:
    """The hint for a read of *path*, or ``''`` when *path* is no harness task output."""
    if not _FOUND.search(path.replace('\\', '/')):
        return ''
    return f'{RULE_ID}: {HAZARD}\n{REMEDY}\ndetails: docs-src/dev/refusals.md#harness-output-is-no-record (dev-lab)'


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """The ``PreToolUse`` hook on ``Read``: hint the in-tree door for a harness task output; never blocks."""
    del argv
    try:
        payload = json.load(stdin or sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict) or cast('dict[str, Any]', payload).get('tool_name') != 'Read':
        return 0
    tool_input: object = cast('dict[str, Any]', payload).get('tool_input')
    path = cast('dict[str, Any]', tool_input).get('file_path') if isinstance(tool_input, dict) else ''
    if said := hint(str(path or '')):
        answer = {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'additionalContext': said}}
        emit(json.dumps(answer))  # the hook answer is this module's whole stdout
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
