"""WHAT A ROLE SERVES: its repos, and the ONE credential each of their forges names -- refused at load when it lies.

The probe and the judge each declare their own ``repos`` (clone or web URLs on any forge) and, per forge
host, a token file; the judge may name a GitHub App instead (``[ops.judge.apps]``, :mod:`dev_lab.dev.forgeapp`).
An empty set, one repository twice, a forge with no credential, a credential no repo uses, a forge credentialed twice
and a malformed App are refused here, once, for every role. Break-glass declares none: its set derives from the
family layer's ``[family_repos]`` (:func:`family_remotes`, user ruling 2026-12-06).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_lab.dev.familymanifest import FAMILY_TABLE, family_rows
from dev_lab.dev.forge import forge_of_url

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ['app_of_forge', 'credential_files', 'credentials_shaped', 'family_remotes', 'served', 'served_by']


def served(repos: tuple[str, ...], tokens: Mapping[str, str], where: str) -> None:
    """Refuse an empty repo set, one identity twice, a forge with no token, or a token no repo uses."""
    if not repos:
        msg = f'{where} serves no repo: declare repos = ["https://<forge>/<owner>/<name>.git", ...]'
        raise ValueError(msg)
    identities = [forge_of_url(url).identity for url in repos]
    if len(set(identities)) != len(identities):
        msg = f'{where} repos name one repository twice: {identities}'
        raise ValueError(msg)
    hosts = {forge_of_url(url).host for url in repos}
    if untokened := sorted(hosts - set(tokens)):
        msg = f'{where} forge {", ".join(untokened)} names no token: add it to {where[:-1]}.tokens]'
        raise ValueError(msg)
    if unused := sorted(set(tokens) - hosts):
        msg = f'{where[:-1]}.tokens] {", ".join(unused)} serves no repo in {where} repos'
        raise ValueError(msg)


def _app_entry(app: Mapping[str, Any]) -> bool:
    """Whether *app* is exactly ``{app_id = <positive integer>, key_file = "<path>"}``."""
    app_id, key_file = app.get('app_id'), app.get('key_file')
    shaped = set(app) == {'app_id', 'key_file'} and isinstance(key_file, str) and bool(key_file)
    return shaped and type(app_id) is int and app_id > 0


def served_by(
    repos: tuple[str, ...], tokens: Mapping[str, str], apps: Mapping[str, Mapping[str, Any]], where: str
) -> None:
    """:func:`served` over a token OR an App per forge, also refusing a forge named by both or by a bad App.

    An App is ``{app_id, key_file}``; a standing GitHub token is refused at load (:mod:`dev_lab.ops.configretired`).
    """
    credentials_shaped(tokens, apps, where)
    served(repos, {**tokens, **dict.fromkeys(apps, '')}, where)


def credentials_shaped(tokens: Mapping[str, str], apps: Mapping[str, Mapping[str, Any]], where: str) -> None:
    """Refuse a forge named by both a token and an App, and a malformed App.

    The half of :func:`served_by` a role whose repos derive elsewhere (break-glass, from ``[family_repos]``) checks
    at load.
    """
    if twice := sorted(set(tokens) & set(apps)):
        msg = f'{where} forge {", ".join(twice)} names both a token and an app: one identity per forge'
        raise ValueError(msg)
    for host, app in apps.items():
        if not _app_entry(app):
            msg = f'{where[:-1]}.apps] {host} must be {{app_id = <positive integer>, key_file = "<path>"}}: {app}'
            raise ValueError(msg)


def family_remotes(family: Mapping[str, Any], *, retired: bool) -> tuple[str, ...]:
    """The ``remote`` of every ``[family_repos]`` row of *family* (name -> ``{remote, branch, retired}``); by name.

    A non-retired row is always one; a ``retired`` row only with *retired* -- break-glass's admission serves it while
    it still has open PRs to merge, its LAND tick never sweeps it (user ruling 2026-12-06). A row with no remote and a
    malformed table hold none.
    """
    rows = family_rows({FAMILY_TABLE: family})
    return tuple(
        str(row['remote'])
        for _, row in sorted(rows.items())
        if str(row.get('remote', '')).strip() and (retired or not row.get('retired'))
    )


def credential_files(tokens: Mapping[str, str], apps: Mapping[str, Mapping[str, Any]]) -> tuple[str, ...]:
    """Every file a role reads a credential from: its token files and its Apps' key files, sorted."""
    return tuple(sorted({*tokens.values(), *(str(app['key_file']) for app in apps.values())}))


def app_of_forge(apps: Mapping[str, Mapping[str, Any]], url: str) -> tuple[int, Path] | None:
    """``(app_id, key_file)`` of the App a role acts as on *url*'s forge, else ``None`` (a token forge)."""
    found = apps.get(forge_of_url(url).host)
    return None if found is None else (int(found['app_id']), Path(str(found['key_file'])))
