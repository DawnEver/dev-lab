"""THE ISSUE/PR DOOR'S ARGUMENTS: the ``issue`` and ``pr`` verb parser, and what a write verb refuses to publish.

Read by :func:`dev_lab.dev.forgeissuepr.issue_and_pr` before any forge call.
"""

from __future__ import annotations

import argparse
import re
import sys
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Final, TextIO

from lab_commons.log import emit

from dev_lab.dev import forgedraft, forgepr, issuetracked, prheads, privatemarkers, queuecomment, rulingcomment
from dev_lab.dev.forge import Transport
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import BudgetSpent, ForgeCallFailed
from dev_lab.dev.forgepublish import issue_refusal
from dev_lab.dev.forgework import ATTACH_MAX_BYTES
from dev_lab.dev.issuekind import KIND_HELP, KINDS

__all__ = [
    'PR_MEANINGS',
    'STDIN_WAIT_S',
    'declared_body',
    'labels',
    'parser',
    'pr_verbs',
    'refused',
    'stdin_bytes',
    'unknown_pr_verb',
]


#: The help of every ``--body-file``: the door for text a console cannot carry through argv.
_BODY_FILE = 'the body from this UTF-8 file (- is stdin): every character arrives, whatever the console code page'
#: What a channel that could not carry the text leaves of it: U+FFFD, or a lone surrogate (an undecodable byte).
_LOST = re.compile(r'[\ufffd\ud800-\udfff]')
#: EVERY ``forge pr`` verb and what it does: the one table the parser, ``pr --help``, the dispatcher
#: (:mod:`dev_lab.dev.forgecli`) and an unknown verb's refusal read. A verb with no row here does not exist.
PR_MEANINGS: Final = {
    'list': 'list pull requests (--state, --head, --limit)',
    'view': 'show one pull request',
    'create': 'open a pull request: a DRAFT unless --ready',
    'edit': 'replace the body from a file or stdin, or append lines to it',
    'retarget': 'move a pull request to another declared base, with the reason',
    'close': 'close a pull request with a reason (no branch is deleted)',
    'reopen': 'reopen a closed pull request with the reason it comes back',
    'ready': 'mark a DRAFT ready for review and merge',
    'draft': 'turn a READY pull request back into a draft: nothing reviews or merges it',
    'hold': 'keep a pull request out of the merge tick (where the forge refuses a draft)',
    'release': 'release a held pull request to the merge tick',
    'continue': 'open the continuation of a merged pull request whose branch was pushed again',
    'breakglass': 'merge a pull request inside an open break-glass wave, with the reason',
    'close-landed': 'close open pull requests whose head already reached its base',
    'close-superseded': 'close pull requests whose content was salvaged elsewhere (--by)',
}
#: The longest a ``--body-file -`` waits for stdin to reach its end, in seconds.
STDIN_WAIT_S: Final = 10.0


def _verb(
    group: argparse._SubParsersAction[argparse.ArgumentParser], name: str, said: str | None = None
) -> argparse.ArgumentParser:
    sub = group.add_parser(name, help=said, allow_abbrev=False)
    sub.add_argument('--json', action='store_true', help='print the normalized result as JSON')
    sub.add_argument(
        '--repo', default='', metavar='OWNER/NAME',
        help="the repository to act on, for one outside the family catalogue (default: the catalogue's home, "
        "else origin)",
    )  # fmt: skip
    return sub


#: The verbs whose ``--reason`` must say why: a close and a reopen are records someone reads later.
_REASONED: Final = frozenset({('pr', 'close'), ('pr', 'reopen'), ('issue', 'reopen')})


def _reopen_args(reopening: argparse.ArgumentParser) -> None:
    """``issue|pr reopen N --reason R``: what comes back, and why, posted as a comment first."""
    reopening.add_argument('number', type=int)
    reopening.add_argument('--reason', required=True, help='why it comes back; posted as a comment first')


