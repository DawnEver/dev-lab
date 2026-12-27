"""A JOURNALED USER RULING IS CONSENT (toolchain D280): an allocation the user already ruled asks for no second code.

``task allocate <slug> <host> <what> --ruling <task>:D<n>`` spends no grant when that row settles it. The row is held
to more than its marker, since an agent writes the row's text and only the quoted words are the user's
(:func:`consent`):

* it is a user ruling that stands: marked, keeping its words, and superseded by no later row;
* its text holds exactly ``allocate <slug> <host> <what>``, so what is granted is written down and not read into it;
* the USER'S WORDS name the task (its slug or its seat) and the host and account or software. A summary that names
  more than the words do grants nothing;
* the words are proven typed: found again in the transcript of the session the row names.

What a rule cannot read is the words' sense: a refusal naming both would pass, so the row's writer answers for it, in
the journal, under their session.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final, NoReturn

from dev_lab.dev import taskjournal, taskproof
from dev_lab.dev.taskauthority import AuthorityRefused

__all__ = ['consent']

_REF: Final = re.compile(r'([a-z0-9]+(?:-[a-z0-9]+)*):D(\d+)')
#: The marker :func:`dev_lab.dev.taskjournal.ruled` writes: the session whose transcript holds the words.
_SESSION: Final = re.compile(r'^\(user, \d{4}-\d{2}-\d{2}, session ([0-9A-Za-z_-]+)\) ')


def _names(text: str, *spellings: str) -> bool:
    """Whether *text* holds one of *spellings* as a whole name, whatever its case; CJK beside it ends a name."""
    return any(one and re.search(rf'(?<![A-Za-z0-9_-]){re.escape(one)}(?![A-Za-z0-9_-])', text, re.IGNORECASE)
               for one in spellings)  # fmt: skip


def _account(name: str) -> str:
    """The account of a ``<cluster>-<account>`` host, as the user says it; ``''`` for another name."""
    return name.partition('-')[2]


def consent(root: Path, ref: str, slug: str, host: str, what: str) -> str:
    """*ref* (``<task>:D<n>``) when that row is the user's standing ruling that *slug* uses *what* on *host*.

    Raises:
        AuthorityRefused: naming which condition the row does not meet, and the door.

    """

    def refuse(why: str) -> NoReturn:
        msg = (
            f'no user authority to allocate task {slug}: the ruling {ref!r} does not grant it -- {why}.\nDoor: '
            f'journal the user\'s own words with `python -m dev_lab.dev.task --task <task> decide "allocate {slug} '
            f'{host} {what}: <why>" --reason "<the words>"`, or ask with `python -m dev_lab.dev.task request allocate '
            f'{slug} {host} {what}` and the user replies `approve <code>`'
        )
        raise AuthorityRefused(msg)

    cited = _REF.fullmatch(ref)
    if cited is None:
        refuse('it is no <task>:D<n>')
    found = taskjournal.record(root / cited[1])
    text = None if found is None else {n: said for n, _, said in found.journal.decisions}.get(int(cited[2]))
    if found is None or text is None:
        refuse('the ledger holds no such decision')
    if later := taskjournal.superseded(found.journal).get(f'D{cited[2]}'):
        refuse(f'D{later} supersedes it')
    marked, words = _SESSION.match(text), taskjournal.words_of(text)
    if marked is None or words is None:
        refuse("it is not marked the user's with their words and session")
    if not _names(text, f'allocate {slug} {host} {what}'):
        refuse(f'its text does not hold "allocate {slug} {host} {what}"')
    task = taskjournal.record(root / slug)
    seat = '' if task is None else task.fields.get('seat', '').strip()
    if not _names(words, slug, seat):
        refuse(f"the user's words name neither {slug} nor its seat {seat or '(none)'}")
    if missing := [name for name in dict.fromkeys((host, what)) if not _names(words, name, _account(name))]:
        refuse(f"the user's words do not name {', '.join(missing)}")
    try:
        taskproof.user_said(words, marked[1])
    except taskproof.Unsaid as unproven:
        refuse(f'its words are not proven here: {unproven}')
    return ref
