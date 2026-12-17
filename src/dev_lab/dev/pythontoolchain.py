"""THE FAMILY PYTHON (user ruling 2026-11-27, dev-lab #1045): ONE interpreter, declared here, followed everywhere.

:data:`VERSION` is the one declaration; nothing else in the family types the number. What derives from it:

* a repo's ``[project] requires-python`` (:data:`REQUIRES_PYTHON`), rendered into its ``pyproject.toml`` by this
  module -- the one door (``python -m dev_lab.dev.famfiles``) runs it -- and judged by :func:`drift`. Every tool reads
  the version from it: ruff infers its target from ``requires-python``, so a ``[tool.ruff] target-version``
  (:data:`RESTATED_KEY`) is a second declaration (a consumer's T45 refused it), removed by the render and named by
  :func:`drift`;
* every venv ``dep --bootstrap`` builds: it builds under the target's ``requires-python``, which only this
  interpreter fits (:func:`dev_lab.dev._dep_python.bootstrap_python`);
* every ``uv sync`` a rendered CI workflow runs (``ci_base.toml``'s ``@python@``): uv-managed on every OS, never the
  runner's own, whose patch moves with the image (dev-lab tests/base@macos 2026-12-17: Homebrew's python@3.14 gave
  3.14.10 to three shards and 3.14.11 to the fourth). A job naming :data:`PATCH_ENV` (a row of ci.yml's matrix)
  syncs onto exactly that patch (:data:`PATCH_SYNC_FLAGS`), which the ``parts`` job resolved once for every shard,
  and refuses an empty one first (:data:`PATCH_GUARD`) -- never a fallback; every other job onto this minor
  (:data:`SYNC_FLAGS`). On macOS the job installs it first and proves its Tk (:func:`macos_provision`, dev-lab
  #1105: uv's standalone build carries the Aqua Tk 9.0, measured 2026-12-17 on its 3.14.10 aarch64-apple-darwin);
* every venv a rendered workflow makes on a bare runner (``ci_base.toml``'s ``@family-venv@``, :data:`FAMILY_VENV`):
  the runner's ``python3`` only bootstraps uv (any minor runs it), which installs this interpreter and makes the venv
  on it -- a data repo's check door on a ``python3`` older than the family failed in seconds installing dev-lab;
* the interpreter a rendered wheels workflow builds and smoke-imports on (:mod:`dev_lab.dev.nativewheels`);
* a cluster deployment's default interpreter (:data:`dev_lab.dev.hpcaccount.spec.DEFAULT_PYTHON`).

WHY ``requires-python`` PINS ONE MINOR (``==3.14.*``). The family runs ONE minor, so the pin is the ruling itself,
spelled as what it does, not a resolver accident inherited by four trees. MEASURED 2026-11-27: with ``>=3.12`` uv
picked the newest interpreter installed (3.15.2 on a workstation, Homebrew 3.15 on the macOS runner, 3.13 on the
Windows one), so the floor alone let every host choose its own. With the pin, every plain ``uv sync``/``uv run`` in a
family tree selects this interpreter (fetching it when absent), and a lock resolves only this minor's wheels. The pin
is a hold, so the render writes its ``#`` reason (:data:`PIN_REASON`) on its line, as
:func:`dev_lab.dev.lockcheck.unreasoned_holds` requires. Moving the family is one edit to :data:`VERSION`, then a
relock and a re-render in each repo.

``python -m dev_lab.dev.pythontoolchain render|check [--repo PATH]``
"""

from __future__ import annotations

import argparse
import json
import re
import tomllib
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Final, cast

import tomlkit
from lab_commons.log import emit

from dev_lab.dev.ciworkflowshape import WORKFLOW_DIRS
from dev_lab.dev.famconfig import OWNED, SectionBase, SectionDelta, inspect_section
from dev_lab.dev.lockcheck import unreasoned_holds
from dev_lab.dev.sectionrender import render_section