def _edit_args(editing: argparse.ArgumentParser) -> None:
    """``pr edit N``: a retitle (``--title``), one body change (``--body``, ``--body-file`` or ``--append-line``)."""
    editing.add_argument('number', type=int)
    editing.add_argument('--title', help='retitle the PR (with or without a body change)')
    edits = editing.add_mutually_exclusive_group()
    edits.add_argument('--body', default=None, help='replace the body with this text')
    edits.add_argument('--body-file', help=_BODY_FILE)
    edits.add_argument(
        '--append-line', action='append', default=[], help='add this line after the current body (repeatable)'
    )


def _issue_number(sub: argparse.ArgumentParser, verb: str) -> None:
    """``issue view|close N``; a close also takes the verification line CLOSE-ON-VERIFIED-ORIGIN reads."""
    sub.add_argument('number', type=int)
    if verb == 'close':
        sub.add_argument(
            '--verified', default=None,
            help=f'a {issuetracked.TRACKED} issue closes only with `{issuetracked.LINE_FORMAT}`',
        )  # fmt: skip


def pr_verbs(names: Iterable[str]) -> str:
    """One line per verb of *names*, ``<verb>  <meaning>`` from :data:`PR_MEANINGS`."""
    return '\n'.join(f'  {name:<17} {PR_MEANINGS[name]}' for name in names)


#: ``pr`` words that are ``issue`` verbs, which act on a PR by its number (the forge numbers both alike).
PR_BY_ISSUE: Final = {'comment': 'issue comment N --body B (a PR is an issue: it comments on PR N)'}


def unknown_pr_verb(words: Sequence[str]) -> str | None:
    """The refusal for ``forge pr <word>`` naming no verb: every verb with its meaning; ``None`` for a verb.

    A word that is an ``issue`` verb serving PRs (:data:`PR_BY_ISSUE`) is answered with that door first.
    """
    if not words or words[0].startswith('-') or words[0] in PR_MEANINGS:
        return None
    door = f'\nDoor: python -m dev_lab.dev.forge {PR_BY_ISSUE[words[0]]}' if words[0] in PR_BY_ISSUE else ''
    return f'[forge] pr {words[0]} is not a verb{door}\nThe `forge pr` verbs are:\n{pr_verbs(PR_MEANINGS)}'


