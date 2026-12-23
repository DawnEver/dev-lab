"""THE DEPENDENCY DOOR, driven by planted controls in BOTH directions.

Every refusal here plants its cause and calls the REAL function: a held lock is a port that answers
with a holder, a moved `env_key` is a port whose key function answers differently after the change,
and the anchors retired are real files on disk that this test writes and then asserts are gone.

TWO-SIDED THROUGHOUT, because a door that refuses everything passes a one-sided test: each refusal
is paired with the permitted case that must still pass -- a free lock permits, an unmoved key
retires NOTHING, and a repo that declares no lock at all is permitted with the gap RENDERED rather
than skipped.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

import pytest
from _box_fake import quiet, record
from lab_commons.box import BOX_ENV, GB, Capacity, NotAdmitted, ProcessEnd, Refused, hold, not_admitted
from lab_commons.census import Process
from lab_commons.compute.model import Demand

from dev_lab.dev import _dep_build, heavybox, hoststrength, liverun, nativelane
from dev_lab.dev import dep as dep_module
from dev_lab.dev._dep_pip import Mode, Version, has_pip, pip_argv
from dev_lab.dev.dep import (
    NO_ANCHORS_DECLARED,
    HeldEnvironmentError,
    Port,
    current_env_key,
    mutate,
)
from dev_lab.dev.envseat import SEAT_WALL_S, EnvironmentSeat

_REQS: Final = ('example-package==1.2.3',)


@pytest.fixture(autouse=True)
def isolated_environment_seats(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fake installers contend in a private broker directory, not the suite runner's environment.

    The suite's sibling workers execute from this same venv, so the live-process census is stubbed; the refusal
    keeps its planted control in ``test_a_live_process_executing_from_the_environment_refuses``.
    """
    monkeypatch.setenv('LAB_COMMONS_RESOURCE_DIR', str(tmp_path / 'resources'))
    monkeypatch.setattr(dep_module, 'executing_from', lambda *_a, **_k: ())


class _Run:
    """A stand-in for `subprocess.run` that records its argv and answers a chosen return code."""

    def __init__(self, returncode: int = 0) -> None:
        self.returncode = returncode
        self.stdout = self.stderr = ''
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, argv: list[str], **kwargs: object) -> _Run:
        self.calls.append(tuple(argv))
        return self


def _keys(*values: str) -> Callable[[], str]:
    """A key function that answers *values* in order -- the planted 'the environment moved' control."""
    seen = iter(values)
    last = [values[-1]]

    def key() -> str:
        last[0] = next(seen, last[0])
        return last[0]

    return key


def _anchors(tmp_path: Path, *names: str) -> tuple[Path, ...]:
    paths = tuple(tmp_path / name for name in names)
    for path in paths:
        path.write_text('[VERDICT tree=abc env=def] PASS\n', encoding='utf-8')
    return paths


def test_the_prefix_is_this_interpreters_and_never_a_parsed_path() -> None:
    """Step 1: the environment is MEASURED, so a sibling repo cannot be caught by a scope bug."""
    run = _Run()
    report = mutate(_REQS, port=Port(name='somewhere'), run=run)
    assert report.prefix == sys.prefix


def test_a_run_holding_this_environment_refuses_and_names_the_holder_and_the_remedy() -> None:
    """PLANTED CONTROL, H1: a run holding the TARGET environment's seat stops the mutation, by name."""
    run = _Run()
    with EnvironmentSeat(sys.prefix, 'verify:repo-under-test').held(), pytest.raises(HeldEnvironmentError) as caught:
        mutate(_REQS, port=Port(name='repo-under-test'), run=run)
    message = str(caught.value)
    assert 'verify:repo-under-test' in message
    assert 'env_key' in message
    assert 'Wait for that run to finish and re-issue' in message
    assert run.calls == [], 'the refusal must precede the mutation, or it guarded nothing'


def test_a_run_holding_another_environment_does_not_refuse(tmp_path: Path) -> None:
    """THE OTHER SIDE: a verify in an unrelated repo's environment is no reason to refuse this one."""
    run = _Run()
    with EnvironmentSeat(tmp_path / 'another-repo' / '.venv', 'verify:another-repo').held():
        report = mutate(_REQS, port=Port(name='repo-under-test'), run=run)
    assert len(run.calls) == 1
    assert report.returncode == 0


