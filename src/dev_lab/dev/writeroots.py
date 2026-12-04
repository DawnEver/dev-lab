"""WRITES-STAY-IN-THE-TREE: an agent writes only into the roots its machine ALLOWS; everything else is refused.

User requirement 2026-11-05: an agent session left scripts in the OS temp dir (Git Bash ``/tmp`` is the same directory
on Windows). A program's artifact goes to ``output/logs/<yy>/<mm>/<dd>/<kind>/``, an experiment to ``scratch/``;
outside a checkout nothing scans, ignores or cleans it.

THE ALLOWLIST (ruling R8, 2026-11-24): the writable roots are a per-machine allowlist, declared in the config source
(``hosts/<machine>.toml`` ``[writeroots] allow``, rendered into the machine file), and EVERY other path is refused --
drive roots, ``<home>/src``, ``/tmp``, ``%TEMP%``, ``$CLAUDE_JOB_DIR/tmp``, OneDrive and a checkout's siblings
above all.
An entry is an absolute path or a token (:data:`~.writeallow.ALLOW_TOKENS`: ``{repos}`` -- every family checkout
the machine file's ``[repos]`` maps, its ``.claude/worktrees`` inside it; ``{lab_root}`` -- an HPC account's declared
root). UNDECLARED, the allowlist is ``{repos}`` alone, and the refusal says so. An entry no machine may allow (a drive
root, the home, a temp dir, ``src``, OneDrive: :func:`~.writeallow.allow_defects`) is refused by name, in
``configcheck`` and here.
Admitted besides, as declared places and never strays: the tool caches, every bound storage root, ``[writeroots]
excluded`` and the harness's own plan files (:func:`admitted_paths`).

Two callers judge a write: the ``codeplace`` write hook (Write/Edit/MultiEdit/NotebookEdit) calls
:func:`refuse_outside_tree`, and the shell deny row :mod:`dev_lab.dev._deny_writeroots_row` prefilters a write whose
target may leave the tree and asks :func:`main` (``--admit``), which places each target
(:func:`dev_lab.dev._writeroots_shell.shell_targets`).

THE CENSUS is the other half: :func:`write_prone_roots` (the OS temp, POSIX ``/tmp`` ``/var/tmp``, each drive's and the
home's ``tmp``, ``temp``, ``var``, ``src``, the bare home, extended by ``[writeroots]`` ``temp``/``census``) is where
:mod:`dev_lab.dev.tmpsweep` LOOKS for strays. A root's KIND decides what the sweep may do: ``temp`` is swept by age,
``census`` (``var``, ``src``: may hold a person's work) and ``home`` (loose non-dot files) are only ever reported.

ONLY OUR OWN IS SWEPT (user ruling 2026-11-11): a temp root is shared with every program on the machine, and none of
that is ours to delete. The family creates its temp entries under ONE prefix, :data:`lab_commons.temp.TEMP_PREFIX`,
and :func:`owned_globs` (that prefix, plus ``[writeroots] owned``) is the whole of what the sweep may remove.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import string
import sys
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Final, Literal

from lab_commons import home as machine_home
from lab_commons import storage as storages
from lab_commons.config import section
from lab_commons.hpc.layout import ROOT_VAR as LAB_ROOT_VAR
from lab_commons.storage import Storage
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev._writeroots_shell import shell_assignments, shell_targets
from dev_lab.dev.disclosure import details_for
from dev_lab.dev.writeallow import DOOR, allow_defects

__all__ = [
    'DRIVE_NAMES',
    'EXCLUDED_GLOBS_IN_TEMP',
    'EXCLUDED_IN_TEMP',
    'HAZARD',
    'REMEDY',
    'RULE_ID',
    'SHARED_FILE_DOORS',
    'Allowance',
    'Root',
    'admitted_paths',
    'allowed_roots',
    'declared',
    'excluded_paths',
    'fixed_drives',
    'judge',
    'loop_variables',
    'owned_globs',
    'place',
    'refuse_outside_tree',
    'write_prone_roots',
]

RULE_ID: Final = 'WRITES-STAY-IN-THE-TREE'
HAZARD: Final = 'outside every checkout nothing scans, ignores or cleans a file, so it outlives the session.'
#: What to do instead, by hand: the deny row's remedy opens it with ``No door:`` (no command door exists), a live
#: refusal with ``Door:`` and the literal path to use (#1770: a refusal reading "No door" taught nothing).
_BY_HAND: Final = (
    "write in the checkout. A program's artifact goes to output/logs/<yy>/<mm>/<dd>/<kind>/, an "
    'experiment to scratch/ of the checkout you work in (user ruling 2026-11-23: no job temp dir either).'
)
REMEDY: Final = f'No door: {_BY_HAND}'


#: Directory names that are write-prone at a drive root and in the home, and the KIND each is.
DRIVE_NAMES: Final[Mapping[str, Literal['temp', 'census']]] = {
    'tmp': 'temp',
    'temp': 'temp',
    'var': 'census',  # may hold a service's data: reported, never swept
    'src': 'census',  # may hold a person's checkouts: reported, never swept
}

#: Names under a TEMP root that are never refused, reported or swept, each with its reason.
EXCLUDED_IN_TEMP: Final[Mapping[str, str]] = {
    'claude': 'the Claude Code harness writes its task output under <temp>/claude/<hash>/<session>/ itself',
    'lab-commons-notices': "dev_lab.dev.branchnotices' per-session forge-read cache",
    'claude-notif-*.ps1': 'the Claude Code harness writes its desktop-notification script here itself',
}

#: The :data:`EXCLUDED_IN_TEMP` names that are GLOBS (a harness file named at random), matched against an entry's
#: name; the rest are exact names, excluded as paths (:func:`excluded_paths`).
EXCLUDED_GLOBS_IN_TEMP: Final = tuple(name for name in EXCLUDED_IN_TEMP if any(c in name for c in '*?['))

#: Environment variables naming a tool cache the family uses; one inside a root is excluded.
_CACHE_VARS: Final = ('UV_CACHE_DIR', 'PIP_CACHE_DIR', 'RUFF_CACHE_DIR')
_TEMP_VARS: Final = ('TEMP', 'TMP', 'TMPDIR')
_POSIX_TEMP: Final = (Path('/') / 'tmp', Path('/') / 'var' / 'tmp')
_FIXED_DRIVE: Final = 3  # GetDriveTypeW's DRIVE_FIXED


@dataclass(frozen=True, slots=True)
class Root:
    """One write-prone root: its path, and whether the sweep may age entries out of it."""

    path: Path
    kind: Literal['temp', 'census', 'home']


def fixed_drives() -> list[Path]:
    """Every fixed drive's root on Windows (``C:/``, ``D:/`` ...); none elsewhere."""
    if os.name != 'nt':
        return []
    kernel = ctypes.WinDLL('kernel32')
    return [Path(f'{d}:/') for d in string.ascii_uppercase if kernel.GetDriveTypeW(f'{d}:\\') == _FIXED_DRIVE]