__all__ = [
    'FAMILY_VENV',
    'MACOS_PROVISION',
    'MANIFEST',
    'PATCH_ENV',
    'PATCH_GUARD',
    'PATCH_MACOS_PROVISION',
    'PATCH_SYNC_FLAGS',
    'PIN_REASON',
    'RENDER_COMMAND',
    'REQUIRES_PYTHON',
    'RESTATED_KEY',
    'SECTIONS',
    'SYNC_FLAGS',
    'UV_BOOT',
    'VERSION',
    'ambient_venvs',
    'drift',
    'family_venv',
    'macos_provision',
    'main',
    'minor_check',
    'unpinned_syncs',
    'write',
]

#: THE family interpreter, as ``<major>.<minor>``: the one place the number is typed.
VERSION: Final = '3.14'

#: ``[project] requires-python``: this minor, any patch, and no other (the pin is the ruling; module docstring).
REQUIRES_PYTHON: Final = f'=={VERSION}.*'
#: The ``#`` reason the render writes on the pin's line: an exact pin is a hold, and lockcheck refuses one unreasoned.
PIN_REASON: Final = 'the one family interpreter (dev_lab.dev.pythontoolchain, user ruling 2026-11-27)'
#: ``[tool.ruff] target-version``: a restatement of the version ruff already infers from ``requires-python``.
RESTATED_KEY: Final = ('tool', 'ruff', 'target-version')
#: What a rendered ``uv sync`` carries outside a part row: this minor, uv-managed -- never the runner's own.
SYNC_FLAGS: Final = f'--python {VERSION} --managed-python'
#: The job env naming the exact patch a row of ci.yml's matrix runs: the ``parts`` job resolves it once for every shard.
PATCH_ENV: Final = 'PARTS_PYTHON'
#: What a rendered ``uv sync`` carries in a job naming :data:`PATCH_ENV`: exactly that patch, uv-managed, no fallback.
PATCH_SYNC_FLAGS: Final = f'--python ${{{{ env.{PATCH_ENV} }}}} --managed-python'
#: The bash step a job naming :data:`PATCH_ENV` runs first: an empty one fails the row by name before a step reads it.
PATCH_GUARD: Final = (
    f'[ -n "${PATCH_ENV}" ] || {{ echo "{PATCH_ENV} is empty: the parts job published no python; rerun parts" >&2; '
    'exit 1; }'
)


def macos_provision(request: str) -> str:
    """The bash step installing uv-managed Python *request* on macOS, then proving its Tk (dev-lab #1105) by name."""
    return (
        f'uv python install {request}\n'
        f'"$(uv python find --managed-python --system {request})" -I -c '
        '"import tkinter; print(tkinter.Tcl().eval(\'info patchlevel\'))" '
        f'|| {{ echo "the managed python {request} lacks Tk (#1105)" >&2; exit 1; }}'
    )


#: The macOS install a job outside a part row runs before its first sync (ciworkflows refuses less): this minor.
MACOS_PROVISION: Final = macos_provision(VERSION)
#: The macOS install a job naming :data:`PATCH_ENV` runs before its first sync: exactly that patch.
PATCH_MACOS_PROVISION: Final = macos_provision(f'"${PATCH_ENV}"')

#: The uv every rendered family venv is made with, bootstrapped by :data:`FAMILY_VENV` from the runner's python3.
UV_BOOT: Final = '"$RUNNER_TEMP/uv-boot/bin/uv"'


def family_venv(version: str) -> str:
    """The command prefix making a venv on Python *version*: ``<this> "<dir>"``. Hermetic: ``-I``, ``--no-config``.

    The runner's ``python3`` (any minor) only bootstraps :data:`UV_BOOT`; uv installs *version* (downloads allowed for
    this one command, whatever the job's ``UV_PYTHON_DOWNLOADS``) and makes the venv on it, never on ``python3``.
    """
    return (
        'python3 -I -m venv "$RUNNER_TEMP/uv-boot" && "$RUNNER_TEMP/uv-boot/bin/python" -I -m pip install -q uv && '
        f'UV_PYTHON_DOWNLOADS=automatic {UV_BOOT} python install -q --no-config {version} && '
        f'{UV_BOOT} venv -q --no-config --clear --managed-python --python {version}'
    )


