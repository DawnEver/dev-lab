"""THE IR SCHEMA DOOR: ``python -m dev_lab.dev.irschema {generate,check,rust,migrate,affected,settle} [--root ROOT]``.

The format is ``docs-src/dev/ir-schema.md``. ``generate`` writes the Python (git-ignored; the IR version is read
from the declared ``version_file``, which only a landing stamps, D220); ``check`` refuses a missing or stale
generated file by name, and :func:`stale_refusal` is the same check as ``verify`` runs it; ``rust --out DIR`` is
what a ``build.rs`` calls; ``migrate`` is the one migrate door; ``affected`` names the modules consuming the
records a change touched; ``settle SHA`` (PROPOSED) is the catch-up door for a landing that skipped its stamp: it
writes the version that landing was due and prints the trailers the catch-up commit carries
(:func:`dev_lab.dev.irstamp.catch_up`).
:func:`changed_reach` is how ``verify --changed`` widens or narrows a selection by the change's class.
:func:`generated` is the one IR writer (``generate``, ``verify`` and the family pytest plugin before a run, the hatch
hook), so a fresh tree (a worktree, a serve host's run tree) imports its package; ``dep`` and the HPC prep job run
``generate`` under the environment they publish.

EXIT CODES: 0 done or nothing to do; 1 refused (each refusal printed with its door).
"""

from __future__ import annotations

import argparse
import ast
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import irmigrate, irpython, irrust
from dev_lab.dev._ir_errors import IRSchemaError
from dev_lab.dev._irrust_buildrs import build_rs
from dev_lab.dev.ircheck import load
from dev_lab.dev.irstamp import catch_up
from dev_lab.dev.irversion import Level, at_revision, classify

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_lab.dev.irmodel import IR

__all__ = ['changed_reach', 'consumers', 'generated', 'main', 'not_ignored', 'stale', 'stale_refusal']

_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 60.0
#: ``git check-ignore``'s exit for a failure (as opposed to 1: not ignored).
_GIT_FAILED: Final = 128
_GENERATE: Final = 'python -m dev_lab.dev.irschema generate'
#: The path every test's footprint reaches (pytest's configuration): a MAJOR change selects through it.
_EVERYTHING: Final = 'pyproject.toml'


def stale(ir: IR) -> list[str]:
    """One ``IR-STALE-GENERATED`` line per generated file that is missing or whose fingerprint line moved."""
    out = []
    for path, content in irpython.expected_files(ir).items():
        want = content.splitlines()[0]
        have = path.read_text(encoding='utf-8').splitlines()[:1] if path.is_file() else []
        if have != [want]:
            state = 'is missing' if not path.is_file() else 'predates its schema or generator'
            out.append(f'IR-STALE-GENERATED: {path} {state} -- {_GENERATE}')
    return out


def not_ignored(ir: IR) -> list[str]:
    """``IR-GENERATED-NOT-IGNORED`` when the root ``.gitignore`` leaves the generated modules tracked.

    Silent without git or outside a repository (``check-ignore`` exits 1 only for a path it does not ignore); a
    ``check-ignore`` that fails inside a repository (a ``.git`` beside the root) is refused rather than read as ignored.
    """
    package_dir = ir.declaration.package_dir.replace('\\', '/').strip('/')
    try:
        done = _door.run(
            [_GIT, '-C', str(ir.declaration.root), 'check-ignore', '-q', f'{package_dir}/_ir_probe.py'],
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=False,
            timeout=_GIT_TIMEOUT_S,
        )
    except OSError:
        return []
    if done.returncode == _GIT_FAILED and (ir.declaration.root / '.git').exists():
        why = (done.stderr or '').strip() or f'exit {_GIT_FAILED}'
        failed = f'git check-ignore failed in {ir.declaration.root} ({why}) -- repair the repository'
        return [f'IR-GENERATED-NOT-IGNORED: {failed}']
    if done.returncode != 1:
        return []
    door = f"add '/{package_dir}/' (or '_ir_*.py') to the repository's root .gitignore"
    return [f'IR-GENERATED-NOT-IGNORED: {package_dir}/_ir_*.py is not git-ignored -- {door}']


def stale_refusal(root: Path) -> str | None:
    """What ``verify`` refuses on: a malformed IR, a stale or un-ignored generated file, or ``None``."""
    if not (root / 'pyproject.toml').is_file():
        return None
    try:
        ir = load(root)
    except IRSchemaError as error:
        return str(error)
    if ir is None:
        return None
    return '\n'.join(stale(ir) + not_ignored(ir)) or None


def generated(root: Path) -> str:
    """THE ONE IR WRITER: *root*'s declared IR where missing or stale, each file written named; why not, else ``''``.

    Every path that renders the IR calls it: the ``generate`` verb (so ``dep`` and the HPC prep job, which run that
    verb under the environment they published), ``verify`` before its stale check, the family pytest plugin and the
    hatch build hook. The writer rewrites only a file whose content differs, so a current tree is left untouched; a
    root declaring no ``[tool.dev_lab.ir_schema]`` (or with no ``pyproject.toml``) writes nothing.
    """
    if not (root / 'pyproject.toml').is_file():
        return ''
    try:
        ir = load(root)
    except IRSchemaError as error:
        return f'{error} -- fix it, then run python -m dev_lab.dev.irschema --root {root} generate'
    for path in irpython.write(ir) if ir is not None else ():
        emit(f'irschema: wrote {path}')
    return ''


