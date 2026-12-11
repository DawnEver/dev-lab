"""The family's per-file commit checks -- the kit alone (no tool the checkout installs), and they REPORT, never rewrite.

``python -m dev_lab.dev.filechecks <check|all> [--skip CHECK]... [--exclude CHECK=REGEX]... [--max-kb N]
<path>...`` -- ONE row of the hook base (``dev_lab/dev/githooks/base.toml``) runs ``all``: the paths are handed
over once and each file is read once, whatever the number of checks. Each finding prints as
``[<check>] <path>[:<line>]: <what>``, and each check that found any ends with ONE ``[<check>] door: <remedy>`` line
(:data:`DOORS`, the failing paths spelled in where the remedy is a command); the exit is 1 when any check found one.

EACH CHECK STAYS ITS OWN, BY NAME. A check knows which paths it judges (:data:`CHECKS`: ``ast`` reads Python,
``json`` JSON, ``jsonl`` exactly one JSON object per line); a repo skips one (``--skip``) or narrows one
(``--exclude CHECK=REGEX``, re.search over the repo-relative POSIX path) by restating the base row's ``run`` in its
own ``[[tool.dev_lab.hooks.pre-commit]]`` row of the same id; a single name still runs that one check alone.

WHY THEY NEVER REWRITE. A fixer that edits a staged file changes the thing under review to fit the
tool, and has twice destroyed content whose bytes were the point (a TSV whose trailing tab is a
column; a published deck). A check names the line; the person fixes it.

A binary file (a NUL byte in its first 8 KiB) is skipped by every text check.
"""

from __future__ import annotations

import argparse
import ast
import json
import platform
import re
import shutil
import sys
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, NamedTuple

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.githooks import fitting
from dev_lab.dev.memoryentry import shape_problems

__all__ = ['ALL', 'CHECKS', 'DOORS', 'LARGE_DOOR', 'Check', 'main']

#: pre-commit-hooks' own default for the large-file check, kept so a repo's measured threshold holds.
DEFAULT_MAX_KB: Final = 500
#: What a large-file finding names: recorded data to the store; a curated card split, or the check narrowed.
LARGE_DOOR: Final = (
    'recorded data a test compares against stays out of git, in the object store '
    '(`python -m dev_lab.dev.baselines put <file> --name N --test T --command "<cmd>"`, one tests/baselines.lock '
    'lock row; docs in dev_lab.dev.baselines); a curated text card the repo keeps in git (its layout places it, '
    'e.g. under data/): split it into cards each under the ceiling, or -- with the user receipt where the repo '
    'freezes its hook table -- narrow the check in the repo pyproject: a [[tool.dev_lab.hooks.pre-commit]] row '
    'id = "filechecks" restating the base run with --exclude large-files=<path regex> or --max-kb N'
)

_GIT: Final = shutil.which('git') or 'git'
_PY_EXE: Final = Path(sys.executable).as_posix()
_SNIFF: Final = 8192
_DEBUG_MODULES: Final = frozenset({'pdb', 'ipdb', 'pudb', 'pdbpp', 'wdb', 'rpdb', 'pydevd', 'q'})

Finding = str
#: One file's findings: its path, its bytes (read once for every check), the parsed options.
Judge = Callable[[Path, bytes, argparse.Namespace], list[Finding]]

#: The selector that runs every check.
ALL: Final = 'all'


class Check(NamedTuple):
    """One check: the paths it judges, and how."""

    #: re.search over the POSIX path; ``None`` judges every path.
    files: str | None
    #: ``None`` for a property of the path SET rather than of one file (``case-conflict``).
    judge: Judge | None


def _text(data: bytes) -> bytes | None:
    return None if b'\0' in data[:_SNIFF] else data


def _committed_size(path: Path) -> int | None:
    """*path*'s size at ``HEAD`` in its own repository, ``None`` when HEAD holds no such file."""
    done = _door.run(
        [_GIT, '-C', str(path.parent or '.'), 'cat-file', '-s', f'HEAD:./{path.name}'],
        capture_output=True, text=True, encoding='utf-8', check=False, timeout=30,
    )  # fmt: skip
    return int(done.stdout) if done.returncode == 0 and done.stdout.strip().isdigit() else None


