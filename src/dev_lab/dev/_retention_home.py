"""The account home's retention rules: slurm outputs, served logs, crate sources, rust toolchains and the uv cache.

Split from :mod:`dev_lab.dev.retentionplan` (MODULE-SIZE-ALARM); the rules are its module docstring's.
"""

from __future__ import annotations

import shlex
import shutil
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Final

from lab_commons.hpc.shell import UV_CACHE_LOCK_FD

from dev_lab.dev import retentionrust as _rust
from dev_lab.dev._retention_paths import Doomed, age, run_tree

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from dev_lab.dev.retentionplan import Policy

__all__ = ['UV_CLEANED', 'home_rules', 'registry_rule', 'toolchains', 'uv_cache_bound', 'uv_prunes']


def home_rules(home: Path, root: Path, policy: Policy, now: datetime) -> list[Doomed]:
    out = [
        Doomed(p, 'slurm-out-finished')
        for p in sorted(home.glob('slurm-*.out'))
        if age(p, now) >= timedelta(seconds=policy.slurm_out)
    ]
    out += [
        Doomed(p, 'log-over-size', rotate=True)
        for p in sorted((root / 'serve').glob('*.log'))
        if p.stat().st_size > policy.log_max
    ]
    # uv's default cache is retired: every uv on the account shares ``<root>/cache/uv`` (spec.uv_cache), so a
    # default cache is a second copy of the same wheels, ~450 k files (census 2026-11-14). Migrated once.
    out.append(Doomed(home / '.cache' / 'uv', 'uv-default-cache-retired'))
    return out


def registry_rule(home: Path, policy: Policy, now: datetime) -> list[Doomed]:
    """Crate sources extracted ``min_age`` ago, for an account with no job (:mod:`.retentionrust`)."""
    young = timedelta(seconds=policy.min_age)
    return [Doomed(p, _rust.RULE_REGISTRY) for p in _rust.registry_sources(home / '.cargo', now, young)]


def toolchains(
    home: Path, root: Path, *, live: set[str], checkouts: Iterable[Path], idle: bool
) -> tuple[tuple[tuple[str, ...], ...], tuple[str, ...]]:
    """``rustup toolchain uninstall`` of every undeclared toolchain while the queue is idle, and why not otherwise."""
    rustup = home / '.rustup'
    trees = [run_tree(root, sha) for sha in sorted(live) if run_tree(root, sha).is_dir()]
    names = _rust.unpinned_toolchains(rustup, _rust.declared_channels(rustup, [*checkouts, *trees]))
    if not names:
        return (), ()
    if not idle:
        why = f'toolchains {", ".join(names)} are declared by nothing; they go once no job of the account is queued'
        return (), (f'{why} or running',)
    command = _rust.rustup_uninstall(home, names)
    if command is None:
        why = f'toolchains {", ".join(names)} are declared by nothing, but no rustup is on PATH or in ~/.cargo/bin'
        return (), (f'{why} to uninstall them',)
    return (command,), ()


def uv_prunes(policy: Policy, *caches: Path) -> list[tuple[str, ...]]:
    uv = shutil.which('uv')
    if not policy.uv_prune or uv is None:
        return []
    return [*((uv, 'cache', 'prune', '--cache-dir', str(c)) for c in caches if c.is_dir()), (uv, 'cache', 'prune')]


#: Beside the account's uv cache: touched by each whole clean, so its age says when the next is due.
UV_CLEANED: Final = 'uv.cleaned'


def uv_cache_bound(policy: Policy, cache: Path, now: datetime) -> tuple[tuple[str, ...], ...]:
    """The ONE command bounding the account's uv cache (module docstring): prune, or clean once ``uv_cache_age`` passed.

    Under ``<cache>.lock`` held exclusive and non-blocking: while any build holds it shared the pass says so and skips.
    """
    uv = shutil.which('uv')
    if not policy.uv_prune or uv is None or not cache.is_dir():
        return ()
    stamp = cache.parent / UV_CLEANED
    due = not stamp.exists() or age(stamp, now) >= timedelta(seconds=policy.uv_cache_age)
    verb = 'clean' if due else 'prune'
    work = shlex.join([uv, 'cache', verb, '--cache-dir', str(cache)])
    work += f' && touch {shlex.quote(str(stamp))}' if due else ''
    fd, lock = UV_CACHE_LOCK_FD, shlex.quote(f'{cache}.lock')
    skip = f'echo "[retention] a build holds {cache}.lock: uv cache {verb} waits for the next pass"; exit 0'
    return (('sh', '-c', f'exec {fd}> {lock}; flock -xn {fd} || {{ {skip}; }}; {work}'),)