def test_a_box_claim_is_not_an_environment_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A run's box claim is a machine resource: holding it alone never refuses a dependency change."""
    monkeypatch.setenv(BOX_ENV, str(tmp_path / 'box.sqlite'))
    run = _Run()
    size = Capacity(cpu=2.0, mem_bytes=2 * GB, seats={})
    demand = Demand(cpu=1, mem_gb=0.5)
    with hold(demand, 60, 'verify:a-run-on-this-machine', 0, key='k', capacity=size, read=quiet(size)):
        mutate(_REQS, port=Port(name='repo-under-test'), run=run)
    assert len(run.calls) == 1


def test_a_moved_env_key_retires_every_anchor_that_exists(tmp_path: Path) -> None:
    """PLANTED CONTROL, H2: the key differs across the change, so the verdicts about it are dead."""
    anchors = _anchors(tmp_path, 'gate.verdict', 'heavy.verdict')
    port = Port(
        name='repo-under-test',
        anchor_paths=lambda: anchors,
        key=_keys('before-key', 'after-key'),
    )
    report = mutate(_REQS, port=port, run=_Run())
    assert report.moved is True
    assert set(report.retired) == {str(path) for path in anchors}
    assert [path.exists() for path in anchors] == [False, False]
    assert 'after-key' in report.render()


def test_an_unmoved_env_key_retires_nothing(tmp_path: Path) -> None:
    """THE OTHER SIDE, and the one that matters: a no-op install must not destroy a live verdict."""
    anchors = _anchors(tmp_path, 'gate.verdict')
    port = Port(name='repo-under-test', anchor_paths=lambda: anchors, key=_keys('same', 'same'))
    report = mutate(_REQS, port=port, run=_Run())
    assert report.moved is False
    assert report.retired == ()
    assert anchors[0].exists()


def test_an_anchor_that_does_not_exist_is_not_reported_as_retired(tmp_path: Path) -> None:
    port = Port(
        name='repo-under-test',
        anchor_paths=lambda: (tmp_path / 'never-written.verdict',),
        key=_keys('before', 'after'),
    )
    report = mutate(_REQS, port=port, run=_Run())
    assert report.moved is True
    assert report.retired == ()


def test_a_repo_with_no_anchors_declared_renders_the_gap() -> None:
    """A moved key with nowhere to remedy it must SAY so; a silent pass is the vacuous green."""
    port = Port(name='no-anchor-repo', key=_keys('before', 'after'))
    report = mutate(_REQS, port=port, run=_Run())
    assert report.moved is True
    assert NO_ANCHORS_DECLARED in report.render()


def test_a_declared_but_empty_anchor_set_is_not_the_same_as_undeclared() -> None:
    port = Port(name='repo', anchor_paths=tuple, key=_keys('before', 'after'))
    report = mutate(_REQS, port=port, run=_Run())
    assert NO_ANCHORS_DECLARED not in report.render()


def _has_pip_stub(_python: str) -> bool:
    return True


def _no_pip_stub(_python: str) -> bool:
    return False


def test_a_venv_without_pip_installs_through_uv_into_that_same_interpreter() -> None:
    """A uv-created venv has no pip, so `-m pip` cannot install into it; `uv pip --python` can."""
    argv = pip_argv(_REQS, mode=Mode.PINNED, version=Version.REPEATS, python='venv/py', pip=_no_pip_stub, uv='uv')
    assert argv[:5] == ('uv', 'pip', 'install', '--python', 'venv/py'), 'the TARGET is still the measured interpreter'
    assert '--no-index' in argv
    assert '--no-deps' in argv
    assert '--reinstall' in argv, "uv spells pip's --force-reinstall as --reinstall"
    assert '--force-reinstall' not in argv
    assert pip_argv(_REQS, python='venv/py', pip=_has_pip_stub, uv='uv')[:4] == ('venv/py', '-m', 'pip', 'install')


def test_no_pip_and_no_uv_keeps_the_pip_spelling_so_the_failure_is_loud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('PATH', '')
    assert pip_argv(_REQS, python='venv/py', pip=_no_pip_stub)[:3] == ('venv/py', '-m', 'pip')


def test_the_pip_probe_answers_for_a_real_interpreter() -> None:
    """The invoking interpreter is answered in-process; a path that is no interpreter has no pip."""
    assert has_pip(sys.executable) == (importlib.util.find_spec('pip') is not None)
    assert has_pip('definitely-not-a-python-binary') is False


