"""THE HOME OF A FAMILY REPO: the family catalogue names it, never a checkout's ``origin``.

THE WALL (2026-12-05). A repo moved to another forge and its old copy was archived; every local checkout still
pointed ``origin`` at the archived copy while the catalogue (``[family_repos]``, :mod:`dev_lab.dev.familymanifest`)
already named the live home. The forge door read ``origin`` alone, so no seat could comment or open a pull request.

ONE SOURCE. :func:`home` answers which repository a forge verb in a checkout talks to:

1. an explicit ``--repo <owner/name>`` (a repository outside the catalogue), on the origin's host; a bare
   ``--repo <name>`` is the catalogue row of that name (its key or its remote's repository name), refused naming
   the candidates when none or several match;
2. else the catalogue row of this checkout -- the row whose remote IS the origin, else whose ``[repos]`` path is
   this checkout's main tree, else the one row naming the origin's repository name -- and, when the origin
   disagrees with it, ONE line naming the mismatch and its door (``git -C <checkout> remote set-url origin <url>``);
3. else the origin, as before.

:func:`archived_line` turns a forge's "archived" refusal into one naming the catalogued home (or ``--repo``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

from dev_lab.dev.checkout import git_out
from dev_lab.dev.familymanifest import family_rows, remote_key
from dev_lab.dev.forge import Forge, UnreadableRemote, forge_of_url

__all__ = ['Home', 'archived_line', 'home']

_ARCHIVED: Final = 'archived'


@dataclass(frozen=True)
class Home:
    """The repository a forge verb reaches, the catalogued url it came from (``''`` when none), and what to say."""

    forge: Forge
    catalogued: str = ''
    said: str = ''


def _main_tree(root: Path) -> Path | None:
    common = git_out(root, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    return Path(common.strip()).parent.resolve() if common and common.strip() else None


def _row_for(origin: Forge, root: Path, live: Mapping[str, Any]) -> str:
    """The catalogued remote of *root*'s family row; ``''`` when no row is this checkout's."""
    remotes = {name: str(row.get('remote', '')) for name, row in family_rows(live).items() if row.get('remote')}
    wanted = remote_key(f'https://{origin.identity}')
    for remote in remotes.values():
        if remote_key(remote) == wanted:
            return remote
    declared: object = live.get('repos', {})
    paths: Mapping[str, object] = cast('Mapping[str, object]', declared) if isinstance(declared, Mapping) else {}
    tree = _main_tree(root) if paths else None
    for name, path in paths.items() if tree is not None else ():
        if name in remotes and Path(str(path)).resolve() == tree:
            return remotes[name]
    named = [remote for remote in remotes.values() if remote_key(remote).rsplit('/', 1)[-1] == origin.repo.lower()]
    return named[0] if len(named) == 1 else ''


def home(root: Path, origin: Forge, live: Mapping[str, Any], *, repo: str = '') -> Home:
    """Where a forge verb in *root* goes, given its *origin* and the machine config *live* (see the module).

    Raises:
        UnreadableRemote: *repo* is neither ``<owner>/<name>`` nor the name of exactly one catalogue row.

    """
    if repo and '/' not in repo.strip('/'):
        return _bare(repo.strip('/'), live)
    if repo:
        owner, _, name = repo.strip('/').partition('/')
        if not owner or not name or '/' in name:
            msg = f'--repo {repo!r} is not <owner>/<name>'
            raise UnreadableRemote(msg)
        return Home(Forge(host=origin.host, owner=owner, repo=name))
    catalogued = _row_for(origin, root, live)
    if not catalogued:
        return Home(origin)
    forge = forge_of_url(catalogued)
    if forge.identity.lower() == origin.identity.lower():
        return Home(origin, catalogued)
    said = (
        f'origin {origin.identity} is not the catalogued home {forge.identity}: the forge door uses the catalogue; '
        f're-point the checkout: git -C {Path(root).as_posix()} remote set-url origin {catalogued}'
    )
    return Home(forge, catalogued, said)


def _bare(name: str, live: Mapping[str, Any]) -> Home:
    """The catalogue row a bare ``--repo <name>`` means: its key or its remote's repository name, case-blind."""
    rows = {key: str(row.get('remote', '')) for key, row in family_rows(live).items() if row.get('remote')}
    wanted = name.lower()
    hits = sorted({remote_key(url): url for key, url in rows.items()
                   if wanted in {key.lower(), remote_key(url).rsplit('/', 1)[-1]}}.items())  # fmt: skip
    if len(hits) == 1:
        return Home(forge_of_url(hits[0][1]), hits[0][1])
    if hits:
        msg = f'--repo {name!r} is ambiguous in [family_repos]: pass one of ' + ', '.join(
            '/'.join(key.split('/')[1:]) + f' ({key})' for key, _ in hits
        )
        raise UnreadableRemote(msg)
    known = ', '.join(sorted(rows)) or 'none'
    msg = f'--repo {name!r} names no family repo in [family_repos] (known: {known}): pass --repo <owner>/<name>'
    raise UnreadableRemote(msg)


def archived_line(refusal: str, where: Home) -> str:
    """One line for a forge refusal saying the repository is archived; ``''`` for any other refusal."""
    if _ARCHIVED not in refusal.lower():
        return ''
    door = (
        f'the catalogued home is {where.catalogued}: re-point origin there (git remote set-url origin '
        f'{where.catalogued})'
        if where.catalogued
        else 'the catalogue names no other home: declare the live one in [family_repos], or pass --repo <owner/name>'
    )
    return f'{where.forge.identity} is archived (read-only); {door}'


# the catalogue resolves a family repo's forge home, split from forgeclient (module-size band)
__provenance__ = ('original',)
