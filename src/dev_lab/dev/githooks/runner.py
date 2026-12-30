"""Run one git hook stage: every hook :mod:`dev_lab.dev.githooks.table` declares for it.

``python -m dev_lab.dev.githooks run <stage> [git's hook arguments]`` -- what each installed
``.git/hooks/<stage>`` shim execs, in the repo's own venv (:mod:`dev_lab.dev.hook_install`).

WHAT A STAGE HANDS A HOOK IS GIT'S OWN CONTRACT, read here once:

* ``pre-commit`` -- the STAGED paths (``git diff --cached``, added/copied/modified/renamed); during a merge, only
  the paths whose staged content differs from EVERY parent -- the merge's own content (a resolution), never a
  file it merely brings in from the other side (user ruling 2026-11-13: whole-tree checks are the forge's). A hook
  selects among them with ``files``/``exclude``, gets them appended when ``pass_files``, and is skipped
  when it selects none unless ``always_run``. A hook that changes the working tree FAILS, so a
  formatter's rewrite is seen and staged by a person rather than committed unseen. Nothing is stashed:
  a hook reads the working tree as it stands.
* ``commit-msg`` -- git's one argument, the message file, appended to every hook's ``run``.
* ``pre-push`` -- git's ref lines (``<local ref> <local sha> <remote ref> <remote sha>``) read from
  stdin ONCE and piped to every hook's stdin; a hook with ``refs`` runs only when a pushed remote ref
  matches and sees only those lines. Paths are the ones the pushed commits change -- a merge commit counts only
  its own content (git's dense combined diff), and a commit the remote already holds counts nothing.
* ``post-commit`` -- no input; ADVISORY (``table.ADVISORY``): the commit is made, so the stage exits 0
  whatever its rows do.

Every hook runs; the stage fails when any hook failed (an advisory stage never, nor an ``advisory`` row). Exit codes
are each hook's own.

ONE INTERPRETER SERVES A STAGE. A row whose ``run`` is ``python -m <module>`` runs IN THIS PROCESS
(:mod:`~dev_lab.dev.githooks.inprocess`: as ``__main__``, with the row's argv, cwd, stdin and env, its output
captured, its exit code read off ``SystemExit``), so a stage of seven Python rows costs one interpreter start, not
eight. Any other row -- a tool (``ruff``), a script path, a shell payload -- and a row declaring ``isolate = true``
runs as its own subprocess (:func:`_subprocess_runner`).

QUIET BY DEFAULT: a hook's output is captured, and a passing or skipped hook prints nothing. A failing
hook's own output is replayed, then one summary line. ``LAB_HOOKS_VERBOSE=1`` also reports passes and skips. An
``advisory`` row only SPEAKS: its output is shown whatever its exit, and no exit of its fails the stage or is a wall.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import forgerepo, lockpins, metrics, venvpointer, walls
from dev_lab.dev.githooks import fitting, inprocess, kitlag, novenv
from dev_lab.dev.githooks._gitread import (
    PushLine,
    clean_merge,
    git,
    merging,
    parse_push_lines,
    pushed_paths,
    rewritten_paths,
    staged_paths,
    worktree_diff,
)
from dev_lab.dev.githooks._rowdoor import door_lines, known_door
from dev_lab.dev.githooks.gitfailure import git_failed, git_timed_out
from dev_lab.dev.githooks.table import ADVISORY, STAGES, Hook, hook_table

__all__ = [
    'IMPORT_ERROR_ENV',
    'PUSH_URL_ENV',
    'ROW_TIMEOUT_S',
    'borrowed_interpreter',
    'in_process',
    'resolve',
    'row_timed_out',
    'run_stage',
]


#: How many characters of path arguments one invocation carries -- under Windows' 32k command line.
_ARG_BUDGET: Final = 24_000

#: What the shim (:func:`dev_lab.dev._hook_shim.shim`) hands the runner: the FIRST candidate whose import probe
#: failed, ``<python>: <its last stderr line>`` -- the real ImportError (#825), so a refusal under a borrowed
#: interpreter says why the checkout's own venv was passed over instead of guessing "missing or half-built".
IMPORT_ERROR_ENV: Final = 'DEV_LAB_HOOK_IMPORT_ERROR'

#: Set to ``1`` to report every pass and skip as well as the failures.
VERBOSE_ENV: Final = 'LAB_HOOKS_VERBOSE'


def resolve(run: Sequence[str], python: str = sys.executable) -> list[str]:
    """*run* with its first word made absolute: ``python`` is *python*; a tool is looked up beside it first."""
    first, *rest = run
    if first == 'python':
        return [python, *rest]
    found = shutil.which(first, path=str(Path(python).parent)) or shutil.which(first)
    return [found or first, *rest]


def _chunks(paths: Sequence[str]) -> list[list[str]]:
    out: list[list[str]] = [[]]
    size = 0
    for path in paths:
        if out[-1] and size + len(path) + 1 > _ARG_BUDGET:
            out.append([])
            size = 0
        out[-1].append(path)
        size += len(path) + 1
    return out


#: Runs ``(argv, cwd, stdin, env)`` and returns ``(exit code, combined output)``.
Runner = Callable[[list[str], Path, str | None, Mapping[str, str]], tuple[int, str]]


#: The wall on one hook row's command: a row is a lint or a gate, never a build; a row that outruns it is stuck.
ROW_TIMEOUT_S: Final = 900


def row_timed_out(argv: Sequence[str], wall: float) -> str:
    """The one line a row's command that outran *wall* leaves: the command, the wall, the door."""
    return (
        f'[githooks] GITHOOKS-ROW-TIMEOUT -- `{" ".join(argv)}` outran its {wall:g}s wall and was stopped. '
        f'Door: run that command alone to see where it stalls (a lock, a network read, a prompt), fix it, '
        f'and retry the git command.\n'
    )