def declared() -> dict[str, Any]:
    """The machine file's ``[writeroots]`` table (``temp``, ``census``, ``excluded``, ``owned``), or ``{}``."""
    return section('writeroots')


def owned_globs(machine: Mapping[str, Any] | None = None) -> tuple[str, ...]:
    """The name globs of a temp root's entries that are OURS: :data:`TEMP_PREFIX`, plus ``[writeroots] owned``."""
    machine = declared() if machine is None else machine
    extra = machine.get('owned', [])
    if not isinstance(extra, list) or not all(isinstance(one, str) and one for one in extra):
        msg = f'[writeroots] owned is {extra!r}; it must be a list of entry-name globs (e.g. "pytest-of-*")'
        raise ValueError(msg)
    return (f'{TEMP_PREFIX}*', *extra)


def _paths(machine: Mapping[str, Any], key: str) -> list[Path]:
    value = machine.get(key, [])
    if not isinstance(value, list) or not all(isinstance(one, str) for one in value):
        msg = f'[writeroots] {key} is {value!r}; it must be a list of absolute paths'
        raise ValueError(msg)
    return [Path(one).expanduser() for one in value]


def write_prone_roots(
    *,
    temp_dirs: Iterable[Path] | None = None,
    home: Path | None = None,
    drives: Iterable[Path] | None = None,
    posix: bool | None = None,
    machine: Mapping[str, Any] | None = None,
) -> tuple[Root, ...]:
    """THE SET: OS temp, POSIX ``/tmp`` ``/var/tmp``, each drive's and the home's :data:`DRIVE_NAMES`, the home.

    Every argument defaults to this machine; a test injects all of them.
    """
    if temp_dirs is None:
        temp_dirs = [Path(tempfile.gettempdir()), *(Path(v) for k in _TEMP_VARS if (v := os.environ.get(k)))]
    home = Path.home() if home is None else home
    drives = fixed_drives() if drives is None else drives
    machine = declared() if machine is None else machine
    roots = [Root(Path(p), 'temp') for p in temp_dirs]
    if os.name != 'nt' if posix is None else posix:
        roots += [Root(p, 'temp') for p in _POSIX_TEMP]
    roots += [Root(base / name, kind) for base in (*drives, home) for name, kind in DRIVE_NAMES.items()]
    roots.append(Root(home, 'home'))
    roots += [Root(p, 'temp') for p in _paths(machine, 'temp')]
    roots += [Root(p, 'census') for p in _paths(machine, 'census')]
    return tuple(dict.fromkeys(roots))


