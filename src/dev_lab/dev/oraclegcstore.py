"""The object store as :mod:`dev_lab.dev.oraclegc` reads it: what it holds, and what a held reference manifest names.

A consumer's reference result is TWO-LEVEL content-addressed: its lock names only a MANIFEST's sha256, and the
manifest -- ``canonical({file: content_hash})``, the bytes :func:`lab_commons.compute.store.result_hash` hashes --
names its member objects (a characteristic row, a capture receipt), which no lock names. :func:`expand` reads each
root through the store's own re-hashing fetch and roots the members of every one that is a manifest, transitively;
each root is read at most once, so the walk is bounded by the store.

A manifest is recognized by its SHAPE (:func:`members_of`): a non-empty JSON object whose every value is a sha256.
Not by its canonical byte form: a re-encoded manifest still keeps its members, and a false recognition only keeps
more. A root that cannot be read is :class:`Unread`, by its cause: a refused or mismatched fetch, a root missing from
the store (it may be a manifest whose members the store still holds), or a root past :data:`MANIFEST_BYTES` (never
fetched just to learn whether it names anything). Whether an unread root names anything is unknown, so the report
calls nothing unreferenced while one stands.
"""

from __future__ import annotations

import json
import re
import tempfile
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Final, Protocol, cast

from lab_commons.objects import OBJECTS_PREFIX
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev.artifactstores import RcloneStore
from dev_lab.dev.storage import lock_objects

if TYPE_CHECKING:
    from lab_commons.objects import RcloneObjects

__all__ = ['MANIFEST_BYTES', 'ObjectStore', 'Store', 'Stored', 'Unread', 'expand', 'listed', 'members_of']

#: The largest root read as a possible manifest: a manifest names a result's few files; a root past this (a vendor
#: reference, a mesh) is never fetched, and is unread by its size.
MANIFEST_BYTES: Final = 1 << 20
#: A stored object's key: ``sha256/<sha>``, two segments.
_KEY_SEGMENTS: Final = 2
_SHA256: Final = re.compile(r'[0-9a-f]{64}')


class Store(Protocol):
    """The object store: its ``rclone lsjson -R`` rows (``Path``, ``Size``, ``ModTime``), and one object's bytes."""

    def files(self) -> list[dict[str, Any]]:
        """Every file the store holds, paths relative to its root."""
        ...

    def read(self, sha256: str, named: Collection[str]) -> bytes:
        """The re-hashed bytes of *sha256*, which *named* (the roots so far) names; a refusal raises."""
        ...


@dataclass(frozen=True)
class Stored:
    """One object the store holds."""

    sha256: str
    bytes: int
    modified: datetime


@dataclass(frozen=True)
class Unread:
    """A root that could not be read (refused, missing, or past the bound): whether it is a manifest is unknown."""

    sha256: str
    cause: str


def listed(rows: Iterable[Mapping[str, Any]]) -> tuple[list[Stored], list[str]]:
    """The listing split into the objects it holds and the paths that are not an object key."""
    stored: list[Stored] = []
    foreign: list[str] = []
    for row in rows:
        parts = PurePosixPath(row['Path']).parts
        if len(parts) == _KEY_SEGMENTS and parts[0] == OBJECTS_PREFIX and _SHA256.fullmatch(parts[1]):
            when = datetime.fromisoformat(str(row['ModTime']))
            stored.append(Stored(parts[1], int(row['Size']), when))
        else:
            foreign.append(row['Path'])
    return stored, foreign


def members_of(data: bytes) -> tuple[str, ...]:
    """The sha256s the manifest *data* names, sorted; none when *data* is not a manifest."""
    try:
        parsed: object = json.loads(data)
    except ValueError:  # not UTF-8 or not JSON: a payload
        return ()
    values = list(cast('dict[str, object]', parsed).values()) if isinstance(parsed, dict) else []
    if not values or not all(isinstance(v, str) and _SHA256.fullmatch(v) for v in values):
        return ()
    return tuple(sorted(set(cast('list[str]', values))))


def expand(roots: dict[str, list[str]], stored: Sequence[Stored], store: Store) -> tuple[Unread, ...]:
    """Root in *roots* every member a manifest root names (named by ``sha256/<manifest>``); the unread roots."""
    sizes = {item.sha256: item.bytes for item in stored}
    queue = sorted(roots)
    seen = set(queue)
    unread: list[Unread] = []
    while queue:
        sha256 = queue.pop()
        size = sizes.get(sha256)
        if size is None or size > MANIFEST_BYTES:
            why = 'missing from the store' if size is None else f'over the read bound, {size} bytes'
            unread.append(Unread(sha256, why))
            continue
        try:
            data = store.read(sha256, frozenset(roots))
        except (OSError, ValueError) as cause:  # a refused fetch, or bytes that do not re-hash
            unread.append(Unread(sha256, str(cause) or type(cause).__name__))
            continue
        for member in members_of(data):
            roots.setdefault(member, []).append(f'{OBJECTS_PREFIX}/{sha256}')
            if member not in seen:
                seen.add(member)
                queue.append(member)
    return tuple(sorted(unread, key=lambda u: u.sha256))


@dataclass(frozen=True)
class ObjectStore:
    """The declared object store: listed through :class:`~dev_lab.dev.artifactstores.RcloneStore`, read re-hashed."""

    tree: Path

    @cached_property
    def objects(self) -> RcloneObjects:
        """The family's ``[storage] objects``, reached from *tree*; none declared is a refusal naming the key."""
        objects = lock_objects(self.tree)
        if objects is None:
            msg = 'the family declares no object store ([storage] objects): there is nothing to collect'
            raise SystemExit(msg)
        return objects

    def files(self) -> list[dict[str, Any]]:
        """Every file the store holds."""
        return RcloneStore(self.objects.remote, '', self.objects.rclone).files('')

    def read(self, sha256: str, named: Collection[str]) -> bytes:
        """The bytes of *sha256* through :meth:`~lab_commons.objects.RcloneObjects.fetch`, which re-hashes them."""
        with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}oraclegc-') as scratch:
            return self.objects.fetch(sha256, Path(scratch) / 'object', lock=named).read_bytes()
