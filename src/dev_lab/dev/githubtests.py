"""GITHUB-TESTS-ON-ACTIONS: a repo hosted on github.com is tested by GitHub Actions alone (user ruling 2026-11-27).

The ruling, repeated many times before it became this mechanism: no host -- an HPC account, an ops host, a
workstation -- ever produces a test part of a GitHub repo. Every place that could make one is refused by name:

* the family's roles binding (:func:`family_refusals`): ``[roles.github] tests``, or a GitHub repo's
  ``[roles.repos."<owner>/<repo>"] tests``, bound to anything but ``"ci"``;
* an HPC account's ``[deploy] repos`` row (:func:`account_refusals`): a GitHub repo (its remote read from the row,
  else its ``[family_repos]`` row) that declares ``verify`` or ``claims`` -- an account may deploy one as the kit,
  never verify it (user ruling 2026-12-06) -- or that the family binds a role of to THIS account's grant;
* a cluster seat's ``forge serve`` on a GitHub repo (:func:`github_serve_refusal`): refused before it reads a part;
* the repo itself (:func:`dev_lab.dev.rolecheck.repo_refusals`): a required part GitHub Actions does not post.

A Gitea repo is untouched: its tests may be bound to a cluster or a host. The forge of a repo is read from its remote
(:func:`dev_lab.dev._forgebackends.backend_for`), the family's ``[family_repos]`` being the one list of remotes.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, Final, cast

from dev_lab.dev._forgebackends import backend_for
from dev_lab.dev.accounthost import grant_of, resolved_repos
from dev_lab.dev.forge import UnreadableRemote, forge_of_url
from dev_lab.dev.roles import CI, HPC, ROLES, TESTS, Unbound, binding, executor_from

__all__ = [
    'DOOR',
    'FORGE',
    'RULE',
    'VERIFIER',
    'account_refusals',
    'family_refusals',
    'github_serve_refusal',
    'on_github',
]

#: The rule's registered id (``dev_lab.dev.rules``).
RULE: Final = 'GITHUB-TESTS-ON-ACTIONS'
#: The forge kind the rule binds, as :mod:`dev_lab.dev.roles` names it.
FORGE: Final = 'github'
#: Where a GitHub repo's part that needs more than the base job goes instead of onto a host.
DOOR: Final = 'its parts come from GitHub Actions: declare them in [tool.dev_lab.parts] hosted'
#: Why an account never verifies a GitHub repo, and the door: who verifies it instead.
VERIFIER: Final = 'GitHub CI is its verifier'
#: The ``[deploy] repos`` keys that make an account verify a repo (its parts, its claims).
VERIFYING_KEYS: Final = ('verify', 'claims')


def _slug(url: str) -> str | None:
    """``<owner>/<repo>`` of a remote *url* hosted on github.com; ``None`` for another forge or an unreadable url."""
    try:
        forge = forge_of_url(url)
    except UnreadableRemote:
        return None
    return f'{forge.owner}/{forge.repo}' if backend_for(forge).name == FORGE else None


def on_github(url: str) -> bool:
    """Whether the remote *url* is a repo hosted on github.com."""
    return _slug(url) is not None


def _github_repos(layer: Mapping[str, Any]) -> Iterator[str]:
    rows: Mapping[str, Mapping[str, Any]] = layer.get('family_repos', {})
    for row in rows.values():
        if slug := _slug(str(row.get('remote', ''))):
            yield slug


def family_refusals(layer: Mapping[str, Any]) -> list[str]:
    """Every ``tests`` binding of *layer* that puts a GitHub repo's tests anywhere but GitHub Actions."""
    found: list[str] = []
    forge_table: Mapping[str, Any] = layer.get('roles', {}).get(FORGE, {})
    seen: set[str] = set()
    if TESTS in forge_table:
        try:
            executor = executor_from(forge_table[TESTS], f'[roles.{FORGE}] {TESTS}')
        except Unbound:
            executor = None  # malformed: roles.host_refusals / the render names it
        if executor is not None and executor.kind != CI:
            seen.add(f'[roles.{FORGE}] {TESTS}')
            found.append(
                f'[roles.{FORGE}] {TESTS} = {executor}: a GitHub repo is tested only by GitHub Actions ({RULE}) -- '
                f'bind {TESTS} = "{CI}"; {DOOR}'
            )
    for repo in _github_repos(layer):
        try:
            where, executor = binding(layer, FORGE, repo, TESTS)
        except Unbound:
            continue
        if executor.kind != CI and where not in seen:
            found.append(
                f'{where} = {executor}: {repo} is on github.com, tested only by GitHub Actions ({RULE}) -- '
                f'bind {TESTS} = "{CI}" or delete the override; {DOOR}'
            )
    return found


def account_refusals(name: str, host: Mapping[str, Any], layer: Mapping[str, Any]) -> list[str]:
    """Every ``[deploy] repos`` row of account file *name* (parsed: *host*) that would serve a GitHub repo's queue."""
    grant = grant_of(name, layer)
    if grant is None:
        return []  # accounthost.check names a file of no grant
    found: list[str] = []
    resolved: list[object] = resolved_repos(host.get('deploy', {}), layer)
    rows = [cast('Mapping[str, Any]', row) for row in resolved if isinstance(row, Mapping)]
    for row in rows:
        repo = _slug(str(row.get('url', '')))
        if repo is None:
            continue
        label = f'{name}: [deploy] repos {row.get("name", repo)} ({repo})'
        if keys := [key for key in VERIFYING_KEYS if key in row]:
            found.append(
                f'{label} declares {" and ".join(keys)}, yet its remote is on github.com: an account may deploy a '
                f'GitHub repo as the kit, never verify it ({RULE}) -- drop {" and ".join(keys)} from the row; '
                f'{VERIFIER}'
            )
            continue
        for role in ROLES:
            try:
                where, executor = binding(layer, FORGE, repo, role)
            except Unbound:
                continue
            here = executor.cluster == grant.get('cluster') and executor.grant_role == grant.get('role')
            if executor.kind == HPC and here:
                found.append(
                    f'{label} would be served here -- {where} = {executor} binds it to this account, yet a GitHub '
                    f'repo is tested only by GitHub Actions ({RULE}): bind its roles off this grant; {DOOR}'
                )
                break
    return found


def github_serve_refusal(repo_url: str) -> str | None:
    """Why a cluster seat's ``forge serve`` refuses *repo_url* -- a GitHub repo -- else ``None``."""
    if not on_github(repo_url):
        return None
    return (
        f'{repo_url} is on github.com: a cluster account never verifies a GitHub repo ({RULE}) -- {VERIFIER}; '
        'serve it nowhere here, and drop any verify or claims on its [deploy] repos row'
    )