def _tracked_python(root: Path) -> list[str]:
    done = _door.run(
        [_GIT, '-C', str(root), 'ls-files', '-z', '--', '*.py'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=_GIT_TIMEOUT_S,
    )
    return [p for p in done.stdout.split('\0') if p] if done.returncode == 0 else []


def consumers(root: Path, ir: IR, records: frozenset[str]) -> tuple[str, ...]:
    """The tracked modules importing one of *records* (qualified) from its generated module, repo-relative."""
    wanted = {}
    for qualified in records:
        module, name = qualified.split('.')
        wanted.setdefault(f'{ir.declaration.package}._ir_{module}', set()).add(name)
    found = []
    for relative in _tracked_python(root):
        try:
            tree = ast.parse((root / relative).read_text(encoding='utf-8'))
        except OSError, SyntaxError, UnicodeDecodeError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module in wanted:
                hit = {alias.name for alias in node.names} & wanted[node.module] or '*' in {a.name for a in node.names}
            elif isinstance(node, ast.Import):
                hit = any(alias.name in wanted for alias in node.names)
            else:
                continue
            if hit:
                found.append(relative)
                break
    return tuple(sorted(found))


def changed_reach(root: Path, changed: list[str], range_spec: str = '') -> list[str]:
    """*changed*, re-read by the IR change's class.

    PATCH reaches nothing of its own, MINOR reaches the consumers of the touched records, MAJOR reaches everything;
    the version file reaches nothing of its own (a landing writes it, D220).
    """
    try:
        ir = load(root)
    except IRSchemaError:
        return changed
    if ir is None:
        return changed
    sources = {*ir.declaration.modules.values(), ir.declaration.quantities}
    if not (sources | {_EVERYTHING}) & set(changed):
        return changed
    revision = range_spec.split('..', maxsplit=1)[0] or 'HEAD'
    change = classify(at_revision(root, revision), ir)
    out = [p for p in changed if p != ir.declaration.version_file]
    if change.level == Level.MAJOR:
        return sorted({*out, _EVERYTHING})
    if change.level == Level.MINOR:
        return sorted({*out, *consumers(root, ir, change.records)})
    return out


def _loaded(root: Path) -> IR | None:
    try:
        ir = load(root)
    except IRSchemaError as error:
        emit(str(error), err=True)
        return None
    if ir is None:
        emit(f'irschema: {root} declares no [tool.dev_lab.ir_schema]; nothing to do')
    return ir


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.irschema``; the process exit code."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.irschema', description=__doc__.splitlines()[0])
    parser.add_argument('--root', type=Path, default=Path.cwd(), help='the repo root (default: the current directory)')
    verbs = parser.add_subparsers(dest='verb', required=True)
    verbs.add_parser('generate', help='write the generated Python (git-ignored)')
    verbs.add_parser('check', help='refuse a malformed IR or a stale or tracked generated file')
    rust = verbs.add_parser('rust', help='write ir.rs into a build directory (a build.rs calls this)')
    rust.add_argument('--out', type=Path, required=True)
    verbs.add_parser('build-rs', help="print the consuming crate's build.rs (it finds the venv interpreter itself)")
    migrate = verbs.add_parser('migrate', help='rewrite stored records at the current version')
    migrate.add_argument('paths', nargs='+', type=Path)
    migrate.add_argument(
        '--renumbered-from', default='', metavar='X.Y.Z',
        help='PROPOSED (D221): re-stamp records holding exactly this version at the current one, once',
    )  # fmt: skip
    affected = verbs.add_parser('affected', help='the change class and the modules consuming the touched records')
    affected.add_argument('--revision', default='HEAD')
    settle = verbs.add_parser('settle', help='PROPOSED: write the version an unstamped landing was due, print trailers')
    settle.add_argument('sha', help='the first-parent landing integrate promote names IR-VERSION-UNSTAMPED')
    parsed = parser.parse_args(argv)
    root = parsed.root.resolve()
    if parsed.verb == 'check':
        return _report([stale_refusal(root)])
    ir = _loaded(root)
    if ir is None:
        return 0 if (root / 'pyproject.toml').is_file() else 1
    if parsed.verb == 'build-rs':
        emit(build_rs(ir.declaration.version_file).rstrip())
        return 0
    return _VERBS[parsed.verb](root, ir, parsed)


def _report(refusals: list[str | None]) -> int:
    lines = [line for line in refusals if line]
    for line in lines:
        emit(line, err=True)
    return 1 if lines else 0


def _generate(root: Path, _ir: IR, _parsed: argparse.Namespace) -> int:
    return _report([generated(root)])


def _rust(_root: Path, ir: IR, parsed: argparse.Namespace) -> int:
    emit(f'irschema: {irrust.write(ir, parsed.out)}')
    return 0


def _migrate(_root: Path, ir: IR, parsed: argparse.Namespace) -> int:
    return _report([irmigrate.migrate(ir, path, parsed.renumbered_from) for path in parsed.paths])


def _affected(root: Path, ir: IR, parsed: argparse.Namespace) -> int:
    change = classify(at_revision(root, parsed.revision), ir)
    emit(f'irschema: {change.level.name} -- {"; ".join(change.why) or "no change"}')
    for path in consumers(root, ir, change.records):
        emit(f'  consumer: {path}')
    return 0


def _settle(root: Path, ir: IR, parsed: argparse.Namespace) -> int:
    try:
        due, trailers = catch_up(root, parsed.sha)
    except ValueError as refused:
        return _report([f'{refused}. Door: run integrate promote to name the unstamped landing, then settle it'])
    path = ir.declaration.root / due.path
    path.write_text(f'{due.version}\n', encoding='utf-8', newline='\n')
    emit(f'irschema: wrote {due.path} = {due.version}; commit it alone, the message ending with:\n\n{trailers}')
    return 0


_VERBS: Final = {
    'generate': _generate, 'rust': _rust, 'migrate': _migrate, 'affected': _affected, 'settle': _settle,
}  # fmt: skip

if __name__ == '__main__':
    raise SystemExit(main())