def _large(path: Path, data: bytes, args: argparse.Namespace) -> list[Finding]:
    """A file ADDED past the threshold, or a tracked one GROWN past it; an edit that does not grow it adds nothing.

    The model is pre-commit-hooks' ``check-added-large-files``: it judges what enters git. Measured on a consumer
    2026-12-03: an edit shrinking a 1.6 MB fixture tracked before the check was refused, blocking an unrelated change.
    """
    size_kb = len(data) / 1024
    if size_kb <= args.max_kb:
        return []
    if (before := _committed_size(path)) is not None and len(data) <= before:
        return []
    return [f'{path}: {size_kb:.0f} KB exceeds {args.max_kb} KB -- {LARGE_DOOR}']


def _target(root: Path) -> tuple[str, tuple[int, int] | None]:
    """*root*'s ``requires-python`` (``''`` when undeclared) and its floor as ``(3, minor)``.

    #1253: ``ast`` judges the Python the project declares, not whichever interpreter runs the hook: it parses at
    the floor where that is older than the running Python, and a finding under an interpreter the project refuses
    names the bootstrap door.
    """
    spec = fitting.requires_python(root) or ''
    floors = [(3, int(minor)) for minor in re.findall(r'(?:>=|==|~=)\s*3\.(\d+)', spec)]
    return spec, min(floors) if floors else None


def _ast(path: Path, data: bytes, _args: argparse.Namespace) -> list[Finding]:
    spec, floor = _target(Path.cwd())
    older = floor if floor is not None and floor < sys.version_info[:2] else None
    try:
        ast.parse(data, filename=str(path), feature_version=older)
    except SyntaxError as exc:
        found = f'{path}:{exc.lineno}: does not parse as Python ({exc.msg})'
        if fitting.fits(platform.python_version(), spec):
            return [found]
        refused = (
            f'{found} -- but this check runs Python {platform.python_version()}, which the project refuses '
            f'(requires-python {spec}): build its environment on a fitting interpreter with '
            f'`{_PY_EXE} -m dev_lab.dev.dep --bootstrap {Path.cwd().as_posix()}`, then commit again'
        )
        return [refused]
    return []


def _json(path: Path, data: bytes, _args: argparse.Namespace) -> list[Finding]:
    try:
        json.loads(data.decode('utf-8'))
    except (ValueError, UnicodeDecodeError) as exc:
        return [f'{path}: not valid JSON ({exc})']
    return []


def _jsonl(path: Path, data: bytes, _args: argparse.Namespace) -> list[Finding]:
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError as exc:
        return [f'{path}: not UTF-8 ({exc})']
    found: list[Finding] = []
    decoder = json.JSONDecoder()
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            found.append(f'{path}:{number}: empty line')
            continue
        try:
            value, end = decoder.raw_decode(line.strip())
        except ValueError as exc:
            found.append(f'{path}:{number}: not valid JSON ({exc})')
            continue
        if end != len(line.strip()):
            found.append(f'{path}:{number}: not one JSON value (text follows column {end + 1})')
        elif not isinstance(value, dict):
            found.append(f'{path}:{number}: not a JSON object ({type(value).__name__})')
    return found


def _toml(path: Path, data: bytes, _args: argparse.Namespace) -> list[Finding]:
    try:
        tomllib.loads(data.decode('utf-8'))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        return [f'{path}: not valid TOML ({exc})']
    return []


def _merge_conflict(path: Path, raw: bytes, _args: argparse.Namespace) -> list[Finding]:
    data = _text(raw)
    if data is None:
        return []
    return [
        f'{path}:{number}: a merge conflict marker'
        for number, line in enumerate(data.splitlines(), 1)
        if line.startswith((b'<<<<<<< ', b'>>>>>>> ')) or line.rstrip(b'\r') == b'<<<<<<<'
    ]


def _debug(path: Path, data: bytes, _args: argparse.Namespace) -> list[Finding]:
    try:
        tree = ast.parse(data, filename=str(path))
    except SyntaxError:
        return []  # the ast check's finding, not this one's
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [
                f'{path}:{node.lineno}: imports {a.name}' for a in node.names if a.name.split('.')[0] in _DEBUG_MODULES
            ]
        elif isinstance(node, ast.ImportFrom) and (node.module or '').split('.')[0] in _DEBUG_MODULES:
            out.append(f'{path}:{node.lineno}: imports from {node.module}')
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'breakpoint':
            out.append(f'{path}:{node.lineno}: calls breakpoint()')
    return out


def _end_of_file(path: Path, raw: bytes, _args: argparse.Namespace) -> list[Finding]:
    data = _text(raw)
    if not data:
        return []
    if not data.endswith(b'\n'):
        return [f'{path}: no newline at the end of the file']
    if data.endswith((b'\n\n', b'\n\r\n')):
        return [f'{path}: blank line(s) at the end of the file']
    return []