#: What every rendered workflow's venv is made with (``@family-venv@``): the family interpreter, never the runner's.
FAMILY_VENV: Final = family_venv(VERSION)
_AMBIENT_VENV: Final = re.compile(r'\bpython3 (?:-I )?-m venv (?!"\$RUNNER_TEMP/uv-boot")')

#: The file both keys live in (ruff's dedicated files are retired: ``_famfiles_registry.RETIRED_PROJECT_FILES``).
MANIFEST: Final = 'pyproject.toml'
#: The one key this fact owns, a one-scalar section the family writer renders and the section reader judges.
SECTIONS: Final[tuple[SectionBase, ...]] = (
    SectionBase('[project]', ('project',), (), {'requires-python': REQUIRES_PYTHON}, {}),
)
RENDER_COMMAND: Final = 'python -m dev_lab.dev.pythontoolchain render'

_NO_DELTA: Final = SectionDelta(repo='family', added={}, dropped={}, ceiling=0)
_RENDERED_BY: Final = '# Rendered by '


def minor_check(want: str) -> str:
    """A ``python -c`` program exiting 0 on Python *want* (``<major>.<minor>``), else 1 naming both and the door.

    Written for any Python 3: it runs on the very interpreter that may be too old for the kit's code.
    """
    return (
        "import sys; have = '%d.%d' % sys.version_info[:2]; "
        f"sys.exit(0 if have == '{want}' else 'KIT-PYTHON-MINOR: the kit venv runs Python ' + have + "
        f"', the kit requires {want}: deploy-fleet --account <this account> (dev_lab.dev.hpcaccount) rebuilds it "
        "in a Slurm job')"
    )


def unpinned_syncs(workflow: object) -> list[str]:
    """Every ``uv sync`` command line in *workflow* (a rendered workflow's data) on no family interpreter's flags."""
    if isinstance(workflow, str):
        return [
            line
            for line in workflow.splitlines()
            if 'uv sync' in line and SYNC_FLAGS not in line and PATCH_SYNC_FLAGS not in line
        ]
    values: Iterable[object] = ()
    if isinstance(workflow, Mapping):
        values = cast('Mapping[object, object]', workflow).values()
    elif isinstance(workflow, list):
        values = cast('list[object]', workflow)
    return [line for value in values for line in unpinned_syncs(value)]


def ambient_venvs(workflow: object) -> list[str]:
    """Every line in *workflow* (a rendered workflow's data) making a venv on the runner's own ``python3``.

    Only :data:`FAMILY_VENV`'s uv bootstrap may: a venv the door installs into must run the family interpreter.
    """
    if isinstance(workflow, str):
        return [line for line in workflow.splitlines() if _AMBIENT_VENV.search(line)]
    values: Iterable[object] = ()
    if isinstance(workflow, Mapping):
        values = cast('Mapping[object, object]', workflow).values()
    elif isinstance(workflow, list):
        values = cast('list[object]', workflow)
    return [line for value in values for line in ambient_venvs(value)]


def _rendered_workflows(root: Path) -> dict[Path, object]:
    """Every rendered workflow file under *root*'s forge directories, parsed (a stamp line, then JSON)."""
    found: dict[Path, object] = {}
    for directory in WORKFLOW_DIRS.values():
        if (root / directory).is_dir():
            for path in sorted((root / directory).glob('*.yml')):
                stamp, _, body = path.read_text(encoding='utf-8').partition('\n')
                if stamp.startswith(_RENDERED_BY):
                    found[path] = json.loads(body)
    return found


