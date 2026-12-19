"""The env, native and cargo builds a retention pass keeps: those a run in flight or a served repo references.

Split from :mod:`dev_lab.dev.retentionplan` (MODULE-SIZE-ALARM); the rules are its module docstring's.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

from dev_lab.dev._retention_paths import Doomed, age, entries, run_tree

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from pathlib import Path

    from dev_lab.dev.retentionplan import Policy

__all__ = ['needed_builds', 'undecided', 'unreferenced_builds']


def _sourced_builds(tree: Path) -> object:
    """The ``{env, native}`` keys a job-file job in *tree* sources from ``.lab-ci/env.sh``; ``None`` unread."""
    try:
        text = (tree / '.lab-ci' / 'env.sh').read_text(encoding='utf-8')
    except OSError:
        return None
    env, native = re.search(r'/envs/([^/"\s:]+)', text), re.search(r'/native/([^/"\s:]+)', text)
    return {'env': env.group(1), 'native': native.group(1) if native else None} if env else None


def needed_builds(
    states: list[tuple[Path, dict[str, Any], datetime]],
    ci: Path,
    occupied: Iterable[str] | None,
    *,
    proven: set[str],
    current: Sequence[tuple[str, object]],
) -> list[tuple[str, object]]:
    """``(who, builds)`` of each run PROVEN in flight and each served repo's current build; ``None`` unread.

    A job in a tree no run state names reads the ``env.sh`` it sources; an unreadable queue reads nothing. A proven
    state naming no builds is unread: its prep may run on any existing env. *who* names the reference and the proof
    it would need, so an undecided rule says why (:func:`undecided`).
    """
    by_sha = {path.name: state for path, state, _ in states}
    needed: list[tuple[str, object]] = [
        (f'in-flight run {sha} (its state names no builds)', by_sha[sha].get('builds'))
        for sha in sorted(proven) if sha in by_sha
    ]  # fmt: skip
    needed += [
        (f'queued job in {sha} (no run state, and no readable .lab-ci/env.sh)', _sourced_builds(run_tree(ci, sha)))
        for sha in sorted(occupied or ()) if sha not in by_sha
    ]  # fmt: skip
    needed += [('the Slurm queue (unread)', None)] if occupied is None else []
    return needed + list(current)


def undecided(needed: list[tuple[str, object]]) -> tuple[str, ...]:
    """The note an env/native/cargo rule that decided nothing says: each unprovable reference, by name."""
    unproven = [who for who, builds in needed if not isinstance(builds, dict)]
    if not unproven:
        return ()
    text = (
        'env-unreferenced, native-unreferenced and cargo-unreferenced decided nothing: an unprovable reference '
        f'is a reference, and {len(unproven)} cannot be proven -- {"; ".join(unproven[:5])}'
    )
    return (text,)


def unreferenced_builds(ci: Path, builds: list[object], now: datetime, policy: Policy) -> list[Doomed]:
    """Env and native directories none of *builds* names; nothing when one of them names none."""
    if not all(isinstance(b, dict) for b in builds):
        return []
    young = timedelta(seconds=policy.min_age)
    out: list[Doomed] = []
    # ``cache/cargo/<native key>`` is lab_commons.hpc.builds.cargo_target, keyed like ``native/<key>``
    for kind, where, rule in (
        ('env', 'envs', 'env'),
        ('native', 'native', 'native'),
        ('native', 'cache/cargo', 'cargo'),
    ):
        named = {cast('dict[str, object]', b).get(kind) for b in builds if isinstance(b, dict)}
        out += [
            Doomed(e, f'{rule}-unreferenced', guard=_build_lock(e) if rule == 'cargo' else None)
            for e in entries(ci / where)
            if e.name.split('.')[0] not in named and age(e, now) >= young
        ]
    return out


def _build_lock(entry: Path) -> Path:
    """The flock a cargo build holds over *entry* (``<target>.lock``, or the lock itself), checked at removal.

    The key directory's own mtime does not move while a rebuild reuses it, so age alone doomed a target a build
    was writing (B92, 2026-12-19: an rlib vanished between compile and link on a verification account).
    """
    return entry if entry.name.endswith('.lock') else entry.with_name(f'{entry.name}.lock')
