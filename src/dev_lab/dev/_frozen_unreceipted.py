"""What of a frozen change the user has not seen yet, each row named by what it does to what they ruled before.

Read from the freeze file, the receipts and the trunk alone, never from a record of who moved a pin: a pin set by the
tool, by hand or by a merge script is found alike. Each changed ``[frozen]`` row no receipt covers is one line:

- ``REPLACES`` / ``REMOVES``: the user ruled this path before (its newest receipt, else the trunk's pin). For a TOML
  file every row inside it that must be confirmed is named under it, since one new pin hides them all;
- ``ADDS``: no receipt and no trunk pin ever named it.

Replacements and removals come first. The RULED rows of a rows-mode path are judged each by itself
(:func:`uncited`): a citation settles the rows ITS commit changed, never every row of the promoted span.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from dev_lab.dev import _frozen_forum, _frozen_level, _frozen_receipts, _frozen_rows
from dev_lab.dev._frozen_receipts import Row
from dev_lab.dev._frozen_since import git, git_or_none

if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Set as AbstractSet
    from pathlib import Path

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    from dev_lab.dev.frozen import Freeze

__all__ = ['ADDS', 'REMOVES', 'REPLACES', 'entries', 'report', 'rows_seen', 'ruled', 'uncited']

REPLACES: Final = 'REPLACES what the user ruled or was told'
REMOVES: Final = 'REMOVES what the user ruled or was told'
ADDS: Final = 'ADDS'


def ruled(repo: str, receipt: bytes | None, base: Freeze | None, key: Ed25519PublicKey | None) -> dict[str, str]:
    """Each ``[frozen]`` path the user ruled, with the pin they saw last: its newest receipt, else the trunk's pin."""
    found: dict[str, str | None] = {
        row.path: row.value for row in (_frozen_receipts.freeze_changes(None, base) if base is not None else ())
    }
    try:
        listed = _frozen_receipts.entries_of(receipt)
    except ValueError:
        listed = []
    verified: list[tuple[float, bool, AbstractSet[Row]]] = []
    for entry in listed:
        try:
            rows = _frozen_receipts.covered_by(repo, entry, key)
        except ValueError, TypeError:
            continue
        verified.append((float(entry['credential']['issued']), 'freeze' in entry, rows))
    for _, whole, rows in sorted(verified, key=lambda one: one[0]):
        if whole:  # it approved the file as it stood: a row it lacks was gone with the user's consent
            found = {}
        found |= {row.path: row.value for row in rows if row.row is None}
    return {path: value for path, value in found.items() if value is not None}


def entries(
    root: Path,
    span: tuple[str | None, str],
    held: AbstractSet[Row],
    freezes: tuple[Freeze | None, Freeze],
    seen: Mapping[str, str],
) -> tuple[list[str], list[str]]:
    """One line per row *held* does not cover that changed between *freezes*, the freeze files at the ends of *span*.

    First those the user must confirm, then those they are only told (:mod:`dev_lab.dev._frozen_level`). What replaces
    or removes a row leads in each; each line says who moved the row, when and why. A row is compared with what the user
    saw last (*seen*) AND with what the trunk pins: a row they were only told of has no receipt, and moving it later is
    a change all the same.
    """
    before, freeze = freezes
    trunk = {row.path: row.value for row in _frozen_receipts.freeze_changes(None, before)} if before else {}
    now = {row.path: row for row in _frozen_receipts.freeze_changes(None, freeze)}
    changed = _frozen_receipts.freeze_changes(before, freeze) | {Row(p, None, None) for p in seen if p not in now}
    confirm: list[tuple[int, str]] = []
    notice: list[tuple[int, str]] = []
    for row in sorted(changed - held):
        bases = [pin for pin in dict.fromkeys((seen.get(row.path), trunk.get(row.path))) if pin and pin != row.value]
        old = bases[0] if bases else None
        kind = ADDS if old is None else REMOVES if row.value is None else REPLACES
        was = f' (was {old[:12]})' if old is not None else ''
        line = f'{kind}: no receipt covers the changed frozen row {row}{was}, {_moved_by(root, span, row)}'
        inside = list(dict.fromkeys(one for base in bases or [None] for one in _waits(root, row, base)))
        (confirm if inside else notice).append((0 if old is not None else 1, '\n    '.join([line, *inside])))
    return _in_order(confirm), _in_order(notice)


