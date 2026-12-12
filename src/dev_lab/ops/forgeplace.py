"""``forge token mint --into PATH | --into-role ROLE``: the minted token written straight into its host file.

A token printed to stdout lands wherever its caller captures it -- a workstation-driven plan run captured one into a
local output file (#1922). With a :class:`Placement` the door never prints the token: it writes it into the
destination on THIS host atomically -- a temporary file beside it, created with the declared mode, owned as declared,
flushed, then renamed over -- and says only ``placed <path> for <login>``. The destination is part of the request,
so the consent's digest (:meth:`dev_lab.ops.forgerequests.TokenRequest.subject`) covers path, owner, mode and form:
a credential granted for one file places into no other. An existing file is refused unless ``--rotate``, before the
consent is spent.

``--into-role R [--forge HOST]`` reads the destination from R's declared file (one source,
:func:`dev_lab.ops.forgewho.role_file`): ``[ops.R.tokens]`` and ``[ops.config] token_file`` hold the bare token,
``[ops.promote] credentials`` is a git credential store whose line for ``--host`` is replaced, the others kept.
``--into PATH`` may instead ask ``--form store``: one git-credential-store line ``https://<login>:<token>@<host>``.
"""

from __future__ import annotations

import os
import shutil
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.ops.giteaadmin import ForgeRefused

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

__all__ = ['FORMS', 'Placement', 'add_arguments', 'from_args', 'place', 'store_logins']

#: The shapes a placed file takes: the bare token, or one git-credential-store line.
FORMS: Final = ('token', 'store')


@dataclass(frozen=True)
class Placement:
    """Where a minted token goes on this host: *path*, its ``user:group`` *owner* ('' keeps root's), *mode*, *form*."""

    path: str
    owner: str = ''
    mode: int = 0o600
    form: str = 'token'
    host: str = ''

    def fields(self) -> dict[str, str]:
        """What the consent digest covers of this destination."""
        return {'into': self.path, 'owner': self.owner, 'mode': f'{self.mode:04o}', 'form': self.form,
                'host': self.host}  # fmt: skip

    def _lines(self) -> list[str]:
        """The destination's non-empty lines (none when absent)."""
        target = Path(self.path)
        return [line for line in target.read_text(encoding='utf-8').splitlines() if line.strip()] if (
            target.exists()) else []  # fmt: skip

    def _others(self) -> list[str]:
        """A store's lines for other forges, kept as they are; a bare-token file keeps none."""
        if self.form != 'store':
            return []
        return [line for line in self._lines() if urllib.parse.urlsplit(line.strip()).hostname != self.host]

    def content(self, login: str, token: str) -> str:
        """The file's text for *login*'s *token* in this form (a store keeps its other forges' lines)."""
        if self.form == 'store':
            return ''.join(f'{line}\n' for line in [*self._others(), f'https://{login}:{token}@{self.host}'])
        return f'{token}\n'

    def admits(self, *, rotate: bool) -> None:
        """Refuse replacing a token unless *rotate*: an existing file, or a store's line for this forge.

        Raises:
            ForgeRefused: the destination holds a token for it and *rotate* is not set.

        """
        if rotate or not Path(self.path).exists():
            return
        if self.form == 'store':
            if len(self._others()) == len(self._lines()):
                return  # the store holds no line for this forge yet
            msg = f'{self.path} holds a line for {self.host}; --rotate replaces it'
            raise ForgeRefused(msg)
        msg = f'{self.path} exists; --rotate replaces it'
        raise ForgeRefused(msg)


def _chown(path: str, owner: str) -> None:
    user, _, group = owner.partition(':')
    if user and group:
        shutil.chown(path, user, group)
    elif user:
        shutil.chown(path, user=user)
    else:
        shutil.chown(path, group=group)


def place(placement: Placement, login: str, token: str, *, chown: Callable[[str, str], None] = _chown) -> str:
    """Write *token* into *placement* atomically; what to say (never the token).

    Raises:
        OSError: the directory is not writable or the owner does not exist; nothing is left behind.

    """
    target = Path(placement.path)
    temporary = target.with_name(f'.{target.name}.{os.getpid()}.tmp')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, placement.mode)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            handle.write(placement.content(login, token))
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(placement.mode)  # the umask may have narrowed it
        if placement.owner:
            chown(str(temporary), placement.owner)
        temporary.replace(target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return f'placed {target} for {login}'


def store_logins(path: str) -> list[tuple[str, str]]:
    """``(host, login)`` of each line of the git credential store *path*; never a token.

    Raises:
        OSError: the file cannot be read.

    """
    lines = [line.strip() for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]
    return [(parts.hostname or '', urllib.parse.unquote(parts.username or ''))
            for parts in map(urllib.parse.urlsplit, lines)]  # fmt: skip


def add_arguments(minting: argparse.ArgumentParser, roles: tuple[str, ...]) -> None:
    """The placement options of ``token mint`` (PROPOSED)."""
    into = minting.add_mutually_exclusive_group()
    into.add_argument('--into', default='', metavar='PATH', help='write the token into PATH on this host, unprinted')
    into.add_argument('--into-role', default='', choices=roles, help="write it into the role's declared token file")
    minting.add_argument('--forge', default=None, help='with --into-role: the forge host (the role holds several)')
    minting.add_argument('--owner', default='', metavar='USER:GROUP', help='the placed file owner (default root)')
    minting.add_argument('--file-mode', default='0600', help='the placed file mode, octal')
    minting.add_argument('--form', default='token', choices=FORMS, help='with --into: bare token or a store line')
    minting.add_argument('--host', default='', help='with --form store: the forge host the line names')


def from_args(args: argparse.Namespace, role_file: Callable[[str, str | None], str]) -> Placement | None:
    """The parsed mint's :class:`Placement`, or ``None`` when it prints; *role_file* names a role's token file.

    Raises:
        ForgeRefused: a malformed mode, a store line without its host, or a store form asked of a role's file.

    """
    if not args.into and not args.into_role:
        return None
    try:
        mode = int(args.file_mode, 8)
    except ValueError:
        msg = f'--file-mode {args.file_mode!r} is not octal'
        raise ForgeRefused(msg) from None
    if args.into:
        if args.form == 'store' and not args.host:
            msg = '--form store needs --host, the forge the line names'
            raise ForgeRefused(msg)
        return Placement(args.into, args.owner, mode, args.form, args.host if args.form == 'store' else '')
    path = role_file(args.into_role, args.forge)
    if args.into_role == 'promote':  # [ops.promote] credentials is a git credential store
        host = args.host or args.forge
        if not host:
            msg = '--into-role promote writes a store line: name its forge with --host'
            raise ForgeRefused(msg)
        return Placement(path, args.owner, mode, 'store', host)
    if args.form != 'token':
        msg = f'the {args.into_role} token file holds the bare token; --form store is --into or promote only'
        raise ForgeRefused(msg)
    return Placement(path, args.owner, mode, 'token')