def excluded_paths(
    roots: Iterable[Root],
    *,
    machine: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    storage: Storage | None = None,
) -> tuple[Path, ...]:
    """What no caller refuses, reports or sweeps: :data:`EXCLUDED_IN_TEMP`, the cache variables, the machine's.

    The machine's are its ``[writeroots] excluded`` and every root it binds a storage kind to
    (:mod:`lab_commons.storage`): a declared place, never a stray.
    """
    env = os.environ if env is None else env
    machine = declared() if machine is None else machine
    names = [name for name in EXCLUDED_IN_TEMP if name not in EXCLUDED_GLOBS_IN_TEMP]  # a glob is matched by name
    found = [root.path / name for root in roots if root.kind == 'temp' for name in names]
    found += [Path(env[var]) for var in _CACHE_VARS if env.get(var)]
    found += _paths(machine, 'excluded')
    found += storage_roots(storages.declared() if storage is None else storage)
    return tuple(dict.fromkeys(found))


def storage_roots(storage: Storage) -> list[Path]:
    """Every bound storage root; a ``{repo}`` placeholder admits every repo's directory under the part before it."""
    return [Path(value.split('{repo}', 1)[0]).expanduser() for value in storage.roots.values()]


def _within(path: Path, base: Path) -> bool:
    return path == base or base in path.parents


def _norm(path: Path) -> Path:
    return Path(os.path.normcase(Path(path).resolve()))


# ---------------------------------------------------------------- THE ALLOWLIST (ruling R8, 2026-11-24)


@dataclass(frozen=True, slots=True)
class Allowance:
    """The roots an agent may write into, and where the list came from: ``declared``, or the ``fallback``."""

    roots: tuple[Path, ...]
    source: Literal['declared', 'fallback']


def allowed_roots(
    *,
    machine: Mapping[str, Any] | None = None,
    repos: Mapping[str, Path] | None = None,
    env: Mapping[str, str] | None = None,
) -> Allowance:
    """The machine's allowlist: ``[writeroots] allow`` with its tokens expanded; undeclared, ``{repos}`` alone.

    A defective declaration raises ``ValueError`` naming each entry (:func:`~.writeallow.allow_defects`), never a
    silent widening.
    """
    machine = declared() if machine is None else machine
    env = os.environ if env is None else env
    entries = machine.get('allow')
    source: Literal['declared', 'fallback'] = 'fallback' if entries is None else 'declared'
    entries = ['{repos}'] if entries is None else entries
    if defects := allow_defects(entries):
        msg = f'{"; ".join(defects)} -- {DOOR}'
        raise ValueError(msg)
    repos = machine_home.repos() if repos is None else repos
    roots: list[Path] = []
    for entry in entries:
        if entry == '{repos}':
            roots += [Path(one) for one in repos.values()]
        elif entry == '{lab_root}':
            roots += [Path(env[LAB_ROOT_VAR]).expanduser()] if env.get(LAB_ROOT_VAR) else []
        else:
            roots.append(Path(entry).expanduser())
    return Allowance(tuple(dict.fromkeys(roots)), source)


