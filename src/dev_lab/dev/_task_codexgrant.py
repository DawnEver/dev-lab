"""THE GRANT A CODEX SESSION'S USER TYPED, recorded when it is spent (:mod:`dev_lab.dev.taskauthority`).

A grant is written by the prompt hook of the session the user types in. Codex runs none for an answer to a question the
agent put (measured 2026-12-29: ``approve 1f4731``, typed so, was refused as never given), and its transcript shows
the words all the same. So the spend itself looks there: every live request for the wanted act whose ``approve <code>``
the user typed in the spending session after the request and within a grant's life becomes a grant dated by that line.
:func:`~dev_lab.dev.taskauthority.consume` then proves it from the same line as it proves any other.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import cast

from dev_lab.dev import codextranscript

__all__ = ['record']


def record(ledger: Path, verb: str, slug: str, *, session: str, at: float) -> None:
    """Record the grants to *verb* task *slug* the user typed in Codex *session*; nothing in any other session."""
    from dev_lab.dev import taskauthority as authority  # noqa: PLC0415 -- the authority asks this module at its spend
    from dev_lab.dev.taskgrantstore import events  # noqa: PLC0415

    if (transcript := codextranscript.transcript_of(session) if session else None) is None:
        return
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
    for text, said_at in list(codextranscript.said(transcript, session)):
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
