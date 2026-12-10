"""The ``ops.secret.place`` consent action and its subject: a leaf any side derives, the host and the workstation alike.

The subject binds the path AND the content's sha256, never the value. It lives apart from :mod:`dev_lab.ops.secretplace`
(which writes the file) so a plan's preflight derives it without importing the placement door and its fleet graph.
"""

from __future__ import annotations

import hashlib
from typing import Final

__all__ = ['ACTION', 'subject']

ACTION: Final = 'ops.secret.place'


def subject(path: str, content: bytes) -> str:
    """The consent subject of writing *content* at *path*: both bound, the value itself never carried."""
    text = f'{ACTION}\npath={path}\nsha256={hashlib.sha256(content).hexdigest()}'
    return hashlib.sha256(text.encode('utf-8')).hexdigest()
