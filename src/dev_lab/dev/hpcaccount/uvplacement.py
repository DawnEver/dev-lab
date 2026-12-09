"""WHERE AN ACCOUNT'S uv CACHE LIVES AND HOW ITS ENVS LINK FROM IT: ``[deploy] uv_cache`` and ``uv_link_mode``.

PROPOSED (2026-12-08, Ada GPFS slowdown; ezztz at 92.9 % of a 2 M file quota): the cache placement is a declared
option, so an account can stop multiplying small files on the shared filesystem. The three placements, each a
real case:

* UNDECLARED -- ``<root>/cache/uv`` (:func:`dev_lab.dev.hpcaccount.spec.uv_cache`), envs ``hardlink``: the cache and
  the envs share one fileset, so a hardlinked file is ONE inode however many envs hold it. The default.
* A SHARED CACHE -- one path both verification accounts name (a group-writable project directory): one copy of
  every wheel for the fleet instead of one per account. Envs on another account's fileset cannot hardlink a file
  they do not own (``protected_hardlinks``), so declare ``uv_link_mode = "copy"`` or ``"clone"`` there.
* NODE-LOCAL -- a path on the node's own disk (``/tmp/<acct>-uv``): the cache costs the shared filesystem no file at
  all, and each env holds its own ``copy`` (the derived mode: a cache outside the root cannot be hardlinked).

The link mode, when undeclared, is DERIVED: ``hardlink`` for a cache inside the declared root, ``copy`` otherwise --
uv's own fallback from a failed hardlink is a copy with a warning, every time. A declared mode outside
:data:`LINK_MODES` is refused naming the key.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Final, NamedTuple

__all__ = ['LINK_MODES', 'Placement', 'placed']

#: uv's ``UV_LINK_MODE`` values.
LINK_MODES: Final = ('hardlink', 'copy', 'clone', 'symlink')


class Placement(NamedTuple):
    """The account's ONE uv cache directory and the ``UV_LINK_MODE`` every env build there uses."""

    cache: Path
    link: str


def placed(default: Path, root: str, *, cache: str = '', link: str = '', home: Path | None = None) -> Placement:
    """The placement *cache* and *link* declare over the *default* cache under *root*; a bad mode refused by name."""
    if link and link not in LINK_MODES:
        msg = f'[deploy] uv_link_mode = {link!r}: declare one of {", ".join(LINK_MODES)}'
        raise ValueError(msg)
    where = default
    if cache:
        where = (home or Path.home()) / cache[2:] if cache.startswith('~/') else Path(cache)
    inside = PurePosixPath(where.as_posix()).is_relative_to(PurePosixPath(Path(root).as_posix())) if root else False
    return Placement(where, link or ('hardlink' if inside else 'copy'))


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)