def _in_order(marked: list[tuple[int, str]]) -> list[str]:
    return [line for _, line in sorted(marked, key=lambda one: one[0])]


def _moved_by(root: Path, span: tuple[str | None, str], row: Row) -> str:
    """Who gave *row* its present state within *span*, when and why: the newest commit there that wrote it.

    Read from the history, never from a record beside it, so a pin moved by hand is named like one the tool moved.
    """
    from dev_lab.dev import frozen  # noqa: PLC0415 -- frozen owns the file name, and reads this module

    base, sha = span
    pinned = row.value and row.value != _frozen_receipts.ROWS_VALUE
    wrote = f'-S{row.value}' if pinned else f'-S"{row.path}"'
    span_ = [sha, *([f'^{base}'] if base else [])]
    shown = ('log', '-1', '--full-history', '--format=%an, %as, %h: %s', wrote, *span_, '--', frozen.FREEZE_FILE)
    said = (git_or_none(root, *shown) or b'').decode('utf-8', 'replace').strip()
    return f'by {said}' if said else 'by a merge that settled the row'


def rows_seen(root: Path, base: str, seen: Mapping[str, str]) -> set[Row]:
    """The RULED rows, against commit *base*, of each TOML file the user ruled whole: they saw every row it holds."""
    found: set[Row] = set()
    for path, oid in seen.items():
        if not path.endswith('.toml'):
            continue
        old, new = git_or_none(root, 'show', f'{base}:{path}'), git_or_none(root, 'cat-file', 'blob', oid)
        if new is not None:
            texts = (old.decode('utf-8', 'replace') if old else None, new.decode('utf-8', 'replace'))
            found |= {Row(path, key, digest) for _, key, digest in _frozen_rows.changes(path, *texts)}
    return found


def _waits(root: Path, row: Row, old: str | None) -> list[str]:
    """What of *row*'s change from pin *old* the user must confirm; empty when they are only told of it."""
    if row.value is None:
        return [f'{row.path} is no longer frozen']
    if _frozen_receipts.ROWS_VALUE in {old, row.value}:
        return [f'{row.path} is judged row by row from here on, or no longer']
    if old is None:
        return _frozen_level.must_confirm(row.path, None, '')
    texts: list[str] = []
    for oid in (old, row.value):
        data = git_or_none(root, 'cat-file', 'blob', oid)
        if data is None:
            return [f'{row.path}: this checkout holds no file {oid[:12]}, so its rows are not compared']
        texts.append(data.decode('utf-8', 'replace'))
    return _frozen_level.must_confirm(row.path, *texts)


def uncited(changed: Mapping[Row, str], held: AbstractSet[Row], cited: AbstractSet[Row]) -> list[str]:
    """The need of each RULED rows-mode row in *changed* neither a receipt covers nor its own commit cites."""
    return [need for row, need in changed.items() if row not in held and row not in cited]


def report(root: Path, at: str) -> str:
    """Every frozen change of *at* past the trunk without consent, as text: what a promotion waits for, then tells."""
    sha = git(root, 'rev-parse', '--verify', f'{at}^{{commit}}').decode().strip()
    trunk = _frozen_forum.trunk_of(root)
    confirm, notice = _frozen_forum.by_level(root, f'origin/{trunk}' if trunk else None, sha)
    past = f'at {sha[:12]} past origin/{trunk}'
    head = f'{len(confirm)} frozen change(s) {past} the user has not consented to: each waits for their confirmation'
    told = f'{len(notice)} more only add a row or a text: told, never waited for (the user may veto one)'
    return '\n'.join([head, *confirm, told, *notice]) + '\n'
