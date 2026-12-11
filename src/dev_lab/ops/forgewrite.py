"""A forge's ``write`` account covers every ``[ops.forge] repos`` entry or withholds it BY NAME.

One of the checks :mod:`dev_lab.ops.configcheck` runs over a server host file; why a write account needs every
repo is :mod:`dev_lab.ops.giteaadmin`'s account-role note.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

__all__ = ['write_gaps']


def write_gaps(forge: Mapping[str, Any]) -> list[str]:
    """Each ``write`` account of ``[ops.forge]`` that omits a forge repo without withholding it by name.

    A write account is one agents work through: it pushes, opens PRs and reads the CI that gates them on every
    forge repo, and only a repo it holds as a collaborator gives it the Actions unit (a team-only reach may not).
    So its ``repos`` (absent: the forge's set) must cover ``[ops.forge] repos``, except the repos its ``withheld``
    names -- the explicit exclusion. A withheld repo the account holds, or one the forge lacks, is refused too.
    """
    shared, found = _names(forge.get('repos')), list[str]()
    accounts: Mapping[str, Any] = forge.get('accounts') or {}
    for login, row in accounts.items():
        if not isinstance(row, Mapping) or cast('Mapping[str, Any]', row).get('role') != 'write':
            continue
        declared = cast('Mapping[str, Any]', row)
        withheld = _names(declared.get('withheld'))
        held = set(_names(declared['repos'])) if 'repos' in declared else set(shared) - set(withheld)
        where = f'[ops.forge.accounts.{login}]'
        if stray := sorted(set(withheld) - set(shared)):
            found.append(f'{where} withheld names {stray}, no [ops.forge] repos entry')
        if granted := sorted(set(withheld) & held):
            found.append(f'{where} withheld names {granted}, which its repos grant: drop one')
        if missing := [repo for repo in shared if repo not in held and repo not in withheld]:
            whole = held | set(missing) == set(shared)
            add = 'drop its repos line (it then holds the whole set)' if whole else f'add {missing} to its repos'
            named = ', '.join(f'"{repo}"' for repo in missing)
            found.append(f'{where} repos omits {missing}: a write account works on, and reads the CI of, every '
                         f'[ops.forge] repo -- {add}, or exclude by name: withheld = [{named}]')  # fmt: skip
    return found


def _names(value: object) -> list[str]:
    """A TOML list of repo names as strings; anything else holds none."""
    return [str(item) for item in cast('list[object]', value)] if isinstance(value, list) else []