def admitted_paths(
    *,
    machine: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    storage: Storage | None = None,
    home: Path | None = None,
) -> tuple[Path, ...]:
    """Declared places a write may land outside the allowlist.

    They are the tool caches, every bound storage root, ``[writeroots] excluded``, and each harness's own plan /
    artifact directories (Claude ``<config>/plans``, and Antigravity
    ``~/.gemini/{antigravity-cli,antigravity,antigravity-ide}/brain`` which the agy system prompt instructs the agent
    to write artifacts into). Never a harness's temp subtree: the harness writes there itself, and an agent's write
    there (a ``$CLAUDE_JOB_DIR/tmp`` above all) is a stray like any other (ruling R8).
    """
    env = os.environ if env is None else env
    machine = declared() if machine is None else machine
    home = Path.home() if home is None else home
    config = _claude_config(env, home=home)
    found = [Path(env[var]) for var in _CACHE_VARS if env.get(var)]
    found += _paths(machine, 'excluded')
    found += storage_roots(storages.declared() if storage is None else storage)
    found.append(config / 'plans')
    for product in ('antigravity-cli', 'antigravity', 'antigravity-ide'):
        found.append(home / '.gemini' / product / 'brain')
    return tuple(dict.fromkeys(found))


def _door(name: str, checkout: Path) -> str:
    """The door line a refusal ends on: :data:`REMEDY` and the literal path under *checkout* to write instead.

    EVERY-WALL-TEACHES (#1070, #997): the door is its own LINE, so :func:`dev_lab.dev.walls.has_remedy` sees it.
    """
    return f'Door: {_BY_HAND} Here: {(checkout / "scratch" / (name or "<name>")).as_posix()}.'


def _claude_config(env: Mapping[str, str], *, home: Path | None = None) -> Path:
    base = Path.home() if home is None else home
    return Path(env['CLAUDE_CONFIG_DIR']).expanduser() if env.get('CLAUDE_CONFIG_DIR') else base / '.claude'


#: Files outside every tree that are shared live state with a door of their own, by name in the Claude config dir:
#: the owning repo (a ``[repos]`` key) and the door's script in it. The refusal names that door, not ``scratch/``.
SHARED_FILE_DOORS: Final[Mapping[str, tuple[str, str]]] = {
    'claude_env_settings.json': ('claude-code-config', 'scripts/settings/settings.mjs'),
}


def _shared_file_door(target: Path, config: Path, repos: Mapping[str, Path] | None) -> str | None:
    """The refusal for *target* if it is a :data:`SHARED_FILE_DOORS` file, through its link or at its real place."""
    for name, (repo, script) in SHARED_FILE_DOORS.items():
        if target not in {_norm(config / name), Path(os.path.normcase(config / name))}:
            continue
        repos = machine_home.repos() if repos is None else repos
        where = Path(repos[repo]) / script if repo in repos else Path(f'<{repo}>') / script
        return (
            f'{RULE_ID}: {name} is shared live state in a synced folder; it is changed only through its door, and '
            f"only on the user's explicit request.\n"
            f'Door: node {where.as_posix()} get|set|add|remove|replace <dotted.path> [<json> ...] '
            '(atomic; refuses a file changed under it).'
        )
    return None