def parser() -> argparse.ArgumentParser:
    """The issue/PR verbs; ``pr --help`` names EVERY ``pr`` verb, a door module's included."""
    built = argparse.ArgumentParser(
        allow_abbrev=False,  # a prefix never selects an option: --body once became --body-file
        prog='dev_lab.dev.forge',
        description='issue and PR verbs on the forge',
        epilog=(
            'also: pr breakglass N --reason R, breakglass open|close|ack|status|audit, pr close-landed [N...], '
            'pr close-superseded N... --by <M|sha|ref>, '
            'issue claim|status N, label create --name N --color C, status post|list SHA, '
            'ci logs|artifact <sha|pr:N|run:ID> (read a CI run); token: auth login|status'
        ),
    )
    nouns = built.add_subparsers(dest='noun', required=True)
    issue = nouns.add_parser('issue', allow_abbrev=False).add_subparsers(dest='verb', required=True)
    listing = _verb(issue, 'list')
    listing.add_argument('--state', choices=('open', 'closed', 'all'), default='open')
    listing.add_argument('--limit', type=int, default=30)
    listing.add_argument('--label', action='append', default=[], help='only issues carrying it (repeatable)')
    for name in ('view', 'close'):
        _issue_number(_verb(issue, name), name)
    _reopen_args(_verb(issue, 'reopen'))
    create = _verb(issue, 'create')
    create.add_argument('--title', required=True)
    create.add_argument('--body', default='')
    create.add_argument('--body-file', help=_BODY_FILE)
    create.add_argument('--kind', required=True, choices=KINDS, help=KIND_HELP)
    create.add_argument('--label', action='append', default=[], help='also label it; a missing one is created')
    label = _verb(issue, 'label')
    label.add_argument('number', type=int)
    label.add_argument('--add', nargs='+', default=[], help='labels to put on it; a missing one is created first')
    label.add_argument('--remove', nargs='+', default=[], help='labels to take off it')
    comment = _verb(issue, 'comment')
    comment.add_argument('number', type=int)
    comment.add_argument('--body', default='')
    comment.add_argument('--body-file', help=_BODY_FILE)
    comment.add_argument(
        '--attach',
        nargs='+',
        action='extend',
        default=[],
        metavar='PATH',
        help=f'files attached to the comment (Gitea; at most {ATTACH_MAX_BYTES >> 20} MiB each); '
        'repeatable, each prints its link and sha256',
    )
    pr = nouns.add_parser(
        'pr',
        allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='every `forge pr` verb (`pr <verb> --help` for its arguments):\n' + pr_verbs(PR_MEANINGS),
    ).add_subparsers(dest='verb', required=True, metavar='{' + ','.join(PR_MEANINGS) + '}')
    pulls = _verb(pr, 'list', PR_MEANINGS['list'])
    pulls.add_argument('--state', choices=('open', 'closed', 'all'), default='open')
    pulls.add_argument(
        '--limit', type=int, default=None,
        help='show only the first N; the default is EVERY one. A cut list says how many it left out, and '
        '--json, read as data, refuses a cut list',
    )  # fmt: skip
    pulls.add_argument('--head', help='only pulls from this branch')
    _verb(pr, 'view', PR_MEANINGS['view']).add_argument('number', type=int)
    closing = _verb(pr, 'close', PR_MEANINGS['close'])
    closing.add_argument('number', type=int)
    closing.add_argument(
        '--reason', required=True, help='why; posted as a comment before the close (no branch deleted)'
    )
    _reopen_args(_verb(pr, 'reopen', PR_MEANINGS['reopen']))
    _edit_args(_verb(pr, 'edit', PR_MEANINGS['edit']))
    moving = _verb(pr, 'retarget', PR_MEANINGS['retarget'])
    moving.add_argument('number', type=int)
    moving.add_argument('--base', required=True, help='the integration branch or a declared branch; nothing else')
    moving.add_argument('--reason', required=True, help='why; posted as a comment before the move')
    opened = _verb(pr, 'create', PR_MEANINGS['create'])
    opened.add_argument('--title', required=True)
    opened.add_argument(
        '--body', default='',
        help='a re-land names each branch it replaces on a line `Supersedes: <branch>`: pruned once it merges (D217)',
    )  # fmt: skip
    opened.add_argument('--body-file', help=_BODY_FILE)
    opened.add_argument('--head', required=True)
    opened.add_argument('--base', required=True)
    opened.add_argument(
        '--ready', action='store_true',
        help='open it ready for review; the default is a DRAFT, marked ready by `forge pr ready N` (D53)',
    )  # fmt: skip
    opened.add_argument(
        '--auto-merge', action='store_true',
        help="arm the forge's native auto-merge on the opened PR; without it none is armed and merge-ready merges",
    )  # fmt: skip
    opened.add_argument(
        '--ready-when-current', action='store_true',
        help=f'open a DRAFT the serve marks ready once its head is current (`{forgedraft.READY_WHEN}` in the body)',
    )  # fmt: skip
    opened.add_argument(
        '--stacked-on', type=int, action='append', default=[], metavar='N',
        help='declare PR N the lower layer: the serve marks this draft ready once N merges (`Stacked-On: #N`)',
    )  # fmt: skip
    return built


def _target_refusal(args: argparse.Namespace, root: Path) -> str:
    """A ``pr create`` head ``pr_heads`` refuses, a ``pr retarget`` base not declared, a queue-issue hand comment."""
    if (args.noun, args.verb) == ('pr', 'create'):
        return prheads.head_refusal(root, args.head)
    if (args.noun, args.verb) == ('pr', 'retarget'):
        return forgepr.retarget_refusal(args.number, args.base, forgepr.declared_bases(root))
    if (args.noun, args.verb) == ('issue', 'comment'):
        return queuecomment.comment_refusal(root, args.number) or ''
    return ''


