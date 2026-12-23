"""CLONE-REMOVE: the door that removes a whole redundant clone, refused while anything in it is unique.

RECURSIVE-DELETE refuses every raw recursive delete, and its doors cover scratch, lanes and linked worktrees -- none
covers a WHOLE CLONE a user decided is redundant (2026-11-19: a second clone of a family repo outside the
checkout). This is that door. It refuses, naming each cause, while:

* a branch (or a linked worktree's detached HEAD) carries commits on no remote;
* any of its trees holds uncommitted or untracked work, or the clone holds a stash;
* a live process works in, executes from or reads it (:func:`dev_lab.dev.liverun.removal_holders`);
* a declared consumer still points at it: a machine-file ``[repos]`` row naming it or a path inside it.

Then it removes the linked worktrees, then the folder -- moved aside first, so a holder Windows reports refuses
before a byte is gone -- and writes one line echoing the user's words, like ``branchset --discard --approved``.

A PLAIN DIRECTORY (no ``.git`` at its root) the user approved goes through the same door (2026-12-03: a stray
``.claude/worktrees/<name>/.venvs`` a failed bootstrap left had no door). It refuses, naming each cause, while it is a
filesystem root or outside both the user's home and every storage base the machine file declares (the folder each
``[storage] roots`` row lives under, e.g. ``C:/lab`` for ``C:/lab/{repo}/venvs``, where regenerable stores and caches
live; 2026-12-21: a 132 GB store there filled the drive and had no agent door), holds any ``.git`` (a checkout or
worktree) at any depth, holds files a checkout tracks, is or contains a declared ``[repos]`` root, or a live process
holds it; the line adds its size.

``python -m dev_lab.dev.cloneremove <path> --approved "<the user's words>"``; exit 1 with every cause, else 0.
"""

from __future__ import annotations

import argparse
import json
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final, cast

from lab_commons import config as machineconfig
from lab_commons.census import processes
from lab_commons.log import emit

from dev_lab.dev.checkout import git_out
from dev_lab.dev.diskusage import remove_tree
from dev_lab.dev.liverun import Census, removal_holders

__all__ = [
    'EVENT',
    'RULE_ID',
    'consumers',
    'main',
    'plain_refusals',
    'refusals',
    'remove',
    'remove_plain',
    'storage_bases',
]

RULE_ID: Final = 'CLONE-REMOVE'
EVENT: Final = 'dev_lab.clone-remove'


def consumers() -> dict[str, str]:
    """The machine file's ``[repos]`` rows as ``repos.<name> -> path`` (``{}`` when there is no file)."""
    path = machineconfig.config_path()
    live = tomllib.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    table = live.get('repos', {})
    return {f'repos.{name}': str(where) for name, where in table.items()} if isinstance(table, Mapping) else {}


def _inside(path: str, clone: Path) -> bool:
    try:
        Path(path).resolve().relative_to(clone.resolve())
    except OSError, ValueError:
        return False
    return True


def _trees(clone: Path) -> list[tuple[Path, str]]:
    """``(tree, HEAD sha)`` of the clone and each linked worktree, from ``git worktree list --porcelain``."""
    found: list[tuple[Path, str]] = []
    tree: Path | None = None
    for line in (git_out(clone, 'worktree', 'list', '--porcelain') or '').splitlines():
        if line.startswith('worktree '):
            tree = Path(line.removeprefix('worktree '))
        elif line.startswith('HEAD ') and tree is not None:
            found.append((tree, line.removeprefix('HEAD ')))
    return found


def refusals(clone: Path, *, census: Census, declared: Mapping[str, str]) -> list[str]:
    """Every reason *clone* must stay; ``[]`` when nothing in it is unique."""
    if not (clone / '.git').is_dir():
        return [f'{clone} is not a main checkout (no .git directory): only a whole clone goes through this door']
    found: list[str] = []
    heads = (git_out(clone, 'for-each-ref', '--format=%(refname:short) %(objectname)', 'refs/heads') or '').split('\n')
    tips = [tuple(row.split(' ', 1)) for row in heads if ' ' in row]
    tips += [(f'detached HEAD of {tree}', sha) for tree, sha in _trees(clone)[1:]]
    for name, sha in tips:
        alone = (git_out(clone, 'rev-list', '--count', sha, '--not', '--remotes') or '0').strip()
        if alone not in {'', '0'}:
            found.append(f'{name} carries {alone} commit(s) on no remote: push it through a PR first')
    trees = _trees(clone)
    for tree, _sha in trees:
        nested = [other.resolve() for other, _ in trees if other != tree and _inside(str(other), tree)]
        changed = [
            line[3:].strip().strip('"')
            for line in (git_out(tree, 'status', '--porcelain', '--untracked-files=all') or '').splitlines()
            if line.strip()
        ]
        if [path for path in changed if not any(_inside(str(tree / path), one) for one in nested)]:
            found.append(f'{tree} holds uncommitted or untracked work: commit it on a branch and land it first')
    if (git_out(clone, 'stash', 'list') or '').strip():
        found.append(f'{clone} holds a stash: apply it on a branch and land it, or the user drops it first')
    found += [
        f'process {one.pid} ({one.command_line[:80]}) holds {clone}: stop it first'
        for one in removal_holders(clone, census=census)
    ]
    found += [
        f'{key} still points at {where}: point it at the kept checkout first'
        for key, where in sorted(declared.items())
        if _inside(where, clone)
    ]
    return found


def _size(path: Path) -> int:
    return sum(one.stat().st_size for one in path.rglob('*') if one.is_file() and not one.is_symlink())


