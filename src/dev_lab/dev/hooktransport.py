"""THE HOOK TRANSPORT: how a settings row reaches its judge -- a process per call, or the resident service.

:mod:`dev_lab.dev.agent_wiring` renders its rows through :data:`HOOK_TRANSPORT` and :func:`http_hook`;
:mod:`dev_lab.dev.hookserve` listens where :func:`service_url` points. Only the address, the switch and the shape of
an HTTP row live here: nothing in this module judges a call.
"""

from __future__ import annotations

from typing import Any, Final

__all__ = [
    'HOOK_TRANSPORT',
    'SERVICE_BEARER_ENV',
    'SERVICE_HOST',
    'SERVICE_PORT',
    'TRANSPORTS',
    'http_hook',
    'service_url',
]

#: THE HOOK TRANSPORT, ONE DECLARED SWITCH (PROPOSED; docs-src/dev/native-speed.md, stage 3). ``'command'`` renders
#: today's rows: a process per hook call (node for the engine, the launcher and Python for the dispatcher), which an
#: on-access scanner prices at 1-3 s a call. ``'http'`` renders every event but the session start
#: (:data:`~dev_lab.dev.agent_wiring.SELF_HEAL_EVENT`) as an HTTP hook to the resident per-user service
#: (:mod:`dev_lab.dev.hookserve`), which holds the engine and the dispatcher loaded and answers with the same rules
#: and the same rows -- no process per call. The session start stays a command: it starts the service
#: (:data:`~dev_lab.dev.agent_wiring.SERVICE_WIRE`), once per session. This is the COMMITTED DEFAULT; a checkout
#: chooses its own with ``agent_guard --install --transport http|command``, which rewrites the tracked settings'
#: rows for that checkout, so exactly one set of rows exists (settings.local.json never carries a hook row: the
#: tool merges both files' rows, and every hook would run twice).
#: FAIL CLOSED WHERE A GUARD STANDS: an unreachable service is a NON-BLOCKING error to the tool, so every PreToolUse
#: row carries ``onFailure: block`` (Claude Code 2.1.295+): the call is refused and the tool's error names the URL,
#: whose query names the door (:data:`~dev_lab.dev.hookserve.SERVICE_START`). The other events fail open as their
#: command rows do today; the tool ignores ``onFailure`` on Stop and SubagentStop.
HOOK_TRANSPORT: Final[str] = 'command'
#: Every transport a checkout may choose (``agent_guard --install --transport``).
TRANSPORTS: Final = ('command', 'http')
#: Loopback only. ONE DECLARED PORT: the committed settings carry the URL and the tool interpolates no variable into
#: it, so a random port could not reach the rows; a second user's service on the box is told apart by the token.
SERVICE_HOST: Final = '127.0.0.1'
SERVICE_PORT: Final = 47613
#: The per-user secret every HTTP row sends (``Authorization: Bearer``), interpolated by the tool from this variable,
#: which the install writes into the ``env`` of the checkout's machine-local settings (hookserve.LOCAL_SETTINGS).
SERVICE_BEARER_ENV: Final = 'DEV_LAB_HOOK_TOKEN'


def service_url(event: str) -> str:
    """The URL *event*'s HTTP row posts to; its tail reads as the door, so the tool's failure line teaches it."""
    return f'http://{SERVICE_HOST}:{SERVICE_PORT}/hook/{event}/if-down/run/dev_lab.dev.hookserve/start'


def http_hook(url: str, timeout: int, *, blocks: bool) -> dict[str, Any]:
    """The settings entry of an HTTP row posting to *url*; with *blocks* a failed call refuses (``onFailure``)."""
    return {
        'type': 'http',
        'url': url,
        'timeout': timeout,
        'headers': {'Authorization': f'Bearer ${{{SERVICE_BEARER_ENV}}}'},
        'allowedEnvVars': [SERVICE_BEARER_ENV],
        **({'onFailure': 'block'} if blocks else {}),
    }
