"""A forge or consent verb starts in under a second: its entry point imports no door it is not running.

MEASURED 2026-12-05: ``python -m dev_lab.dev.forge ...`` and ``python -m dev_lab.ops.consent ...`` took 30-60 s before
``argparse`` saw a word -- the dispatch imported every door, and a door's graph reached storage, the deny table, the
network-verb rows. Each entry point is imported in a FRESH interpreter (``sys.modules`` of this one is shared by every
test) and the modules it loaded are read back; a heavy one named here is a regression.
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from dev_lab.dev import forgecli

#: Never loaded to START a verb: the network-verb table, storage, the hook/deny table, the hand-action log.
_HEAVY = (
    'dev_lab.dev.netverb',
    'dev_lab.dev.storage',
    'dev_lab.dev.hooks',
    'dev_lab.dev.metrics',
    'lab_commons.objects',
)


def _loaded(*modules: str) -> set[str]:
    """The modules a fresh interpreter holds after importing *modules*."""
    probe = f'import json, sys\nimport {", ".join(modules)}\nprint(json.dumps(sorted(sys.modules)))'
    done = subprocess.run(
        [sys.executable, '-c', probe], capture_output=True, text=True, encoding='utf-8', check=True, timeout=300
    )
    return set(json.loads(done.stdout))


def _doors() -> set[str]:
    tables = (*forgecli.NOUNS.values(), *forgecli.PR_VERBS.values())
    return {f'dev_lab.dev.{door.module}' for door in tables if isinstance(door, forgecli.Door)}


def test_the_forge_dispatch_imports_no_door_and_nothing_heavy() -> None:
    """``python -m dev_lab.dev.forge`` runs forge.py, then the dispatch: neither imports a door or the heavy graph."""
    loaded = _loaded('dev_lab.dev.forge', 'dev_lab.dev.forgecli')
    assert 'dev_lab.dev.forgecli' in loaded, 'PLANTED CONTROL: the probe reads what the import loaded'
    doors = _doors() | {'dev_lab.dev.forgeissuepr', 'dev_lab.dev.forgeissue'}
    assert len(doors) > 30, 'the door table is read whole'
    assert not loaded & doors, f'the dispatch imported doors before routing: {sorted(loaded & doors)}'
    assert not loaded & set(_HEAVY), f'starting a forge verb imported {sorted(loaded & set(_HEAVY))}'


@pytest.mark.parametrize(
    ('entry', 'absent'),
    [
        ('dev_lab.ops.consent.client', ('dev_lab.dev.hookbypass', *_HEAVY)),
        ('dev_lab.dev.forgebreakglass', ('dev_lab.dev.breakglassaudit', 'dev_lab.dev.forgelanding')),
    ],
)
def test_a_verb_module_defers_what_one_subverb_reads(entry: str, absent: tuple[str, ...]) -> None:
    """A verb module defers what one subverb alone reads.

    The consent client reads the deny table only for a hook-bypass request; break-glass the audit and the gates
    only for ``audit`` and a gated merge.
    """
    assert set(absent) <= _loaded(*absent), 'PLANTED CONTROL: the probe sees the deferred modules once imported'
    loaded = _loaded(entry)
    assert not loaded & set(absent), f'{entry} imported {sorted(loaded & set(absent))} as it loaded'
