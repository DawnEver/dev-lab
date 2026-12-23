"""Git hooks: the TOML-declared stages and their one runner, plus the hook SCRIPTS the family ships.

``python -m dev_lab.dev.githooks run <stage>`` runs every hook :mod:`~dev_lab.dev.githooks.table`
declares for a stage (:mod:`~dev_lab.dev.githooks.runner`); it is what each installed
``.git/hooks/<stage>`` shim execs in the repo venv (:mod:`dev_lab.dev.hook_install`). The rest of
this module ships bash payloads a hook row may run with ``script <name>``.

WHY A PAYLOAD AND NOT A DOCUMENTED FILE TO COPY. ``bump-version.sh`` existed twice -- once in
consumer-a, once in consumer-b -- and the two had drifted for months in one direction only: every
fix landed in the copy whose author hit the defect. A "shared" script each repo copies is the fork
it claims to remove, wearing a new name, so the shared thing here is an INSTALLED FILE. A consumer
declares ``lab-commons[dev]`` and names a MODULE:

    python -m dev_lab.dev.githooks script bump-version

That line resolves through the interpreter already running, cannot go stale against a checkout it
never reads, and updates with the dependency. There is no path for a consumer to write down and no
copy for a fix to miss.

WHY A SUBPACKAGE RATHER THAN A ``.sh`` BESIDE THE MODULES. The payload has to travel in the wheel,
and a data file inside a package directory does; a loose script beside ``src/`` does not. The
directory is also the answer to "which scripts are shipped" -- :data:`SCRIPTS` is derived from what
is on disk, so a script that is added is shipped and one that is deleted stops being advertised,
rather than either being a list somebody maintains.

WHAT THE SCRIPTS MAY NOT DO is assume a repo. Every repo-specific decision a hook needs arrives as
an environment variable, and each script's own header names them. A hook that branched on a repo
name would be the fork again, one indirection along. A decision that is DERIVABLE here carries a
default (the release branch reads from the remote's HEAD); a decision that is a FACT ABOUT ONE REPO
carries none, and the script refuses when it is missing -- ``cz-push-range.sh``'s base ref is of that
second kind, because a default would hand every other repo one repo's answer while looking like it
worked. A hook row passes them with its ``env`` table.

NOT EVERY SHIPPED SCRIPT IS A HOOK, and the distinction is enforced rather than left to a reader.
``with-venv.sh`` is a WRAPPER -- it takes the command to run as its arguments -- and
``git-env-repair.sh`` is a FRAGMENT that must be SOURCED, so running it is a no-op that exits 0 and
reads exactly like a hook that passed. :data:`KINDS` is the registry, :data:`SCRIPTS` is derived from
the directory, and :func:`undeclared` is two-sided: a script shipped without a row and a row naming
no script are both named. :func:`run_hook` refuses a fragment for the same reason the kinds exist.

A COMMIT NO HOOK SEES still passes the commit-msg stage (HOOKS-ARE-WIRED): a family door that commits where git
runs no stage -- the relock on a CI runner, the claim's ``commit-tree`` -- hands its message to
:func:`stamped_message`, which runs ``run commit-msg`` on it as the installed shim would and returns what the rows
stamped (``Forge-Host``, the head gate's ``hooks-wired`` mark), never an exemption keyed on who commits. The stage
runs as the DOOR, with no session (:func:`dev_lab.dev.labsession.machine_env`): a door stamps a session itself
(:func:`dev_lab.dev.labsession.trailers`) or carries none, and a session row would judge the checkout's own branch,
which a door's commit need not be on (the claim is cut from the integration checkout).
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.hpc.retired import refusal
from lab_commons.log import emit
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev.githooks import runner
from dev_lab.dev.githooks.table import STAGES
from dev_lab.dev.harness import PYTHON_ENV, child_env
from dev_lab.dev.labsession import machine_env

__all__ = [
    'FRAGMENT',
    'HOOK',
    'HOOKS',
    'HOOK_SUFFIX',
    'KINDS',
    'SCRIPTS',
    'SCRIPT_TIMEOUT_S',
    'STAGE_TIMEOUT_S',
    'WRAPPER',
    'HookNotShipped',
    'NoBash',
    'NotRunnable',
    'bash_executable',
    'hook_path',
    'kind',
    'main',
    'run_hook',
    'scripts_of_kind',
    'stamped_message',
    'undeclared',
]

#: Every shipped script is a bash script; the suffix is what :data:`SCRIPTS` is derived through.
HOOK_SUFFIX: Final = '.sh'

#: Runnable as a hook row`s command: the runner invokes it and reads its exit code.
HOOK: Final = 'hook'
#: Takes the command to run as its arguments; a hook entry wraps a real command in it.
WRAPPER: Final = 'wrapper'
#: Must be SOURCED into a running shell. Executing one does nothing and exits 0, which is why
#: :func:`run_hook` refuses it: a no-op that exits 0 is indistinguishable from a hook that passed.
FRAGMENT: Final = 'fragment'

_HERE: Final = Path(__file__).resolve().parent

#: Every shipped script, BY NAME, derived from the directory rather than written down, so a script
#: that is added is shipped and a script that is deleted stops being advertised. Sorted so the error
#: message a typo produces is stable enough to be diffed.
SCRIPTS: Final[tuple[str, ...]] = tuple(sorted(p.stem for p in _HERE.glob(f'*{HOOK_SUFFIX}')))

#: What each shipped script IS. The registry owns this; the directory owns which scripts exist, and
#: :func:`undeclared` is where the two are made to agree in both directions.
KINDS: Final[dict[str, str]] = {
    'bump-version': HOOK,
    'cz-push-range': HOOK,
    'git-env-repair': FRAGMENT,
    'with-venv': WRAPPER,
}

#: The subset that is wired as a git hook entry -- derived from both, so a script whose kind changes
#: leaves this set without anyone editing it.
HOOKS: Final[tuple[str, ...]] = tuple(name for name in SCRIPTS if KINDS.get(name) == HOOK)


class HookNotShipped(LookupError):
    """A hook was asked for by a name this package does not ship.

    Its own class rather than ``KeyError`` because the caller it is aimed at is a consumer's hook
    row, and the fix is to correct the name or to ship the hook here -- not to guard the lookup.
    """


class NotRunnable(TypeError):
    """A shipped script was asked to RUN that is not run at all.

    Only ``FRAGMENT`` reaches this today, and the refusal is the point: sourcing is the contract, so
    executing the file returns 0 having done nothing, which a caller reads as a hook that passed.
    """


class NoBash(RuntimeError):
    """No bash interpreter could be resolved on this box.

    ASSERTED RATHER THAN SKIPPED, for the reason consumer-a' own tag-hook guard gives: every hook
    entry in this family starts with ``bash``, so a box without one runs no hooks at all. That is a
    finding, not a reason to report success.
    """


def hook_path(name: str) -> Path:
    """The absolute path of a shipped script, as installed.

    Args:
        name: The script's name without its suffix, e.g. ``'bump-version'``.

    Raises:
        HookNotShipped: When *name* is not in :data:`SCRIPTS`.

    """
    candidate = _HERE / f'{name}{HOOK_SUFFIX}'
    if name not in SCRIPTS or not candidate.is_file():
        msg = f'{name!r} is not a script this package ships; shipped: {", ".join(SCRIPTS) or "(none)"}'
        raise HookNotShipped(msg)
    return candidate


def kind(name: str) -> str:
    """What a shipped script IS -- :data:`HOOK`, :data:`WRAPPER` or :data:`FRAGMENT`.

    Raises:
        HookNotShipped: When *name* is not shipped, or is shipped with no row in :data:`KINDS`.
            An undeclared script is refused rather than defaulted to ``HOOK``: guessing is what
            would let a fragment be run as a hook, which is the failure the registry exists for.

    """
    hook_path(name)
    declared = KINDS.get(name)
    if declared is None:
        msg = f'{name!r} is shipped with no row in KINDS; declare what it is before it can be reached'
        raise HookNotShipped(msg)
    return declared


def scripts_of_kind(wanted: str) -> tuple[str, ...]:
    """Every shipped script declared as *wanted*, in :data:`SCRIPTS` order."""
    return tuple(name for name in SCRIPTS if KINDS.get(name) == wanted)


def undeclared(
    shipped_scripts: Sequence[str] | None = None,
    declared_kinds: dict[str, str] | None = None,
) -> tuple[str, ...]:
    """Both sides of the registry: a script with no row, and a row naming no script.

    Returned rather than raised so a test can assert it empty, and PURE over its arguments so a
    planted control drives THIS function rather than a second implementation that would agree with
    it by construction. An empty result over an EMPTY directory would be vacuous, which is why the
    caller binds a floor on :data:`SCRIPTS` instead of trusting this alone.

    Args:
        shipped_scripts: What is on disk; :data:`SCRIPTS` when omitted.
        declared_kinds: What the registry says; :data:`KINDS` when omitted.

    """
    shipped = set(SCRIPTS if shipped_scripts is None else shipped_scripts)
    kinds = KINDS if declared_kinds is None else declared_kinds
    declared = set(kinds)
    out = [f'{name}: shipped with no row in KINDS' for name in sorted(shipped - declared)]
    out += [f'{name}: declared in KINDS, and no such script is shipped' for name in sorted(declared - shipped)]
    out += [
        f'{name}: declared as {kinds[name]!r}, which is not one of {HOOK!r}, {WRAPPER!r}, {FRAGMENT!r}'
        for name in sorted(shipped & declared)
        if kinds[name] not in {HOOK, WRAPPER, FRAGMENT}
    ]
    return tuple(out)


def bash_executable() -> str:
    """Resolve bash: ``PATH`` first, then the one git itself installs.

    On Windows ``bash`` is frequently absent from ``PATH`` while ``git`` is present, and Git for
    Windows ships its own at ``<git>/../bin/bash.exe``. Looked up rather than spelled, so the
    subprocess call below carries an absolute path instead of resolving against whatever ``PATH``
    the caller happened to have.

    Raises:
        NoBash: When neither route resolves.

    """
    found = shutil.which('bash')
    if found:
        return found
    git = shutil.which('git')
    if git:
        for relative in ('../bin/bash.exe', '../../bin/bash.exe'):
            candidate = (Path(git).parent / relative).resolve()
            if candidate.is_file():
                return str(candidate)
    msg = "no bash could be resolved (PATH, then git's own installation); this box can run no hook"
    raise NoBash(msg)


#: The wall on one shipped hook script under bash: a script is a check, never a build.
SCRIPT_TIMEOUT_S: Final = 900


def run_hook(name: str, args: Sequence[str] = (), *, cwd: Path | None = None) -> int:
    """Run a shipped hook and return ITS exit code, unaltered.

    The code is returned rather than raised on: a hook decides its own policy about blocking the
    operation it is attached to, and a wrapper that converted a 0 into an exception -- or the
    reverse -- would be making that decision from outside the file that documents it.

    THE INTERPRETER IS PASSED DOWN AS ``LAB_PYTHON``, because this function is the only place that
    knows it. A shipped script that needs THIS PACKAGE must import it from the environment the consumer installed it
    into, and a bash script cannot recover ``sys.executable``: it would have to guess from ``PATH``,
    and the guess that missed would report an ImportError as a policy refusal. Handing it down costs
    one environment variable and removes the guess. A hook that does not use it is unaffected.

    Raises:
        NotRunnable: When *name* is a :data:`FRAGMENT`. It is sourced, so running it would exit 0
            having done nothing -- a pass the caller cannot tell from a real one.

    """
    if kind(name) == FRAGMENT:
        msg = (
            f'{name!r} is a {FRAGMENT}: it is SOURCED into a shell (`. "$(python -m '
            f'dev_lab.dev.githooks script --path {name})"`), never run. Running it would exit 0 having '
            f'done nothing, which reads exactly like a hook that passed.'
        )
        raise NotRunnable(msg)
    try:
        done = _door.run(
            [bash_executable(), str(hook_path(name)), *args],
            cwd=None if cwd is None else str(cwd),
            check=False,
            env=child_env({PYTHON_ENV: sys.executable}),
            timeout=SCRIPT_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        emit(
            f'[githooks] GITHOOKS-SCRIPT-TIMEOUT -- hook script {name} outran its {SCRIPT_TIMEOUT_S}s wall and was '
            f'stopped. Door: run `python -m dev_lab.dev.githooks script {name}` alone to see where it stalls, fix '
            f'that, and retry the git command.',
            err=True,
        )
        return 1
    return done.returncode


#: The wall on the one commit-msg stage :func:`stamped_message` runs for a door's commit.
STAGE_TIMEOUT_S: Final = 1800.0


def stamped_message(tree: Path, message: str, refused: Callable[[str], Exception]) -> str:
    """*message* passed through *tree*'s commit-msg stage: the text the rows left, stamps included.

    The stage runs in *tree* as ``python -m dev_lab.dev.githooks run commit-msg <file>`` under this interpreter
    (every commit-msg row is ``kit_only``), as the installed shim would, with no session (the module docstring says
    why); a repo declaring no family hooks runs no row and gets *message* back unchanged.

    Raises:
        Exception: *refused* (the calling door's own refusal) when the stage exits non-zero, naming the exit code and
            the commit's subject; the rows' own output went to the console.

    """
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}commit-msg-') as held:
        file = Path(held) / 'COMMIT_EDITMSG'
        file.write_text(message, encoding='utf-8', newline='\n')
        stage = [sys.executable, '-m', 'dev_lab.dev.githooks', 'run', 'commit-msg', str(file)]
        code = _door.run(stage, check=False, timeout=STAGE_TIMEOUT_S, cwd=tree, env=machine_env(tree)).returncode
        if code:
            subject = message.partition('\n')[0]
            msg = (
                f'the family commit-msg stage exited {code} on `{subject}` in {tree} (its rows said why above).\n'
                'Door: correct what the rows name, then run the same command again'
            )
            raise refused(msg)
        return file.read_text(encoding='utf-8')


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.githooks run <stage> [git args]`` | ``script <name> [args]``.

    ``run`` executes a stage's declared hooks (:mod:`dev_lab.dev.githooks.runner`) -- what an
    installed ``.git/hooks/<stage>`` shim calls. ``script`` runs, locates or lists a shipped script.
    """
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.githooks',
        description='Run a git hook stage declared in TOML, or a hook script shipped by lab-commons.',
    )
    verbs = parser.add_subparsers(dest='verb', required=True)
    run = verbs.add_parser('run', help='run every hook declared for a stage')
    run.add_argument('stage', help=f'one of {", ".join(STAGES)}; another is skipped with its cause')
    run.add_argument('args', nargs=argparse.REMAINDER, help="git's own hook arguments")
    script = verbs.add_parser('script', help='run, locate or list a shipped script')
    script.add_argument('hook', nargs='?', help=f'which script ({", ".join(SCRIPTS) or "none shipped"})')
    script.add_argument('args', nargs=argparse.REMAINDER, help='arguments forwarded to the script')
    script.add_argument('--path', action='store_true', help='print the script path instead of running it')
    script.add_argument('--list', action='store_true', help='print every shipped script, one per line')
    script.add_argument(
        '--kind',
        choices=(HOOK, WRAPPER, FRAGMENT),
        help=f'with --list, only scripts of this kind; a {FRAGMENT} is sourced rather than run',
    )
    words = list(sys.argv[1:] if argv is None else argv)
    if words and (refused := refusal('dev_lab.dev.githooks', words[0])):
        parser.error(refused)
    parsed = parser.parse_args(words)

    if parsed.verb == 'run':
        return runner.main(parsed.stage, parsed.args)
    if parsed.list:
        listed = SCRIPTS if parsed.kind is None else scripts_of_kind(parsed.kind)
        emit('\n'.join(listed))
        return 0
    if not parsed.hook:
        parser.error('a script name is required (or --list)')
    if parsed.path:
        emit(f'{hook_path(parsed.hook)}')
        return 0
    return run_hook(parsed.hook, parsed.args)