def test_resolution_is_the_default_and_pinned_is_the_narrow_mode() -> None:
    resolving = pip_argv(_REQS, mode=Mode.RESOLVE, python='py', pip=_has_pip_stub)
    pinned = pip_argv(_REQS, mode=Mode.PINNED, python='py', pip=_has_pip_stub)
    assert '--no-index' not in resolving, 'a dependency change that cannot resolve is not a dependency change'
    assert '--no-deps' not in resolving
    assert '--no-index' in pinned
    assert '--no-deps' in pinned
    assert resolving[:4] == ('py', '-m', 'pip', 'install')


def test_a_repeating_version_forces_a_reinstall_and_an_identifying_one_never_does() -> None:
    """THE RATCHET, both sides.

    Measured against pip 26.2.1's resolver: a local wheel already installed at the same version is SKIPPED with exit
    code 0 unless `--force-reinstall` is given --
    so a self-build needs the flag. Every other install must NOT get it: forcing a published
    dependency reinstalls bytes that are already correct, on every call.
    """
    repeats = pip_argv(_REQS, mode=Mode.PINNED, version=Version.REPEATS, python='py', pip=_has_pip_stub)
    assert '--force-reinstall' in repeats
    for mode in Mode:
        identifies = pip_argv(_REQS, mode=mode, version=Version.IDENTIFIES, python='py', pip=_has_pip_stub)
        assert '--force-reinstall' not in identifies, f'{mode} forced a reinstall nobody asked for'
        assert pip_argv(_REQS, mode=mode, python='py', pip=_has_pip_stub) == identifies, (
            'IDENTIFIES must be the default'
        )
    assert len(list(Mode)) == 2, 'the floor: this scan must cover every mode there is'


def test_the_argv_the_report_declares_is_the_argv_the_child_was_given() -> None:
    """THE DECLARATION. `Report.argv` is the only thing a reader sees, so it must BE the command.

    This is the defect that produced `Version`: a caller needing a flag the door would not emit
    composed it into the injected `run`, and the report then named a command pip never got. The
    door answers the fact instead, and the argv stays single-sourced.
    """
    run = _Run()
    port = Port(name='repo', anchor_paths=tuple, key=_keys('same'))
    report = mutate(_REQS, port=port, mode=Mode.PINNED, version=Version.REPEATS, run=run)
    assert len(run.calls) == 1, 'the floor: a scan over no call is vacuous'
    assert run.calls[0] == report.argv
    reinstall = '--force-reinstall' if report.argv[1:3] == ('-m', 'pip') else '--reinstall'
    assert reinstall in report.argv, 'pip and uv each get their own spelling of the reinstall'
    assert reinstall in report.render(), 'a flag absent from the rendered command is unread'


def test_a_dry_run_checks_everything_and_mutates_nothing(tmp_path: Path) -> None:
    anchors = _anchors(tmp_path, 'gate.verdict')
    run = _Run()
    port = Port(name='repo', anchor_paths=lambda: anchors, key=_keys('before', 'after'))
    report = mutate(_REQS, port=port, run=run, dry_run=True)
    assert run.calls == []
    assert report.returncode is None
    assert anchors[0].exists(), 'a dry run that retired an anchor would have mutated the thing it reports on'
    assert 'would install' in report.render()


def test_a_dry_run_names_a_held_environment_in_its_plan_and_refuses_nothing() -> None:
    """A plan is not a run: the holder that would refuse the real change is a line of it. PLANTED: the real one."""
    run = _Run()
    with EnvironmentSeat(sys.prefix, 'gate:lane').held():
        report = mutate(_REQS, port=Port(name='repo', key=_keys('same')), run=run, dry_run=True)
        assert 'gate:lane' in report.render()
        assert 'would install' in report.render()
        with pytest.raises(HeldEnvironmentError):
            mutate(_REQS, port=Port(name='repo', key=_keys('same')), run=run)
    assert run.calls == []
    free = mutate(_REQS, port=Port(name='repo', key=_keys('same')), run=run, dry_run=True)
    assert 'WOULD BE REFUSED' not in free.render(), 'PLANTED CONTROL: a free environment plans with no such line'


def test_a_dry_run_makes_no_claim_on_the_box(monkeypatch: pytest.MonkeyPatch) -> None:
    """Measured 2026-12-01: ``--bootstrap --dry-run`` asked the ledger for a native build's memory and exited 1.

    The seat here refuses EVERY claim, as a box with no free memory does: a dry run never asks, so it still plans.
    PLANTED CONTROL: the real change asks, and is refused.
    """

    @contextmanager
    def full(_self: EnvironmentSeat) -> Iterator[None]:
        msg = 'dep:x: not admitted -- lacking mem_gb (8 asked, 1.7 free)'
        raise NotAdmitted(msg)
        yield

    monkeypatch.setattr(EnvironmentSeat, 'held', full)
    run = _Run()
    report = mutate(_REQS, port=Port(name='x', key=_keys('same')), run=run, dry_run=True)
    assert report.returncode is None
    assert 'would install' in report.render()
    with pytest.raises(HeldEnvironmentError, match='lacking mem_gb'):
        mutate(_REQS, port=Port(name='x', key=_keys('same')), run=run)
    assert run.calls == []


