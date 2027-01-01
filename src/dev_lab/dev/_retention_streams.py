"""WHAT OF A ROUND'S STREAM OUTLIVES ITS TREE: the one file beside an unrecorded run's state the carry reads."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lab_commons.hpc.layout import ROOT
from lab_commons.hpc.records import stream_sources

from dev_lab.dev._retention_paths import Doomed, run_tree

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ['current_tag', 'kept_streams', 'retired_kept_streams']


def current_tag(state: Mapping[str, Any] | None) -> str:
    current: Mapping[str, Any] = (state or {}).get('current') or {}
    return str(current.get('tag', ''))


def kept_streams(ci: Path, sha: str, state: Mapping[str, Any] | None) -> tuple[tuple[Path, Path], ...]:
    """Each round in flight's stream of an unrecorded run, a slow one beside its repeat (``lagging``) too.

    Every one goes into the one file :func:`lab_commons.hpc.records.stream_sources` keeps.
    """
    lagging = [str(one['tag']) for one in (state or {}).get('lagging', ())]
    found: list[tuple[Path, Path]] = []
    for tag in (*lagging, current_tag(state)):
        if tag:
            live, kept = (ci / source.split(f'{ROOT}/', 1)[1] for source in stream_sources(sha, tag))
            found.append((live, kept))
    return tuple(found)


def retired_kept_streams(ci: Path, states: list[tuple[Path, dict[str, Any], datetime]]) -> list[Doomed]:
    """Each run kept in the retired ``streams/<tag>.txt`` shape, its current round upgraded into one file.

    Upgraded only while the run is unrecorded and its tree is gone -- the one case a reader opens it; a tree
    still present streams the round itself and is kept from (:func:`kept_streams`) when it goes.
    """
    doomed: list[Doomed] = []
    for path, state, _ in states:
        old = path / 'streams'
        if not old.is_dir():
            continue
        tag = current_tag(state)
        live = not run_tree(ci, path.name).exists() and 'record' not in state and tag
        keep = ((old / f'{tag}.txt', kept_streams(ci, path.name, state)[0][1]),) if live else ()
        doomed.append(Doomed(old, 'streams-upgraded', keep=keep))
    return doomed


# ORIGINAL: 2026-12-01, a round's stream kept beside its state; split from retentionplan 2027-01-01
__provenance__ = ('original',)