def _mixed(path: Path, raw: bytes, _args: argparse.Namespace) -> list[Finding]:
    data = _text(raw)
    if data is None:
        return []
    crlf = data.count(b'\r\n')
    lf = data.count(b'\n') - crlf
    return [f'{path}: mixes CRLF ({crlf}) and LF ({lf}) line endings'] if crlf and lf else []


def _trailing(path: Path, raw: bytes, _args: argparse.Namespace) -> list[Finding]:
    data = _text(raw)
    if data is None:
        return []
    return [
        f'{path}:{number}: trailing whitespace'
        for number, line in enumerate(data.splitlines(), 1)
        if line != line.rstrip(b' \t')
    ]


def _memory_shape(path: Path, raw: bytes, _args: argparse.Namespace) -> list[Finding]:
    """A memory entry's missing frontmatter, met at commit rather than at the push MEMORY-SHAPE judges (#1737)."""
    return list(shape_problems(str(path), raw.decode('utf-8', 'replace')))


def _case_conflicts(paths: Sequence[Path]) -> list[Finding]:
    tracked = _door.run(
        [_GIT, 'ls-files', '-z'], capture_output=True, text=True, encoding='utf-8', check=True, timeout=120
    ).stdout.split('\0')
    seen: dict[str, set[str]] = {}
    for name in {*filter(None, tracked), *(p.as_posix() for p in paths)}:
        parts = name.split('/')
        for depth in range(1, len(parts) + 1):
            prefix = '/'.join(parts[:depth])
            seen.setdefault(prefix.casefold(), set()).add(prefix)
    asked = {p.as_posix().casefold() for p in paths}
    return [
        f'{" vs ".join(sorted(names))}: names differ only in case'
        for key, names in sorted(seen.items())
        if len(names) > 1 and any(a == key or a.startswith(f'{key}/') for a in asked)
    ]


_PY: Final = r'\.pyi?$'

#: Every check by name, in the order its findings print.
CHECKS: Final[dict[str, Check]] = {
    'large-files': Check(None, _large),
    'ast': Check(_PY, _ast),
    'case-conflict': Check(None, None),
    'json': Check(r'\.json$', _json),
    'jsonl': Check(r'\.jsonl$', _jsonl),
    'merge-conflict': Check(None, _merge_conflict),
    'toml': Check(r'\.toml$', _toml),
    'debug-statements': Check(_PY, _debug),
    'end-of-file': Check(None, _end_of_file),
    'mixed-line-ending': Check(None, _mixed),
    'trailing-whitespace': Check(None, _trailing),
    'memory-shape': Check(r'(?:^|/)\.claude/memory/.*\.md$', _memory_shape),
}


def _rewrite(expr: str) -> str:
    """A normalize command over the failing files (``{paths}``): *expr* maps a file's bytes ``b`` to fixed ones."""
    return (
        f'normalize with `{_PY_EXE} -c "import sys,pathlib;[(p:=pathlib.Path(f)).write_bytes((lambda b: {expr})'
        '(p.read_bytes())) for f in sys.argv[1:]]" {paths}`, then git add them again'
    )


#: Each check's door, printed once after its findings; ``{paths}`` is the failing paths, space-separated.
DOORS: Final[dict[str, str]] = {
    'large-files': LARGE_DOOR,
    'ast': 'fix the syntax at the named line; the file must parse under the Python the hook runs',
    'case-conflict': 'rename one path so no two differ only in case (`git mv <old> <new>`), then commit again',
    'json': 'fix the named JSON so it parses (`python -m json.tool <path>` shows the first error)',
    'jsonl': 'rewrite the named lines so the file holds exactly one JSON object per line (no blank line, no '
    'array or scalar, no second value on a line), then git add the file',
    'merge-conflict': 'resolve the conflict at the named line and delete every marker, then git add the file',
    'toml': 'fix the named TOML so it parses (the finding names the line and column)',
    'debug-statements': 'delete the named debugger import or breakpoint() call, then git add the file',
    'end-of-file': _rewrite(r"b.rstrip(b'\r\n')+b'\n'") + ' (the file ends in exactly one newline)',
    'mixed-line-ending': 'declared EOL {eol} (.gitattributes, `git check-attr eol`): '
    + _rewrite('{to_eol}').replace('then git add them again', 'then `git add --renormalize {paths}`'),
    'memory-shape': 'open each entry with `---` / `name: <slug>` / `description: <one line>` / `---`, then '
    '`git add {paths}` and commit again',
    'trailing-whitespace': 'strip the trailing spaces or tabs at the named lines (where they are data, as a TSV '
    'column, narrow the check with --exclude trailing-whitespace=<path regex>), then git add the file',
}