def refuse_outside_tree(
    path: Path,
    *,
    allowed: Allowance | None = None,
    admitted: Iterable[Path] | None = None,
    checkout: Path | None = None,
    config: Path | None = None,
    repos: Mapping[str, Path] | None = None,
) -> str | None:
    """The refusal for writing *path* outside every allowed root and admitted place; ``None`` inside one.

    A checkout's sibling, a drive root, the temp dir, OneDrive: all are simply not on the list. The door names
    *checkout*'s ``scratch/`` (the one the write came from; default the cwd) as the literal place to write instead,
    except for a shared file with a door of its own (:data:`SHARED_FILE_DOORS` under *config*, the Claude config dir).
    """
    checkout = Path.cwd() if checkout is None else checkout
    target = _norm(Path(path))
    try:
        allowed = allowed_roots() if allowed is None else allowed
    except ValueError as defect:
        return f'{RULE_ID}: this machine declares an unusable allowlist: {defect}\n{details_for(RULE_ID)}'
    admitted = admitted_paths() if admitted is None else admitted
    if any(_within(target, _norm(one)) for one in (*allowed.roots, *admitted)):
        return None
    if door := _shared_file_door(target, _claude_config(os.environ) if config is None else config, repos):
        return f'{door}\n{details_for(RULE_ID)}'
    if allowed.source == 'declared':
        whose = "this machine's [writeroots] allow"
    else:
        whose = 'the fallback, the family checkouts of [repos] ([writeroots] allow is undeclared here)'
    listed = ', '.join(root.as_posix() for root in allowed.roots) or 'none'
    return (
        f'{RULE_ID}: {Path(path).as_posix()} is outside every writable root of {whose}: {listed} -- {HAZARD}\n'
        f'{_door(Path(path).name, checkout)} A root this machine truly needs: {DOOR}.\n{details_for(RULE_ID)}'
    )


#: A variable as a shell spells it in a path: ``${NAME}``, ``$env:NAME``, ``$NAME``, ``%NAME%``.
_VARIABLE: Final = re.compile(r'\$\{(\w+)\}|\$env:(\w+)|\$(\w+)|%(\w+)%', flags=re.IGNORECASE)


def place(target: str, cwd: str, base: Path, *, env: Mapping[str, str] | None = None) -> Path | None:
    """The path *target* names (relative to *cwd* as spelled, itself relative to *base*); ``None`` if unplaceable.

    Expands ``$NAME``, ``${NAME}``, ``$env:NAME``, ``%NAME%`` and ``~``; a variable this process does not hold is
    unplaceable. On Windows, Git Bash's ``/tmp`` is the OS temp dir and ``/c/...`` is ``C:/...``.
    """
    env = os.environ if env is None else env
    folded = {key.casefold(): value for key, value in env.items()}

    def expand(text: str) -> str | None:
        names = _VARIABLE.findall(text)
        if any(''.join(one).casefold() not in folded for one in names):
            return None
        text = _VARIABLE.sub(
            lambda m: folded[''.join(m.groups(default='')).casefold()].replace('\\', '/'), text
        ).replace('\\', '/')
        if os.name == 'nt':
            if text == '/tmp' or text.startswith('/tmp/'):  # noqa: S108 -- Git Bash's spelling, translated, never used
                text = Path(tempfile.gettempdir()).as_posix() + text[4:]
            elif drive := re.match(r'^/([A-Za-z])(?:/|$)', text):
                text = f'{drive.group(1).upper()}:/{text[3:]}'
        return text

    where, spelled = expand(cwd), expand(target)
    if where is None or spelled is None:
        return None
    path = Path(spelled).expanduser()
    if os.name != 'nt' and re.match(r'^[A-Za-z]:/', spelled):
        return Path('/', spelled)  # a drive root this OS lacks: absolute, and below no root it can allow
    if path.is_absolute():
        return path
    return base / Path(where).expanduser() / path if where else base / path


#: A ``for NAME in WORDS; do`` header (bash): NAME is a loop variable, not the environment's.
_FOR: Final = re.compile(r'(?:^|[;&|\n(]\s*)for\s+([A-Za-z_]\w*)\s+in\s+([^;\n]*?)\s*[;\n]\s*do\b')
#: A word list that is ONE repo-relative listing of the checkout the line runs in: ``git ls-files`` or a
#: ``--name-only`` ``git diff``/``show``/``ls-tree``, no ``-C``/``--git-dir`` elsewhere, no pipe that could rewrite it.
_REPO_LISTING: Final = re.compile(
    r'^"?\$\(\s*git\s+(?:ls-files\b|(?:diff|show|ls-tree)\b(?=[^)]*\s--name-only\b))[^()|;&`$<>]*\)"?$'
)
#: What a repo-relative loop item stands for when the target is placed: a plain name below the line's cwd.
_LOOP_ITEM: Final = 'loop-item'


