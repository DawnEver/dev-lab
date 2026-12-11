"""FAMILY-KEY-DECLARED: a change that reads a family-file key lands only once hosts-config main declares it.

lab-commons 6c0a95241 moved its callers to ``[storage] objects``/``objects_cap`` while hosts-config's
``family.toml`` declared only ``runs``: every upload in the family refused for hours and nothing refused at land
time. So a consumer's suite asserts the keys lab-commons reads with no fallback -- the one schema,
:data:`lab_commons.storage.FAMILY_KEYS`, read by :func:`lab_commons.storage.undeclared_family_keys` (in lab-commons
itself the checkout's own; elsewhere the locked one) -- against hosts-config MAIN's family file. A consumer calls::

    from dev_lab.dev.famtests.familykeys import assert_family_keys_declared

    def test_every_required_family_key_is_declared() -> None:
        assert_family_keys_declared(clone=None)

The family file read is hosts-config main's ``origin/main`` blob, fetched through
:func:`~dev_lab.dev.netverb.run_network_verb` into *clone* (``None``: this machine's ``[devhost] source``), else that
clone's checked-out ``family.toml``. With neither reachable the check SKIPS with ONE warning naming the cause (user
ruling 2026-12-09: hosts-config should always be reachable; never a silent pass, never a hard failure). The reverse
-- hosts-config retiring a key the locked lab-commons still requires -- is
:func:`dev_lab.ops.configcheck.required_key_defects`.
"""

from __future__ import annotations

import tomllib
import warnings
from typing import TYPE_CHECKING, Any, Final

import lab_commons.launch as _door
import pytest
from lab_commons import storage

from dev_lab.dev import allocation, netverb

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['UNREACHED', 'FamilyKeyUnchecked', 'FamilyKeysUndeclared', 'assert_family_keys_declared', 'main_family']

#: The family file's path in hosts-config and the branch it lands on.
FAMILY_FILE: Final = 'family.toml'
TRUNK: Final = 'main'
_FETCH_TIMEOUT_S: Final = 60.0
#: The outcome an unreached family file raises (the ruled skip): named so a caller asserts it by this name.
UNREACHED: Final = pytest.skip.Exception


class FamilyKeyUnchecked(UserWarning):
    """No hosts-config family file was reachable, so FAMILY-KEY-DECLARED was skipped: the cause is the message."""


class FamilyKeysUndeclared(AssertionError):
    """A key lab-commons reads with no fallback is absent from hosts-config main's family file."""


class _Unreachable(LookupError):
    pass


def main_family(clone: Path) -> tuple[dict[str, Any], str]:
    """Hosts-config main's family file and where it was read: the fetched ``origin/main`` blob, else the checkout."""
    if not (clone / '.git').exists():
        msg = f'{clone.as_posix()} is no hosts-config clone'
        raise _Unreachable(msg)
    fetched = netverb.run_network_verb(
        ['git', 'fetch', '--quiet', 'origin', TRUNK], cwd=clone, timeout=_FETCH_TIMEOUT_S
    )
    if fetched.ok:
        shown = _door.run(
            ['git', 'show', f'origin/{TRUNK}:{FAMILY_FILE}'],
            cwd=clone, capture_output=True, text=True, encoding='utf-8', check=False,
        )  # fmt: skip
        if shown.returncode == 0:
            return tomllib.loads(shown.stdout), f'hosts-config origin/{TRUNK}:{FAMILY_FILE}'
    local = clone / FAMILY_FILE
    if not local.is_file():
        msg = f'origin/{TRUNK} was not fetched ({fetched.diagnosis.value}) and {local.as_posix()} does not exist'
        raise _Unreachable(msg)
    return tomllib.loads(local.read_text(encoding='utf-8')), f'the local hosts-config checkout {local.as_posix()}'


def assert_family_keys_declared(*, clone: Path | None) -> None:
    """Raise :class:`FamilyKeysUndeclared` naming each required key main lacks; unreached: skip, warned."""
    try:
        family, where = main_family(clone if clone is not None else allocation.config_clone())
    except LookupError as unreached:
        line = f'FAMILY-KEY-DECLARED skipped: no hosts-config family file reachable ({unreached})'
        warnings.warn(line, FamilyKeyUnchecked, stacklevel=2)
        pytest.skip(line)
    if missing := storage.undeclared_family_keys(family):
        msg = (
            f'FAMILY-KEY-DECLARED: {", ".join(missing)} is read with no fallback but {where} does not declare it: '
            'land the hosts-config change declaring it first, then this one'
        )
        raise FamilyKeysUndeclared(msg)
