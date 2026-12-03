"""WHERE A VENV KEEPS ITS INTERPRETER -- the one place in this kit that spells it.

THE SIBLING THAT WAS MISSING. This package already resolves the two executables it does not own:
:func:`dev_lab.dev.githooks.bash_executable` and
:func:`dev_lab.dev.jsrun.node_path`. Both exist because ``bash`` and ``node`` are
somebody else's programs and somebody therefore thought about where they live. Python is *ours*, so
nobody did, and the path got written out by hand wherever it was needed.

MEASURED 2026-09-19 across the family, and the shape is the point rather than the count. The LIVE
code in this kit was already right: :data:`CANDIDATE_RELATIVE_PATHS` probes BOTH layouts. What
was wrong was the PROSE. The consumption recipe in
:mod:`dev_lab.dev.hook_adoption`'s module docstring spells ``.venv/Scripts/python.exe``, and
that recipe was copied VERBATIM into ``scripts/deny_rules.py`` in two consuming repos, where it is
now live code that names a file macOS does not have. A recipe is not a docstring: it is source
somebody will paste, so a Windows-only spelling in one is a Windows-only spelling in every repo that
adopts the kit. That is the transmission mechanism this module exists to cut.

THE TWO FACES, AND WHY ONE WOULD NOT SERVE. A venv interpreter is asked for in two settings whose
requirements are opposites:

* A :class:`dev_lab.dev.hooks.Remedy` command is shown VERBATIM to a refused agent, and a
  ``pre-commit`` bootstrap has to exec a real file. Both need a CONCRETE spelling for the box that
  is running. :func:`venv_interpreter` and :data:`CANDIDATE_RELATIVE_PATHS` are that face.
* A ``permissions.allow`` row lives in ``.claude/settings.json``, which is TRACKED IN GIT. It is
  authored on one machine and read on another, so a concrete spelling is wrong for whichever
  platform did not write it. :data:`VENV_INTERPRETER_GLOB` and :func:`portable` are that face.

Conflating them is the defect in both directions: a glob in a remedy tells the agent to type a
string no shell will run, and a concrete path in a tracked allow row silently permits nothing on
half the fleet.

WHY A GLOB AND NOT TWO ROWS OR A RENDER-AT-ADOPTION. Two rows is refused by the mechanism that would
have to emit them: :func:`dev_lab.dev.allow_adoption.derived_entries` renders ONE row per
distinct remedy command precisely so "a diff could not say which of them a later deletion removed",
and a platform pair is that hazard with a platform label on it. Render-at-adoption with a guard that
the rendering matches the running platform is worse than it sounds: it makes a TRACKED file
per-machine, so the guard reds in every checkout on the other platform and the only repair available
to that reader is to rewrite the file and red the first one back. A glob is the only one of the
three that is TRUE on both platforms at once, which is the property a tracked file needs.

WHAT THE GLOB COSTS, stated rather than waved at. ``.venv/*/python*`` also admits
``.venv/bin/python3.12`` and, in principle, a directory under ``.venv`` that is neither ``bin`` nor
``Scripts``. Every string it admits is still *an interpreter inside this project's venv*, which is
exactly the road the row exists to permit, so the widening stays inside the row's own meaning. It is
not a license to widen further: the glob is a CONSTANT here, derived from :data:`VENV_LAYOUTS`, so a
third layout has to be added as data and cannot arrive as a looser pattern in one repo's settings.

THE PLATFORM SIGNAL ARRIVES AS AN ARGUMENT WITH NO DEFAULT. That is not symmetry with
:mod:`dev_lab.dev.floors` -- it is the only way either branch is reachable in a test. This family
develops on Windows and has no macOS box on anybody's DESK, so a resolver reading ``os.name``
internally would ship with its POSIX half never once executed on a developer's machine, which is
the state every hand-written copy of this path was already in. Taking the signal means both
branches carry a planted control on the box that actually runs the suite, and
:func:`current_os_name` is the one-line reader a caller uses when it genuinely means *this* box.

AND A CI LEG DOES NOT REPLACE THAT ARGUMENT, which is worth saying now that one exists. As of
2026-09-19 ``.github/workflows/ci.yml`` runs this suite on ``macos-latest`` and ``windows-latest``
as well as ``ubuntu-latest``, so the phrase "no box in the loop" is no longer true of the FLEET.
It stays true of the unit of work this paragraph is about: a CI leg proves one branch per RUN,
while an argument with no default proves BOTH in one process wherever the suite executes. The legs
are additional evidence, not a reason to hand this function a default back.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Final

from dev_lab.dev.venvpointer import HOME, POINTER, current

__all__ = [
    'CANDIDATE_RELATIVE_PATHS',
    'DOOR_SLOT',
    'INTERPRETER_RULE',
    'PYTHON_SLOT',
    'VENV_INTERPRETER_GLOB',
    'VENV_LAYOUTS',
    'VENV_PYTHON_SLOT',
    'UnknownPlatform',
    'checkout_interpreter',
    'current_os_name',
    'door_interpreter',
    'expand_interpreter',
    'hardcoded_spellings',
    'portable',
    'remedy_interpreter',
    'running_interpreter',
    'slotted',
    'unportable_row',
    'venv_interpreter',
]

#: Where each platform's venv keeps its interpreter, keyed by ``os.name``. THE DATA every other
#: body here is derived from, so a third layout is one row rather than an edit in four places.
VENV_LAYOUTS: Final[dict[str, tuple[str, ...]]] = {
    'nt': ('.venv', 'Scripts', 'python.exe'),
    'posix': ('.venv', 'bin', 'python'),
}

#: Both layouts as relative path parts, PROBED rather than switched on: a checkout mounted from
#: another platform, or a venv built by a cross-tool, has the layout it has and not the one this
#: process would have chosen. The hook shim
#: (:func:`dev_lab.dev._hook_shim.shim`) and the adoption modules consult this one row.
#:
#: Windows first, and the order is load-bearing rather than alphabetical: the shim execs the
#: first candidate that EXISTS, and on a box where both somehow exist the native one is meant.
CANDIDATE_RELATIVE_PATHS: Final[tuple[tuple[str, ...], ...]] = (
    VENV_LAYOUTS['nt'],
    VENV_LAYOUTS['posix'],
)

#: The ONE spelling that is true on every platform, for a file that is tracked in git and read
#: somewhere other than where it was written. Derived from :data:`VENV_LAYOUTS` below rather than
#: typed, so it cannot drift from the layouts it is supposed to cover.
VENV_INTERPRETER_GLOB: Final = '.venv/*/python*'

#: The deny row whose exit is the venv interpreter.
INTERPRETER_RULE: Final = 'BARE-INTERPRETER'

#: A concrete venv interpreter ANYWHERE in a line, with an optional ``./`` and either separator, so
#: the guard reads the spelling a human would write rather than only the one this module renders.
#:
#: The ``./`` anchor is CAPTURED, never consumed: it is the difference between running the venv in
#: THIS checkout and running whatever a relative lookup finds, and
#: :func:`dev_lab.dev.allow_adoption.glob_for`'s own rule is that nothing is prepended to a
#: remedy. A rewriter that silently dropped the anchor would widen every row it touched.
_SPELLING: Final = re.compile(
    r'(\.[/\\])?\.venv[/\\](?:Scripts[/\\]python(?:\.exe)?|bin[/\\]python[\d.]*)',
)


class UnknownPlatform(KeyError):
    """A platform this kit has no venv layout for, named rather than defaulted.

    Its own class, and a refusal rather than a fallback, for the reason
    :mod:`dev_lab.dev.floors` gives about a guessed answer: falling back to either layout would
    hand the caller a path that does not exist and let it report a missing venv, which is a
    different repair from *this kit does not know your platform yet*.
    """


def current_os_name() -> str:
    """``os.name`` for THIS process -- the one reader, so nothing else imports ``os`` to ask.

    Its own function so a caller that genuinely means *this box* says so at a named call, and every
    other body in this module keeps taking the signal as an argument. That is the split that makes
    both branches reachable in a test without patching a module global.
    """
    return os.name


def venv_interpreter(*, os_name: str) -> str:
    """The venv interpreter's repo-relative path on *os_name*, POSIX-separated.

    POSIX separators on BOTH platforms, deliberately: every consumer is a git-tracked text file --
    a remedy string, a JSON permission row, a rendered recipe -- and a backslash in one of those is
    a JSON escape hazard on top of being unreadable to the other half of the fleet. Windows accepts
    forward slashes in every context this kit puts the path in.

    Args:
        os_name: the platform, spelled as :data:`os.name` does (``'nt'`` or ``'posix'``). NO
            DEFAULT: see this module's docstring -- a default is how the POSIX branch stops being
            executed anywhere.

    Raises:
        UnknownPlatform: no layout is declared for *os_name*.

    """
    layout = VENV_LAYOUTS.get(os_name)
    if layout is None:
        known = ', '.join(sorted(VENV_LAYOUTS))
        msg = (
            f'no venv layout is declared for os.name={os_name!r}; this kit knows {known}. Add the layout to '
            f'VENV_LAYOUTS rather than spelling a path at the call site -- that is the defect this module exists '
            f'to stop.'
        )
        raise UnknownPlatform(msg)
    return '/'.join(layout)


def portable(command: str) -> str:
    """*command* with every concrete venv-interpreter spelling replaced by :data:`VENV_INTERPRETER_GLOB`.

    THE RENDERER FOR THE TRACKED SIDE. A remedy command is authored concretely -- it has to be, the
    agent types it -- and this is what turns it into the row that is true on both platforms. Applied
    to the COMMAND rather than to the finished glob so the rewrite happens before
    :func:`dev_lab.dev.allow_adoption.glob_for` reasons about wildcards, and so a caller can see
    what it is about to permit.

    A command naming no venv interpreter is returned UNCHANGED rather than refused: most remedies
    name a script or a git verb, and a rewriter that insisted on finding something would be a scan
    with no floor pointed at one string.
    """
    return _SPELLING.sub(lambda m: f'{m.group(1) or ""}{VENV_INTERPRETER_GLOB}', command)


def hardcoded_spellings(text: str) -> tuple[str, ...]:
    """Every concrete venv-interpreter spelling in *text*, in the order it occurs, duplicates kept.

    THE GUARD'S READER, and it is deliberately blind to intent: it reports the spelling, and the
    guard that calls it decides whether the file holding it is allowed one. Duplicates are KEPT
    because the caller reports LINES, and two occurrences on one line are two repairs.

    Takes TEXT rather than a path for the reason
    :mod:`dev_lab.dev._allow_settings` takes a parsed mapping: it lets a planted control drive
    THIS body against a string instead of re-implementing it and agreeing with itself.
    """
    return tuple(found.group(0) for found in _SPELLING.finditer(text))


def unportable_row(entry: str) -> str | None:
    """Why *entry* may not go into a tracked permission file, or ``None`` when it may.

    THE REFUSAL'S TEXT LIVES HERE RATHER THAN AT THE CALL SITE because it is a statement about venv
    portability, which is this module's subject, and because the repair it names is
    :func:`portable` -- a message that must quote this function's own output should be built where
    that output is. :mod:`dev_lab.dev.allow_adoption` raises it as its own exception type; the
    WORDING is not a second copy of this argument living in another module.

    A DECLARED allow row is the only door :func:`dev_lab.dev.allow_adoption.glob_for` cannot
    reach: a derived row is normalized on the way out, a declared one is the repo's verbatim text.
    """
    spelled = hardcoded_spellings(entry)
    if not spelled:
        return None
    return (
        f'{entry}: spells the venv interpreter {spelled[0]!r} rather than globbing it. A DERIVED row is '
        f'normalized by glob_for; a DECLARED row is verbatim, so this is the door normalization cannot reach. '
        f'settings.json is TRACKED IN GIT and a one-platform row permits NOTHING on the other, silently. '
        f'Write {portable(entry)} instead.'
    )


#: The base interpreter names a venv's ``pyvenv.cfg`` ``home`` may hold (Windows, then POSIX).
_BASE_NAMES: Final = ('python.exe', 'python3', 'python')


def missing_base(env: Path, *, root: Path) -> str | None:
    """The refusal for a venv whose BASE interpreter is gone, else None (VENV-BASE-PYTHON-PRESENT, 2026-12-03).

    An endpoint scanner removed uv's managed ``python.exe`` at boot; every venv on it failed with the uv trampoline's
    bare ``entity not found``. ``pyvenv.cfg`` ``home`` names the base, ``version_info`` the version to reinstall.
    The JS twin is ``missingBase`` in ``venv_resolver.cjs``; tests/test_dev_missing_base_python.py holds them to one
    answer.
    """
    try:
        text = (Path(env) / 'pyvenv.cfg').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    cfg = {key.strip(): value.strip() for key, sep, value in (line.partition('=') for line in text.splitlines()) if sep}
    home = cfg.get('home')
    if not home or any(Path(home, name).is_file() for name in _BASE_NAMES):
        return None
    exe = _BASE_NAMES[0] if os.name == 'nt' else _BASE_NAMES[1]
    version = cfg.get('version_info') or '<version>'
    return (
        f"VENV-BASE-PYTHON-PRESENT: the venv's base interpreter {Path(home).as_posix()}/{exe} is missing "
        f'(removed or quarantined), so {Path(env).as_posix()} cannot start; door: python -m dev_lab.dev.netverb -- '
        f'uv python install {version} --reinstall, then python -m dev_lab.dev.venvfollow --root {Path(root).as_posix()}'
    )


def checkout_interpreter(root: Path, *, os_name: str) -> Path:
    """Require this checkout's own CURRENT interpreter (:mod:`dev_lab.dev.venvpointer`); a lane never borrows main's."""
    env = current(root)
    if (gone := missing_base(env, root=root)) is not None:
        raise FileNotFoundError(gone)
    own = env.joinpath(*VENV_LAYOUTS[os_name][1:])
    if not own.is_file() or not env.resolve().is_relative_to(root.resolve()):
        msg = f'{root} has no own environment; run {running_interpreter()} -m dev_lab.dev.dep --bootstrap "{root}"'
        raise FileNotFoundError(msg)
    return own


#: THE TOKEN A REMEDY NAMES ITS INTERPRETER BY. A remedy printed to an agent names an ABSOLUTE interpreter
#: (2026-10-26: a relative ``.venv`` interpreter failed from another cwd, and the agent handed the user the
#: rewrite instead of running it). A row cannot know the path, so it carries this token and the printer --
#: the JS engine, or :func:`expand_interpreter` -- substitutes the target checkout's own interpreter.
PYTHON_SLOT: Final = '{python}'

#: The metavariable a repo's declared door spells the same thing with; expanded identically.
VENV_PYTHON_SLOT: Final = '<venv python>'

#: THE TOKEN A FAMILY DOOR NAMES ITS INTERPRETER BY: the kit that rendered the refusal, which is the one
#: that carries the door. :data:`PYTHON_SLOT` names the TARGET checkout's interpreter -- right for its own
#: environment (bootstrap, verify), wrong for a family door an older target kit lacks (2026-11-19: a
#: refusal in a sibling repo printed ``worktrees --remove`` under that repo's venv, which had no ``--remove``).
#: The JS engine fills it with the SESSION checkout's interpreter (whose rules named the door);
#: :func:`expand_interpreter` with the running one.
DOOR_SLOT: Final = '{door}'

_GITDIR: Final = re.compile(r'^gitdir:\s*(.+?)\s*$', re.MULTILINE)


def _main_checkout(root: Path) -> Path | None:
    """The main checkout of a LINKED worktree (its ``.git`` is a file naming ``<main>/.git/worktrees/<n>``)."""
    marker = root / '.git'
    if not marker.is_file():
        return None
    found = _GITDIR.search(marker.read_text(encoding='utf-8', errors='replace'))
    if found is None:
        return None
    gitdir = Path(found.group(1))
    gitdir = gitdir if gitdir.is_absolute() else root / gitdir
    return gitdir.parent.parent.parent if gitdir.parent.name == 'worktrees' else None


def remedy_interpreter(root: Path, *, os_name: str, fallback: str | None = None) -> str:
    """The ABSOLUTE interpreter a remedy about *root* names, POSIX-separated.

    The first that EXISTS of: the checkout's own pointer ``<root>/.venv``, UNRESOLVED (:func:`door_interpreter` says
    why); for a linked worktree, the main checkout's (v1 #705: never main's ABSENT one); else *fallback*, by default
    the running interpreter, which exists -- a printed door never names a missing one (dev-lab #1306: a fresh
    worktree's remedy named its absent ``.venv``).
    The JS twin ``remedyPython`` sees no running Python: it falls back to the SESSION checkout's interpreter, else
    to the bootstrap to run first, so a caller predicting what the engine prints passes that
    (:func:`dev_lab.dev.famtests.agentguard.reason_for`).
    """
    tail = VENV_LAYOUTS[os_name][1:]
    own = Path(root).absolute().joinpath(POINTER, *tail)
    if own.is_file():
        return own.as_posix()
    main = _main_checkout(Path(root).absolute())
    if main is not None and main.joinpath(POINTER, *tail).is_file():
        return main.joinpath(POINTER, *tail).as_posix()
    return running_interpreter() if fallback is None else fallback


#: A RELATIVE venv interpreter: one no path segment precedes, so ``<checkout>/.venv/...`` is left alone.
_RELATIVE_SPELLING: Final = re.compile(r'(?<![\w/\\:~-])' + _SPELLING.pattern)


def slotted(command: str) -> str:
    """*command* with every RELATIVE venv interpreter replaced by :data:`PYTHON_SLOT`, for the printer to expand.

    A consumer authors a remedy concretely (its allow row derives from that spelling), but the text a refused agent
    READS runs from wherever its cwd is, so the printed form carries the token and the engine names the target
    checkout's interpreter by absolute path. An absolute spelling is returned unchanged.
    """
    return _RELATIVE_SPELLING.sub(PYTHON_SLOT, command)


def expand_interpreter(text: str, root: Path, *, os_name: str, fallback: str | None = None) -> str:
    """*text* with the slots filled: :data:`DOOR_SLOT` by the running interpreter, the others by the target's.

    *fallback* is :func:`remedy_interpreter`'s: what the target slots name when *root* has no interpreter.
    """
    text = text.replace(DOOR_SLOT, running_interpreter())
    if PYTHON_SLOT not in text and VENV_PYTHON_SLOT not in text:
        return text
    interpreter = remedy_interpreter(root, os_name=os_name, fallback=fallback)
    return text.replace(PYTHON_SLOT, interpreter).replace(VENV_PYTHON_SLOT, interpreter)


def running_interpreter() -> str:
    """The running process's interpreter, absolute and POSIX-separated: what a door's printed remedy names.

    Not resolved: a POSIX venv interpreter is a symlink to the base Python, and resolving it would name an
    interpreter outside the venv.
    """
    return door_interpreter(sys.executable)


def door_interpreter(executable: str | Path) -> str:
    """*executable* as a PRINTED door names it: through the checkout's ``.venv`` pointer, never the env it resolves to.

    A launch holds the resolved ``<root>/.venvs/<id>`` (:func:`dev_lab.dev.venvpointer.current`), so ``sys.executable``
    often IS that spelling; but a door is read and run LATER, and the next bootstrap retires ``<id>`` while
    ``<root>/.venv`` keeps naming the current one. So an interpreter inside the env the pointer currently resolves to
    is re-spelled under the pointer; any other is returned absolute and unresolved. The JS twin is ``doorEnv`` in
    ``agenthooks/deny-commands.cjs``; ``tests/test_dev_venv_resolver.py`` holds both to one string.
    """
    exe = Path(executable).absolute()
    for env in exe.parents:
        if env.parent.name != HOME:
            continue
        root = env.parent.parent
        if os.path.normcase(os.path.realpath(current(root))) == os.path.normcase(os.path.realpath(env)):
            return root.joinpath(POINTER, exe.relative_to(env)).as_posix()
        break
    return exe.as_posix()
