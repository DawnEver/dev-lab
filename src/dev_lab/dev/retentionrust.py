"""WHAT RETENTION DELETES OF THE RUST TOOLCHAIN -- every rustup toolchain nothing pins, and extracted crate sources.

Measured 2026-11-14 on a serving cluster account: ``~/.rustup/toolchains`` held 135 k files (another account 757);
one toolchain is 45-65 k files, so each toolchain no commit asks for is a quarter of a run's tree, kept forever.

* A TOOLCHAIN (``~/.rustup/toolchains/<channel>-<host triple>``) is kept only while it is DECLARED: the
  ``rust-toolchain.toml`` channel of a served checkout (rendered from the family pin, :mod:`dev_lab.dev.rusttoolchain`)
  or of a tree a LIVE run file names, plus rustup's default only while a served checkout building Rust pins none.
  Measured 2026-12-01: a verification account still held 135 k files in ``~/.rustup`` -- the default and the trees of
  runs merely active within ``min_age`` kept a second toolchain beside the declared one. Every other toolchain goes
  through ``rustup toolchain uninstall`` (:func:`rustup_uninstall`), rustup's own door, and ONLY WHILE NO JOB OF THE
  ACCOUNT IS QUEUED OR RUNNING (a job may be building with it, or installing beside it); the pass runs in the tick,
  inside the account's declared setup. A pin that cannot be read, an unreadable queue or a busy one removes nothing,
  and the plan says which.
* EXTRACTED CRATE SOURCES (``~/.cargo/registry/src/<index>/<crate>``) are a cache of a cache: cargo re-extracts each
  from its ``registry/cache/<index>/<crate>.crate`` on the next build that needs it, with no network. They go as
  ``cargo-registry-src`` once extracted ``min_age`` ago and ONLY WHILE NO JOB OF THE ACCOUNT IS QUEUED OR RUNNING; the
  ``.crate`` files stay. A build only READS its sources, so their mtime stays at the extraction however often they are
  used: by age alone the rule deleted sources under running builds, and ``tests/cargo`` failed in another
  third-party crate each time (measured 2026-12-22).
"""

from __future__ import annotations

import shutil
import tomllib
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final

__all__ = ['RULE_REGISTRY', 'declared_channels', 'registry_sources', 'rustup_uninstall', 'unpinned_toolchains']

RULE_REGISTRY: Final = 'cargo-registry-src'
_PIN_FILES: Final = ('rust-toolchain.toml', 'rust-toolchain')


def _channel(checkout: Path) -> str | None:
    """The channel *checkout* pins, ``''`` when it pins none, ``None`` when its pin file cannot be read."""
    for name in _PIN_FILES:
        pin = checkout / name
        if not pin.is_file():
            continue
        try:
            text = pin.read_text(encoding='utf-8')
        except OSError:
            return None
        if name == 'rust-toolchain' and not text.lstrip().startswith('['):
            return text.strip()
        try:
            return str(tomllib.loads(text).get('toolchain', {}).get('channel', ''))
        except tomllib.TOMLDecodeError:
            return None
    return ''


def _default(rustup: Path) -> str:
    try:
        settings = tomllib.loads((rustup / 'settings.toml').read_text(encoding='utf-8'))
    except OSError, tomllib.TOMLDecodeError:
        return ''
    return str(settings.get('default_toolchain', ''))


def _builds_rust(checkout: Path) -> bool:
    return (checkout / 'Cargo.toml').is_file() or any(checkout.glob('*/Cargo.toml'))


def declared_channels(rustup: Path, checkouts: Iterable[Path]) -> set[str] | None:
    """Every channel *checkouts* pin, plus rustup's default while one building Rust pins none; ``None`` unprovable."""
    channels: set[str] = set()
    for checkout in checkouts:
        if not checkout.is_dir():
            return None
        channel = _channel(checkout)
        if channel is None:
            return None
        channels.add(channel or (_default(rustup) if _builds_rust(checkout) else ''))
    return {c for c in channels if c}


def _is_pinned(name: str, channels: set[str]) -> bool:
    return any(name == c or name.startswith(f'{c}-') for c in channels)


def unpinned_toolchains(rustup: Path, channels: set[str] | None) -> list[str]:
    """Each installed toolchain no channel names; none when *channels* is ``None`` or empty (nothing is proved)."""
    toolchains = rustup / 'toolchains'
    if not channels or not toolchains.is_dir():
        return []
    return [entry.name for entry in sorted(toolchains.iterdir()) if not _is_pinned(entry.name, channels)]


def rustup_uninstall(home: Path, names: list[str]) -> tuple[str, ...] | None:
    """``rustup toolchain uninstall <names>``; ``None`` when there is nothing to remove or no rustup to remove it."""
    found = shutil.which('rustup')
    rustup = found or (
        str(home / '.cargo' / 'bin' / 'rustup') if (home / '.cargo' / 'bin' / 'rustup').is_file() else ''
    )
    return (rustup, 'toolchain', 'uninstall', *names) if names and rustup else None


def registry_sources(cargo: Path, now: datetime, young: timedelta) -> list[Path]:
    """Every crate extracted under ``registry/src`` at least *young* ago, in use or not: the caller proves idle.

    The ``.crate`` cache is never named.
    """
    src = cargo / 'registry' / 'src'
    indexes = [i for i in sorted(src.iterdir()) if i.is_dir()] if src.is_dir() else []
    crates = [crate for index in indexes for crate in sorted(index.iterdir())]
    return [c for c in crates if now - datetime.fromtimestamp(c.lstat().st_mtime, now.tzinfo) >= young]
