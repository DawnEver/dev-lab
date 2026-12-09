"""OWNER-DAG and DECLARED-LAYOUT before a break-glass merge: the trial-merge tree must pass both static checks.

User ruling 2026-12-02 ("break-glass: add the dependency-graph check and the layout check", user, translated):
break-glass waives tests, evidence and review, never these two static walls -- twice a break-glass merge landed an
owner-DAG violation on a consumer's integration branch and every seat's verify then refused (v1 #2102, #2115).
:func:`problems` judges the tree git's ``merge-tree --write-tree`` yields for the head into ``origin/<base>`` -- git
objects only, never a checkout -- exported to a scratch directory and judged by the SAME functions verify runs
(:func:`dev_lab.dev.ownerdag.problems`, :func:`dev_lab.dev.layout.layout_violations`). A repo declaring neither table is
unaffected.
"""

from __future__ import annotations

import io
import tarfile
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.launch import run
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev import deptable, ownerdag
from dev_lab.dev.codeplace import LAYOUT_FILE
from dev_lab.dev.forge import fetch_origin
from dev_lab.dev.layout import layout_violations
from dev_lab.dev.layout_table import RULE_ID as LAYOUT_RULE
from dev_lab.dev.layout_table import LayoutNotDeclared

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ['DOORS', 'problems']

#: How each refused rule passes break-glass.
DOORS: Final = {
    ownerdag.RULE_ID: (
        f'fix the import on the PR branch, or declare the edge in {deptable.FILE} with the user`s receipt; push, then '
        'rerun break-glass'
    ),
    LAYOUT_RULE: (
        f'move the path home on the PR branch, or declare it in {LAYOUT_FILE} with the user`s receipt; push, then '
        'rerun break-glass'
    ),
}


def _git(root: Path, *args: str) -> bytes | None:
    done = run(['git', '-c', 'core.quotepath=off', *args], cwd=root, capture_output=True, check=False, timeout=120)
    return done.stdout if done.returncode == 0 else None


def _judge(tree: Path, files: list[str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    if deptable.declared(tree):
        try:
            decl = deptable.load(tree)
        except deptable.DependenciesError as exc:
            dag = [str(exc)]
        else:
            dag = ownerdag.problems(tree, decl, files) if decl is not None else []
        if dag:
            found[ownerdag.RULE_ID] = dag
    if (tree / LAYOUT_FILE).is_file():
        try:
            _, placed = layout_violations(tree)
        except LayoutNotDeclared as exc:
            placed = [str(exc)]
        if placed:
            found[LAYOUT_RULE] = placed
    return found


def problems(root: Path, base: str, head: str, *, fetch: Callable[[Path], None] | None = None) -> dict[str, list[str]]:
    """Each refused rule's lines for *head* merged into ``origin/<base>`` in *root*; empty when both checks pass."""
    if not (deptable.declared(root) or (root / LAYOUT_FILE).is_file()):
        return {}
    (fetch or fetch_origin)(root)
    written = _git(root, 'merge-tree', '--write-tree', f'refs/remotes/origin/{base}', head)
    if written is None:
        return {}  # a conflict: admission's wall names it, and nothing merged can be judged
    tree = written.decode('utf-8').split()[0]
    listed = _git(root, 'ls-tree', '-r', '-z', '--name-only', tree)
    archive = _git(root, 'archive', '--format=tar', tree)
    if listed is None or archive is None:
        why = f'{head[:12]} into origin/{base} cannot be judged: git could not read trial tree {tree[:12]} in {root}'
        return {ownerdag.RULE_ID: [why]}
    files = [name for name in listed.decode('utf-8').split('\0') if name]
    with (
        tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}breakglass-static-') as scratch,
        tarfile.open(fileobj=io.BytesIO(archive)) as tar,
    ):
        tar.extractall(scratch, filter='data')
        return _judge(Path(scratch), files)


# ORIGINAL: 2026-12-03, the owner-DAG and layout checks a break-glass trial-merge tree must pass
__provenance__ = ('original',)
