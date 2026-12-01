"""The git hooks a repo runs, declared ONCE in TOML: the family base plus the repo's own layer.

ONE SOURCE PER LAYER. The base is data shipped in this package (``base.toml`` beside this module);
a repo's layer is ``[[tool.dev_lab.hooks.<stage>]]`` in its own ``pyproject.toml``. Nothing is
rendered and nothing is parsed back: :func:`hook_table` merges the two layers in memory, and the
runner (:mod:`dev_lab.dev.githooks.runner`) and the installer (:mod:`dev_lab.dev.hook_install`)
both read that one answer.

THE MERGE IS BY ``id``. A repo row naming a base id is merged over it key by key -- the way a repo
narrows one check (``exclude``) without restating it; a repo row with a new id is appended, in the
order written. A key this module does not know RAISES, as does a stage it does not know, a row with
no ``run``, a key that means nothing at its stage, and a ``run`` that hands the interpreter to
somebody else (``uv``/``uvx``): every hook runs in the repo's own venv, so a launcher that may sync,
create or swap that venv is refused when the table is read rather than discovered at commit time.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Final

from dev_lab.dev.family import declared_table

__all__ = [
    'ADVISORY',
    'BASE_PATH',
    'STAGES',
    'Hook',
    'HookTableError',
    'base_rows',
    'hook_table',
    'merge',
    'repo_rows',
]

#: The git hook types the family runs, in the order a commit then a push meets them.
STAGES: Final[tuple[str, ...]] = ('pre-commit', 'commit-msg', 'post-commit', 'pre-push', 'post-merge', 'post-checkout')
#: Stages that run after git has done the act: a row there only speaks, and never changes the exit status.
ADVISORY: Final = frozenset({'post-commit', 'post-merge', 'post-checkout'})

#: The family base, as data.
BASE_PATH: Final = Path(__file__).resolve().parent / 'base.toml'

#: Launchers that choose (and may sync or create) an interpreter of their own.
_FOREIGN_LAUNCHERS: Final = frozenset({'uv', 'uv.exe', 'uvx', 'uvx.exe'})

#: Keys meaningful only where a stage selects paths, and only where a push names refs.
_PATH_KEYS: Final = frozenset({'files', 'exclude', 'pass_files'})
_PATH_STAGES: Final = frozenset({'pre-commit', 'pre-push'})


class HookTableError(ValueError):
    """A hook declaration this module cannot run as written -- raised, never guessed around."""


@dataclass(frozen=True)
class Hook:
    """One hook at one stage, after the layers are merged."""

    stage: str
    id: str
    run: tuple[str, ...]
    files: str | None = None
    exclude: str | None = None
    pass_files: bool = False
    always_run: bool = False
    refs: str | None = None
    #: pre-push only: it judges the COMMITS a push publishes, so a push whose every ref update is a deletion skips it
    #: (2026-12-01, v1 #1 69192: the delete door's lease was refused by a commit row on a detached checkout); the
    #: deletion's own judges -- ``lossless-delete``, ``session-branch`` -- carry no such mark and always run.
    commits: bool = False
    env: dict[str, str] = field(default_factory=dict[str, str])
    #: It CREATES the checkout's own venv, so it runs on whichever dev_lab interpreter the shim found: a checkout
    #: with no venv is the case it exists for (2026-11-13: a new worktree's hooks all skipped, the venv never came).
    bootstraps: bool = False
    #: It judges git, the forge and tracked text with the kit alone -- no tool or package the checkout's own
    #: environment installs -- so a judged stage whose every row is one runs on whichever dev_lab interpreter the
    #: shim found (2026-12-01: committed work could not be pushed from a wired worktree with no venv of its own).
    kit_only: bool = False
    #: Run as its own subprocess even when it is a ``python -m`` row the runner would run in process.
    isolate: bool = False
    #: It only SPEAKS (a notice, a warning): its output is shown whatever its exit, which never fails the stage.
    advisory: bool = False
    #: The rule a failure of this row is (a tool row prints none of its own: ``RUFF``); else the id upper-cased.
    rule: str = ''
    #: The door a failure of this row names, printed as ``<rule>: ...`` then ``Door: <remedy> [paths]`` (#842): a tool
    #: row (a linter) prints findings and no remedy line, so the row declares it.
    remedy: str = ''

    def wall_rule(self) -> str:
        """The rule this row's failure is recorded as when its output names none: :attr:`rule`, else the id."""
        return self.rule or self.id.upper()

    def selects(self, path: str) -> bool:
        """Whether *path* (repo-relative, POSIX) is one this hook judges."""
        if self.files is not None and not re.search(self.files, path):
            return False
        return self.exclude is None or not re.search(self.exclude, path)


_KEYS: Final = frozenset(f.name for f in fields(Hook)) - {'stage'}


def _check_selectors(stage: str, row: dict[str, Any], origin: str) -> None:
    """`files`/`exclude`/`refs`: only where the stage hands a hook paths or refs, and valid regexes."""
    if stage not in _PATH_STAGES and _PATH_KEYS & set(row):
        msg = f'{origin}: {stage} hook {row["id"]!r} selects paths, and {stage} hands a hook none'
        raise HookTableError(msg)
    for key in ('refs', 'commits'):
        if stage != 'pre-push' and key in row:
            msg = f'{origin}: {stage} hook {row["id"]!r} declares `{key}`; only a push names refs'
            raise HookTableError(msg)
    for key in ('files', 'exclude', 'refs'):
        if key in row:
            try:
                re.compile(row[key])
            except (re.error, TypeError) as exc:
                msg = f'{origin}: {stage} hook {row["id"]!r} has an invalid `{key}` regex: {exc}'
                raise HookTableError(msg) from exc


