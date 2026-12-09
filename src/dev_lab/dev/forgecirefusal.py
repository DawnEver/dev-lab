"""What a failed CI read says, and the door its cause names -- split from :mod:`dev_lab.dev.forgeci` (module-size band).

A permission refusal is the ACCOUNT's grant on that repo (the credential authenticated), never ``auth login``; only
a refused CREDENTIAL names it (2026-11-29: an agent told to log in again whose account simply lacked Actions read).
"""

from __future__ import annotations

from http import HTTPStatus
from typing import Final

from dev_lab.dev.forgecredential import LOGIN_DOOR
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgework import GITEA, Client

__all__ = ['ACCOUNT_DOOR', 'refusal', 'status_of']


def status_of(failed: ForgeCallFailed) -> int:
    """The HTTP status *failed* ended on; a download's message is never printed (a redirect's URL is signed)."""
    return failed.report.attempts[-1].returncode if failed.report.attempts else 0


#: The door of an ACCOUNT refused Actions read on a Gitea forge: its grant is declared, then applied under consent.
ACCOUNT_DOOR: Final = (
    "the [ops.forge.accounts.{login}] declaration (role, repos) in the forge host's config file -- a write role "
    'grants every repo unit, Actions included, on each repo it holds; the user applies it (config apply, then '
    'forge account ensure --login {login}) under consent'
)


def refusal(failed: ForgeCallFailed, host: str, client: Client) -> str:
    """What a failed API read says, with the door its cause names: the ACCOUNT's grant, the credential, no API.

    A permission refusal (the credential authenticated, the account lacks the right) never names ``auth login``:
    a new token of the same account is refused the same. Only a refused CREDENTIAL names it.
    """
    status = status_of(failed)
    if failed.permission:
        login, repo = _login(client), f'{client.forge.owner}/{client.forge.repo}'
        door = (
            ACCOUNT_DOOR.format(login=login)
            if client.backend is GITEA
            else f"the account's Actions read on {repo} (a collaborator grant, or a fine-grained token's Actions read)"
        )
        return f'{failed} -- account {login} lacks Actions read on {repo}; the door is {door}'  # fmt: skip
    if status in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}:
        return (f'{failed} -- the forge refused the stored credential itself; store a working token: '
                f'{LOGIN_DOOR.format(host=host)}')  # fmt: skip
    if status == HTTPStatus.NOT_FOUND:
        return f'{failed} -- {host} answered 404: no such run, pull request or job, or this forge has no Actions API'
    return str(failed)


def _login(client: Client) -> str:
    """The login the credential authenticates as; ``<this account>`` when even that read fails."""
    try:
        return client.whoami()
    except ForgeCallFailed:
        return '<this account>'


# the refusal and its door, split from forgeci at the module-size band (2026-11-29)
__provenance__ = ('original',)