def _labels(
    root: Path, args: argparse.Namespace, env: Mapping[str, str] | None, transport: Transport
) -> tuple[str, ...]:
    """The labels on the issue *args* comments on; ``()`` when the forge cannot say (the comment then says why)."""
    try:
        return client_for(root, env=env, transport=transport, repo=args.repo).issue_view(args.number).labels
    except ForgeCallFailed, BudgetSpent, OSError, KeyError, TypeError, ValueError:
        return ()


def _issue_text_refusal(
    args: argparse.Namespace, root: Path, env: Mapping[str, str] | None, transport: Transport
) -> str | None:
    """An issue's kind label on create; on comment, BROADCAST-FROM-JOURNAL and RELAY-IS-NOT-DONE."""
    if (args.noun, args.verb) == ('issue', 'create'):
        return issue_refusal(root, args.label)
    if (args.noun, args.verb) == ('issue', 'comment'):
        labels = _labels(root, args, env, transport)
        return rulingcomment.comment_refusal(args.number, args.body, labels, rulingcomment.tasks_for(root))
    return None


def refused(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    root: Path,
    env: Mapping[str, str] | None,
    transport: Transport,
) -> str | None:
    """Why the verb is refused before any write: a reasonless close, a PUBLIC repo's text naming a private value.

    Every verb in :data:`_PUBLISHED_TEXT` publishes what a person typed; a private repository is where private
    names belong, and an unreadable visibility is scanned (fail closed).
    """
    if (args.noun, args.verb) in _REASONED and not args.reason.strip():
        parser.error(f'{args.noun} {args.verb}: --reason must say why')
    if (args.noun, args.verb) == ('pr', 'edit') and not (
        args.title or args.body is not None or args.body_file or args.append_line
    ):
        parser.error('pr edit: nothing to write -- give --title T, --body B, --body-file F or --append-line L')
    if (args.noun, args.verb) == ('pr', 'create') and args.ready and args.ready_when_current:
        parser.error('pr create: --ready opens it ready; --ready-when-current opens a draft -- choose one')
    if said := _target_refusal(args, root):
        return said
    if (published := _PUBLISHED_TEXT.get((args.noun, args.verb))) is None:
        return None
    what, texts = published
    if said := _body_read(args) or _lost(what, texts(args)):
        return said
    if said := _issue_text_refusal(args, root, env, transport):
        return said
    private, why = privatemarkers.repo_is_private(root, env=env, transport=transport)
    if private:
        return None
    if why:
        emit(f'[forge] scanning the {what} for private markers: {why}', err=True)
    public = privatemarkers.public_names(root, env=env, transport=transport)
    return privatemarkers.text_refusal('\n'.join(texts(args)), what, public=public)


#: Each write verb that publishes typed text: what a refusal calls it, and the argument fields that hold it.
_PUBLISHED_TEXT: dict[tuple[str, str], tuple[str, Callable[[argparse.Namespace], tuple[str, ...]]]] = {
    ('pr', 'create'): ('PR title or body', lambda a: (a.title, a.body)),
    ('pr', 'close'): ('close reason', lambda a: (a.reason,)),
    ('pr', 'reopen'): ('reopen reason', lambda a: (a.reason,)),
    ('issue', 'reopen'): ('reopen reason', lambda a: (a.reason,)),
    ('pr', 'edit'): (
        'PR title or body',
        lambda a: (a.title or '', a.body if a.body is not None else '\n'.join(a.append_line)),
    ),
    ('pr', 'retarget'): ('retarget reason', lambda a: (a.reason,)),
    ('issue', 'create'): ('issue title or body', lambda a: (a.title, a.body)),
    ('issue', 'comment'): ('comment body', lambda a: (a.body,)),
    ('issue', 'label'): ('label names', lambda a: (*a.add, *a.remove)),
}