#: Each declared EOL's normalize expression over a file's bytes ``b`` (the mixed-line-ending door's ``{to_eol}``).
_TO_EOL: Final[dict[str, str]] = {
    'lf': r"b.replace(b'\r\n',b'\n')",
    'crlf': r"b.replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')",
}


def _declared_eol(path: Path) -> str:
    """*path*'s EOL as its ``.gitattributes`` declare it (``git check-attr eol``); the family's ``lf`` when unset."""
    said = _door.run(
        [_GIT, 'check-attr', 'eol', '--', path.name],
        cwd=path.parent,
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=60,
    ).stdout
    eol = said.rsplit(':', 1)[-1].strip()
    return eol if eol in _TO_EOL else 'lf'


def _door_of(name: str, failing: Sequence[Path]) -> str:
    """*name*'s door over the *failing* paths; the line-ending door names the first one's declared EOL."""
    door = DOORS[name].replace('{paths}', ' '.join(p.as_posix() for p in failing) or '<path>...')
    if '{eol}' in door:
        eol = _declared_eol(failing[0]) if failing else 'lf'
        door = door.replace('{eol}', eol).replace('{to_eol}', _TO_EOL[eol])
    return door


def _name(text: str) -> str:
    if text not in CHECKS:
        msg = f'unknown check {text!r}; the checks are {sorted(CHECKS)}'
        raise argparse.ArgumentTypeError(msg)
    return text


def _exclusion(text: str) -> tuple[str, re.Pattern[str]]:
    name, sep, pattern = text.partition('=')
    if not sep:
        msg = f'{text!r} is not CHECK=REGEX'
        raise argparse.ArgumentTypeError(msg)
    try:
        return _name(name), re.compile(pattern)
    except re.error as exc:
        msg = f'{text!r}: an invalid regex ({exc})'
        raise argparse.ArgumentTypeError(msg) from exc


def _parse(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.filechecks', description=__doc__.splitlines()[0])
    parser.add_argument('check', choices=[ALL, *sorted(CHECKS)], help=f'one check, or {ALL!r} for every one')
    parser.add_argument('paths', nargs='*', type=Path)
    parser.add_argument('--skip', action='append', default=[], type=_name, metavar='CHECK', help='not this check')
    parser.add_argument(
        '--exclude', action='append', default=[], type=_exclusion, metavar='CHECK=REGEX', help='not these paths'
    )
    parser.add_argument('--max-kb', type=int, default=DEFAULT_MAX_KB, help='large-files: the threshold')
    return parser.parse_args(argv)


def _findings(args: argparse.Namespace) -> list[str]:
    """Every chosen check over the paths it selects, each file read once, as ``[<check>] <finding>`` lines."""
    chosen = [name for name in CHECKS if args.check in (ALL, name) and name not in args.skip]
    excluded: dict[str, list[re.Pattern[str]]] = {}
    for name, pattern in args.exclude:
        excluded.setdefault(name, []).append(pattern)
    present = [path for path in args.paths if path.is_file()]

    def selected(name: str) -> list[Path]:
        files = CHECKS[name].files
        return [
            path
            for path in present
            if (files is None or re.search(files, path.as_posix()))
            and not any(pattern.search(path.as_posix()) for pattern in excluded.get(name, ()))
        ]

    read: dict[Path, bytes] = {}
    out: list[str] = []
    for name in chosen:
        judge, paths = CHECKS[name].judge, selected(name)
        if judge is None:
            found = _case_conflicts(paths) if paths else []
        else:
            found = [f for path in paths for f in judge(path, read.setdefault(path, path.read_bytes()), args)]
        out += [f'[{name}] {finding}' for finding in found]
        if found:
            failing = list(dict.fromkeys(p for p in paths if any(f.startswith(str(p)) for f in found)))
            out.append(f'[{name}] door: {_door_of(name, failing)}')
    return out


def main(argv: Sequence[str] | None = None) -> int:
    """``0`` no finding, ``1`` at least one -- each printed as ``[<check>] <path>[:<line>]: <what>``, then its door."""
    findings = _findings(_parse(sys.argv[1:] if argv is None else argv))
    for finding in findings:
        emit(finding)
    return 1 if findings else 0


if __name__ == '__main__':
    raise SystemExit(main())