_DEAD_HOLDER = (
    'import os, sys\n'
    'from dev_lab.dev.envseat import EnvironmentSeat\n'
    'with EnvironmentSeat(sys.argv[1], "dep:a-bootstrap-that-died").held():\n'
    '    os._exit(0)\n'
)


def test_a_seat_whose_holder_died_is_reclaimed_at_the_next_admission() -> None:
    """A lease ends with its process: a holder killed inside its seat leaves a row a day ahead, and it blocks nothing.

    The ledger (``lab_commons.box``) reaps a row whose pid is gone at the next admission; this pins that the
    dependency door rides on it. PLANTED CONTROL: a LIVE holder refuses
    (``test_a_run_holding_this_environment_refuses_and_names_the_holder_and_the_remedy``).
    """
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
    subprocess.run([sys.executable, '-c', _DEAD_HOLDER, sys.prefix], check=True, env=env, timeout=120)
    run = _Run()
    report = mutate(_REQS, port=Port(name='repo', key=_keys('same')), run=run)
    assert report.returncode == 0
    assert len(run.calls) == 1
    assert not EnvironmentSeat.holders(sys.prefix)


def test_a_native_change_holds_a_bare_seat_and_its_build_is_a_bounded_box_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE LEASE A WAITER READS. The build's cores and memory rode on the seat's claim, whose wall is a day.

    Measured 2026-12-01 by a consumer: four bootstraps queued in turn, each refused naming a bootstrap that "holds 4
    until" a day ahead -- a LIVE holder printed with the seat's ceiling. The seat now asks no core and no memory
    (two native changes of two environments never contend for it), and the build is its own box run, which ends
    with its process and declares the build's wall, not a day.
    """
    monkeypatch.setattr(_dep_build.cargostep, 'tracked_workspaces', lambda _root: ('Cargo.toml',))
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: False)
    monkeypatch.setattr(heavybox, 'UNENFORCED_PLATFORMS', frozenset())  # enforced here, whatever this OS is
    monkeypatch.setattr(_dep_build, '_origin', lambda _root: '')
    seen: list[tuple[int, int]] = []
    boxed: list[tuple[str, ...]] = []

    class _Built(_Run):
        def __call__(self, argv: list[str], **kwargs: object) -> _Run:
            boxed.append(tuple(argv))
            seen.extend((one.cpu, one.mem_bytes) for one in EnvironmentSeat.holders(sys.prefix))
            record(argv, ProcessEnd(0, 'exit', 0, 0.0, 0.0, 'fake', 'k', None))
            return super().__call__(argv, **kwargs)

    report = dep_module._change(
        ['uv', 'sync'],
        port=Port(name='x', key=_keys('same')),
        prefix=sys.prefix,
        python=None,
        run=_Built(),
        dry_run=False,
        cwd=Path.cwd(),
    )
    assert report.returncode == 0
    assert seen == [(0, 0)], 'the seat held cores or memory: a second native change would queue behind it'
    assert boxed[0][boxed[0].index('--wall') + 1] == str(heavybox.BUILD_WALL_S)
    assert heavybox.BUILD_WALL_S < SEAT_WALL_S


def test_a_boxed_native_build_runs_cargo_at_the_cores_it_claimed_whatever_env_it_was_handed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """v1 #1278: a build claimed 2 cores but cargo ran -j 24 under the cap, hoarding memory at ~1% CPU.

    The claim's cores reach cargo (CARGO_BUILD_JOBS) even when the caller handed no environment.
    """
    monkeypatch.setattr(_dep_build.cargostep, 'tracked_workspaces', lambda _root: ('Cargo.toml',))
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: False)
    monkeypatch.setattr(heavybox, 'UNENFORCED_PLATFORMS', frozenset())
    monkeypatch.setattr(_dep_build, '_origin', lambda _root: '')
    envs: list[object] = []

    class _Built(_Run):
        def __call__(self, argv: list[str], **kwargs: object) -> _Run:
            envs.append(kwargs.get('env'))
            claimed = argv[argv.index('--cpu') + 1]
            envs.append(claimed)
            record(argv, ProcessEnd(0, 'exit', 0, 0.0, 0.0, 'fake', 'k', None))
            return super().__call__(argv, **kwargs)

    dep_module._change(
        ['uv', 'sync'], port=Port(name='x', key=_keys('same')), prefix=sys.prefix, python=None, run=_Built(),
        dry_run=False, cwd=Path.cwd(),
    )  # fmt: skip
    env, claimed = envs[0], envs[1]
    assert isinstance(env, dict), 'no environment reached the build: cargo took every host core'
    assert env['CARGO_BUILD_JOBS'] == str(int(float(str(claimed))))


def test_a_failed_command_still_checks_whether_the_environment_moved(tmp_path: Path) -> None:
    """A non-zero pip is not a promise that nothing changed, and the door does not make one."""
    anchors = _anchors(tmp_path, 'gate.verdict')
    port = Port(name='repo', anchor_paths=lambda: anchors, key=_keys('before', 'after'))
    report = mutate(_REQS, port=port, run=_Run(returncode=1), dry_run=False)
    assert report.returncode == 1
    assert report.moved is True
    assert not anchors[0].exists()


def test_an_empty_requirement_set_refuses_rather_than_running_a_bare_pip() -> None:
    with pytest.raises(ValueError, match='names nothing'):
        mutate((), port=Port(name='repo'), run=_Run())


def test_the_shared_key_is_available_to_every_repo_without_an_adapter() -> None:
    """The env_key half of the port has a default, which is why only anchors are injected."""
    first, second = current_env_key(), current_env_key()
    assert first == second
    assert len(first) >= 8


def test_a_queue_ahead_is_named_as_the_cause_not_a_verdict_in_this_environment(monkeypatch) -> None:
    """PLANTED (live 2026-10-17, 1d698d494d31): a brand-new tree, nothing in it, refused as 'a verdict is running'."""

    @contextmanager
    def queued(_self: EnvironmentSeat) -> Iterator[None]:
        msg = "dep:x: not admitted -- queued behind 'verify:p8', which came first (strict FIFO)"
        raise NotAdmitted(msg)
        yield

    monkeypatch.setattr(EnvironmentSeat, 'held', queued)
    run = _Run()
    with pytest.raises(HeldEnvironmentError) as caught:
        mutate(_REQS, port=Port(name='x'), run=run)
    message = str(caught.value)
    assert 'a verdict is running' not in message
    assert "queued behind 'verify:p8'" in message
    assert not_admitted(message), 'the cause still classifies as capacity across the process boundary'
    assert run.calls == []


def test_a_live_process_executing_from_the_environment_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL for the fixture's census stub: a process running from the prefix refuses, before the child."""
    monkeypatch.setattr(dep_module, 'executing_from', liverun.executing_from)
    runner = Process(1, 0, str(Path(sys.prefix) / 'python.exe'), 'python -m pytest', 3600.0, sys.prefix)
    run = _Run()
    with pytest.raises(HeldEnvironmentError):
        mutate(_REQS, port=Port(name='x'), run=run, census=lambda: [runner])
    assert run.calls == []


