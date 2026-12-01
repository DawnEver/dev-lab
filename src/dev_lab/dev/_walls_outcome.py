"""The OUTCOME of a tool call as a hook payload carries it -- the text of it that can be a refusal, or none.

The walls hook (:mod:`dev_lab.dev.walls`) reads a refusal only out of a call that FAILED. Harnesses say "failed"
differently, and the outcome is classified here before any line of output is read:

* a top-level ``error`` string -- Claude Code's ``PostToolUseFailure``, and a tool denial on any harness: read.
* an explicit NON-ZERO exit status in the payload (:func:`exit_status`): the call failed whatever event name it came
  under. A harness bridge may hand every host ``PostToolUse`` on as the canonical ``PostToolUse`` and keep the host's
  fields as they are (the Codex adapter, read 2026-12-01: no outcome is normalized), so a shell call that exited 1
  arrives as a "success" event with its status nested in the response. Its output is read.
* an explicit ZERO exit status, or a ``PostToolUse`` event with neither of the above: the call SUCCEEDED. What it
  printed -- stdout or stderr, a source listing full of refusal docstrings -- is output, never a refusal: nothing.
* no event name, no status, no error (a harness that says none of it): the response's ``stderr`` alone, as before.
"""

from __future__ import annotations

import json
from typing import Any, Final, cast

__all__ = ['EXIT_KEYS', 'SUCCEEDED', 'error_text', 'exit_status']

#: The hook event of a tool call that SUCCEEDED; a failed call arrives as ``PostToolUseFailure`` with its error.
SUCCEEDED: Final = 'PostToolUse'
#: The names an exit status is carried under, across harnesses and their response shapes.
EXIT_KEYS: Final = ('exit_code', 'exitCode', 'returncode', 'return_code', 'exit_status')
#: Where a failed call's own text is, most specific first: its stderr, else its combined or plain output.
_TEXT_KEYS: Final = ('stderr', 'aggregated_output', 'aggregatedOutput', 'output', 'stdout')


def _response(payload: dict[str, Any]) -> dict[str, Any]:
    """The payload's ``tool_response`` as a table: itself, a JSON object it is the text of, else empty."""
    response = payload.get('tool_response')
    if isinstance(response, str) and response.lstrip().startswith('{'):
        try:
            response = json.loads(response)
        except ValueError:
            return {}
    return cast('dict[str, Any]', response) if isinstance(response, dict) else {}


def exit_status(payload: dict[str, Any]) -> int | None:
    """The exit status the payload states: at its top, in its response, or in that response's ``metadata``."""
    response = _response(payload)
    metadata = response.get('metadata')
    for table in (payload, response, metadata if isinstance(metadata, dict) else {}):
        for key in EXIT_KEYS:
            status = cast('dict[str, Any]', table).get(key)
            if isinstance(status, int) and not isinstance(status, bool):
                return status
    return None


def error_text(payload: dict[str, Any]) -> str:
    """The text of the payload's outcome that can be a refusal (module docstring); ``''`` for a call that succeeded."""
    said = payload.get('error')
    if isinstance(said, str):
        return said
    response = _response(payload)
    status = exit_status(payload)
    if status:
        return next((str(response[key]) for key in _TEXT_KEYS if response.get(key)), '')
    if status == 0 or payload.get('hook_event_name') == SUCCEEDED:
        return ''
    return str(response.get('stderr') or '')
