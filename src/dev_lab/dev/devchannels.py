"""``devhost channels``: this machine's declared session channels (source -> user) as JSON, or a loud refusal.

The session bridge reads this door to tag each Telegram message ``declared``. An empty declaration is REFUSED,
never printed as ``{}``: a bridge adopting ``{}`` as a successful read tagged the user's own messages
``declared="false"`` for its whole life (user ruling 2026-12-14: the user's Telegram IS the user on every dev
machine). The declaration itself is :func:`.devschema.declared_channels`; the family declares the user's id once
in ``family.toml [dev] channels``, a host overriding it only for another person's machine.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from lab_commons.log import emit

from dev_lab.dev import devschema
from dev_lab.dev.venvpath import running_interpreter

__all__ = ['run']

if TYPE_CHECKING:
    from collections.abc import Mapping


def run(live: Mapping[str, Any]) -> int:
    """Print *live*'s channel declaration as JSON (0); refuse a malformed or empty one, naming its door (2)."""
    try:
        channels = devschema.declared_channels(live)
    except ValueError as malformed:
        emit(f'refused: {malformed}', err=True)
        return 2
    if not channels:
        emit(
            'refused: this machine declares no session channel (its machine file holds no [agent] channels). Door: '
            'declare it in hosts-config family.toml [dev] channels (every dev machine) or hosts/<machine>.toml, then '
            f're-render: {running_interpreter()} -m dev_lab.dev.devhost render --write',
            err=True,
        )
        return 2
    emit(json.dumps(channels, sort_keys=True))
    return 0


__provenance__ = ('original',)
