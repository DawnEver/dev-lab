"""THE ISSUE/PR DOOR'S ARGUMENTS: the ``issue`` and ``pr`` verb parser, and what a write verb refuses to publish.

Read by :func:`dev_lab.dev.forgecli.issue_and_pr` before any forge call.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from lab_commons.log import emit

from dev_lab.dev import forgedraft, forgepr, issuetracked, privatemarkers, queuecomment
from dev_lab.dev.forge import Transport
from dev_lab.dev.issuekind import KINDS

__all__ = ['parser', 'refused']


#: The help of every ``--body-file``: the door for text a console cannot carry through argv.
_BODY_FILE = 'the body from this UTF-8 file (- is stdin): every character arrives, whatever the console code page'
#: What a channel that could not carry the text leaves of it: U+FFFD, or a lone surrogate (an undecodable byte).
_LOST = re.compile(r'[\ufffd\ud800-\udfff]')


def _verb(group: argparse._SubParsersAction, name: str) -> argparse.ArgumentParser:
    sub = group.add_parser(name)
    sub.add_argument('--json', action='store_true', help='print the normalized result as JSON')
    return sub


def _issue_number(sub: argparse.ArgumentParser, verb: str) -> None:
    """``issue view|close N``; a close also takes the verification line CLOSE-ON-VERIFIED-ORIGIN reads."""
    sub.add_argument('number', type=int)
    if verb == 'close':
        sub.add_argument(
            '--verified', default=None,
            help=f'a {issuetracked.TRACKED} issue closes only with `{issuetracked.LINE_FORMAT}`',
        )  # fmt: skip


def parser(pr_doors: Iterable[str] = ()) -> argparse.ArgumentParser:
    """The issue/PR verbs; *pr_doors* are the ``pr`` verbs a door module owns, named in ``pr --help``."""
    built = argparse.ArgumentParser(
        prog='dev_lab.dev.forge',
        description='issue and PR verbs on the forge',
        epilog=(
            'also: pr breakglass N --reason R, breakglass open|close|ack|status, pr close-landed [N...], '
            'pr close-superseded N... --by <M|sha|ref>, '
            'issue claim|status N, label create --name N --color C, status post|list SHA, '
            'ci logs|artifact <sha|pr:N|run:ID> (read a CI run); token: auth login|status'
        ),
    )
    nouns = built.add_subparsers(dest='noun', required=True)
    issue = nouns.add_parser('issue').add_subparsers(dest='verb', required=True)
    listing = _verb(issue, 'list')
    listing.add_argument('--state', choices=('open', 'closed', 'all'), default='open')
    listing.add_argument('--limit', type=int, default=30)
    listing.add_argument('--label', action='append', default=[], help='only issues carrying it (repeatable)')
    for name in ('view', 'close'):
        _issue_number(_verb(issue, name), name)
    create = _verb(issue, 'create')
    create.add_argument('--title', required=True)
    create.add_argument('--body', default='')
    create.add_argument('--body-file', help=_BODY_FILE)
    create.add_argument('--kind', required=True, choices=KINDS, help='an issue is a need, defect or decision')
    create.add_argument('--label', action='append', default=[], help='also label it; a missing one is created')
    label = _verb(issue, 'label')
    label.add_argument('number', type=int)
    label.add_argument('--add', nargs='+', default=[], help='labels to put on it; a missing one is created first')
    label.add_argument('--remove', nargs='+', default=[], help='labels to take off it')
    comment = _verb(issue, 'comment')
    comment.add_argument('number', type=int)
    comment.add_argument('--body', default='')
    comment.add_argument('--body-file', help=_BODY_FILE)
    doors = ', '.join(sorted(pr_doors))
    pr = nouns.add_parser(
        'pr', epilog=f'also, each its own door (`pr <verb> --help`): {doors}' if doors else None
    ).add_subparsers(dest='verb', required=True)
    pulls = _verb(pr, 'list')
    pulls.add_argument('--state', choices=('open', 'closed', 'all'), default='open')
    pulls.add_argument('--limit', type=int, default=30)
    pulls.add_argument('--head', help='only pulls from this branch')
    _verb(pr, 'view').add_argument('number', type=int)
    closing = _verb(pr, 'close')
    closing.add_argument('number', type=int)
    closing.add_argument(
        '--reason', required=True, help='why; posted as a comment before the close (no branch deleted)'
    )
    editing = _verb(pr, 'edit')
    editing.add_argument('number', type=int)
    edits = editing.add_mutually_exclusive_group(required=True)
    edits.add_argument('--body-file', help='replace the body with this UTF-8 file')
    edits.add_argument(
        '--append-line', action='append', default=[], help='add this line after the current body (repeatable)'
    )
    moving = _verb(pr, 'retarget')
    moving.add_argument('number', type=int)
    moving.add_argument('--base', required=True, help='the integration branch or a declared branch; nothing else')
    moving.add_argument('--reason', required=True, help='why; posted as a comment before the move')
    opened = _verb(pr, 'create')
    opened.add_argument('--title', required=True)
    opened.add_argument('--body', default='')
    opened.add_argument('--body-file', help=_BODY_FILE)
    opened.add_argument('--head', required=True)
    opened.add_argument('--base', required=True)
    opened.add_argument(
        '--ready', action='store_true',
        help='open it ready for review; the default is a DRAFT, marked ready by `forge pr ready N` (D53)',
    )  # fmt: skip
    opened.add_argument(
        '--ready-when-current', action='store_true',
        help=f'open a DRAFT the serve marks ready once its head is current (`{forgedraft.READY_WHEN}` in the body)',
    )  # fmt: skip
    return built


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
    if (args.noun, args.verb) == ('pr', 'close') and not args.reason.strip():
        parser.error('pr close: --reason must say why')
    if (args.noun, args.verb) == ('pr', 'create') and args.ready and args.ready_when_current:
        parser.error('pr create: --ready opens it ready; --ready-when-current opens a draft -- choose one')
    if (args.noun, args.verb) == ('pr', 'retarget') and (
        said := forgepr.retarget_refusal(args.number, args.base, forgepr.declared_bases(root))
    ):
        return said
    if (args.noun, args.verb) == ('issue', 'comment') and (said := queuecomment.comment_refusal(root, args.number)):
        return said
    if (published := _PUBLISHED_TEXT.get((args.noun, args.verb))) is None:
        return None
    what, texts = published
    if said := _body_read(args) or _lost(what, texts(args)):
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
    ('pr', 'edit'): ('PR body', lambda a: (forgepr.edit_text(a),)),
    ('pr', 'retarget'): ('retarget reason', lambda a: (a.reason,)),
    ('issue', 'create'): ('issue title or body', lambda a: (a.title, a.body)),
    ('issue', 'comment'): ('comment body', lambda a: (a.body,)),
    ('issue', 'label'): ('label names', lambda a: (*a.add, *a.remove)),
}


#: The verbs whose ``--body-file`` loads into ``--body``; ``pr edit`` has no ``--body`` and reads its file itself.
_BODY_FROM_FILE = frozenset({('pr', 'create'), ('issue', 'create'), ('issue', 'comment')})


def _body_read(args: argparse.Namespace) -> str | None:
    """Load ``--body-file`` (UTF-8, strict) into ``args.body``; the refusal when it cannot be, or no comment body."""
    if (args.noun, args.verb) not in _BODY_FROM_FILE:
        return None
    if named := args.body_file:
        if args.body:
            return f'[forge] {args.noun} {args.verb}: give --body or --body-file, not both'
        try:
            raw = sys.stdin.buffer.read() if named == '-' else Path(named).read_bytes()
            args.body = raw.decode('utf-8')
        except (OSError, UnicodeDecodeError) as unread:
            return f'[forge] {args.noun} {args.verb}: --body-file {named} cannot be read as UTF-8 ({unread})'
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