def storage_bases(machine: Mapping[str, Any] | None = None) -> list[Path]:
    """The folder each machine-file ``[storage] roots`` row lives under: its text before ``{``, else its parent."""
    table: Mapping[str, Any] = machineconfig.machine() if machine is None else machine
    storage: object = table.get('storage', {})
    roots: object = cast('Mapping[str, object]', storage).get('roots', {}) if isinstance(storage, Mapping) else {}
    values = cast('Mapping[str, object]', roots).values() if isinstance(roots, Mapping) else ()
    texts = [str(one) for one in values]
    bases: set[Path] = set()
    for text in texts:
        base = Path(text.split('{', 1)[0]) if '{' in text else Path(text).parent
        if base.anchor and base != Path(base.anchor):
            bases.add(base)
    return sorted(bases)


def plain_refusals(
    path: Path, *, census: Census, declared: Mapping[str, str], home: Path, bases: list[Path] | None = None
) -> list[str]:
    """Every reason the plain directory *path* must stay; ``[]`` when it is a removable plain directory."""
    if not path.is_dir():
        return [f'{path} does not exist or is not a directory']
    where = path.resolve()
    if where == Path(where.anchor) or where.parent == where:
        return [f'{where} is a filesystem root: never removed']
    allowed = [home, *(storage_bases() if bases is None else bases)]
    if any(where == one.resolve() for one in allowed) or not any(_inside(str(where), one) for one in allowed):
        named = ', '.join(str(one) for one in allowed)
        why = f'{where} is outside the user home and every declared storage base ({named}) or is one itself'
        return [f'{why}: the user removes it']
    found = [
        f'{one} is a .git (a checkout or worktree inside): use worktrees --remove or the whole-clone door'
        for one in sorted(where.rglob('.git'))
    ]
    top = git_out(where, 'rev-parse', '--show-toplevel')
    if top and (tracked := git_out(where, 'ls-files', '--', '.')) and tracked.strip():
        found.append(f'{where} holds files tracked by {top.strip()}: remove them through a commit')
    found += [
        f'{key} is declared at {at}: a declared repo root stays'
        for key, at in sorted(declared.items())
        if _inside(at, where)
    ]
    found += [
        f'process {one.pid} ({one.command_line[:80]}) holds {where}: stop it first'
        for one in removal_holders(where, census=census)
    ]
    return found


def remove_plain(
    path: Path,
    approved: str,
    *,
    census: Census = processes,
    declared: Mapping[str, str] | None = None,
    home: Path | None = None,
    bases: list[Path] | None = None,
) -> tuple[int, str]:
    """Remove the plain directory *path* the user approved; ``(exit code, the one line)``.

    *bases* are the storage bases beside the home (``None``: the machine file's, :func:`storage_bases`).
    """
    if not approved.strip():
        return 1, f'{RULE_ID}: refused -- removing a directory needs the user own words in --approved'
    found = plain_refusals(
        path,
        census=census,
        declared=consumers() if declared is None else declared,
        home=home or Path.home(),
        bases=bases,
    )
    if found:
        return 1, f'{RULE_ID}: {path} stays:\n' + '\n'.join(f'  {why}' for why in found)
    size = _size(path)
    remove_tree(path)
    record = {'event': EVENT, 'path': str(path), 'kind': 'directory', 'bytes': size, 'approved': approved.strip()}
    return 0, f'{json.dumps(record)}\nremoved directory {path} ({size} bytes) -- approved: "{approved.strip()}"'


def remove(
    clone: Path, approved: str, *, census: Census = processes, declared: Mapping[str, str] | None = None
) -> tuple[int, str]:
    """Remove *clone* the user approved (*approved*: their words); ``(exit code, the one line)``.

    A path with no ``.git`` at its root is a plain directory: :func:`remove_plain`.
    """
    if not (clone / '.git').exists():
        return remove_plain(clone, approved, census=census, declared=declared)
    if not approved.strip():
        return 1, f'{RULE_ID}: refused -- removing a whole clone needs the user own words in --approved'
    if found := refusals(clone, census=census, declared=consumers() if declared is None else declared):
        return 1, f'{RULE_ID}: {clone} stays:\n' + '\n'.join(f'  {why}' for why in found)
    for tree, _sha in _trees(clone)[1:]:
        git_out(clone, 'worktree', 'remove', '--force', str(tree))
    aside = clone.with_name(f'{clone.name}.removing')
    try:
        clone.rename(aside)
    except OSError as error:
        return 1, f'{RULE_ID}: {clone} stays (in use -- {error}; nothing more was deleted)'
    remove_tree(aside)
    record = {'event': EVENT, 'path': str(clone), 'approved': approved.strip()}
    return 0, f'{json.dumps(record)}\nremoved clone {clone} -- approved: "{approved.strip()}"'


def main(argv: list[str] | None = None) -> int:
    """``<path> --approved "<words>"``: remove a whole clone nothing unique lives in, or a plain directory."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.cloneremove', description=main.__doc__)
    parser.add_argument('path', type=Path)
    parser.add_argument('--approved', required=True, help="the user's own words approving the removal")
    args = parser.parse_args(argv)
    code, line = remove(args.path, args.approved)
    emit(line, err=code != 0)
    return code


if __name__ == '__main__':
    raise SystemExit(main())


# ORIGINAL: no door removed a whole redundant clone; RECURSIVE-DELETE refused it with no exit (2026-11-19).
__provenance__ = ('original',)
