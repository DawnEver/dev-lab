"""THE GRANT A CODEX OR ANTIGRAVITY USER TYPED, recorded when it is spent (:mod:`dev_lab.dev.taskauthority`).

A grant is written by the prompt hook of the session the user types in. Codex runs none for an answer to a question the
agent put (measured 2026-12-29: ``approve 1f4731``, typed so, was refused as never given), and Antigravity runs no
prompt hook at all, while each harness's transcript shows the user's words all the same. So the spend itself looks
there: every live request for the wanted act whose ``approve <code>`` the user typed in the spending session after the
request and within a grant's life becomes a grant dated by that line. :func:`~dev_lab.dev.taskauthority.consume` then
proves it from the same line as it proves any other.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

from dev_lab.dev import agytranscript, codextranscript
from dev_lab.dev.taskgrantstore import events

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

__all__ = ['record']


def _locate(session: str) -> tuple[Path, Callable[[Path, str], Iterator[tuple[str, str]]]] | None:
    if not session:
        return None
    if transcript := agytranscript.transcript_of(session):
        return transcript, agytranscript.said
    if transcript := codextranscript.transcript_of(session):
        return transcript, codextranscript.said
    return None


def record(ledger: Path, verb: str, slug: str, *, session: str, at: float) -> None:
    """Record grants to *verb* task *slug* typed in a Codex or Antigravity *session*; nothing in any other."""
    from dev_lab.dev import taskauthority as authority  # noqa: PLC0415 -- the authority asks this module at its spend

    if (found := _locate(session)) is None:
        return
    transcript, read = found
    history = events(ledger)
    granted = {e.get('code') for e in history if e.get('event') == 'granted'}
    asked = {
        str(e.get('code')): float(cast('float', e.get('at', 0)))
        for e in history
        if e.get('event') == 'requested' and e.get('code') not in granted
        and any((item['verb'], item['slug']) == (verb, slug) for item in authority.asks(e))
    }  # fmt: skip
    if not asked:
        return
    for text, said_at in list(read(transcript, session)):
        try:
            typed = datetime.fromisoformat(said_at).timestamp()
        except ValueError:
            continue
        codes = [code for code in authority.approvals(text) if code in asked and asked[code] <= typed]
        if codes and 0 <= at - typed <= authority.GRANT_S:
            authority.grant_from_prompt(ledger, text, session, transcript=str(transcript), now=typed)
            asked = {code: when for code, when in asked.items() if code not in codes}


# ORIGINAL: the grant read at its spend, for a session whose prompt hook never saw it (2026-12-29)
__provenance__ = ('original',)