def _subprocess_runner(argv: list[str], cwd: Path, stdin: str | None, env: Mapping[str, str]) -> tuple[int, str]:
    try:
        done = _door.run(
            argv,
            cwd=cwd,
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
            check=False,
            env={**os.environ, **env},
            timeout=ROW_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as slow:
        said = slow.output if isinstance(slow.output, str) else ''
        return 1, f'{said}{row_timed_out(argv, ROW_TIMEOUT_S)}'
    return done.returncode, done.stdout or ''


#: How a row that runs in this interpreter begins (:func:`in_process`); the module follows.
_PYTHON_M: Final = ('python', '-m')


def in_process(hook: Hook) -> bool:
    """Whether *hook* runs in this interpreter: a ``python -m <module>`` row not declaring ``isolate``."""
    return not hook.isolate and len(hook.run) > len(_PYTHON_M) and hook.run[: len(_PYTHON_M)] == _PYTHON_M


def _in_process_runner(argv: list[str], cwd: Path, stdin: str | None, env: Mapping[str, str]) -> tuple[int, str]:
    """:data:`Runner` for a ``[python, -m, module, *args]`` argv, run in this interpreter (:func:`in_process`)."""
    return inprocess.run(argv[2], argv[3:], cwd, stdin, env)


def _argvs(hook: Hook, stage: str, git_args: Sequence[str], chosen: Sequence[str]) -> list[list[str]]:
    base = resolve(hook.run)
    if stage == 'commit-msg':
        return [[*base, *git_args[:1]]]
    if hook.pass_files and chosen:
        return [[*base, *chunk] for chunk in _chunks(chosen)]
    return [base]


def _run_hook(
    hook: Hook,
    argvs: list[list[str]],
    root: Path,
    stdin: str | None,
    runner: Runner | None,
    *,
    env: Mapping[str, str],
    tree: str,
    committed: Sequence[str] = (),
) -> tuple[int, str, str]:
    """Each argv in turn, stopping at the first failure; ``(exit, output, the working tree's diff after it)``.

    *runner* ``None`` runs the row in this interpreter when :func:`in_process`, else as a subprocess. At pre-commit
    a hook that changes the working tree (*tree*, the diff before it) FAILS, so a formatter's rewrite is seen and
    staged by a person; the tree it leaves is the next hook's baseline, so each hook costs one diff and only the
    rewriter is blamed.

    In a pathspec commit (SHARED-CHECKOUT) only a change to a path the commit holds (*committed*) fails it: a path
    outside it may be another session's live edit during the row, which no door of this commit can mend, so it is
    named in a note -- with the pathspec door, should it be a file this row generates -- and the commit goes on.
    """
    run = runner or (_in_process_runner if in_process(hook) else _subprocess_runner)
    code, output = 0, ''
    for argv in argvs:
        try:
            code, out = run(argv, root, stdin, {**env, **hook.env})
        except FileNotFoundError:
            code, out = 1, missing_executable(hook, argv[0], root)
        output += out
        if code:
            break
    if hook.stage == 'pre-commit' and (after := worktree_diff(root)) != tree:
        changed, pathspec, merge = rewritten_paths(tree, after), pathspec_commit({**os.environ, **env}), merging(root)
        if pathspec and not merge:
            inside = [path for path in changed if path in set(committed)]
            if not inside:
                return code, f'{output}{outside_note(hook, changed)}\n', after
            changed = tuple(inside)
        said = rewrote_lines(hook, changed, merging=merge, pathspec=pathspec)
        return code or 1, f'{output}{said}\n', after
    return code, output, tree


def outside_note(hook: Hook, paths: Sequence[str]) -> str:
    """*paths*, outside a pathspec commit, changed while row *hook* ran: named, never failing the commit."""
    named = ' '.join(paths)
    return (
        f'[githooks] pre-commit row {hook.id}: {named} changed while it ran but lies outside this pathspec commit '
        '(another session in this shared checkout, which this commit leaves alone); should it be a file this row '
        f'generates, commit it the same way: git commit -- {named}'
    )


def missing_executable(hook: Hook, executable: str, root: Path) -> str:
    """Row *hook* names an *executable* that is not there (a half-built venv): the row, the file, the door."""
    return (
        f'{hook.wall_rule()}: {hook.stage} row {hook.id} could not start: its executable {executable} does not exist '
        f'(a half-built venv?)\n'
        f'  Door: {fitting.bootstrap_interpreter(root)} -m dev_lab.dev.dep --bootstrap {root.as_posix()}\n'
    )


def pathspec_commit(env: Mapping[str, str]) -> bool:
    """Whether the commit a pre-commit hook judges is a pathspec one (``git commit -- <paths>``).

    git builds such a commit in a temporary ``next-index-*.lock`` index handed down as ``GIT_INDEX_FILE``, leaving the
    shared index -- and whatever another session staged in it -- out of the commit.
    """
    return Path(env.get('GIT_INDEX_FILE', '')).name.startswith('next-index')


def rewrote_lines(hook: Hook, paths: Sequence[str], *, merging: bool, pathspec: bool = False) -> str:
    """A pre-commit row rewrote *paths*: the commit was NOT made, and the door is staging them (#6998).

    During a *merging* commit the door is one command repeated until it passes (#1737): a message given by ``-m``
    is retyped on every abort, so the resolution lines live in git's ``MERGE_MSG`` and ``--no-edit`` reuses them.
    A *pathspec* commit's door adds the rewritten paths to its pathspec, never ``git add``: the shared index may hold
    another session's staged files, which a plain commit after ``git add`` would sweep in (#1737 item 5, option A).
    """
    named = ' '.join(paths) or 'the working tree'
    if pathspec and not merging:
        return (
            f'{hook.wall_rule()}: commit aborted: {named} changed by pre-commit row {hook.id} in a pathspec commit\n'
            f'  Door: git commit -- {named} <the paths you committed> (the same pathspec commit with these added; '
            'never git add, which would sweep in what another session staged)'
        )
    if merging:
        return (
            f'{hook.wall_rule()}: commit aborted: {named} changed by pre-commit row {hook.id}; the merge is still '
            'in progress and its message (with every resolution line) belongs in MERGE_MSG '
            '(git rev-parse --git-path MERGE_MSG), never in -m\n'
            f'  Door: git add {named} && git commit --no-edit'
        )
    return (
        f'{hook.wall_rule()}: commit aborted: {named} changed by pre-commit row {hook.id}; '
        f'git add {named} and commit again\n  Door: git add {named}, review the change, and commit again'
    )


def _note(line: str) -> None:
    """A pass or a skip: shown only under :data:`VERBOSE_ENV`."""
    if os.environ.get(VERBOSE_ENV) == '1':
        emit(line)


def _selected(
    stage: str, root: Path, hooks: Sequence[Hook] | None, push: Sequence[PushLine], *, borrowed: bool
) -> tuple[Hook, ...] | None:
    """The hooks of *stage* to run -- none for a pre-push with no ref line; ``None`` when *stage* is refused.

    Under a BORROWED interpreter (the shim found no venv of this checkout's own that imports dev_lab) a row of
    the checkout's own environment would run in the wrong one. A judged stage whose every row is ``kit_only`` runs
    whole (a push of committed work needs no environment build); one holding any other row is REFUSED naming those
    rows and the bootstrap door, and an advisory stage runs only its ``bootstraps`` rows -- the ones that create the
    missing venv (dev-lab #639) -- and its ``kit_only`` ones (the session-worktree mark of a new tree).

    Git's protocol: a push whose every ref is already up to date (a retry after an attempt that
    landed) still runs pre-push, with no ref line. It publishes nothing, so nothing is judged.
    """
    if stage == 'pre-push' and not push:
        _note('[githooks] pre-push: no ref line on stdin -- this push publishes nothing, so nothing is judged')
        return ()
    chosen = tuple(hook_table(root).get(stage, ()) if hooks is None else hooks)
    if not borrowed:
        return chosen
    needing = [hook.id for hook in chosen if not (hook.kit_only or hook.bootstraps)]
    if stage not in ADVISORY and not needing:
        _note(f'[githooks] {stage}: no venv of its own -- every row is kit-only and runs on {sys.executable}')
        return chosen
    python = fitting.bootstrap_interpreter(root)
    door = (
        f'{python} -m dev_lab.dev.dep --bootstrap {root.as_posix()}'
        if python is not None
        else (
            f'no interpreter that imports dev_lab satisfies its requires-python {fitting.requires_python(root)!r} '
            f'(this one is {platform.python_version()}): fetch a fitting Python with {sys.executable} -m '
            f'dev_lab.dev.netverb -- uv python install "{fitting.requires_python(root)}", create a venv on it with '
            'dev_lab, then run '
            f'<that python> -m dev_lab.dev.dep --bootstrap {root.as_posix()}'
        )
    )
    if stage not in ADVISORY:
        emit(novenv.refusal(stage, root, needing, door, probe=os.environ.get(IMPORT_ERROR_ENV, '').strip()), err=True)
        return None
    if said := _kit_behind_lock(stage, root, door):
        emit(said, err=True)
        return ()
    for hook in chosen:
        if hook.bootstraps:
            emit(
                f'[githooks] {stage}: this checkout has no venv -- {hook.id} bootstraps it; else run: {door}', err=True
            )
    return tuple(hook for hook in chosen if hook.bootstraps or hook.kit_only)


def _kit_behind_lock(stage: str, root: Path, door: str) -> str | None:
    """ENV-BEHIND-LOCK at the borrowed fallback: the borrowed kit's git deps against *root*'s ``uv.lock``.

    Consumer v1 #1557: a new worktree's post-checkout fell back to the main checkout's stale kit, whose follow
    ignored ``lab.nativeBuild=false`` and detached a native build. A kit behind the target's lock launches nothing.
    The door is the target's own bootstrap only: following the main checkout first (2026-12-11) stalled whenever that
    checkout held another session's uncommitted edits, and its lock is not the target's anyway.
    """
    stale = lockpins.mismatches(lockpins.installed_git(), lockpins.locked_git(root / 'uv.lock'))
    if not stale:
        return None
    lagging = '; '.join(f'{one.name} {one.commit[:12]}, lock pins {pin[:12]}' for one, pin in stale)
    return (
        f"[githooks] {stage}: ENV-BEHIND-LOCK -- the borrowed kit {sys.executable} is behind {root.as_posix()}'s "
        f'lock ({lagging}), so nothing was launched.\n'
        f'[githooks] {stage}: Door: {door} --no-native (it syncs THIS checkout`s own lock whatever kit '
        'runs it and builds no native: a hook needs none, verify still does), then retry.'
    )


def _report(stage: str, hook: Hook, code: int, output: str) -> int:
    """*code*, after showing a failure's own output -- a pass is shown only under :data:`VERBOSE_ENV`.

    An ``advisory`` row's output is shown whatever its exit, and its exit is never a failure: ``0``.
    """
    if hook.advisory:
        if output.strip():
            emit(output.rstrip(), err=True)
        if code:
            emit(f'[githooks] {stage} {hook.id}: advisory (exit {code}); not a refusal', err=True)
        else:
            _note(f'[githooks] {stage} {hook.id}: passed')
        return 0
    if not code:
        _note(f'[githooks] {stage} {hook.id}: passed')
    elif output.strip():
        emit(output.rstrip(), err=True)
    return code


def run_stage(
    stage: str,
    git_args: Sequence[str] = (),
    *,
    root: Path,
    stdin: str = '',
    hooks: Sequence[Hook] | None = None,
    runner: Runner | None = None,
    env: Mapping[str, str] | None = None,
    borrowed: bool = False,
) -> int:
    """Run every hook of *stage* in *root*; ``0`` when all passed or were skipped, else ``1``.

    Args:
        stage: one of :data:`~dev_lab.dev.githooks.table.STAGES`.
        git_args: the arguments git passed the hook (commit-msg: the message file; pre-push: remote, url).
        root: the checkout's top level; every hook runs there.
        stdin: what git wrote on the hook's stdin (pre-push: the ref lines).
        hooks: the hooks to run; the merged table of *root* when omitted.
        runner: runs ``(argv, cwd, stdin, env)`` and returns ``(exit code, output)``; injected for tests only. When
            omitted, a row runs in this interpreter when :func:`in_process`, else as a subprocess.
        env: variables every hook of the stage runs with (beneath its own ``env``): ``integrate`` points git at
            the repository while *root* holds the merged tree's manifest.
        borrowed: the running interpreter is not *root*'s own venv (:func:`borrowed_interpreter`).

    """
    if stage not in STAGES:
        # A shim newer than this interpreter's dev_lab (a stale venv) names a stage it does not know: skipping it
        # keeps the git command it rides on (a checkout, a worktree add) instead of rolling it back (#1765).
        emit(
            f'[githooks] {stage}: skipped -- this dev_lab ({sys.prefix}) does not know the stage; it runs '
            f'{list(STAGES)}. Door: bring the venv current with `python -m dev_lab.dev.dep --bootstrap {root}`.',
            err=True,
        )
        return 0
    try:
        if stage == 'pre-push' and forgerepo.admit_push(root, git_args, stdin):
            return 0
        if lagging := (None if borrowed else kitlag.kit_behind_lock(stage, root)) or kitlag.kit_behind_integration(
            stage, root
        ):
            emit(lagging, err=True)
            return 1
        return _run_stage(
            stage, git_args, root=root, stdin=stdin, hooks=hooks, runner=runner, env=env, borrowed=borrowed
        )
    except subprocess.CalledProcessError as failed:
        emit(git_failed(stage, failed), err=True)
        return 1
    except subprocess.TimeoutExpired as slow:
        emit(git_timed_out(stage, slow), err=True)
        return 1


def _past_clean_merge(stage: str, root: Path, hooks: Sequence[Hook]) -> list[Hook]:
    """*hooks* less, at a CLEAN merge (:func:`clean_merge`), the rows judging only what a commit writes -- said.

    A clean merge writes only what its parents held: every pre-commit row, and a commit-msg row declaring
    ``skip_clean_merge``, would judge content already judged on each side (v1 D394: ~4 min per merge commit).
    """
    if stage not in {'pre-commit', 'commit-msg'} or not clean_merge(root):
        return list(hooks)
    kept: list[Hook] = []
    for hook in hooks:
        if stage == 'pre-commit' or hook.skip_clean_merge:
            _note(f'[githooks] {stage} {hook.id}: skipped -- a clean merge writes only what its parents held')
        else:
            kept.append(hook)
    return kept


def _run_stage(
    stage: str,
    git_args: Sequence[str],
    *,
    root: Path,
    stdin: str,
    hooks: Sequence[Hook] | None,
    runner: Runner | None,
    env: Mapping[str, str] | None,
    borrowed: bool,
) -> int:
    push = parse_push_lines(stdin) if stage == 'pre-push' else ()
    selected_hooks = _selected(stage, root, hooks, push, borrowed=borrowed)
    if selected_hooks is None:
        return 1
    paths: tuple[str, ...] = ()
    tree = ''
    if stage == 'pre-commit':
        paths, tree = staged_paths(root), worktree_diff(root)
    failed: dict[str, str] = {}
    declared: dict[str, str] = {}
    walked: dict[PushLine, tuple[str, ...]] = {}
    for hook in _past_clean_merge(stage, root, selected_hooks):
        lines = push
        if hook.refs is not None:
            lines = tuple(line for line in push if not line.deleted and re.search(hook.refs, line.remote_ref))
            if not lines:
                _note(f'[githooks] {stage} {hook.id}: skipped -- no pushed ref matches {hook.refs!r}')
                continue
        if stage == 'pre-push':
            paths = pushed_paths(root, lines, walked)
        chosen = [path for path in paths if hook.selects(path)]
        if stage != 'commit-msg' and not chosen and not hook.always_run:
            _note(f'[githooks] {stage} {hook.id}: skipped -- no path selected')
            continue
        hook_stdin = ''.join(f'{line.line}\n' for line in lines) if stage == 'pre-push' else None
        argvs = _argvs(hook, stage, git_args, chosen)
        code, output, tree = _run_hook(
            hook, argvs, root, hook_stdin, runner, env=_stage_env(stage, git_args, env), tree=tree, committed=paths
        )
        given = chosen if hook.pass_files else ()
        if code and not hook.advisory and (hook.remedy or known_door(hook, given)):
            output = f'{output.rstrip()}\n{door_lines(stage, hook, given)}\n'
        if _report(stage, hook, code, output):
            failed[hook.id] = output
            declared[hook.id] = hook.wall_rule() if hook.remedy else hook.rule
    _log(root, stage, failed, push, declared)
    return _verdict(stage, list(failed))


#: The URL git pushes to (its second pre-push argument), handed to every pre-push hook; a hook's argv cannot carry it.
PUSH_URL_ENV: Final = 'DEV_LAB_PUSH_URL'


def _stage_env(stage: str, git_args: Sequence[str], env: Mapping[str, str] | None) -> dict[str, str]:
    """*env*, plus at pre-push :data:`PUSH_URL_ENV`."""
    pushed = {PUSH_URL_ENV: git_args[1]} if stage == 'pre-push' and len(git_args) > 1 else {}
    return {**(env or {}), **pushed}


def _log(
    root: Path,
    stage: str,
    failed: Mapping[str, str],
    push: Sequence[PushLine] = (),
    declared: Mapping[str, str] | None = None,
) -> None:
    """The stage's metrics (:mod:`dev_lab.dev.metrics`): one refusal per failed hook, and every pre-push as a push.

    A refusal goes through :func:`dev_lab.dev.walls.refused`, so it is this session's wall too: the failed hook's
    *failed* output (``hook id -> output``) is what says whether it named a door, which rule it is (the rule its
    refusal line names, else the row's *declared* rule, else its id: :func:`dev_lab.dev.walls.hook_rule`), and its
    cause line.

    A push line names the branch and tip it publishes (the first ref it does not delete): a branch's first push
    is where its edit starts.
    """
    refused = {} if stage in ADVISORY else failed
    if stage != 'pre-push' and not refused:
        return
    repo = metrics.repo_of(root)
    if stage == 'pre-push':
        head = next((line for line in push if not line.deleted), None)
        branch = head.remote_ref.removeprefix('refs/heads/') if head else ''
        metrics.record(
            metrics.PUSH,
            root=root,
            repo=repo,
            vcs_ref_head_name=branch,
            vcs_ref_head_revision=head.local_sha if head else '',
        )
    for hook_id, output in refused.items():
        rule = walls.hook_rule(hook_id, output, (declared or {}).get(hook_id, ''))
        walls.refused(root, repo=repo, rule=rule, reason=stage, remedy=walls.names_its_door(output), cause=output)


def _verdict(stage: str, failed: Sequence[str]) -> int:
    """The stage's exit: ``1`` when a hook failed, except at an ADVISORY stage, whose act is already done."""
    if failed and stage in ADVISORY:
        emit(f'[githooks] {stage}: {", ".join(failed)} failed; the act is done, so this is not a refusal', err=True)
        return 0
    if failed:
        emit(f'[githooks] {stage}: {len(failed)} hook(s) failed: {", ".join(failed)}', err=True)
        return 1
    return 0


def main(stage: str, git_args: Sequence[str]) -> int:
    """The ``run`` subcommand: the checkout's top level from git, stdin read once when the stage has one."""
    root = Path(git(Path.cwd(), 'rev-parse', '--show-toplevel').strip())
    stdin = sys.stdin.read() if stage == 'pre-push' and not sys.stdin.isatty() else ''
    return run_stage(stage, git_args, root=root, stdin=stdin, borrowed=borrowed_interpreter(root))


def borrowed_interpreter(root: Path) -> bool:
    """Whether this interpreter is NOT *root*'s own environment.

    The shim falls back to the main checkout's venv, or the one recorded at install, only when *root* has no venv
    that imports dev_lab. Its own is the one :func:`dev_lab.dev.venvpointer.current` names: a legacy ``.venv``
    directory the pointer passed over is not.
    """
    return Path(sys.prefix).resolve() != venvpointer.current(root).resolve()