def drift(root: Path) -> list[str]:
    """Every place *root* declares or renders a Python other than the family's, each with its door; ``[]`` when none."""
    out: list[str] = []
    for base in SECTIONS:
        report = inspect_section(root / MANIFEST, base, _NO_DELTA)
        if report.status != OWNED:
            said = '; '.join(report.offending) or report.detail
            out.append(f'{MANIFEST} {base.artifact}: {said} -- {RENDER_COMMAND}')
    if _unreasoned(root / MANIFEST):
        out.append(
            f'{MANIFEST} requires-python: the pin carries no `#` reason (lockcheck refuses a hold without one) '
            f'-- {RENDER_COMMAND} writes it'
        )
    if _restates(root / MANIFEST):
        out.append(
            f'{MANIFEST} [tool.ruff] target-version: restates the version ruff infers from requires-python '
            f'(the Python version is declared once) -- {RENDER_COMMAND} removes it'
        )
    for path, workflow in _rendered_workflows(root).items():
        out += [
            f'{path.relative_to(root).as_posix()}: `{line.strip()}` syncs without `{SYNC_FLAGS}` -- the family '
            f'Python reaches a workflow through ci_base.toml; drop the override, then `python -m dev_lab.dev.famfiles`'
            for line in unpinned_syncs(workflow)
        ]
        out += [
            f"{path.relative_to(root).as_posix()}: `{line.strip()}` makes a venv on the runner's python3 -- use "
            '`@family-venv@ "<dir>"` (pythontoolchain.FAMILY_VENV), then `python -m dev_lab.dev.ciworkflows render`'
            for line in ambient_venvs(workflow)
        ]
    return out


def _restates(path: Path) -> bool:
    """Whether the manifest at *path* carries :data:`RESTATED_KEY`."""
    if not path.is_file():
        return False
    table: object = tomllib.loads(path.read_text(encoding='utf-8'))
    for key in RESTATED_KEY:
        if not isinstance(table, dict):
            return False
        table = cast('dict[str, object]', table).get(key)
    return table is not None


def _unreasoned(path: Path) -> bool:
    """Whether the manifest at *path* holds :data:`REQUIRES_PYTHON` with no ``#`` reason on its line or above."""
    return path.is_file() and any(f'"{REQUIRES_PYTHON}"' in hold for hold in unreasoned_holds(path.read_text('utf-8')))


def _reason(path: Path) -> None:
    """Write :data:`PIN_REASON` as the ``requires-python`` line's trailing comment in *path*."""
    document = tomlkit.parse(path.read_text(encoding='utf-8'))
    document['project']['requires-python'].comment(PIN_REASON)  # pyright: ignore[reportAttributeAccessIssue,reportIndexIssue]
    path.write_text(tomlkit.dumps(document), encoding='utf-8', newline='')


def _drop_restated(path: Path) -> None:
    """Remove the ``[tool.ruff]`` table's ``target-version`` line (and its render comment) from *path*."""
    kept: list[str] = []
    table = ''
    for line in path.read_text(encoding='utf-8').splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith('['):
            table = stripped.split('#', 1)[0].strip()
        if table == '[tool.ruff]' and stripped.split('=', 1)[0].strip() == 'target-version':
            if kept and kept[-1].lstrip().startswith('#') and 'family Python' in kept[-1]:
                kept.pop()
            continue
        kept.append(line)
    path.write_text(''.join(kept), encoding='utf-8', newline='')


def write(root: Path) -> str:
    """Render the family Python's keys into *root*'s manifest; one status line. Every other key stays the repo's."""
    path = root / MANIFEST
    if not path.is_file():
        msg = f'{path}: no manifest to render the family Python into'
        raise FileNotFoundError(msg)
    if (
        not _restates(path)
        and not _unreasoned(path)
        and all(inspect_section(path, base, _NO_DELTA).status == OWNED for base in SECTIONS)
    ):
        return f'{MANIFEST}: current'
    for base in SECTIONS:
        render_section(path, base)
    if _unreasoned(path):
        _reason(path)
    if _restates(path):
        _drop_restated(path)
    return f'{MANIFEST}: rendered'


def main(argv: list[str] | None = None) -> int:
    """CLI: ``render`` writes the manifest's keys; ``check`` exits 1 naming every drift (manifest and workflows)."""
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.pythontoolchain', description=(__doc__ or '').splitlines()[0]
    )
    parser.add_argument('action', choices=('render', 'check'))
    parser.add_argument('--repo', type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    root = args.repo.resolve()
    if args.action == 'render':
        emit(f'[pythontoolchain] {write(root)}')
        return 0
    found = drift(root)
    for line in found:
        emit(f'[pythontoolchain] {line}')
    if not found:
        emit(f'[pythontoolchain] {MANIFEST} and every rendered workflow run Python {VERSION}')
    return 1 if found else 0


if __name__ == '__main__':
    raise SystemExit(main())