def test_a_watch_holding_the_environment_is_named_with_its_stop_and_rearm(monkeypatch: pytest.MonkeyPatch) -> None:
    """A forge watch still refuses -- its interpreter holds the venv's files open -- and names its stop and re-arm.

    A real run beside it keeps the plain refusal.
    """
    monkeypatch.setattr(dep_module, 'executing_from', liverun.executing_from)
    python = str(Path(sys.prefix) / 'python.exe')
    command = f'{python} -m dev_lab.dev.forge watch --session abc --stream'
    watch = Process(7, 0, python, command, 3600.0, sys.prefix)
    with pytest.raises(HeldEnvironmentError) as caught:
        mutate(_REQS, port=Port(name='x'), run=_Run(), census=lambda: [watch])
    message = str(caught.value)
    assert 'pid 7 (a forge watch)' in message
    assert 'dev_lab.dev.stoprun --pid 7' in message
    assert 'forge watch --session abc --stream' in message.split('re-arm', 1)[1]
    runner = Process(8, 0, python, 'python -m pytest', 3600.0, sys.prefix)
    with pytest.raises(HeldEnvironmentError) as plain:
        mutate(_REQS, port=Port(name='x'), run=_Run(), census=lambda: [watch, runner])
    assert 're-arm' not in str(plain.value)


