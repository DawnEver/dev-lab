"""A refusal a reader raises as a type, said by every door as ONE named line with its door, never a traceback.

A reader (the layout, the placement, the forge remote) refuses a repo declaration it cannot read by raising a
subclass of :class:`TypedRefusal` naming its ``wall`` and ``door``; an entry point (``forge``) catches the family
once instead of one ``except`` per class. This module imports nothing, so a light dispatch can catch it.
"""

from __future__ import annotations

from typing import ClassVar

__all__ = ['TypedRefusal']
__provenance__ = ('original',)


class TypedRefusal(Exception):
    """A declaration refused by name: ``wall`` is its upper-case ID, ``door`` the one way through."""

    wall: ClassVar[str]
    door: ClassVar[str]

    def line(self, where: str) -> str:
        """The one refusal line for a door *where* (e.g. ``forge land``)."""
        return f'{self.wall}: {where}: {self} -- door: {self.door}'
