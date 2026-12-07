"""OPEN FIX AT PUSH (D442, PROPOSED): a head the reviewer judged FIX is named where a seat adds work to it.

D442: a head judged FIX fixes its regressions before new work. The verdict is the PR thread's latest
``FIRST-REVIEW: <word>`` line (:func:`dev_lab.dev.forgeland.land_verdict`, the one reader). Two voices:

* ``pre-push`` (``open-fix`` row, ``advisory``, the pushed ``pr/*`` refs) -- names the head, the verdict comment and
  the door, with how many new commits the push adds;
* ``task next`` -- the same line for the task's ``pr/<task>/integration`` PR.

A WARNING, never a refusal (PROPOSED: the user rules later). The forge read is bounded by :data:`DEADLINE_S`;
a failure or the deadline says :data:`UNREAD` and the verb goes on; :func:`run` exits 0 whatever it found.
"""

from __future__ import annotations

import subprocess
import sys
import threading
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev.refspec import PushedRef, pushed_refs

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Comment, PullRequest

__all__ = ['DEADLINE_S', 'FIX_WORD', 'UNREAD', 'Reader', 'line', 'main', 'run', 'task_line']

#: The wall-clock bound on one forge read, in seconds; past it the verb goes on.
DEADLINE_S: Final = 5.0
#: The verdict word D442 names.
FIX_WORD: Final = 'fix'
#: What an unreadable review says (its cause follows).
UNREAD: Final = 'could not read the review'
_TAG: Final = '[open-fix]'
_PREFIX: Final = 'pr/'
_ZERO: Final = '0' * 40

#: A head's open PR and its thread, oldest first; ``None`` with no open PR.
Reader = Callable[[str], 'tuple[PullRequest, Iterable[Comment]] | None']


def line(head: str, *, reader: Reader, new_commits: int | None = None, deadline: float = DEADLINE_S) -> str:
    """The warning for *head* when its open PR's latest verdict is FIX; ``''`` otherwise; :data:`UNREAD` on failure."""
    from dev_lab.dev.forgeland import land_verdict  # noqa: PLC0415 (read only when a pr/* head is pushed)

    found: list[tuple[PullRequest, tuple[str, Comment] | None] | None] = []
    failed: list[Exception] = []

    def read() -> None:
        try:
            got = reader(head)
            found.append(None if got is None else (got[0], land_verdict(got[1])))
        except Exception as exc:  # noqa: BLE001 -- a warning must never fail a git verb
            failed.append(exc)

    worker = threading.Thread(target=read, daemon=True)
    worker.start()
    worker.join(deadline)
    if worker.is_alive():
        return f'{_TAG} {head}: {UNREAD} (timed out after {deadline:g} s); D442 not checked'
    if failed:
        return f'{_TAG} {head}: {UNREAD} ({type(failed[0]).__name__}: {failed[0]}); D442 not checked'
    got = found[0]
    if got is None or got[1] is None or got[1][0] != FIX_WORD:
        return ''
    pull, (_, comment) = got[0], got[1]
    door = f'address the FIX on {head} first'
    if new_commits is not None:
        door += f'; this push adds {new_commits} new commit{"" if new_commits == 1 else "s"}'
    return f'{_TAG} {head}: PR #{pull.number} judged FIX ({comment.url or f"comment {comment.id}"}) -- {door}'


def _forge_reader(root: Path) -> Reader:
    def read(head: str) -> tuple[PullRequest, Iterable[Comment]] | None:
        from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415 (a network leaf)
        from dev_lab.dev.forgepulls import comment_list, open_pr_on  # noqa: PLC0415

        client = client_for(root)
        pull = open_pr_on(client, head)
        return None if pull is None else (pull, comment_list(client, pull.number))

    return read


def _count(root: Path, ref: PushedRef) -> int | None:
    """How many commits the push adds to *ref*: past the remote's tip, or (a new branch) past every remote ref."""
    span = [ref.local_sha, '--not', '--remotes'] if ref.created or ref.remote_sha in {'', _ZERO} else [
        f'{ref.remote_sha}..{ref.local_sha}']  # fmt: skip
    try:
        out = subprocess.run(['git', '-C', str(root), 'rev-list', '--count', *span],  # noqa: S607
                             capture_output=True, text=True, timeout=10, check=True)  # fmt: skip
        return int(out.stdout.strip())
    except OSError, subprocess.SubprocessError, ValueError:
        return None


def task_line(root: Path, slug: str) -> str:
    """The open-FIX warning for task *slug*'s ``pr/<slug>/integration`` PR; ``''`` with none."""
    return line(f'{_PREFIX}{slug}/integration', reader=_forge_reader(root))


def run(root: str | Path, lines: Iterable[str]) -> int:
    """Warn for every pushed ``pr/*`` ref whose PR stands at FIX; always 0."""
    try:
        base = Path(root)
        refs = [
            (r, r.branch) for r in pushed_refs(lines) if not r.deleted and r.branch and r.branch.startswith(_PREFIX)
        ]
        if refs:
            reader = _forge_reader(base)
            said = [line(branch, reader=reader, new_commits=_count(base, r)) for r, branch in refs if branch]
            if text := '\n'.join(s for s in said if s):
                emit(text, err=True)
    except Exception:  # noqa: BLE001, S110 -- a warning must never fail a git verb
        pass
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.openfix [ROOT]``: git's pre-push lines on stdin; always exits 0."""
    args = list(sys.argv[1:] if argv is None else argv)
    stdin = '' if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    return run(args[0] if args else Path.cwd(), stdin.splitlines())


if __name__ == '__main__':
    raise SystemExit(main())
