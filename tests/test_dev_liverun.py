"""``dev_lab.dev.liverun`` -- a checkout whose run is live refuses edits, merges and re-syncs; an idle one does not.

TWO KINDS OF CONTROL. The judgment (which process is a run of which tree, what is the tree) is driven over a
PLANTED census, both directions, at full speed. Then the whole chain is driven for real once: a real venv in
a throwaway checkout, a real sleeper executing from it, the real census, the real JS engine and the real
Edit hook -- refusing while the sleeper lives and naming its pid, silent for an idle checkout.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from lab_commons.census import Process, processes
from lab_commons.proc import kill_process_tree

from dev_lab.dev import agenthooks, dep, liverun, processkinds, worktreeplace
from dev_lab.dev.disclosure import problems
from dev_lab.dev.hook_adoption import HookAdoption, render
from dev_lab.dev.hooks import DENY_RULES, denies, rules_by_id
from dev_lab.dev.jsrun import node_path

#: The real owner door, kept before the autouse fixture plants a stand-in.
_TELL_OWNER = liverun.tell_owner
_SCRIPTS = 'Scripts' if os.name == 'nt' else 'bin'
_PYTHON = 'python.exe' if os.name == 'nt' else 'python'


def _checkout(path: Path) -> Path:
    (path / '.git').mkdir(parents=True)
    return path


def _proc(
    pid: int, exe: Path | str, *, ppid: int = 1, age: float | None = 600.0, cmd: str = '', cwd: Path | str | None = None
) -> Process:
    """A process; by default a sweep, whose cwd is the checkout its venv interpreter lives in."""
    where = str(Path(exe).parents[2]) if cwd is None and exe else str(cwd or '')
    return Process(pid, ppid, str(exe), cmd or f'{exe} -m app case sweep cases/x', age, where)


@pytest.fixture(autouse=True)
def _no_owner_is_told(monkeypatch: pytest.MonkeyPatch) -> None:
    """A planted pid may be a real process of this box: no test reads its environment or writes its inbox."""
    monkeypatch.setattr(liverun, 'tell_owner', lambda _root, one: f'Owner: planted for pid {one.pid}.')


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = _checkout(tmp_path / 'repo')
    _checkout(root / '.claude' / 'worktrees' / 'lane')
    return root


def _own_words(text: str, root: Path) -> str:
    """*text* with *root* spelled as a short stand-in: the budget judges the message, not where the test's tree sits.

    The tree is a caller's data, and pytest's system-temp dir (D104) can be far deeper than a
    worktree a refusal names in practice.
    """
    return text.replace(root.as_posix(), 'C:/repo').replace(str(root), 'C:/repo')


def _venv_python(root: Path) -> Path:
    return root / '.venv' / _SCRIPTS / _PYTHON


# ----------------------------------------------------------------------------------------- which process is a run


def test_a_sweep_reading_the_tree_locks_the_tree_and_its_venv(tree: Path) -> None:
    """PLANTED: the measured v3 shape -- venv interpreter, cwd in the tree (`-m` puts the cwd on sys.path)."""
    run = _proc(4242, _venv_python(tree))
    assert liverun.live_runs(tree, census=lambda: [run], me=1) == (run,)
    assert liverun.executing_from(tree / '.venv', census=lambda: [run], me=1) == (run,)


def test_a_serve_in_its_own_work_root_locks_the_venv_and_not_the_tree(tree: Path) -> None:
    """PLANTED: a forge serve executes from the venv and works in its own root, so the tree stays editable."""
    serve = _proc(5151, _venv_python(tree), cwd=tree / '.claude' / 'worktrees', cmd='python -m dev_lab.dev.forge serve')
    assert liverun.live_runs(tree, census=lambda: [serve], me=1) == ()
    assert liverun.executing_from(tree / '.venv', census=lambda: [serve], me=1) == (serve,)


def test_an_armed_forgefeed_await_is_not_a_run_of_the_tree_and_a_sweep_beside_it_still_is(tree: Path) -> None:
    """PLANTED (v1 #1509): the armed TASK-HEARS-ITS-FORGE-EVENTS await only reads the forge; a sweep locks."""
    python = _venv_python(tree)
    hearer = _proc(6161, python, cmd=f'{python} -m dev_lab.dev.forgefeed await --task t')
    sweep = _proc(4242, python)
    assert liverun.live_runs(tree, census=lambda: [hearer], me=1) == ()
    assert liverun.live_runs(tree, census=lambda: [hearer, sweep], me=1) == (sweep,)


def test_a_log_tail_in_the_tree_is_not_a_reader_and_a_script_it_names_is(tree: Path) -> None:
    """Measured: day-old `tail -F output/...` processes sit with cwd in the checkout; they read only output/."""
    (tree / 'scratch').mkdir()
    (tree / 'scratch' / 'v3_long_run.copy.sh').write_text('', encoding='utf-8')
    tail = _proc(61, '/usr/bin/tail', cwd=tree, cmd=f'tail -n 0 -F {(tree / "output" / "x.log").as_posix()}')
    chain = _proc(62, '/usr/bin/bash', cwd=tree, cmd='bash scratch/v3_long_run.copy.sh')
    assert liverun.live_runs(tree, census=lambda: [tail, chain], me=1) == (chain,)


def test_an_outside_interpreter_running_an_outside_module_in_the_tree_is_not_a_run(tree: Path, tmp_path: Path) -> None:
    """MEASURED 2026-11-07: a session launcher whose cwd was the checkout refused every ``git worktree add``.

    It is a uv-managed interpreter running ``-m ai_lab.session`` with a ``--settings <file in the tree>`` flag. Its
    module resolves from its own interpreter, not the cwd, and a flag's value is configuration it reads, not code it
    executes. PLANTED CONTROL: the tree's venv running pytest there, an outside interpreter whose ``-m`` module
    lives in the cwd, and a script operand in the tree are all still runs.
    """
    (tree / 'app').mkdir()
    (tree / 'app' / '__init__.py').write_text('', encoding='utf-8')
    (tree / 'scratch').mkdir()
    (tree / 'scratch' / 'chain.sh').write_text('', encoding='utf-8')
    uv = tmp_path / 'uv' / 'python' / _PYTHON
    launchers = [
        _proc(
            57512 + n,
            uv,
            cwd=tree,
            cmd=f'"{uv}"  -m ai_lab.session claude --dangerously-load-development-channels server:session-bridge '
            f'--settings {settings}',
        )
        for n, settings in enumerate([tree / '.claude' / 'automode.json', tree / 'scratch' / 'chain.sh'])
    ]
    pytest_run = _proc(71, _venv_python(tree), cwd=tree, cmd=f'"{_venv_python(tree)}" -m pytest')
    cwd_run = _proc(72, uv, cwd=tree, cmd=f'"{uv}" -m app case sweep')
    script_run = _proc(73, '/usr/bin/bash', cwd=tmp_path, cmd=f'bash {(tree / "scratch" / "chain.sh").as_posix()}')
    runs = [pytest_run, cwd_run, script_run]
    assert liverun.live_runs(tree, census=lambda: launchers, me=1) == ()
    assert liverun.live_runs(tree, census=lambda: [*launchers, *runs], me=1) == tuple(runs)


def test_a_process_of_a_nested_worktree_or_of_no_checkout_is_not_the_mains_run(tree: Path, tmp_path: Path) -> None:
    lane = _proc(11, _venv_python(tree / '.claude' / 'worktrees' / 'lane'))
    elsewhere = _proc(12, tmp_path / 'other' / _PYTHON, cwd=tmp_path / 'other')
    unreadable = _proc(13, '', cwd='')
    census = [lane, elsewhere, unreadable]
    assert liverun.live_runs(tree, census=lambda: census, me=1) == ()
    assert liverun.live_runs(tree / '.claude' / 'worktrees' / 'lane', census=lambda: census, me=1) == (lane,)


def test_a_hook_young_process_is_not_a_run_and_an_old_one_is(tree: Path) -> None:
    """The floor: concurrent hooks start through the same interpreter and live for under a second."""
    young = _proc(21, _venv_python(tree), age=liverun.RUN_FLOOR_S / 2)
    old = _proc(22, _venv_python(tree), age=liverun.RUN_FLOOR_S * 2)
    assert liverun.live_runs(tree, census=lambda: [young, old], me=1) == (old,)


def test_a_git_hook_and_its_children_are_not_runs(tree: Path) -> None:
    """MEASURED 2026-11-16: another session's commit hook, a python older than the floor, refused a merge here.

    A process that git started is a hook of a git command, which ends with it. PLANTED CONTROL: the same
    interpreter started by a shell rather than git is a run.
    """
    python = _venv_python(tree)
    git = _proc(70, '/usr/bin/git', cmd='git commit -m x', cwd=tree)
    hook_shell = _proc(71, '/usr/bin/sh', ppid=70, cmd='sh .git/hooks/pre-commit', cwd=tree)
    hook = _proc(72, python, ppid=71, cmd=f'{python} -m dev_lab.dev.githooks pre-commit')
    shell = _proc(80, '/usr/bin/bash', cmd='bash', cwd=tree)
    run = _proc(81, python, ppid=80)
    census = [git, hook_shell, hook, shell, run]
    assert liverun.live_runs(tree, census=lambda: census, me=1) == (run,)


def test_the_asker_and_its_own_in_tree_family_are_not_runs(tree: Path) -> None:
    """The hook's launcher, a test's pytest workers: kin of an in-tree ancestor of the asker."""
    python = _venv_python(tree)
    launcher = _proc(30, python, ppid=2)
    me = _proc(31, '/usr/bin/python3', ppid=30, cwd=tree)
    worker = _proc(32, python, ppid=30)
    stranger = _proc(40, python, ppid=2)
    census = [launcher, me, worker, stranger]
    assert liverun.live_runs(tree, census=lambda: census, me=31) == (stranger,)


def _spawn_worker(pid: int, parent: int, tree: Path) -> Process:
    """A multiprocessing spawn child, as Windows launches it: `spawn_main(parent_pid=...)`, cwd inherited."""
    cmd = (
        '"python.exe" "-c" "from multiprocessing.spawn import spawn_main; '
        f'spawn_main(parent_pid={parent}, pipe_handle=1088)" "--multiprocessing-fork"'
    )
    return _proc(pid, _venv_python(tree), ppid=parent, cmd=cmd, cwd=tree, age=86_400.0)


def test_a_spawn_worker_whose_parent_is_gone_is_an_orphan_not_a_run(tree: Path) -> None:
    """MEASURED 2026-10-24 in a consumer-a worktree: two day-old spawn workers of a dead pid refused every mutation.

    A multiprocessing child serves its parent through a pipe; with the parent gone it can never advance, so it
    holds the tree's cwd and nothing else. PLANTED CONTROL: the same worker whose parent is alive is a run.
    """
    orphan = _spawn_worker(50, 45_560, tree)
    assert liverun.live_runs(tree, census=lambda: [orphan], me=1) == ()
    parent = _proc(60, _venv_python(tree))
    child = _spawn_worker(61, 60, tree)
    assert liverun.live_runs(tree, census=lambda: [parent, child], me=1) == (parent, child)


def test_a_shell_script_or_a_git_read_that_names_the_tree_is_not_a_run_of_it(tree: Path, tmp_path: Path) -> None:
    """MEASURED 2026-11-17: a wait loop in another session locked the tree it waited on -- a deadlock.

    ``timeout 580 bash -c "until [ $(git -C <tree> rev-parse HEAD) != <sha> ]; ..."`` ran from another folder and
    executed nothing of the tree, yet its command line named the tree's path, so the agent working there could
    never move the HEAD the loop waited for. A shell's ``-c`` script is TEXT: every command it starts is a process
    of its own, judged by what IT executes. And git executes no code of the tree (its hooks were never runs).
    The wrapper shape is the Bash tool's own ``bash -c -l "eval '...'"``, whose escaped inner quotes split the
    script into words. PLANTED CONTROL: the tree's venv running pytest there, a script operand in the tree, and
    the same ``bash -c`` whose CHILD is that pytest are all still runs.
    """
    (tree / 'scratch').mkdir()
    (tree / 'scratch' / 'chain.sh').write_text('', encoding='utf-8')
    elsewhere = tmp_path / 'session'
    elsewhere.mkdir()
    loop = f'until [ $(git -C {tree.as_posix()} rev-parse HEAD) != abc123 ]; do sleep 20; done'
    readers = [
        _proc(81, '/usr/bin/timeout', cwd=elsewhere, cmd=f'timeout 580 bash -c "{loop}"'),
        _proc(82, '/usr/bin/bash', cwd=elsewhere, cmd=f'bash -c "{loop}"'),
        _proc(83, '/usr/bin/bash', cwd=elsewhere, cmd=f'"bash.exe" -c -l "eval \'timeout 580 bash -c \\"{loop}\\"\'"'),
        _proc(84, '/usr/bin/git', ppid=82, cwd=elsewhere, cmd=f'git -C {tree.as_posix()} log -1 --format=%H'),
    ]
    assert liverun.live_runs(tree, census=lambda: readers, me=1) == ()
    wrapper = _proc(90, '/usr/bin/bash', cwd=elsewhere, cmd=f'bash -c "cd {tree.as_posix()} && python -m pytest"')
    pytest_run = _proc(91, _venv_python(tree), ppid=90, cwd=tree, cmd=f'"{_venv_python(tree)}" -m pytest')
    script_run = _proc(92, '/usr/bin/bash', cwd=elsewhere, cmd=f'bash {(tree / "scratch" / "chain.sh").as_posix()}')
    assert liverun.live_runs(tree, census=lambda: [*readers, wrapper, pytest_run, script_run], me=1) == (
        pytest_run,
        script_run,
    )


# ----------------------------------------------------------------------------------------------- what is the tree


def test_the_tree_is_the_checkout_minus_its_outputs_and_agent_state(tree: Path) -> None:
    assert liverun.in_tree(tree / 'src' / 'a.py', tree)
    assert liverun.in_tree(tree / 'pyproject.toml', tree)
    assert not liverun.in_tree(tree / 'output' / 'logs' / 'run.log', tree), 'a run writes its own logs there'
    assert not liverun.in_tree(tree / '.claude' / 'memory' / 'note.md', tree)
    assert not liverun.in_tree(tree / '.claude' / 'worktrees' / 'lane' / 'src' / 'a.py', tree), 'another checkout'


# ----------------------------------------------------------------------------------------------- the Edit hook


def _edit(path: Path, tool: str = 'Edit') -> io.StringIO:
    key = 'notebook_path' if tool == 'NotebookEdit' else 'file_path'
    return io.StringIO(json.dumps({'tool_name': tool, 'tool_input': {key: str(path)}, 'cwd': str(path.parent)}))


@pytest.mark.parametrize('tool', ['Edit', 'Write', 'MultiEdit', 'NotebookEdit'])
def test_the_hook_denies_an_edit_of_a_tree_with_a_live_run_and_names_it(
    tree: Path, tool: str, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _proc(4242, _venv_python(tree), cmd='python.exe -m app deck run cases/x')
    assert liverun.main(['hook'], stdin=_edit(tree / 'src' / 'a.py', tool), census=lambda: [run]) == 0
    decision = json.loads(capsys.readouterr().out)['hookSpecificOutput']
    assert decision['permissionDecision'] == 'deny'
    reason = decision['permissionDecisionReason']
    assert reason.startswith('TREE-HAS-A-LIVE-RUN:')
    assert 'pid 4242 (python -m app deck run cases/x)' in reason
    assert 'Owner: planted for pid 4242.' in reason
    assert 'another worktree' in reason


@pytest.mark.parametrize('target', ['output/logs/run.log', '.claude/memory/note.md'])
def test_the_hook_allows_writes_outside_the_tree_while_a_run_is_live(
    tree: Path, target: str, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _proc(4242, _venv_python(tree))
    assert liverun.main(['hook'], stdin=_edit(tree / target), census=lambda: [run]) == 0
    assert capsys.readouterr().out == ''


def test_the_hook_allows_an_edit_of_an_idle_tree(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert liverun.main(['hook'], stdin=_edit(tree / 'src' / 'a.py'), census=list) == 0
    assert capsys.readouterr().out == ''


def test_the_hook_ignores_an_unreadable_payload_and_other_tools(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run = _proc(4242, _venv_python(tree))
    assert liverun.main(['hook'], stdin=io.StringIO('not json'), census=lambda: [run]) == 0
    read = json.dumps({'tool_name': 'Read', 'tool_input': {'file_path': str(tree / 'src' / 'a.py')}})
    assert liverun.main(['hook'], stdin=io.StringIO(read), census=lambda: [run]) == 0
    assert capsys.readouterr().out == ''


def test_the_tree_mode_exits_one_naming_the_run_and_zero_when_idle(
    tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _proc(4242, _venv_python(tree))
    assert liverun.main(['--tree', str(tree / 'src')], census=lambda: [run]) == 1
    assert 'pid 4242' in capsys.readouterr().out
    assert liverun.main(['--tree', str(tree)], census=list) == 0


# --------------------------------------------------------------------------------------------- the deny row


def test_the_row_binds_only_while_a_run_is_live() -> None:
    """The registry's own text half: refused live, free idle; a read-only near-miss is free either way."""
    rule = rules_by_id(DENY_RULES)[liverun.RULE_ID]
    for command in rule.refuses:
        assert denies((rule,), command, live=True) == rule.id, command
        assert denies((rule,), command) is None, command
    for command in rule.permits:
        assert denies((rule,), command, live=True) is None, command


# --------------------------------------------------------------------------------- dep refuses a venv in use


def test_dep_refuses_an_environment_a_live_process_executes_from(tmp_path: Path) -> None:
    prefix = tmp_path / 'env'
    user = _proc(5151, prefix / _SCRIPTS / _PYTHON, cmd='python -m app deck run cases/x')
    ran: list[object] = []
    port = dep.Port(name='repo', anchor_paths=lambda: (), key=lambda: 'k')
    with pytest.raises(dep.HeldEnvironmentError, match=r'pid 5151 \(python -m app deck run'):
        dep._change(
            ['uv', 'sync'], port=port, prefix=str(prefix), python=None, run=ran.append, dry_run=False,
            census=lambda: [user],
        )  # fmt: skip
    assert ran == [], 'the mutation ran under a live process'


def test_dep_mutates_an_environment_nothing_executes_from(tmp_path: Path) -> None:
    prefix = tmp_path / 'env'
    elsewhere = _proc(5151, tmp_path / 'other' / _SCRIPTS / _PYTHON)
    seen: list[list[str]] = []

    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, '', '')

    port = dep.Port(name='repo', anchor_paths=lambda: (), key=lambda: 'k')
    report = dep._change(
        ['uv', 'sync'], port=port, prefix=str(prefix), python=None, run=run, dry_run=False, census=lambda: [elsewhere]
    )
    assert report.returncode == 0
    assert seen == [['uv', 'sync']]


def test_dep_retries_a_transient_resolve_through_the_network_door(tmp_path: Path) -> None:
    """INCIDENT (1): `uv sync` failed once on forge auth and was not retried; through netverb it recovers."""
    answers = [
        subprocess.CompletedProcess([], 1, '', 'remote: Failed to authenticate user\n'),
        subprocess.CompletedProcess([], 0, '', ''),
    ]  # fmt: skip
    calls: list[list[str]] = []

    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return answers[len(calls) - 1]

    port = dep.Port(name='repo', anchor_paths=lambda: (), key=lambda: 'k')
    report = dep._change(
        ['uv', 'sync', '--frozen'], port=port, prefix=str(tmp_path / 'env'), python=None, run=run, dry_run=False,
        census=list,
    )  # fmt: skip
    assert report.returncode == 0
    assert len(calls) == 2, 'the transient was not retried'


# ------------------------------------------------------------------------------------------- the real chain


@pytest.fixture(scope='module')
def live_tree(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Path, int]]:
    """A throwaway checkout with a REAL venv and a REAL sleeper executing from it, old enough to be a run."""
    root = _checkout(tmp_path_factory.mktemp('live') / 'repo')
    subprocess.run([sys.executable, '-m', 'venv', '--without-pip', str(root / '.venv')], check=True, timeout=300)
    # past any wall of this module: at 300 s it had ended before the last tests on a slow Windows runner asked for it
    sleeper = subprocess.Popen([str(_venv_python(root)), '-c', 'import time; time.sleep(7200)'], cwd=root)
    try:
        deadline = time.monotonic() + 60
        while not liverun.live_runs(root) and time.monotonic() < deadline:
            time.sleep(0.5)
        yield root, sleeper.pid
    finally:
        kill_process_tree(sleeper.pid)
        sleeper.wait(timeout=30)


def test_the_real_census_sees_a_real_run_and_the_hook_names_its_pid(live_tree: tuple[Path, int]) -> None:
    root, pid = live_tree
    runs = liverun.live_runs(root, census=processes)
    assert pid in {one.pid for one in runs}
    out = io.StringIO()
    sys_stdout, sys.stdout = sys.stdout, out
    try:
        liverun.main(['hook'], stdin=_edit(root / 'src' / 'a.py'))
    finally:
        sys.stdout = sys_stdout
    assert f'pid {pid}' in json.loads(out.getvalue())['hookSpecificOutput']['permissionDecisionReason']


def _junction(link: Path, target: Path) -> None:
    if os.name == 'nt':
        shell = os.environ.get('COMSPEC', 'cmd.exe')
        subprocess.run([shell, '/c', 'mklink', '/J', str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


def test_the_real_engine_refuses_a_merge_into_a_live_tree_and_allows_an_idle_one(
    live_tree: tuple[Path, int], tmp_path: Path
) -> None:
    """PLANTED BOTH WAYS through the locked Node: the same `git -C <tree> merge` is refused live and free idle."""
    root, pid = live_tree
    session = _checkout(tmp_path / 'session')
    _junction(session / '.venv', Path(sys.prefix))
    hooks = session / '.claude' / 'hooks'
    hooks.mkdir(parents=True)
    rules = hooks / 'deny-rules.json'
    rules.write_text(render(HookAdoption(app_name='s', declared_absent=frozenset(_NEEDING))), encoding='utf-8')
    idle = _checkout(tmp_path / 'idle')
    live = agenthooks.decide(f'git -C {root.as_posix()} merge origin/integrate/main', rules, cwd=session)
    assert live is not None
    assert live.startswith('TREE-HAS-A-LIVE-RUN:'), live
    assert f'pid {pid}' in live
    assert agenthooks.decide(f'git -C {idle.as_posix()} merge origin/integrate/main', rules, cwd=session) is None
    assert agenthooks.decide(f'git -C {root.as_posix()} status', rules, cwd=session) is None


#: Every row needing a repo artifact, declared absent so the planted adoption renders without remedies.
_NEEDING = {rule.id for rule in DENY_RULES if rule.needs is not None}


def _session_whose_interpreter_cannot_answer(root: Path) -> Path:
    """A session checkout whose ``.venv`` python is NOT Python (a copy of the locked Node): every probe crashes."""
    session = _checkout(root)
    node = node_path()
    python = session / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    python.parent.mkdir(parents=True)
    try:
        os.link(node, python)
    except OSError:
        shutil.copy2(node, python)
    hooks = session / '.claude' / 'hooks'
    hooks.mkdir(parents=True)
    (hooks / 'deny-rules.json').write_text(
        render(HookAdoption(app_name='s', declared_absent=frozenset(_NEEDING))), encoding='utf-8'
    )
    return session


@pytest.mark.parametrize(
    'spelling',
    [
        'git -C {tree} merge origin/integrate/main',
        'git -c core.autocrlf=false -C {tree} merge origin/integrate/main',
        'uv --directory {tree} sync',
        'uv --project={tree} run pytest',
    ],
)
def test_a_live_run_probe_that_cannot_answer_refuses_and_names_the_target(tmp_path: Path, spelling: str) -> None:
    """The harm is irreversible, so a crashed probe is not "no live run"; the target is the tree the call names."""
    session = _session_whose_interpreter_cannot_answer(tmp_path / 'session')
    tree = _checkout(tmp_path / 'tree')
    rules = session / '.claude' / 'hooks' / 'deny-rules.json'
    said = agenthooks.decide(spelling.format(tree=tree.as_posix()), rules, cwd=session)
    assert said is not None
    assert said.startswith('TREE-HAS-A-LIVE-RUN: could not confirm'), said
    assert str(tree) in said or tree.as_posix() in said


@pytest.mark.parametrize(
    'spelling',
    [
        'git -C {other} status && git -C {tree} merge origin/integrate/main',
        'cd {tree} && git merge origin/integrate/main && cd {other}',
        'git -C {other} log -1; cd {tree} && uv sync',
        'python -m dev_lab.dev.dep --lock-upgrade {tree}',
        # 2026-12-06: a worktree's own sync was judged against the session cwd, where another seat's watcher sat.
        'python -m dev_lab.dev.dep --root {tree} --sync',
        'python -m dev_lab.dev.dep --sync --root={tree}',
        # 2026-11-17: a wrapper hid the mutating command, and a `cd` inside `bash -c` was never followed.
        'timeout 50m python -m dev_lab.dev.dep --lock-upgrade {tree}',
        "timeout 50m bash -c 'cd {tree} && git merge origin/integrate/main'",
        'cd {other} && bash -c "git -C {other} status; cd {tree} && uv sync"',
    ],
)
def test_the_live_run_target_is_the_tree_the_matching_segment_acts_in(tmp_path: Path, spelling: str) -> None:
    """INCIDENT: the target was the first dir ANY segment named (or the last `cd`), not the mutating one's."""
    session = _session_whose_interpreter_cannot_answer(tmp_path / 'session')
    tree, other = _checkout(tmp_path / 'tree'), _checkout(tmp_path / 'other')
    rules = session / '.claude' / 'hooks' / 'deny-rules.json'
    said = agenthooks.decide(spelling.format(tree=tree.as_posix(), other=other.as_posix()), rules, cwd=session)
    assert said is not None
    assert said.startswith('TREE-HAS-A-LIVE-RUN: could not confirm'), said
    assert str(tree) in said or tree.as_posix() in said, said


@pytest.mark.parametrize(
    'spelling',
    [
        'git -C {tree} merge --ff-only origin/main',
        'git -C "{tree}" merge --ff-only origin/main 2>&1 | tail -3',
        'git -C {tree} fetch origin && git -C {tree} merge --ff-only origin/main',
        'cd {tree}; git merge --ff-only origin/main',
        'for r in {tree} {other}; do git -C "$r" merge --ff-only origin/main; done',
        'for r in {tree}; do git -C $r merge --ff-only origin/main || exit 1; done',
        'for r in {tree}; do\n  git -C "${{r}}" merge --ff-only origin/main\ndone',
        'for r in {tree}; do cd "$r" && git merge --ff-only origin/main; done',
        'python -m dev_lab.dev.netverb --cwd {tree} -- git pull --ff-only',
    ],
)
def test_the_live_run_target_is_never_the_session_cwd_when_the_command_names_another_tree(
    tmp_path: Path, spelling: str
) -> None:
    """The judged tree is the one the command names -- ``git -C``, ``cd X``, a ``for`` loop's words, ``--cwd``.

    MEASURED 2026-11-25: a loop merging sibling repos was refused for the SESSION cwd's live run, although the
    command touched only the sibling trees.
    """
    session = _session_whose_interpreter_cannot_answer(tmp_path / 'session')
    tree, other = _checkout(tmp_path / 'tree'), _checkout(tmp_path / 'other')
    rules = session / '.claude' / 'hooks' / 'deny-rules.json'
    said = agenthooks.decide(spelling.format(tree=tree.as_posix(), other=other.as_posix()), rules, cwd=session)
    assert said is not None
    assert said.startswith('TREE-HAS-A-LIVE-RUN: could not confirm'), said
    assert str(tree) in said or tree.as_posix() in said, said
    assert f'{session} (' not in said, said
    assert f'{session.as_posix()} (' not in said, said


def test_a_session_venv_without_the_kit_is_no_refusal(tmp_path: Path) -> None:
    """A checkout mid-adoption has a real interpreter that cannot import dev_lab: nobody to ask, not a crash."""
    session = _session_whose_interpreter_cannot_answer(tmp_path / 'session')
    python = session / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    shutil.rmtree(session / '.venv')
    subprocess.run([sys.executable, '-m', 'venv', '--without-pip', str(session / '.venv')], check=True, timeout=120)
    assert python.exists()
    tree = _checkout(tmp_path / 'tree')
    rules = session / '.claude' / 'hooks' / 'deny-rules.json'
    assert agenthooks.decide(f'git -C {tree.as_posix()} merge origin/integrate/main', rules, cwd=session) is None


@pytest.mark.parametrize(
    ('probe', 'refused'),
    [
        ('raise SystemExit(1)', False),
        ('raise MemoryError', False),
        ('print("TREE-HAS-A-LIVE-RUN: planted"); raise SystemExit(1)', True),
    ],
)
def test_a_probe_the_box_starved_refuses_nothing(tmp_path: Path, probe: str, *, refused: bool) -> None:
    """2027-01-01: on a box out of memory the probe died without a word, and an ordinary merge was refused (D286).

    PLANTED CONTROL: the same probe that answers with a run refuses.
    """
    session = _session_whose_interpreter_cannot_answer(tmp_path / 'session')
    shutil.rmtree(session / '.venv')
    subprocess.run([sys.executable, '-m', 'venv', '--without-pip', str(session / '.venv')], check=True, timeout=120)
    (site,) = [one for one in (session / '.venv').rglob('site-packages') if one.parent.name != 'lib64']
    (site / 'dev_lab' / 'dev').mkdir(parents=True)
    (site / 'dev_lab' / 'dev' / 'liverun.py').write_text(f'{probe}\n', encoding='utf-8')
    tree = _checkout(tmp_path / 'tree')
    rules = session / '.claude' / 'hooks' / 'deny-rules.json'
    said = agenthooks.decide(f'git -C {tree.as_posix()} merge origin/integrate/main', rules, cwd=session)
    assert said == ('TREE-HAS-A-LIVE-RUN: planted' if refused else None)


def test_a_command_the_row_does_not_match_never_asks_the_probe(tmp_path: Path) -> None:
    """PLANTED CONTROL for the test above: the same broken probe, a read-only command, nothing refused."""
    session = _session_whose_interpreter_cannot_answer(tmp_path / 'session')
    tree = _checkout(tmp_path / 'tree')
    rules = session / '.claude' / 'hooks' / 'deny-rules.json'
    assert agenthooks.decide(f'git -C {tree.as_posix()} status', rules, cwd=session) is None


def test_a_serve_works_in_a_root_that_is_not_the_tree(tree: Path) -> None:
    """By construction: `forge serve` chdirs to its work root, where its cwd reads no tree."""
    work = worktreeplace.work_root(tree)
    assert work.is_dir()
    assert not liverun.in_tree(work, tree)
    serve = _proc(7, _venv_python(tree), cwd=work, cmd='python -m dev_lab.dev.forge serve')
    assert not liverun.reads_tree(serve, tree)


def test_an_argument_whose_stat_raises_is_no_path_and_the_census_survives(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MEASURED 2026-10-21: an argument naming a busy named pipe made ``Path.exists`` raise WinError 231."""
    pipe = 'C:/pipe/busy'
    real = Path.exists

    def exists(self: Path, *args: object, **kwargs: object) -> bool:
        if self.as_posix() == pipe:
            raise OSError(231, 'All pipe instances are busy')
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, 'exists', exists)
    reader = _proc(9, 'C:/bin/node.exe', cmd=f'node.exe {pipe} {tree / "src"}', cwd='C:/')
    (tree / 'src').mkdir()
    assert liverun.live_runs(tree, census=lambda: (reader,), me=1) == (reader,)


# ------------------------------------------------------------------------------------- the refusal's text


def test_the_refusal_fits_the_budget_names_the_pid_and_its_command_line_cut_short(tree: Path) -> None:

    long_cmd = 'python.exe -m app deck run cases/x ' + '--flag value ' * 40
    text = liverun.refusal(tree, [_proc(4242, _venv_python(tree), cmd=long_cmd)])
    assert problems(_own_words(text, tree), 'refusal') == []
    assert 'pid 4242 (python -m app deck run cases/x --flag value' in text
    assert long_cmd not in text
    assert 'its owner stops it:' in text
    assert 'dev_lab.dev.stoprun --pid 4242' in text


def test_the_owner_session_is_named_and_told_through_its_inbox(tree: Path) -> None:
    """2026-12-06: another seat's watcher blocked a sync, and the refusal named neither its owner nor told it."""
    watcher = _proc(4242, 'C:/py/python.exe', cmd='python.exe watch.py --poll 60', cwd=tree)
    told: list[tuple[str, str]] = []
    env = {'CLAUDE_CODE_SESSION_ID': '0d5a3f9e-1111-2222-3333-444455556666'}
    line = _TELL_OWNER(tree, watcher, environ=lambda _pid: env, deliver=lambda s, t: told.append((s, t)))
    assert told, told
    assert told[0][0] == env['CLAUDE_CODE_SESSION_ID'], told
    assert 'pid 4242' in told[0][1]
    assert 'stoprun --pid 4242' in told[0][1]
    assert env['CLAUDE_CODE_SESSION_ID'] in line
    assert 'told' in line
    assert 'outside the checkout' in line
    text = liverun.refusal(tree, [watcher], line)
    assert problems(_own_words(text, tree), 'refusal') == []
    assert 'watch.py --poll 60' in text
    assert line in text


def test_an_owner_no_environment_names_is_said_plainly_and_told_nothing(tree: Path) -> None:
    watcher = _proc(4242, 'C:/py/python.exe', cmd='python.exe watch.py', cwd=tree)
    told: list[tuple[str, str]] = []
    line = _TELL_OWNER(tree, watcher, environ=lambda _pid: None, deliver=lambda s, t: told.append((s, t)))
    assert told == []
    assert 'Owner: unknown' in line
    assert 'no channel can tell it' in line


def test_a_claude_session_holder_is_a_session_and_is_never_offered_to_stop(tree: Path) -> None:

    session = _proc(46928, 'C:/py/python.exe', cmd='python.exe -m ai_lab.session claude --settings x.json', cwd=tree)
    text = liverun.refusal(tree, [session])
    assert problems(_own_words(text, tree), 'refusal') == []
    assert 'pid 46928 (a Claude session)' in text
    assert 'stoprun' not in text
    assert 'another worktree' in text


def test_an_ssh_holder_names_the_session_close_verb_not_stoprun(tree: Path) -> None:
    """The stoprun door refuses an sshhold holder (no run signature); its working door is ``sshhold close <dest>``.

    PLANTED CONTROL: the ordinary-run test above still names stoprun.
    """
    holder = _proc(5151, _venv_python(tree), cmd='python.exe -m dev_lab.dev._sshholder box --hours 2 --ssh ["ssh"]')
    text = liverun.refusal(tree, [holder])
    assert problems(_own_words(text, tree), 'refusal') == []
    assert 'dev_lab.dev.sshhold close box' in text
    assert 'stoprun' not in text


def test_a_deep_interpreter_is_counted_once_per_line_so_every_door_fits_the_budget(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G-LIVERUN-REMEDY-BUDGET: a deep worktree's interpreter twice on one line ran 416 chars.

    PLANTED: the slot expands to a path outside the tree, so the stand-in does not shorten it.
    """
    deep = Path('/').absolute().as_posix() + 'nested/' * 18 + '.venv/Scripts/python.exe'  # absolute on every OS
    monkeypatch.setattr(sys, 'executable', deep)
    for holder in (
        _proc(4242, _venv_python(tree)),
        _proc(5151, _venv_python(tree), cmd='python.exe -m dev_lab.dev._sshholder box --hours 2 --ssh ["ssh"]'),
    ):
        text = liverun.refusal(tree, [holder])
        assert problems(_own_words(text, tree), 'refusal') == []
        assert all(line.count(deep) <= 1 for line in text.splitlines())
        assert f'{deep} -m dev_lab.dev.reap.' in text


def test_several_holders_are_counted_not_listed(tree: Path) -> None:
    runs = [_proc(pid, _venv_python(tree)) for pid in (11, 12, 13)]
    text = liverun.refusal(tree, runs)
    assert 'pid 11 (' in text
    assert 'and 2 more' in text
    assert len(text.splitlines()) == 3


def test_a_tree_not_yet_created_holds_no_run_even_inside_a_live_checkout(tree: Path) -> None:
    """``git worktree add X && cd X && git switch -c lane``: X does not exist when the hook judges, so no run is in it.

    PLANTED CONTROL: the live checkout X sits inside is refused; the not-yet-created X under it is not.
    """
    run = _proc(4242, _venv_python(tree))
    assert liverun.main(['--tree', str(tree)], census=lambda: [run]) == 1
    assert liverun.main(['--tree', str(tree / '.claude' / 'worktrees' / 'new')], census=lambda: [run]) == 0


def test_the_real_engine_judges_the_target_worktree_not_the_checkout_holding_it(
    live_tree: tuple[Path, int], tmp_path: Path
) -> None:
    """INCIDENT 2026-11-07: TREE-HAS-A-LIVE-RUN fired twenty times on lane commands inside ``.claude/worktrees/``.

    The engine resolved a target that did not exist yet to the nearest ``.git`` above it -- the live main
    checkout -- and judged THAT run. PLANTED CONTROL: the same verb aimed at the live checkout itself is refused.
    """
    root, _pid = live_tree
    session = _checkout(tmp_path / 'session')
    _junction(session / '.venv', Path(sys.prefix))
    hooks = session / '.claude' / 'hooks'
    hooks.mkdir(parents=True)
    rules = hooks / 'deny-rules.json'
    rules.write_text(render(HookAdoption(app_name='s', declared_absent=frozenset(_NEEDING))), encoding='utf-8')
    lane = (root / '.claude' / 'worktrees' / 'fresh').as_posix()
    created = f'git -C {root.as_posix()} worktree add -b lane/fresh {lane} HEAD && cd {lane} && git switch -c lane/x'
    assert agenthooks.decide(created, rules, cwd=session) is None
    assert agenthooks.decide(f'git -C {lane} switch -c lane/y', rules, cwd=session) is None
    refused = agenthooks.decide(f'git -C {root.as_posix()} switch -c lane/z', rules, cwd=session)
    assert refused is not None
    assert refused.startswith('TREE-HAS-A-LIVE-RUN:'), refused


@pytest.mark.parametrize(
    'shape',
    [
        "timeout 50m bash -c 'cd {tree} && git merge origin/integrate/main'",
        'timeout 50m python -m dev_lab.dev.dep --lock-upgrade {tree}',
    ],
)
def test_the_real_engine_judges_the_tree_a_wrapped_command_acts_in_not_the_cwd(
    live_tree: tuple[Path, int], tmp_path: Path, shape: str
) -> None:
    """MEASURED 2026-11-17, twice: the call's cwd held a live run, the command acted in another tree, and was refused.

    ``timeout 50m bash -c 'cd <B> && ...'`` and ``timeout 50m python -m dev_lab.dev.dep --lock-upgrade <C>`` -- the
    bound BACKGROUND-SHELL-IS-BOUNDED requires -- were judged against the cwd: the wrapper hid the mutating
    command from the target resolver, and a ``cd`` inside a ``bash -c`` script was never followed. PLANTED
    CONTROL: the same shape aimed at the live tree from an idle cwd is refused and names the run.
    """
    root, pid = live_tree
    session = _checkout(tmp_path / 'session')
    _junction(session / '.venv', Path(sys.prefix))
    hooks = session / '.claude' / 'hooks'
    hooks.mkdir(parents=True)
    rules = hooks / 'deny-rules.json'
    rules.write_text(render(HookAdoption(app_name='s', declared_absent=frozenset(_NEEDING))), encoding='utf-8')
    idle = _checkout(tmp_path / 'idle')
    assert agenthooks.decide(shape.format(tree=idle.as_posix()), rules, cwd=root) is None
    refused = agenthooks.decide(shape.format(tree=root.as_posix()), rules, cwd=idle)
    assert refused is not None
    assert refused.startswith('TREE-HAS-A-LIVE-RUN:'), refused
    assert f'pid {pid}' in refused


def test_a_removal_never_counts_its_own_launcher_but_still_counts_its_kin(tmp_path: Path) -> None:
    """A removal never counts its own venv launcher (dev-lab#791 wall 1).

    On Windows a venv ``python.exe`` re-spawns the base interpreter with the same arguments, so the asker's PARENT
    runs the very same ``-m dev_lab.dev.worktrees`` line. PLANTED CONTROLS: a parent running anything else, and an
    unrelated process running the same line, still hold the tree.
    """
    tree = _checkout(tmp_path / 'tree')
    exe = tmp_path / 'main' / '.venv' / _SCRIPTS / _PYTHON
    line = f'{exe} -m dev_lab.dev.worktrees --remove x --root {tree}'
    launcher = Process(10, 1, str(exe), line, 5.0, str(tree))
    me = Process(11, 10, str(exe), line, 5.0, str(tree))
    assert liverun.removal_holders(tree, census=lambda: [launcher, me], me=11) == ()
    session = Process(10, 1, str(exe), f'{exe} -m ai_lab.session runtime', 5.0, str(tree))
    assert liverun.removal_holders(tree, census=lambda: [session, me], me=11) == (session,)
    stranger = Process(20, 1, str(exe), line, 5.0, str(tree))
    assert liverun.removal_holders(tree, census=lambda: [launcher, me, stranger], me=11) == (stranger,)


def test_the_real_engine_judges_the_trees_a_command_names_not_the_live_session_cwd(
    live_tree: tuple[Path, int], tmp_path: Path
) -> None:
    """Every tree a mutating segment names is judged, and only those -- never the live session cwd.

    MEASURED 2026-11-25: from a session cwd holding a live run, a loop merging sibling repos was refused for THAT
    run. PLANTED CONTROL: the same loop with the live tree among its words -- second, so only an all-targets judge
    sees it -- is refused and names the run.
    """
    root, pid = live_tree
    session = _checkout(tmp_path / 'session')
    _junction(session / '.venv', Path(sys.prefix))
    hooks = session / '.claude' / 'hooks'
    hooks.mkdir(parents=True)
    rules = hooks / 'deny-rules.json'
    rules.write_text(render(HookAdoption(app_name='s', declared_absent=frozenset(_NEEDING))), encoding='utf-8')
    one, two = _checkout(tmp_path / 'one').as_posix(), _checkout(tmp_path / 'two').as_posix()
    free = (
        f'for r in {one} {two}; do git -C "$r" merge --ff-only origin/main; done',
        f'for r in {one} {two}; do\n  git -C "${{r}}" merge --ff-only origin/main || exit 1\ndone',
        f'git -C {one} merge --ff-only origin/main && git -C {two} merge --ff-only origin/main',
        f'python -m dev_lab.dev.netverb --cwd {one} -- git pull --ff-only',
    )
    for line in free:
        assert agenthooks.decide(line, rules, cwd=root) is None, line
    live = root.as_posix()
    refused = (
        f'for r in {one} {live}; do git -C "$r" merge --ff-only origin/main; done',
        f'git -C {one} merge --ff-only origin/main && git -C {live} merge --ff-only origin/main',
        f'python -m dev_lab.dev.netverb --cwd {live} -- git pull --ff-only',
        f'for r in {one}; do cd {live} && git merge --ff-only origin/main; done',
    )
    for line in refused:
        # a guard that finds no answer in its time lets the command pass (toolchain D286): a slow runner is asked again
        said = next(filter(None, (agenthooks.decide(line, rules, cwd=tmp_path) for _ in range(3))), None)
        assert said is not None, line
        assert said.startswith('TREE-HAS-A-LIVE-RUN:'), said
        assert f'pid {pid}' in said, said


def test_a_tree_spelled_through_an_unset_variable_is_judged_by_the_cwd_and_says_so(
    live_tree: tuple[Path, int], tmp_path: Path
) -> None:
    """The guard cannot resolve ``"$TARGET"``: the cwd is judged, and a refusal names the variable and the door.

    The door is spelling the tree literally. PLANTED CONTROL: from an idle cwd the same line is free.
    """
    root, pid = live_tree
    session = _checkout(tmp_path / 'session')
    _junction(session / '.venv', Path(sys.prefix))
    hooks = session / '.claude' / 'hooks'
    hooks.mkdir(parents=True)
    rules = hooks / 'deny-rules.json'
    rules.write_text(render(HookAdoption(app_name='s', declared_absent=frozenset(_NEEDING))), encoding='utf-8')
    line = 'git -C "$TARGET" merge --ff-only origin/main'
    said = agenthooks.decide(line, rules, cwd=root)
    assert said is not None
    assert said.startswith('TREE-HAS-A-LIVE-RUN: the tree is spelled through a shell variable'), said
    assert 'spell each tree literally' in said, said
    assert f'pid {pid}' in said, said
    assert agenthooks.decide(line, rules, cwd=_checkout(tmp_path / 'idle')) is None


def test_a_bridge_server_holder_names_the_update_door_not_stoprun(tree: Path) -> None:
    """A session-bridge channel server is a stdio child of a session: stopping it cuts the session off its Topic.

    Its door is claude-code-config's ``setup.js --update``, which moves the tree under it. PLANTED CONTROL: a
    bridge server held together with an ordinary run is still offered stoprun for that run.
    """
    (tree / 'claude_plugins' / 'session-bridge').mkdir(parents=True)
    (tree / 'claude_plugins' / 'session-bridge' / 'server.mjs').write_text('', encoding='utf-8')
    server = _proc(7373, 'C:/nodejs/node.exe', cmd=f'node {tree}/claude_plugins/session-bridge/server.mjs', cwd=tree)
    assert liverun.live_runs(tree, census=lambda: (server,), me=1) == (server,)
    text = liverun.refusal(tree, [server])
    assert problems(_own_words(text, tree), 'refusal') == []
    assert 'pid 7373 (the session-bridge server)' in text
    assert f'node {tree.as_posix()}/scripts/setup/setup.js --update' in text
    assert 'stoprun' not in text
    mixed = liverun.refusal(tree, [server, _proc(4242, _venv_python(tree))])
    assert 'dev_lab.dev.stoprun --pid' in mixed
    assert 'setup.js --update' not in mixed


def test_a_viewer_of_a_tree_file_is_no_live_run_but_still_occupies_it(tree: Path) -> None:
    """A ``tail -f`` of a scratch log executes no code of the tree: an edit may proceed, a removal may not.

    Measured 2026-12-02: an orphaned ``tail -n +1 -f <tree>/scratch/.../digest_match.log`` locked a checkout
    against every git and venv verb for a day.
    """
    log = tree / 'scratch' / 'digest.log'
    log.parent.mkdir(parents=True)
    log.write_text('')
    tail = _proc(30, 'D:/Program Files/Git/usr/bin/tail.exe', cmd=f'"tail.exe" -n +1 -f {log.as_posix()}', cwd='C:/')
    assert liverun.live_runs(tree, census=lambda: [tail], me=99) == ()
    assert liverun.occupants(tree, census=lambda: [tail], me=99) == (tail,)


def test_a_holder_is_described_by_its_command_line_truncated() -> None:
    """EVERY-WALL-TEACHES: a pid alone cannot be told apart; its command line says whose run it is."""
    wake = Process(36860, 1, r'C:\Program Files\Git\usr\bin\bash.exe', 'bash scratch/x/wake.sh', 1.0, '')
    assert 'pid 36860 (bash scratch/x/wake.sh)' in processkinds.describe([wake])
    long = Process(7, 1, '/usr/bin/python', '/usr/bin/python -m app ' + 'x' * 300, 1.0, '')
    said = processkinds.describe([long])
    assert 'python -m app' in said
    assert len(said) < 140, 'a long command line is truncated'