def test_a_queued_refusal_names_the_bound_it_waited_and_the_door(monkeypatch: pytest.MonkeyPatch) -> None:
    """LIVE 2026-11-29 (v1 #1, host G): a sync's native build refused on short memory named neither bound nor door."""
    boxed: list[tuple[str, ...]] = []

    class _Queued(_Run):
        def __call__(self, argv: list[str], **kwargs: object) -> _Run:
            boxed.append(tuple(argv))
            record(argv, Refused('dep build: not admitted -- no room -- lacking mem_gb (4 asked, 3 free)'))
            return super().__call__(argv, **kwargs)

    monkeypatch.setattr(_dep_build.cargostep, 'tracked_workspaces', lambda _root: ('Cargo.toml',))
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: False)
    monkeypatch.setattr(heavybox, 'UNENFORCED_PLATFORMS', frozenset())  # enforced here, whatever this OS is
    monkeypatch.setattr(_dep_build, '_origin', lambda _root: '')
    with pytest.raises(HeldEnvironmentError) as caught:
        dep_module._change(
            ['uv', 'sync'],
            port=Port(name='x'),
            prefix=sys.prefix,
            python=None,
            run=_Queued(),
            dry_run=False,
            cwd=Path.cwd(),
        )
    message = str(caught.value)
    assert boxed
    assert boxed[0][boxed[0].index('--queue-s') + 1] == f'{heavybox.BUILD_WAIT_S:g}'
    assert boxed[0][-3:] == ('--', 'uv', 'sync')
    assert f'{heavybox.BUILD_WAIT_S:.0f} s' in message
    assert 'lacking mem_gb' in message
    assert 'python -m lab_commons.box claims' in message


def test_the_build_is_boxed_by_the_declared_platforms_and_the_interpreter_is_never_relabelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Whether a build is boxed is decided by ``heavybox.UNENFORCED_PLATFORMS``, which a test may set; never by ``sys``.

    Measured 2026-12-01 on the forge's Linux part: three tests set ``sys.platform`` to ``win32`` through a module's
    ``sys`` (the ONE interpreter-wide module), and the next ``shutil.which`` took the Windows path and died on a
    ``_winapi`` that is ``None`` there. Both sides are driven here on whatever OS runs this, and ``sys.platform`` is
    read back unchanged; ``shutil.which`` still answers.
    """
    here = sys.platform
    monkeypatch.setattr(_dep_build.cargostep, 'tracked_workspaces', lambda _root: ('Cargo.toml',))
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: False)
    monkeypatch.setattr(_dep_build, '_origin', lambda _root: '')
    monkeypatch.setattr(heavybox, 'UNENFORCED_PLATFORMS', frozenset({here}))
    unboxed = _dep_build.NativeBuild.of(['uv', 'sync'], Path.cwd())
    assert (unboxed.argv, unboxed.record) == (['uv', 'sync'], None)
    monkeypatch.setattr(heavybox, 'UNENFORCED_PLATFORMS', frozenset())
    boxed = _dep_build.NativeBuild.of(['uv', 'sync'], Path.cwd())
    assert boxed.record is not None
    assert boxed.argv[-3:] == ['--', 'uv', 'sync']
    assert sys.platform == here
    assert shutil.which(Path(sys.executable).name, path=str(Path(sys.executable).parent))


def test_no_dependency_door_test_relabels_the_interpreters_platform() -> None:
    """PLANTED on this OS too: the spelling that broke Linux is absent from the tests of the door it broke."""
    spelled = 'sys, ' + "'platform'"
    for name in ('test_dev_dep.py', 'test_dev_dep_target.py', 'test_dev_dep_local.py'):
        text = (Path(__file__).parent / name).read_text(encoding='utf-8')
        assert spelled not in text, f'{name} sets sys.platform: patch heavybox.UNENFORCED_PLATFORMS instead'


def test_a_sync_that_rebuilds_no_native_asks_no_build_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    """v1 #1 65300: a sync whose native inputs did not move was refused for an 8 GB build claim; it asks none."""
    monkeypatch.setattr(_dep_build.cargostep, 'tracked_workspaces', lambda _root: ('Cargo.toml',))
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: False)
    monkeypatch.setattr(heavybox, 'UNENFORCED_PLATFORMS', frozenset())  # enforced here, whatever this OS is
    monkeypatch.setattr(_dep_build, '_origin', lambda _root: '')
    idle = _dep_build.NativeBuild.of(['uv', 'sync'], Path.cwd(), builds=False)
    assert (idle.argv, idle.record) == (['uv', 'sync'], None)
    built = _dep_build.NativeBuild.of(['uv', 'sync'], Path.cwd(), builds=True)
    assert built.record is not None
    assert '--queue-s' in built.argv


