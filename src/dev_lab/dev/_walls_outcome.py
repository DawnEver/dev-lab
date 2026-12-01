"""The OUTCOME of a tool call as a hook payload states it: FAILED, SUCCEEDED or UNKNOWN, and the text to inspect.

The walls hook (:mod:`dev_lab.dev.walls`) reads a refusal out of a tool call's outcome. Harnesses state the outcome
differently, and one states none, so it is classified here BEFORE any line of output is read -- three ways, never two:

* FAILED -- the payload SAYS so: a non-empty top-level ``error`` (Claude Code's ``PostToolUseFailure``, a tool denial
  on any harness), or an explicit NON-ZERO exit status (:func:`exit_status`; also a leading ``Exit code N`` line, the
  form a harness prints). An empty ``error`` says nothing and masks nothing. The failed call's text is inspected with
  EVERY refusal pattern of :mod:`walls`: a rule line, a hook-error wrapper, a harness denial, a door's
  ``<door>: refused`` line.
* SUCCEEDED -- an explicit ZERO exit status. Nothing is inspected: what a successful call printed is output.
* UNKNOWN -- no error and no status. This is not a guess: Codex 0.172.0 hands a shell call's ``PostToolUse`` hook the
  command's output as ONE SCALAR STRING and no exit status (read at tag ``rust-v0.172.0``: ``ExecCommandToolOutput::
  post_tool_use_response`` in ``codex-rs/core/src/tools/context.rs`` returns ``JsonValue::String``, keeping
  ``exit_code`` for Code Mode only; ``command_input`` in ``codex-rs/hooks/src/events/post_tool_use.rs`` adds none),
  and Claude Code's ``PostToolUse`` carries none either. Identical output of an exit 0 and of a non-zero call cannot
  be told apart here, so failure is NEVER inferred from free-form output: only the STRUCTURED lines the family's own
  refusal printers emit in a fixed form are inspected -- a ``<RULE-ID>:`` line LEADING the text (optionally behind
  the harness's ``<Event>:<Tool> hook error:``), and a ``[githooks] <stage>: refused`` line at a line start. The
  heuristic patterns -- ``<word>: refused`` anywhere, a denial word in prose, a hook-error line below other output --
  never apply to UNKNOWN: a docstring's ``Raises:``/``Refused:``, a quoted ``door=``, a comment naming a refusal are
  what a listing prints.

Each text is one stream; a refusal LEADS its stream, so the streams of a response are inspected one by one.
"""

from __future__ import annotations

import json
import re
from enum import StrEnum
from typing import Any, Final, cast

__all__ = ['EXIT_KEYS', 'Outcome', 'exit_status', 'outcome']

#: The names an exit status is carried under, across harnesses and their response shapes.
EXIT_KEYS: Final = ('exit_code', 'exitCode', 'returncode', 'return_code', 'exit_status')
#: Where a call's own text is in a response table, most specific first.
_TEXT_KEYS: Final = ('stderr', 'aggregated_output', 'aggregatedOutput', 'output', 'stdout')
#: The harness's first line of a failed shell call: its status, stated in the text.
_EXIT_LINE: Final = re.compile(r'\s*Exit code (-?\d+)\b')


class Outcome(StrEnum):
    """What the payload states about how the call ended (module docstring)."""

    FAILED = 'failed'
    SUCCEEDED = 'succeeded'
    UNKNOWN = 'unknown'


def _table(response: object) -> dict[str, Any]:
    """*response* as a table: itself, a JSON object it is the text of, else empty (a scalar is text, not a table)."""
    if isinstance(response, str) and response.lstrip().startswith('{'):
        try:
            response = json.loads(response)
        except ValueError:
            return {}
    return cast('dict[str, Any]', response) if isinstance(response, dict) else {}


def exit_status(payload: dict[str, Any]) -> int | None:
    """The exit status the payload states: at its top, in its response, or in that response's ``metadata``."""
    response = _table(payload.get('tool_response'))
    metadata = response.get('metadata')
    for table in (payload, response, metadata if isinstance(metadata, dict) else {}):
        for key in EXIT_KEYS:
            status = cast('dict[str, Any]', table).get(key)
            if isinstance(status, int) and not isinstance(status, bool):
                return status
    return None


def outcome(payload: dict[str, Any]) -> tuple[Outcome, tuple[str, ...]]:
    """``(outcome, texts)`` of the payload: how the call ended, and each stream of its text to inspect."""
    said = payload.get('error')
    if isinstance(said, str) and said.strip():
        return Outcome.FAILED, (said,)
    response = payload.get('tool_response')
    table = _table(response)
    scalar = response if isinstance(response, str) and not table else ''
    texts = (scalar,) if scalar else tuple(str(table[key]) for key in _TEXT_KEYS if table.get(key))
    status = exit_status(payload)
    if status is None and texts and (stated := _EXIT_LINE.match(texts[0])):
        status = int(stated.group(1))
    if status:
        return Outcome.FAILED, texts[:1]
    return (Outcome.SUCCEEDED, ()) if status == 0 else (Outcome.UNKNOWN, texts)
