"""The family's object store as the baselines door's :class:`Store` -- lock-named objects only, under the cap.

One namespace (``sha256/<hex>``, user ruling 2026-11-30): a baseline goes up through the ONE upload door
(:meth:`lab_commons.objects.RcloneObjects.put`), which refuses a sha256 no lock names, a class that is not stored
and an upload crossing the family's cap; it comes back only by a sha256 the lock names.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from dev_lab.dev.storage import lock_objects

if TYPE_CHECKING:
    from lab_commons.objects import RcloneObjects

__all__ = ['Store', 'Undeclared', 'object_store']


class Undeclared(LookupError):
    """The family declares no object store: the message names where it is declared."""


class Store(Protocol):
    """A content-addressed store of lock-named files: :meth:`put` one up, :meth:`get` its bytes back."""

    @property
    def name(self) -> str:
        """The store's name in the local cache path."""
        ...

    def put(self, path: Path, *, lock: Collection[str], kind: str) -> str:
        """Store *path*, of class *kind*, which *lock* names; its sha256. Refused when it does not."""
        ...

    def get(self, sha256: str, dest: Path, *, lock: Collection[str]) -> Path:
        """The bytes of *sha256*, which *lock* names, written to *dest*."""
        ...


@dataclass(frozen=True)
class _ObjectStore:
    """The family object store (:class:`lab_commons.objects.RcloneObjects`) as a :class:`Store`."""

    name: str
    objects: RcloneObjects

    def put(self, path: Path, *, lock: Collection[str], kind: str) -> str:
        return self.objects.put(path, lock=lock, kind=kind).sha256

    def get(self, sha256: str, dest: Path, *, lock: Collection[str]) -> Path:
        return self.objects.fetch(sha256, dest, lock=lock)


def object_store(root: Path) -> Store:
    """The declared, reached object store for the checkout *root*; undeclared raises :class:`Undeclared`."""
    objects = lock_objects(root)
    if objects is None:
        msg = (
            'the family declares no object store: baselines have nowhere to live -- declare [storage] objects = '
            '"<remote>:<path>" with objects_cap = "<n> GiB" in the family file'
        )
        raise Undeclared(msg)
    return _ObjectStore(objects.remote.partition(':')[0], objects)
