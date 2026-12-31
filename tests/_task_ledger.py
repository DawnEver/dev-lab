"""Stand in for the machine's task ledger (:mod:`dev_lab.dev.taskledger`) and the branch that names a task.

The ledger is ONE per machine at a derived path, ``<machine home>/repos/tasks`` (user ruling 2026-11-23), a clone of
the family ``[tasks] remote``; conftest gives each test its own machine home. :func:`plant_ledger` makes that path a
git clone; :func:`open_task` writes a task as the task door's open does; :func:`on_branch` puts a
checkout on a branch, which is the only thing that says which task it works on.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict

from lab_commons.home import part

from dev_lab.dev import taskproof
from dev_lab.dev.taskledger import LEDGER_DIR

_GIT = shutil.which('git') or 'git'


def plant_ledger() -> Path:
    """Make this machine's derived ledger path a git repository; the path.

    A clone of a real remote is refused: a test called without conftest's own machine home planted its tasks in the
    machine's ledger, and the next publish sent them to every seat (2026-12-31).
    """
    where = part('repos') / LEDGER_DIR
    if (config := where / '.git' / 'config').is_file() and '://' in config.read_text(encoding='utf-8'):
        msg = f'{where} is a clone of a real remote: run this test through pytest, whose conftest gives it its own home'
        raise RuntimeError(msg)
    where.mkdir(parents=True, exist_ok=True)
    if not (where / '.git').exists():
        subprocess.run([_GIT, 'init', '-q', str(where)], check=True, capture_output=True)
    return where


def open_task(ledger: Path, slug: str, *, authority: str = 'a1', status: str = 'open', extra: str = '') -> str:
    """Write ``<ledger>/<slug>/TASK.md`` as rem's task-open does; the task id ``<slug>@<authority>``."""
    folder = ledger / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'TASK.md').write_text(f'---\nauthority: {authority}\nstatus: {status}\n{extra}---\n', encoding='utf-8')
    return f'{slug}@{authority}'


def on_branch(root: Path, branch: str) -> Path:
    """Make *root* a git checkout (when it is none) whose HEAD is *branch*; *root*."""
    if not (root / '.git').exists():
        subprocess.run([_GIT, 'init', '-q', str(root)], check=True, capture_output=True)
    subprocess.run([_GIT, 'symbolic-ref', 'HEAD', f'refs/heads/{branch}'], cwd=root, check=True, capture_output=True)
    return root


class Proof(TypedDict):
    """Where a grant's proof is: the harness session and its transcript."""

    session: str
    transcript: str


def typed(prompt: str, session: str = 's', *, at: float | None = None, **fields: object) -> Proof:
    """Append *prompt* to the harness transcript of *session* as the user typing it; the grant's proof locator.

    *fields* override the transcript line's (a planted forgery: ``isSidechain=True``, ``origin={'kind': 'agent'}``).
    """
    transcript = taskproof.harness_projects() / 'C--repo' / f'{session}.jsonl'
    transcript.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromtimestamp(time.time() if at is None else at, UTC).isoformat().replace('+00:00', 'Z')
    line = {'type': 'user', 'isSidechain': False, 'sessionId': session, 'timestamp': stamp,
            'origin': {'kind': 'human'}, 'message': {'role': 'user', 'content': prompt}, **fields}  # fmt: skip
    with transcript.open('a', encoding='utf-8') as out:
        out.write(json.dumps(line) + '\n')
    return Proof(session=session, transcript=str(transcript))


def typed_mid_turn(prompt: object, session: str = 's', *, at: float | None = None, **fields: object) -> None:
    """Append *prompt* to *session*'s transcript as the harness stores a message the user typed MID-TURN.

    The shape is read off real transcripts (2026-12-04): a top-level ``attachment`` line, ``queued_command`` with
    ``commandMode: prompt``, ``origin: {kind: human}`` and ``humanTurn: true``; the raw words sit in ``prompt`` and
    the harness's own wrapping ("The user sent a new message while you were working: ...") only in ``rendered``.
    *fields* override the attachment's (a planted forgery: ``origin={'kind': 'peer'}``).
    """
    transcript = taskproof.harness_projects() / 'C--repo' / f'{session}.jsonl'
    transcript.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromtimestamp(time.time() if at is None else at, UTC).isoformat().replace('+00:00', 'Z')
    attachment = {'type': 'queued_command', 'prompt': prompt, 'commandMode': 'prompt', 'origin': {'kind': 'human'},
                  'timestamp': stamp, 'humanTurn': True, **fields}  # fmt: skip
    rendered = (
        '<system-reminder>\nThe user sent a new message while you were working:\n'
        f'{prompt}\n\nThis is how Claude Code surfaces messages the user sends mid-turn.\n</system-reminder>'
    )
    line = {'type': 'attachment', 'isSidechain': False, 'sessionId': session, 'timestamp': stamp,
            'attachment': attachment, 'rendered': [{'content': rendered}], 'renderedRole': 'system'}  # fmt: skip
    with transcript.open('a', encoding='utf-8') as out:
        out.write(json.dumps(line) + '\n')


def typed_payload(prompt: str, session: str = 's') -> str:
    """The harness's ``UserPromptSubmit`` payload for *prompt*, its transcript holding the user typing it."""
    proof = typed(prompt, session)
    return json.dumps({'prompt': prompt, 'session_id': session, 'transcript_path': proof['transcript']})
