"""``forge attachment get <url-or-uuid> -o PATH [--sha256 HEX]`` and ``forge issue attachments N``: the download side.

``forge issue comment N --attach PATH`` uploads a file too large for git (the family refuses files over 500 KB);
this door brings it back: an authenticated download through the forge client, bounded by
:data:`~dev_lab.dev.forgework.ATTACH_MAX_BYTES`, refused when it does not hash to the named sha256, written only
once whole. ``issue attachments N`` lists each comment's attachments (comment id, name, uuid, size). Gitea only:
GitHub has no comment attachments, and the refusal names its doors.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from lab_commons.log import emit

from dev_lab.dev import _forgework_verbs
from dev_lab.dev.forge import Transport, forge_transport
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgework import GITHUB, AttachRefused

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from dev_lab.dev.forgework import Client

__all__ = ['GITHUB_NO_ATTACHMENTS', 'Listed', 'Saved', 'attachment_url', 'fetch', 'issue_attachments', 'main']

#: GitHub keeps no comment attachments behind its API, so there is nothing for this door to read there.
GITHUB_NO_ATTACHMENTS: Final = (
    'GitHub has no comment attachments behind its REST API, so nothing was read. Door: a release asset '
    '(python -m dev_lab.dev.forge records get <name>), or a CI artifact (python -m dev_lab.dev.forge ci artifact <ref>)'
)
_UUID: Final = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', re.IGNORECASE)
_HEX64: Final = re.compile(r'[0-9a-f]{64}')


@dataclass(frozen=True)
class Saved:
    """One downloaded attachment: where it was written, its sha256 and size."""

    path: str
    sha256: str
    bytes: int


@dataclass(frozen=True)
class Listed:
    """One attachment on one comment of an issue."""

    comment: int
    name: str
    uuid: str
    size: int
    url: str


def _gitea(client: Client) -> None:
    if client.backend is GITHUB:
        raise AttachRefused(GITHUB_NO_ATTACHMENTS)


def attachment_url(client: Client, ref: str) -> str:
    """The download URL *ref* names: a bare uuid is ``https://<forge host>/attachments/<uuid>``, a URL is itself."""
    _gitea(client)
    if _UUID.fullmatch(ref):
        return f'https://{client.backend.host(client.forge)}/attachments/{ref}'
    if not ref.startswith(('https://', 'http://')):
        msg = f'{ref!r} is neither an attachment uuid nor a URL. Door: python -m dev_lab.dev.forge issue attachments N'
        raise AttachRefused(msg)
    return ref


def fetch(client: Client, ref: str, dest: Path, *, sha256: str | None = None) -> Saved:
    """Download attachment *ref* into *dest*; nothing is written unless it is bounded and hashes to *sha256*."""
    if sha256 is not None and not _HEX64.fullmatch(sha256 := sha256.lower()):
        msg = f'--sha256 {sha256!r} is not 64 hex digits. Door: name the sha256 the upload printed'
        raise AttachRefused(msg)
    content = client.download(attachment_url(client, ref))
    _forgework_verbs.bounded(ref, content)
    got = hashlib.sha256(content).hexdigest()
    if sha256 is not None and got != sha256:
        msg = (
            f'{ref} hashes to sha256={got} ({len(content)} bytes), not the named {sha256}, so nothing was written. '
            'Door: check the attachment named is the one meant, or re-attach it'
        )
        raise AttachRefused(msg)
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(f'{dest.name}.partial')
    partial.write_bytes(content)
    partial.replace(dest)
    return Saved(str(dest), got, len(content))


def issue_attachments(client: Client, number: int) -> tuple[Listed, ...]:
    """Every attachment on issue *number*'s comments, in comment order."""
    _gitea(client)
    comments: list[Mapping[str, Any]] = client.call('GET', f'{client.repo}/issues/{number}/comments') or []
    return tuple(
        Listed(
            int(comment['id']),
            str(asset.get('name') or ''),
            str(asset.get('uuid') or ''),
            int(asset.get('size') or 0),
            str(asset.get('browser_download_url') or ''),
        )
        for comment in comments
        for asset in comment.get('assets') or ()
    )


def _parser() -> argparse.ArgumentParser:
    built = argparse.ArgumentParser(prog='dev_lab.dev.forge attachment', description=__doc__.splitlines()[0])
    verbs = built.add_subparsers(dest='verb', required=True)
    get = verbs.add_parser('get', help='download one attachment (Gitea)')
    get.add_argument('ref', help='the attachment URL, or its uuid')
    get.add_argument('-o', '--output', required=True, type=Path, help='where to write it')
    get.add_argument('--sha256', help='refuse unless it hashes to this (the upload printed it)')
    listing = verbs.add_parser('list', help="each comment's attachments on issue N")
    listing.add_argument('number', type=int)
    listing.add_argument('--json', action='store_true')
    return built


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
) -> int:
    """``get <url-or-uuid> -o PATH [--sha256 HEX]`` | ``list N [--json]``; exit 1 on a forge failure, 2 on a refusal."""
    args = _parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    client = client_for(Path.cwd() if cwd is None else cwd, env=env, transport=transport)
    try:
        if args.verb == 'get':
            saved = fetch(client, args.ref, args.output, sha256=args.sha256)
            emit(f'saved {saved.path} sha256={saved.sha256} bytes={saved.bytes}')
            return 0
        listed = issue_attachments(client, args.number)
    except ForgeCallFailed as failed:
        emit(f'[forge] {failed}', err=True)
        return 1
    except AttachRefused as refused:
        emit(f'[forge] {refused}', err=True)
        return 2
    if args.json:
        emit(json.dumps([asdict(one) for one in listed], indent=2))
    else:
        rows = [f'comment {one.comment}  {one.name}  {one.uuid}  {one.size} bytes' for one in listed]
        emit('\n'.join(rows) or f'issue #{args.number}: no attachments')
    return 0