def test_a_native_sync_runs_cargo_locked_and_refuses_an_untracked_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    """NATIVE-BUILD-USES-ITS-LOCK on the local path: the build env says --locked; a missing lock refuses first."""
    monkeypatch.setattr(_dep_build.cargostep, 'tracked_workspaces', lambda _root: ('Cargo.toml',))
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: False)
    monkeypatch.setattr(heavybox, 'UNENFORCED_PLATFORMS', frozenset())
    monkeypatch.setattr(_dep_build, '_origin', lambda _root: '')
    monkeypatch.setattr(_dep_build.nativelock, 'refusal', lambda _root, _sha='HEAD': None)
    built = _dep_build.NativeBuild.of(['uv', 'sync'], Path.cwd())
    assert built.env['MATURIN_PEP517_ARGS'] == '--locked'
    monkeypatch.setattr(_dep_build.nativelock, 'refusal', lambda _root, _sha='HEAD': 'tracks no Cargo.lock (untracked)')
    with pytest.raises(_dep_build.nativelock.UnlockedNative, match='untracked'):
        _dep_build.NativeBuild.of(['uv', 'sync'], Path.cwd())


def test_a_host_declared_build_profile_runs_the_native_build_and_claims_its_cores(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A weak workstation: the host's ``native_build_env``, fitted by heavybox, runs the build and sets its cores."""
    monkeypatch.setattr(_dep_build.cargostep, 'tracked_workspaces', lambda _root: ('Cargo.toml',))
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: False)
    monkeypatch.setattr(heavybox, 'UNENFORCED_PLATFORMS', frozenset())
    monkeypatch.setattr(_dep_build, '_origin', lambda _root: '')
    monkeypatch.setattr(_dep_build.nativelock, 'refusal', lambda _root, _sha='HEAD': None)
    thin = {'CARGO_PROFILE_RELEASE_LTO': 'thin', 'CARGO_BUILD_JOBS': '1'}
    monkeypatch.setattr(heavybox.devdeclared, 'native_build_env', lambda: dict(thin))
    with pytest.raises(AttributeError):  # heavybox.fit_build alone reads the host profile (c164895)
        _ = importlib.import_module(_dep_build.__name__).devdeclared
    built = _dep_build.NativeBuild.of(['uv', 'sync'], Path.cwd())
    assert built.env['CARGO_PROFILE_RELEASE_LTO'] == 'thin'
    assert built.env['CARGO_BUILD_JOBS'] == '1'
    assert built.profile == heavybox.profile_id(thin)
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: True)  # no claim of its own: the profile still runs it
    nested = _dep_build.NativeBuild.of(['uv', 'sync'], Path.cwd())
    assert (nested.record, nested.env['CARGO_PROFILE_RELEASE_LTO']) == (None, 'thin')


