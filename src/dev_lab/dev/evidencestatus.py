"""THE EVIDENCE RECORD's producer: the author's own run, posted as a commit status on the head it measured (D320).

``verify --post`` (PROPOSED) posts :data:`VERIFY_CONTEXT` under
:data:`~dev_lab.dev.forgecontexts.EVIDENCE_PREFIX` on the commit a clean run measured: the verdict's outcome as the
state (:func:`~dev_lab.dev.forgestatus.state_for`), the counts and the log digest as the description
(:func:`post_verify`). The ready gate EVIDENCE-AT-HEAD (:mod:`dev_lab.dev.forgegates`) reads it at the PR's head sha,
so a status posted on any other sha is no evidence of that head.

A run is evidence of a commit only when the tree was clean and HEAD unmoved throughout
(:func:`~dev_lab.dev.forgestatus.verdict_commit`); any other run posts nothing and says why. It posts through the one
status door, :func:`~dev_lab.dev.forgestatus.status_post`. This is the author's evidence, not the forge's verdict
(``tests/<part>``, VERDICTS-FROM-THE-FORGE): no producer claim is needed to post it.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgecontexts import EVIDENCE_PREFIX
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgestatus import state_for, status_post

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client
    from dev_lab.dev.verdict import Verdict

# ORIGINAL: 2026-12-14, the EVIDENCE-AT-HEAD producer (D320), re-implemented from pr/toolchain/evidence-producers
__provenance__ = ('original',)

__all__ = ['VERIFY_CONTEXT', 'post_verify']

VERIFY_CONTEXT: Final = f'{EVIDENCE_PREFIX}verify'
_NO_COMMIT: Final = (
    'the tree was dirty or HEAD moved during the run, so it is evidence of no commit; commit, then re-run with --post'
)


def post_verify(root: Path, verdict: Verdict, commit: str | None, *, client: Client | None = None) -> str:
    """Post *verdict* as :data:`VERIFY_CONTEXT` on *commit*; the one line to print (a refused post included)."""
    if commit is None:
        return f'verify --post: nothing posted -- {_NO_COMMIT}'
    result = verdict.result
    reported = len(result.proof.reported) if result.proof is not None else 0
    description = (
        f'{result.outcome.value}: {reported} reported, {len(result.failures)} failed; '
        f'log {verdict.log.digest[:16]} ({verdict.log.lines} lines)'
    )
    state = state_for(result.outcome)
    try:
        status_post(client or client_for(root), commit, context=VERIFY_CONTEXT, state=state, description=description)
    except ForgeCallFailed as failed:
        return f'verify --post: the post failed ({failed}); the verdict stands -- re-run with --post to post it'
    return f'verify --post: {VERIFY_CONTEXT} {state} on {commit[:12]} -- {description}'