def loop_variables(command: str) -> dict[str, bool]:
    """Each ``for`` variable *command* binds, and whether its word list is a repo-relative listing (#1770).

    Such an item is a path git prints relative to the checkout, so a target spelled from it is placed as a plain name
    below the line's cwd; any other word list (a literal, ``find``, a pipe, ``git -C <elsewhere>``) is unresolved.
    """
    return {name: bool(_REPO_LISTING.match(words.strip())) for name, words in _FOR.findall(command)}


def _unheld(spelled: str, command: str, env: Mapping[str, str]) -> str:
    """Why *spelled* is unplaceable: the first variable it names that *env* lacks, and whether *command* computes it."""
    held = {key.casefold() for key in env}
    names = [''.join(m.groups(default='')) for m in _VARIABLE.finditer(spelled)]
    name = next((one for one in names if one.casefold() not in held), names[0] if names else '')
    if name in loop_variables(command):
        return (
            f'${name}, a loop variable whose word list is no repo-relative listing (only `$(git ls-files ...)` or a '
            f'`--name-only` `git diff`/`show`/`ls-tree` of this checkout is resolved)'
        )
    if re.search(rf'(?:^|[;&|\n]\s*){re.escape(name)}=', command):
        return f'${name}, assigned on this line from a computed value that is not resolved'
    return f'${name}, a variable neither this session nor a literal assignment on this line holds'


def judge(
    payload: Mapping[str, Any], *, allowed: Allowance | None = None, admitted: Iterable[Path] | None = None
) -> str | None:
    """The refusal for the shell call in hook *payload*, or ``None``: every target it writes is placed and judged."""
    tool_input = payload.get('tool_input')
    command = tool_input.get('command') if isinstance(tool_input, Mapping) else None
    if not isinstance(command, str):
        return None
    base = Path(str(payload.get('cwd') or Path.cwd()))
    env = {**os.environ, **shell_assignments(command)}
    for name, listed in loop_variables(command).items():
        env = {key: value for key, value in env.items() if key.casefold() != name.casefold()}
        if listed:
            env[name] = _LOOP_ITEM
    for target, cwd in shell_targets(command):
        path = place(target, cwd, base, env=env)
        if path is None:
            spelled = f'{cwd}/{target}' if cwd else target
            name = Path(target).name
            return (
                f'{RULE_ID}: {spelled} names {_unheld(spelled, command, env)}, so no writable root can be shown to '
                f'hold it.\nDoor: spell the target as a literal path (a same-line literal assignment `NAME=<literal>` '
                f'is resolved before the write is judged; a computed one, `NAME=$(...)`, is not), loop over '
                f'`$(git ls-files ...)` or a `--name-only` git listing, or write the files with a script under '
                f'scratch/.\n'
                f'{_door("" if "$" in name or "%" in name else name, base)}\n{details_for(RULE_ID)}'
            )
        if reason := refuse_outside_tree(path, allowed=allowed, admitted=admitted, checkout=base):
            return reason
    return None


def main(argv: list[str] | None = None, *, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> int:
    """``--admit``: judge the shell hook payload on stdin; exit 1 with the refusal on stdout, else 0."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.writeroots', description=main.__doc__)
    parser.add_argument('--admit', action='store_true', required=True)
    parser.parse_args(argv)
    try:
        payload = json.loads((stdin or sys.stdin.buffer).read().decode('utf-8'))
    except ValueError:
        return 0
    reason = judge(payload) if isinstance(payload, dict) else None
    if reason is None:
        return 0
    out = stdout or sys.stdout.buffer
    out.write(reason.encode('utf-8'))
    out.flush()
    return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
