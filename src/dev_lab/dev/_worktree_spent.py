"""SPENT LEFTOVERS a seat removes with its tree on the TOOL'S OWN PROOF, never on its say-so (every-wall-teaches).

A tree holding unlanded work is refused and sent to the user. Some leftovers are not work, and the doors prove it
themselves -- ``worktrees --remove``, and for a MERGED lane ``branchset --apply`` / ``--discard`` alike, through ONE
judgment, :func:`spent`:

* :func:`scratch_proof` -- the tree's only untracked content sits in its scratch directory and every entry
  there settles on a reason the tool proves (user ruling 2026-12-14: cleaning a landed tree is the mechanism's, not
  the user's):

  - a PROVABLE discard reason of the scratch door (:data:`PROVABLE`: ``empty``, ``pycache``, ``landed``);
  - every file of it is either a RUN RECORD -- under an ``output/logs/<yy>/<mm>/<dd>/<kind>/`` shaped path -- which is
    PROMOTED to the owning checkout's ``output/logs/`` at the same place (its one owner: moved there, a ``.jsonl``
    ledger already there taking the lines it lacks, an identical file already there taking nothing) -- or a
    ``spent-helper`` input: not owned-shaped (a test, a package, a manifest, a ``.git``), at most
    :data:`HELPER_BYTES`, untouched for the quiet window, named by no tracked file (``git grep -F`` of its path
    under scratch), and no NOTE (``.md``: what a seat wrote down is read later; its author promotes or discards it).

  An entry nothing settles is named with the file and the reason that failed, and its own scratch door. Nothing
  moves until every entry settles and the tree is judged free: :func:`promote` runs the moves after that.
* :func:`superseded_proof` -- a DETACHED tree's uncommitted tracked edits are an OLDER state of landed work: every
  changed path's working-tree content and index content (as git would store them, its filters applied) is a blob
  that path held at some commit of a holder (the trunk, the integration branch, a session, a task integration
  branch), or the path is deleted (its committed content stays in the HEAD a ref holds). One path that fails names
  the remove refusal; anything not proven stays the user's call.
* the same proof for a BRANCH tree's uncommitted tracked edits (a lane whose holder took them by a later commit, then
  moved on in the same files): only commits SINCE the tree's HEAD count -- a blob seen there proves the content reached
  a holder after the lane's base, and so does a clean ``git merge-file`` of the tree's content into such a blob over
  the base that leaves the blob unchanged (landed, then edited further on the same lines); a blob held only before
  the base is a revert no holder took. A deletion proves itself
  only when a holder commit since the base deleted the path.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from lab_commons import launch
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev._scratch_objects import GitUnanswered
from dev_lab.dev._scratch_owners import unit
from dev_lab.dev._scratch_verdict import DISCARD_DOOR, file_misfits, misfits
from dev_lab.dev.codeplace import PlacementNotDeclared, scratch_placement
from dev_lab.dev.reclaim import blockers, removal_refusal, untracked_work
from dev_lab.dev.taskhead import GLOBS

__all__ = [
    'FOLDS',
    'HELPER_BYTES',
    'PROVABLE',
    'Spent',
    'diff_hash',
    'folded',
    'holder_refs',
    'promote',
    'scratch_proof',
    'spent',
    'superseded_proof',
    'tracked_diff',
]

#: The scratch discard reasons whose fit the tool proves from content alone: no file, only caches, only landed copies.
PROVABLE: Final = ('empty', 'pycache', 'landed')
#: The largest file the tool settles as a spent agent-written input: a test input or note, never a data set.
HELPER_BYTES: Final = 1 << 20
#: A run record's place under any prefix: ``output/logs/<yy>/<mm>/<dd>/<kind>/<rest>``, captured from ``<yy>``.
_RECORD: Final = re.compile(r'(?:^|/)output/logs/(\d{2}/\d{2}/\d{2}/[^/]+/.+)$')
#: The field of a ``--raw`` row naming the path's blob after the commit (``:mode mode old new status``).
_NEW_BLOB: Final = 3
#: The trailer a fold commit carries: ``Folds: <branch> <sha256 of the side tree's full tracked diff>``.
FOLDS: Final = 'Folds'
_TASK_HEADS: Final = tuple(f'{home}/{glob}' for home in ('refs/heads', 'refs/remotes/origin') for glob in GLOBS)


@dataclass(frozen=True)
class Spent:
    """One tree's leftovers judged: *said* what the tool proved (``''``: not proven), *why* the first that failed.

    *records* are the run records to promote, ``(source, owner's path)``, run by :func:`promote` once the tree is
    judged free.
    """

    said: str = ''
    why: str = ''
    records: tuple[tuple[Path, Path], ...] = ()


def _git(tree: Path, *args: str, stdin: str | None = None) -> str | None:
    done = launch.run(
        ['git', '-C', str(tree), *args], input=stdin, capture_output=True, text=True, encoding='utf-8', check=False
    )
    return done.stdout if done.returncode == 0 else None


def _files(entry: Path) -> list[Path]:
    return sorted(p for p in entry.rglob('*') if p.is_file()) if entry.is_dir() else [entry]


def _record_misfit(path: Path, dest: Path) -> str:
    """Why *path* cannot be promoted onto *dest*; ``''`` when it can (absent, identical, or a ledger to extend)."""
    if not dest.exists() or path.suffix.casefold() == '.jsonl' or dest.read_bytes() == path.read_bytes():
        return ''
    return f'the owner already holds a different {dest.as_posix()}'


def _helper_misfit(tree: Path, path: Path, scratch: Path, owned: dict[Path, str], quiet_s: float) -> str:
    """Why *path* is not a spent agent-written input; ``''`` when it is.

    A tracked file OWNS it when it names its path under *scratch* (``dxf/bare.dxf``; the bare name for a file at the
    scratch root). A bare-name match deeper down is no owner: a tracked test writing its own ``tmp_path / 'bare.dxf'``
    never reads the scratch copy (a consumer's landed lane, 2026-12-14, refused on exactly that collision).
    """
    if path in owned:
        return f'{owned[path]}: promote it'
    if (size := path.stat().st_size) > HELPER_BYTES:
        return f'{size} bytes, over the {HELPER_BYTES} a spent input may hold'
    if (age := time.time() - path.stat().st_mtime) < quiet_s:
        return f'written {age / 60:.0f} min ago, within the {quiet_s / 60:g} min quiet window'
    if path.suffix.casefold() == '.md':
        return 'a note: promote it to .claude/memory/<yyyy>/<mm>/<dd>/, or discard it as read'
    named = _git(tree, 'grep', '-l', '-F', '-e', path.relative_to(scratch).as_posix()) or ''
    if first := next(iter(named.split()), ''):
        return f'named by tracked {first}: it has an owner'
    return ''


def _entry(
    tree: Path, owner: Path, rel: str, scratch: Path, quiet_s: float
) -> tuple[str, list[tuple[Path, Path]], str]:
    """One scratch entry settled: ``(its reason, its records, '')``, or ``('', [], why it does not settle)``."""
    entry = tree / rel
    try:
        reason = next((r for r in PROVABLE if not misfits(entry, r)), '')
    except GitUnanswered as unknown:
        return '', [], str(unknown)
    if reason:
        return reason, [], ''
    owned = file_misfits(entry, 'spent-helper')
    records: list[tuple[Path, Path]] = []
    for path in _files(entry):
        local = path.relative_to(tree).as_posix()
        if found := _RECORD.search(local):
            dest = owner / 'output' / 'logs' / found[1]
            if why := _record_misfit(path, dest):
                return '', [], f'{local}: {why}'
            records.append((path, dest))
        elif why := _helper_misfit(tree, path, scratch, owned, quiet_s):
            return '', [], f'{local}: {why}'
    reason = f'promoted to {owner.as_posix()}/output/logs' if records else 'spent-helper'
    return reason, records, ''


def scratch_proof(
    tree: Path, untracked: tuple[str, ...], *, owner: Path, quiet_s: float
) -> tuple[bool, str, tuple[tuple[Path, Path], ...]]:
    """Whether *untracked* (tree-relative POSIX paths) is all scratch the tool settles; ``(proven, why, records)``.

    ``(False, '', ())``: something lies outside scratch, so this proof has nothing to say. ``(False, why, ())``:
    an entry settles on no reason, *why* naming each such entry, its failing file and reason, and the scratch door.
    ``(True, what, records)``: every entry settles, *what* naming each with its reason; *records* go to *owner*.
    """
    try:
        prefix = scratch_placement(tree).scratch.strip('/') + '/'
    except PlacementNotDeclared:
        return False, '', ()
    if not untracked or any(not path.startswith(prefix) for path in untracked):
        return False, '', ()
    entries = sorted({prefix + unit(path.removeprefix(prefix).split('/')) for path in untracked})
    said: list[str] = []
    unproven: list[str] = []
    records: list[tuple[Path, Path]] = []
    for rel in entries:
        reason, moves, why = _entry(tree, owner, rel, tree / prefix, quiet_s)
        if why:
            unproven.append(f'{rel} ({why}; judge it in the tree: {DISCARD_DOOR} {rel} --as <reason>)')
        said.append(f'{rel} ({reason})')
        records += moves
    if unproven:
        return False, f'untracked scratch no proof settles -- {"; ".join(unproven)}', ()
    return True, ', '.join(said), tuple(records)


def promote(main: Path, tree: Path, records: tuple[tuple[Path, Path], ...], *, quiet_s: float) -> str:
    """Move each run record of *tree* to its owner's path; ``''`` when all are there, else why one is not.

    Nothing moves while *tree* itself may not go (:func:`dev_lab.dev.reclaim.removal_refusal`, *main* its repository).
    An absent owner file takes the record whole; an existing ``.jsonl`` ledger takes the lines it lacks; an
    identical one takes nothing (the source goes with the tree).
    """
    if records and (refused := removal_refusal(main, tree, quiet_s)):
        return refused
    for source, dest in records:
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                shutil.move(source, dest)
            elif dest.read_bytes() != source.read_bytes():
                held = set(dest.read_text(encoding='utf-8').splitlines())
                lacking = [line for line in source.read_text(encoding='utf-8').splitlines() if line not in held]
                text = dest.read_text(encoding='utf-8')
                joint = '' if not text or text.endswith('\n') else '\n'
                with dest.open('a', encoding='utf-8', newline='') as out:
                    out.write(joint + ''.join(f'{line}\n' for line in lacking))
        except OSError as lost:
            return f'the run record {source} could not reach its owner {dest}: {lost}'
    return ''


def spent(owner: Path, tree: Path, holders: tuple[str, ...], *, quiet_s: float) -> Spent:
    """THE ONE JUDGMENT of *tree*'s unlanded leftovers: proven spent (``said``), or why not, or nothing to say.

    Untracked: :func:`scratch_proof` against *owner*, the main checkout its run records belong to. Tracked: a branch
    tree whose whole tracked diff a holder commit since its HEAD records as folded (:func:`folded`), else
    :func:`superseded_proof` on *holders* -- a detached tree's against their whole history, a branch tree's against
    their commits since its HEAD (the lane's base).
    """
    changed, loose = blockers(tree), untracked_work(tree)
    if changed is None or loose is None:
        return Spent()
    said: list[str] = []
    records: tuple[tuple[Path, Path], ...] = ()
    if loose:
        proven, why, records = scratch_proof(tree, loose, owner=owner, quiet_s=quiet_s)
        if not proven:
            return Spent(why=why)
        said.append(f'its untracked scratch proven spent: {why}')
    if changed:
        branch = (_git(tree, 'branch', '--show-current') or '').strip()
        since = (_git(tree, 'rev-parse', 'HEAD') or '').strip() if branch else ''
        if branch and not since:
            return Spent()
        if branch and (digest := folded(tree, branch, since, holders)):
            said.append(f'its tracked edits are folded: {FOLDS}: {branch} {digest}')
            return Spent('; '.join(said), '', records)
        if why := superseded_proof(tree, changed, holders, since=since):
            return Spent(why=f'its tracked edits are not proven an older state of landed work: {why}')
        said.append(f'its tracked edits proven an older state of landed work: {", ".join(changed[:5])}')
    return Spent('; '.join(said), '', records)


def holder_refs(tree: Path, holders: tuple[str, ...]) -> tuple[str, ...]:
    listed = _git(tree, 'for-each-ref', '--format=%(refname)', *_TASK_HEADS) or ''
    return (*holders, *listed.split())


def _path_blobs(tree: Path, refs: tuple[str, ...], path: str, since: str = '') -> frozenset[str] | None:
    """Every blob *path* held at a commit reachable from *refs* and not from *since* (merges included).

    A deletion shows as the all-zero blob. ``None`` when git cannot say.
    """
    exclude = (f'^{since}',) if since else ()
    out = _git(tree, 'log', '-m', '--no-renames', '--raw', '--no-abbrev', '--format=', *refs, *exclude, '--', path)
    if out is None:
        return None
    rows = (row.split() for row in out.splitlines() if row.startswith(':'))
    return frozenset(fields[_NEW_BLOB] for fields in rows if len(fields) > _NEW_BLOB)


def _path_misfit(tree: Path, refs: tuple[str, ...], path: str, staged: str | None, since: str) -> str:
    """Why *path*'s working-tree and index content are not held by *refs* (since *since*); ``''`` when they are."""
    present = (tree / path).is_file()
    if not present and staged is None and not since:
        return ''
    blobs = _path_blobs(tree, refs, path, since)
    if blobs is None:
        return f'git could not read the history of {path}'
    where = ', '.join(refs) + (f' since {since[:10]}' if since else '')
    if since and staged == (_git(tree, 'rev-parse', f'HEAD:{path}') or '').strip():
        staged = None  # unstaged: the index holds the base's own content, no edit of its own
    if not present and since and not any(set(blob) == {'0'} for blob in blobs):
        return f'{path}: deleted here, but no commit of {where} deleted it'
    if present and not _held(tree, path, (tree / path).read_bytes(), blobs, since):
        return f'{path}: its working-tree content is in no commit of {where}, nor merged into one'
    if staged is not None and not _held(tree, path, _blob(tree, staged), blobs, since):
        return f'{path}: its staged content is in no commit of {where}, nor merged into one'
    return ''


def _blob(tree: Path, ref: str) -> bytes:
    """The bytes of blob *ref* (``<commit>:<path>`` or an id); empty when git holds none."""
    done = launch.run(['git', '-C', str(tree), 'cat-file', 'blob', ref], capture_output=True, check=False)
    return done.stdout if done.returncode == 0 else b''


def _held(tree: Path, path: str, side: bytes, blobs: frozenset[str], since: str) -> bool:
    """*side* is a holder blob of *path*, or (with *since*) a holder blob already CONTAINS it.

    Contains: ``git merge-file`` of *side* into the holder blob over the lane's base (``since:path``; empty for an
    added file) is clean and yields the holder blob unchanged -- everything the side changed the holder already has,
    even when it edited the same lines further. A conflict or any change is no proof.
    """
    held = frozenset(b for b in blobs if set(b) != {'0'})
    side_id = (
        launch.run(['git', '-C', str(tree), 'hash-object', '--stdin'], input=side, capture_output=True, check=False)
        .stdout.decode()
        .strip()
    )
    if side_id in held or not since:
        return side_id in held
    base = _blob(tree, f'{since}:{path}')
    with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as scratch:
        root = Path(scratch)
        (root / 'base').write_bytes(base)
        (root / 'side').write_bytes(side)
        for blob in held:
            ours = _blob(tree, blob)
            (root / 'ours').write_bytes(ours)
            merged = launch.run(
                ['git', 'merge-file', '-p', str(root / 'ours'), str(root / 'base'), str(root / 'side')],
                capture_output=True,
                check=False,
            )
            if merged.returncode == 0 and merged.stdout == ours:
                return True
    return False


def superseded_proof(tree: Path, changed: tuple[str, ...], holders: tuple[str, ...], *, since: str = '') -> str:
    """Why *tree*'s tracked edits *changed* are NOT work on *holders*; ``''`` when every one is.

    Each changed path: its working-tree blob AND its index blob each one *path* held at a commit of a holder (with
    *since*, only commits it cannot reach). A deletion: with no *since*, it loses nothing the held HEAD lacks; with
    *since*, a holder commit it cannot reach deleted the path too.
    """
    refs = holder_refs(tree, holders)
    if not refs:
        return 'no holder ref to prove the edits against'
    staged = _git(tree, 'ls-files', '--stage', '-z', '--', *changed)
    if staged is None:
        return 'git could not read the index'
    index = {row.split('\t', 1)[1]: row.split()[1] for row in staged.split('\0') if '\t' in row}
    for path in changed:
        if why := _path_misfit(tree, refs, path, index.get(path), since):
            return why
    return ''


def tracked_diff(tree: Path) -> bytes:
    """*tree*'s full tracked diff against its HEAD (staged and unstaged, binary); empty if none or unreadable."""
    done = launch.run(
        ['git', '-C', str(tree), 'diff', 'HEAD', '--binary', '--full-index', '--no-color', '--no-ext-diff'],
        capture_output=True,
        check=False,
    )
    return done.stdout if done.returncode == 0 else b''


def diff_hash(diff: bytes) -> str:
    """The identity a ``Folds:`` trailer names: the sha256 of a side tree's :func:`tracked_diff`."""
    return hashlib.sha256(diff).hexdigest() if diff else ''


def folded(tree: Path, branch: str, since: str, holders: tuple[str, ...]) -> str:
    """*tree*'s diff hash when a holder commit not reachable from *since* carries ``Folds: <branch> <it>``; else ``''``.

    The identity is exact: an edit after the fold changes the hash, and the trailer no longer names the tree.
    """
    if not (digest := diff_hash(tracked_diff(tree))) or not (refs := holder_refs(tree, holders)):
        return ''
    trailers = _git(tree, 'log', f'--format=%(trailers:key={FOLDS},valueonly)', *refs, f'^{since}') or ''
    return digest if f'{branch} {digest}' in {line.strip() for line in trailers.splitlines()} else ''