#: The verbs whose ``--body-file`` loads the text once before checking and publishing it.
_BODY_FROM_FILE = frozenset({('pr', 'create'), ('pr', 'edit'), ('issue', 'create'), ('issue', 'comment')})


def stdin_bytes(stream: TextIO | None = None, wait_s: float = STDIN_WAIT_S) -> bytes:
    """All of stdin, or :class:`TimeoutError` naming the cause and the door: a terminal, or no end in *wait_s*.

    MEASURED 2026-12-01: a ``--body-file -`` in a background shell, whose stdin never reaches its end, waited for
    ever and the verb created nothing. The read runs beside the verb, so a stream that never ends is left behind.
    """
    stream = stream or sys.stdin
    door = 'write the body to a UTF-8 file and pass --body-file <path>, or pipe it: `... | forge ... --body-file -`'
    if stream is None or stream.isatty():
        msg = f'reads stdin, and stdin is a terminal (or closed) with nothing piped in -- {door}'
        raise TimeoutError(msg)
    read: list[bytes] = []
    reader = threading.Thread(target=lambda: read.append(stream.buffer.read()), daemon=True)
    reader.start()
    reader.join(wait_s)
    if not read:
        msg = f'reads stdin, which did not reach its end within {wait_s:g} s (nothing closed it) -- {door}'
        raise TimeoutError(msg)
    return read[0]


def _body_read(args: argparse.Namespace) -> str | None:
    """Load ``--body-file`` (UTF-8, strict) into ``args.body``; the refusal when it cannot be, or no comment body."""
    if (args.noun, args.verb) not in _BODY_FROM_FILE:
        return None
    if named := args.body_file:
        if args.body:
            return f'[forge] {args.noun} {args.verb}: give --body or --body-file, not both'
        try:
            raw = stdin_bytes() if named == '-' else Path(named).read_bytes()
            args.body = raw.decode('utf-8')
        except TimeoutError as waited:
            return f'[forge] {args.noun} {args.verb}: --body-file - {waited}'
        except (OSError, UnicodeDecodeError) as unread:
            return (
                f'[forge] {args.noun} {args.verb}: --body-file {named} cannot be read as UTF-8 ({unread})\n'
                f'Door: pipe the body on stdin, no file needed: `... | python -m dev_lab.dev.forge {args.noun} '
                f'{args.verb} ... --body-file -` (a file must exist and be UTF-8)'
            )
    if (args.noun, args.verb) == ('issue', 'comment') and not args.body.strip():
        return '[forge] issue comment: a body is required (--body "<text>" or --body-file <utf-8 file>)'
    return None


def _lost(what: str, texts: Iterable[str]) -> str | None:
    """The refusal of a *what* a console already damaged (U+FFFD, a lone surrogate): a record is never sent lossy."""
    if not any(_LOST.search(text) for text in texts):
        return None
    return (
        f'[forge] the {what} was damaged in transit (U+FFFD or an undecodable byte: a console code page could not '
        'carry a character such as " · " or CJK through argv), so it is not sent. Door: write the text to a UTF-8 '
        'file and pass --body-file <path> (or - for stdin)'
    )


def labels(args: argparse.Namespace) -> Sequence[str]:
    """The labels an issue verb names: ``label --add`` and ``list``/``create --label``; the other verbs name none."""
    if args.verb == 'label':
        return args.add
    return args.label if args.verb in {'list', 'create'} else ()


def declared_body(args: argparse.Namespace) -> str:
    """*args*' PR body, ending with the declared :data:`~dev_lab.dev.forgedraft.STACKED_ON` and ``READY_WHEN`` lines."""
    lines = [forgedraft.STACKED_ON.format(n=n) for n in args.stacked_on]
    lines += [forgedraft.READY_WHEN] if args.ready_when_current else []
    if not lines:
        return args.body
    return '\n\n'.join([*([args.body] if args.body else []), '\n'.join(lines)])