def _hook(stage: str, row: dict[str, Any], origin: str) -> Hook:
    unknown = set(row) - _KEYS
    if unknown:
        msg = f'{origin}: {stage} hook {row.get("id")!r} has unknown key(s) {sorted(unknown)}; known: {sorted(_KEYS)}'
        raise HookTableError(msg)
    if not isinstance(row.get('id'), str) or not row['id']:
        msg = f'{origin}: a {stage} hook has no `id`'
        raise HookTableError(msg)
    run = row.get('run')
    if not isinstance(run, list) or not run or not all(isinstance(word, str) and word for word in run):
        msg = f'{origin}: {stage} hook {row["id"]!r} needs `run`, a non-empty list of strings'
        raise HookTableError(msg)
    if run[0] in _FOREIGN_LAUNCHERS:
        msg = (
            f'{origin}: {stage} hook {row["id"]!r} runs {run[0]!r}, which picks (and may sync or create) an '
            f'interpreter of its own. Every hook already runs in this repo`s venv: write `run = ["python", ...]` '
            f'or the tool`s own name.'
        )
        raise HookTableError(msg)
    _check_selectors(stage, row, origin)
    for key in ('rule', 'remedy'):
        if not isinstance(row.get(key, ''), str):
            msg = f'{origin}: {stage} hook {row["id"]!r} has a `{key}` that is not a string'
            raise HookTableError(msg)
    env = row.get('env', {})
    if not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
        msg = f'{origin}: {stage} hook {row["id"]!r} has an `env` that is not a table of strings'
        raise HookTableError(msg)
    return Hook(stage=stage, **{**row, 'run': tuple(run)})


def _rows(table: dict[str, Any], origin: str) -> dict[str, tuple[dict[str, Any], ...]]:
    unknown = set(table) - set(STAGES)
    if unknown:
        msg = f'{origin}: unknown hook stage(s) {sorted(unknown)}; the family runs {list(STAGES)}'
        raise HookTableError(msg)
    out = {}
    for stage, rows in table.items():
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            msg = f'{origin}: `{stage}` must be an array of tables ([[...{stage}]])'
            raise HookTableError(msg)
        out[stage] = tuple(rows)
    return out


def base_rows() -> dict[str, tuple[dict[str, Any], ...]]:
    """The family base, raw, by stage."""
    return _rows(tomllib.loads(BASE_PATH.read_text(encoding='utf-8')), str(BASE_PATH))


def repo_rows(root: Path) -> dict[str, tuple[dict[str, Any], ...]] | None:
    """A repo's own layer, raw, by stage; ``None`` when it does not opt in (no ``[tool.dev_lab.hooks]``)."""
    pyproject = root / 'pyproject.toml'
    if not pyproject.is_file():
        return None
    data = tomllib.loads(pyproject.read_text(encoding='utf-8'))
    hooks = declared_table(data, 'hooks')
    return None if hooks is None else _rows(hooks, str(pyproject))


def merge(
    base: dict[str, tuple[dict[str, Any], ...]],
    layer: dict[str, tuple[dict[str, Any], ...]],
    *,
    origin: str = 'hooks',
) -> dict[str, tuple[Hook, ...]]:
    """Merge *layer* over *base*: same id merges key by key, a new id appends. PURE."""
    out: dict[str, tuple[Hook, ...]] = {}
    for stage in STAGES:
        merged: dict[str, dict[str, Any]] = {}
        for source, rows in (('base', base.get(stage, ())), (origin, layer.get(stage, ()))):
            seen: set[str] = set()
            for row in rows:
                hook_id = row.get('id')
                if hook_id in seen:
                    msg = f'{source}: {stage} declares hook {hook_id!r} twice'
                    raise HookTableError(msg)
                seen.add(hook_id)
                merged[hook_id] = {**merged.get(hook_id, {}), **row}
        for hook_id, row in merged.items():
            if 'run' not in row:
                ids = [base_row.get('id') for base_row in base.get(stage, ())]
                msg = (
                    f'{origin}: {stage} hook {hook_id!r} names no base row, so it needs `run`; the base {stage} '
                    f'rows are {ids}. A retired id was folded into one of them: narrow that row instead, as its '
                    'comment in dev_lab/dev/githooks/base.toml says.'
                )
                raise HookTableError(msg)
        hooks = tuple(_hook(stage, row, origin) for row in merged.values())
        if hooks:
            out[stage] = hooks
    return out


def hook_table(root: Path) -> dict[str, tuple[Hook, ...]]:
    """Every hook *root* runs, by stage: the family base with the repo's layer merged over it.

    A repo OPTS IN by declaring ``[tool.dev_lab.hooks]`` (an empty table takes the base as is); one
    that does not runs no hook and declares no stage, so a checkout that is not a family project is
    never reported unprotected.
    """
    layer = repo_rows(root)
    return {} if layer is None else merge(base_rows(), layer, origin=str(root / 'pyproject.toml'))