def test_bootstrap_asks_native_unless_the_native_build_is_held(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # dev-lab #1843 follow-up: the bootstrap's native gate reads native_build_held, so a weak host declaring its
    # low-memory build profile reaches _native_build; weak_here alone (no profile read) held it back.
    monkeypatch.setattr(nativelane, 'opted_out', lambda _root: False)
    monkeypatch.setattr(hoststrength, 'weak_here', lambda *_a: 'weak host: profiledhost')
    monkeypatch.setattr(hoststrength, 'native_build_held', lambda *_a: '')
    assert nativelane.asks_native(tmp_path, ['example-native'])
    monkeypatch.setattr(hoststrength, 'native_build_held', lambda *_a: 'weak host: weakhost ... native_build_env')
    assert not nativelane.asks_native(tmp_path, ['example-native'])
    monkeypatch.setattr(hoststrength, 'native_build_held', lambda *_a: '')
    assert not nativelane.asks_native(tmp_path, [])


_REPO: Final = 'https://g/native.git'


@pytest.fixture
def a_boxed_native(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A tree whose sync builds a native in the box, learned under a repo of the test's own table."""
    monkeypatch.setattr(_dep_build.cargostep, 'tracked_workspaces', lambda _root: ('Cargo.toml',))
    monkeypatch.setattr(heavybox, 'inside_a_claim', lambda: False)
    monkeypatch.setattr(heavybox, 'UNENFORCED_PLATFORMS', frozenset())
    monkeypatch.setattr(heavybox, 'reach_mem_gb', lambda: 64.0)
    monkeypatch.setattr(_dep_build, '_origin', lambda _root: _REPO)
    monkeypatch.setattr(_dep_build.nativelock, 'refusal', lambda _root, _sha='HEAD': None)
    monkeypatch.setattr(_dep_build.learned, 'directory', lambda: tmp_path / 'learned')


def _wall(build: _dep_build.NativeBuild) -> int:
    return int(build.argv[build.argv.index('--wall') + 1])


@pytest.mark.usefixtures('a_boxed_native')
def test_a_native_build_its_box_wall_stopped_is_named_and_the_next_claim_asks_a_longer_wall() -> None:
    """LIVE 2026-12-17: a 1-CPU release compile outlived its 1800 s wall and only cargo's 101 was said.

    rustc died 143 and every retry was stopped the same way. The wall is named with its seconds and cores, and learned.
    """
    built = _dep_build.NativeBuild.of(['uv', 'sync'], Path.cwd())
    assert _wall(built) == heavybox.BUILD_WALL_S
    cpu = float(built.argv[built.argv.index('--cpu') + 1])
    record(built.argv, ProcessEnd(101, 'wall', 2 * GB, 1790.0, 1800.4, 'fake', 'k', None))
    why = built.refusal()
    assert why is not None
    assert 'stopped by its box wall after 1800 s' in why
    assert f'on {cpu:g} CPU' in why
    assert str(Path.cwd()) in why
    assert 'not a compile error' in why
    again = _dep_build.NativeBuild.of(['uv', 'sync'], Path.cwd())
    assert _wall(again) > heavybox.BUILD_WALL_S, 'the retry asked the wall that stopped it'
    assert f'{_wall(again)} s wall' in why
    assert again.bound(1800.0) > _wall(again) + heavybox.BUILD_WAIT_S, 'the caller would stop it before its box wall'


@pytest.mark.usefixtures('a_boxed_native')
def test_a_native_build_that_fails_to_compile_keeps_cargos_own_report_and_its_wall() -> None:
    """PLANTED CONTROL: exit 101 with no wall kill is a compile error -- the box names nothing and learns no wall."""
    built = _dep_build.NativeBuild.of(['uv', 'sync'], Path.cwd())
    record(built.argv, ProcessEnd(101, 'exit', 2 * GB, 90.0, 60.0, 'fake', 'k', None))
    assert built.refusal() is None
    assert _wall(_dep_build.NativeBuild.of(['uv', 'sync'], Path.cwd())) == heavybox.BUILD_WALL_S


@pytest.mark.usefixtures('a_boxed_native')
def test_a_native_build_whose_learned_wall_outlives_its_environment_build_is_refused_up_front() -> None:
    """A wall past what an environment build may run (venvcurrent.BUILD_WALL_S) is refused before it runs.

    The refusal names the wall, the cores and the door (the forge-published wheel); re-issuing cannot help.
    """
    for _ in range(8):
        try:
            built = _dep_build.NativeBuild.of(['uv', 'sync'], Path.cwd())
        except _dep_build.NoNativeHere as refused:
            said = str(refused)
            break
        stopped = float(_wall(built))
        record(built.argv, ProcessEnd(-9, 'wall', GB, stopped, stopped, 'fake', 'k', None))
        assert built.refusal() is not None
    else:
        pytest.fail('a build stopped at every wall it was given was never refused')
    assert 's wall on' in said
    assert 'prebuilt = true' in said
    assert 'tests/rust' in said


@pytest.mark.usefixtures('a_boxed_native')
def test_the_door_bounds_a_boxed_native_build_past_its_box_wall() -> None:
    """The caller's 1800 s bound equaled the box's wall and counted the queue, so it fired first.

    The box then never recorded the wall kill. The door now bounds the run past the box's queue and wall.
    """
    bounds: list[tuple[object, int]] = []

    class _Built(_Run):
        def __call__(self, argv: list[str], **kwargs: object) -> _Run:
            bounds.append((kwargs.get('timeout'), int(argv[argv.index('--wall') + 1])))
            record(argv, ProcessEnd(0, 'exit', GB, 1.0, 1.0, 'fake', 'k', None))
            return super().__call__(argv, **kwargs)

    dep_module._change(
        ['uv', 'sync'], port=Port(name='x', key=_keys('same')), prefix=sys.prefix, python=None, run=_Built(),
        dry_run=False, cwd=Path.cwd(),
    )  # fmt: skip
    (timeout, wall), *_ = bounds
    assert isinstance(timeout, float)
    assert timeout > wall + heavybox.BUILD_WAIT_S
