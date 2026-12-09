"""The prep job door (:mod:`dev_lab.dev.hpcaccount.prep`): a served repo's environment is built in a Slurm job.

ONE-LOGIN-POLLER (user ruling 2026-11-27): the login-node tick never builds. It reads whether the live environment
is stamped with the current key, and otherwise asks lab-commons' prep job to run this kit's ``prep-build``.
"""

from __future__ import annotations

import shlex
import sys
import types
from pathlib import Path
from typing import Final

import pytest
from lab_commons import launch
from lab_commons.hpc.builds import Builds
from lab_commons.hpc.grants import Grant, Machine

from dev_lab.dev.hpcaccount import prep, steps, tick
from dev_lab.dev.hpcaccount import spec as deploy_spec
from dev_lab.dev.hpcaccount.checks import PINNED_RUST
from dev_lab.dev.hpcaccount.steps import STAMP
from dev_lab.dev.lockcheck import TOOLCHAIN

FORGE: Final = 'https://forge.example/team'


def _none() -> Machine:
    """A routed machine reaching no grant: what the faked door is handed."""
    return Machine(session=None, grants=())


def _live(checkout: Path, stamp: str | None, *, tools: bool = True) -> None:
    live = checkout / '.venv'
    live.mkdir(parents=True)
    if stamp is not None:
        (live / STAMP).write_text(stamp, encoding='utf-8')
    if tools:
        prep.stamp_tools(checkout, ())


def test_an_environment_stamped_with_the_key_is_prepared(tmp_path: Path) -> None:
    """PLANTED CONTROLS: another key, no stamp at all, and a key stamp with no tools stamp, are not."""
    _live(tmp_path / 'a', 'k1')
    assert prep.prepared(tmp_path / 'a', 'k1')
    assert not prep.prepared(tmp_path / 'a', 'k2')
    _live(tmp_path / 'b', None)
    assert not prep.prepared(tmp_path / 'b', 'k1')
    assert not prep.prepared(tmp_path / 'c', 'k1'), 'no environment at all'
    _live(tmp_path / 'd', 'k1', tools=False)
    assert not prep.prepared(tmp_path / 'd', 'k1'), 'built before its needs were proven on a node: the job runs again'


def test_a_lab_commons_without_the_prep_job_is_refused_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every wall teaches: the refusal names the missing function and the lane that provides it."""
    monkeypatch.setitem(sys.modules, 'lab_commons.hpc.prep', types.ModuleType('lab_commons.hpc.prep'))
    said = prep.submit(Path('/r/repos/alpha'), 'k1', python='3.13', root='/r', script='true', kit='c0ffee')
    assert said == prep.ABSENT
    assert 'submit_env_prep' in said
    assert 'pr/toolchain/arch-prep-job' in said


def test_the_prep_job_is_asked_with_the_checkout_key_python_root_and_script(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[object, ...]] = []
    module = types.ModuleType('lab_commons.hpc.prep')

    routed = _none()

    def submit_env_prep(
        checkout: Path, key: str, *, python: str, root: str, script: str, kit: str, retry: bool, machine: Machine
    ) -> str:
        asked.append((checkout, key, python, root, script, kit, retry, machine))
        return 'submitted job 42'

    monkeypatch.setattr(module, 'submit_env_prep', submit_env_prep, raising=False)
    monkeypatch.setitem(sys.modules, 'lab_commons.hpc.prep', module)
    said = prep.submit(
        Path('/r/repos/alpha'), 'k1', python='3.13', root='/r', script='x', kit='c0ffee', machine=lambda: routed
    )
    assert said == 'submitted job 42'
    assert asked == [(Path('/r/repos/alpha'), 'k1', '3.13', '/r', 'x', 'c0ffee', False, routed)]


def test_a_failed_prep_job_line_names_its_retry_door(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every wall teaches: Ada 2026-11-28, a failed envprep job was reported every tick with no door to retry it.

    PLANTED CONTROL: a submitted line, and a stale failure the job door resubmitted itself, name no door.
    """
    answer = ['job 600 failed: /r/jobs/envprep/k1/prep.log: FAILED: no cargo']
    module = types.ModuleType('lab_commons.hpc.prep')
    monkeypatch.setattr(module, 'submit_env_prep', lambda *_a, **_kw: answer[0], raising=False)
    monkeypatch.setitem(sys.modules, 'lab_commons.hpc.prep', module)
    monkeypatch.setattr(prep.getpass, 'getuser', lambda: 'ezxmw9')
    said = prep.submit(Path('/r/repos/alpha'), 'k1', python='3.13', root='/r', script='x', kit='c0ffee', machine=_none)
    assert said.endswith('retry: python -m dev_lab.dev.hpcaccount prep-retry --account ezxmw9 alpha')
    for quiet in ('submitted job 7', 'job 600 failed under kit old, not c0ffee: submitted job 7'):
        answer[0] = quiet
        again = prep.submit(
            Path('/r/repos/alpha'), 'k1', python='3', root='/r', script='x', kit='c0ffee', machine=_none
        )
        assert again == quiet


#: ``sacctmgr -nP show assoc format=account,partition,qos`` of an account holding four associations.
ASSOC_FOUR: Final = (
    'acct-ampere||costed\nacct-interactive||interactive\nacct-costed||costed,dev,gpu-dev\nacct-free||dev,free,gpu-dev\n'
)
#: The same of an account holding only the interactive and the free association.
ASSOC_TWO: Final = 'acct-interactive||interactive\nacct-free||dev,free,gpu-dev\n'


def _grant(account: str, partitions: tuple[str, ...] = (), qos: dict[str, str] | None = None) -> Grant:
    return Grant('member', ('login.cluster.example',), account, partitions=partitions, qos=qos or {})


def test_the_prep_route_derives_from_the_accounts_own_association() -> None:
    """G-PREP-QOS: one cluster-wide partition and QOS map asked of every account: 'Invalid qos specification'.

    The prep's partition and QOS come from the association of the DECLARED slurm_account: the first declared
    partition it admits, on a QOS it holds -- the declared one when it does, else the partition's namesake.
    PLANTED CONTROL: the costed account keeps the costed partition the free account may not ask.
    """
    free = prep.route(_grant('acct-free', ('costed', 'free'), {'costed': 'costed'}), ASSOC_FOUR)
    assert isinstance(free, Grant)
    assert (free.partitions, free.qos, free.account_qos) == (('free',), {'free': 'free'}, 'free')
    assert prep.route(_grant('acct-free', ('costed', 'free'), {'costed': 'costed'}), ASSOC_TWO) == free
    costed = prep.route(_grant('acct-costed', ('costed', 'free'), {'costed': 'costed'}), ASSOC_FOUR)
    assert isinstance(costed, Grant)
    assert (costed.partitions, costed.qos, costed.account_qos) == (('costed',), {'costed': 'costed'}, 'costed')


def test_a_partition_naming_no_held_qos_takes_the_associations_default() -> None:
    """A partition with no declared QOS and no held namesake is asked with no --qos: the association's default.

    Measured 2026-12-03: asking only named QOSes sent every free-account prep to the one GPU partition whose declared
    QOS it held, and found the costed account no route. PLANTED CONTROL: a declared QOS is still asked by name.
    """
    for account in ('acct-free', 'acct-costed'):
        cpu = prep.route(_grant(account, ('short', 'gpu'), {'gpu': 'free'}), ASSOC_FOUR)
        assert isinstance(cpu, Grant)
        assert (cpu.partitions, cpu.qos, cpu.account_qos) == (('short',), {}, '')
    gpu = prep.route(_grant('acct-free', ('gpu',), {'gpu': 'free'}), ASSOC_FOUR)
    assert isinstance(gpu, Grant)
    assert (gpu.partitions, gpu.qos) == (('gpu',), {'gpu': 'free'})


def test_the_prep_route_keeps_every_declared_partition_on_the_first_ones_qos() -> None:
    """2026-12-08: envprep jobs asked shortq ALONE and sat PENDING for hours on its drained nodes while defq was idle.

    The route keeps every declared partition the association admits on the first one's QOS
    (:func:`~dev_lab.dev.hpcaccount._fleet_kit.cpu_partitions`), so Slurm starts the job wherever it fits first.
    PLANTED CONTROL: a partition reached under another QOS stays out of the one submission.
    """
    for account in ('acct-free', 'acct-costed'):
        cpu = prep.route(_grant(account, ('shortq', 'defq', 'gpu'), {'gpu': 'free'}), ASSOC_FOUR)
        assert isinstance(cpu, Grant)
        assert (cpu.partitions, cpu.qos, cpu.account_qos) == (('shortq', 'defq'), {}, '')
    named = prep.route(_grant('acct-free', ('shortq', 'defq', 'gpu'), {'shortq': 'dev', 'defq': 'dev'}), ASSOC_FOUR)
    assert isinstance(named, Grant)
    assert (named.partitions, named.qos, named.account_qos) == (
        ('shortq', 'defq'), {'shortq': 'dev', 'defq': 'dev'}, 'dev'
    )  # fmt: skip


def test_no_legal_prep_route_is_refused_naming_the_association() -> None:
    """Refused before anything is submitted: the line names the account, its association rows and what was asked."""
    said = prep.route(_grant('acct-free', ('costed',), {'costed': 'costed'}), ASSOC_TWO)
    assert isinstance(said, str)
    assert said.startswith(prep.NO_ROUTE)
    assert 'acct-free||dev,free,gpu-dev' in said
    assert 'costed' in said
    missing = prep.route(_grant('acct-costed', ('costed',)), ASSOC_TWO)
    assert isinstance(missing, str)
    assert 'no association of slurm_account acct-costed' in missing


def test_a_refused_route_submits_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    module = types.ModuleType('lab_commons.hpc.prep')
    monkeypatch.setattr(module, 'submit_env_prep', lambda *_a, **_kw: pytest.fail('submitted'), raising=False)
    monkeypatch.setitem(sys.modules, 'lab_commons.hpc.prep', module)
    why = f'{prep.NO_ROUTE}: acct-free holds acct-free||free'
    said = prep.submit(
        Path('/r/repos/alpha'), 'k1', python='3', root='/r', script='x', kit='c0ffee', machine=lambda: why
    )
    assert said == why


def test_the_kit_is_its_checkouts_commit(tmp_path: Path) -> None:
    """What builds the env: the kit checkout's HEAD. PLANTED CONTROL: no checkout gives a stable placeholder."""
    spec, _machine = _deployed(tmp_path, root=tmp_path.as_posix())
    assert prep.kit_of(spec).startswith('unreadable:')
    kit = deploy_spec.checkout_of(spec, spec.repos[0])
    kit.mkdir(parents=True)
    git = ['git', '-C', str(kit), '-c', 'user.name=t', '-c', 'user.email=t@t']
    for argv in (['init', '-q'], ['commit', '-q', '--allow-empty', '-m', 'x']):
        launch.run([*git, *argv], check=True)
    head = launch.run(
        [*git, 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True, encoding='utf-8'
    ).stdout.strip()
    assert prep.kit_of(spec) == head


def _deployed(tmp_path: Path, root: str = '/r/src') -> tuple[deploy_spec.Deployment, Path]:
    repos = (
        deploy_spec.Repo(deploy_spec.KIT, f'{FORGE}/dev-lab.git', 'trunk'),
        deploy_spec.Repo('alpha', f'{FORGE}/alpha.git', 'trunk'),
    )
    spec = deploy_spec.Deployment('h', root, '3.13', repos, role=deploy_spec.VERIFICATION)
    machine = tmp_path / 'config.toml'
    machine.write_text(deploy_spec.render(spec), encoding='utf-8')
    return spec, machine


def test_the_job_runs_this_kits_prep_build_from_the_kit_checkout(tmp_path: Path) -> None:
    spec, _machine = _deployed(tmp_path)
    script = prep.job_script(spec, spec.repos[1])
    assert script.startswith(f'cd {shlex.quote(str(deploy_spec.checkout_of(spec, spec.repos[0])))} && ')
    assert script.endswith('-m dev_lab.dev.hpcaccount prep-build alpha')


def test_the_job_body_probes_its_tools_on_the_node_then_builds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The needs probe moved off the login node into the job (Ada 2026-10-25: a tool proven once was gone later).

    PLANTED CONTROL: a need that does not run refuses before any build; once it runs, the build runs.
    """
    _spec, machine = _deployed(tmp_path)
    built: list[str] = []
    pruned: list[str] = []
    runs = {'uv': True, 'rclone': True, 'cc': False}
    monkeypatch.setattr(tick, 'follow_uv', lambda: '')
    monkeypatch.setattr(tick, 'declared', lambda _c: Builds(install='uv sync', needs=('cc',)))
    monkeypatch.setattr(tick, '_runs', lambda _sh, _env, tool: runs[tool])
    monkeypatch.setattr(tick, 'build', lambda _step, _spec, _home, repo: built.append(repo.name) or 0)
    monkeypatch.setattr(tick, 'prune_uv', lambda _step, spec: pruned.append(spec.root) or 0)
    stamped: list[tuple[str, ...]] = []
    monkeypatch.setattr(prep, 'stamp_tools', lambda _checkout, tools: stamped.append(tuple(tools)))
    assert tick.prep_build('alpha', home=tmp_path, config=machine) == 2, 'cc has no installer: refused by name'
    assert built == []
    runs['cc'] = True
    assert tick.prep_build('alpha', home=tmp_path, config=machine) == 0
    assert built == ['alpha']
    assert pruned == ['/r/src'], 'the ONE uv cache is pruned after the build'
    assert stamped == [('cc',)], 'the needs proven on the node are stamped once the build published'
    assert tick.prep_build('gamma', home=tmp_path, config=machine) == 2, 'an undeclared repo is refused'


def _cargo_node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, built: int = 0) -> tuple[Path, Path, list[str]]:
    """A node where cargo does not run until its installer ran; every shell line the job runs is recorded."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    spec, machine = _deployed(tmp_path, root=tmp_path.as_posix())
    checkout = deploy_spec.checkout_of(spec, spec.repos[1])
    (checkout / '.venv').mkdir(parents=True)
    ran: list[str] = []
    installed = {'uv': True, 'rclone': True, 'cargo': False}

    def change(_step: object, _what: str, argv: list[str], **_kw: object) -> int:
        ran.append(argv[-1])
        if 'sh.rustup.rs' in argv[-1]:
            installed['cargo'] = True
        return 0

    def runs(_sh: object, env: str, tool: str) -> bool:
        ran.append(f'{env}; {tool} --version')
        return installed[tool]

    monkeypatch.setattr(tick, 'follow_uv', lambda: '')
    monkeypatch.setattr(tick, 'declared', lambda _c: Builds(install='uv sync', needs=('cargo',)))
    monkeypatch.setattr(tick, '_runs', runs)
    monkeypatch.setattr(tick, '_said', lambda *_a: '')
    monkeypatch.setattr(tick.Step, 'change', change)
    monkeypatch.setattr(tick, 'build', lambda *_a: built)
    monkeypatch.setattr(tick, 'prune_uv', lambda *_a: 0)
    return checkout, machine, ran


def test_the_job_installs_cargo_pinned_in_the_checkout_and_stamps_it_proven(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ada 2026-11-28: v1's cargo part waited ``lacking cargo``. The job installs it, pinned, and stamps it proven.

    Every probe runs IN THE CHECKOUT, so its ``rust-toolchain.toml`` applies; with the file, ``rustup toolchain
    install`` runs there. PLANTED CONTROLS: no toolchain file, no pin step; a failed build stamps nothing.
    """
    checkout, machine, ran = _cargo_node(tmp_path, monkeypatch)
    (checkout / TOOLCHAIN).write_text('[toolchain]\nchannel = "1.100.0"\n', encoding='utf-8')
    assert prep.proven(checkout) == frozenset()
    assert tick.prep_build('alpha', home=tmp_path, config=machine) == 0
    here = f'cd {shlex.quote(str(checkout))}'
    assert any('sh.rustup.rs' in line for line in ran), ran
    assert f'{here} && {PINNED_RUST}' in ran
    assert ran[-1] == f'{here}; cargo --version', 'proven again after the installs, in the checkout'
    assert prep.proven(checkout) == {'cargo'}

    unpinned, machine, ran = _cargo_node(tmp_path / 'b', monkeypatch)
    assert tick.prep_build('alpha', home=tmp_path, config=machine) == 0
    assert not any(PINNED_RUST in line for line in ran)
    assert prep.proven(unpinned) == {'cargo'}

    failed, machine, _ran = _cargo_node(tmp_path / 'c', monkeypatch, built=1)
    assert tick.prep_build('alpha', home=tmp_path, config=machine) == 1
    assert prep.proven(failed) == frozenset()


def test_a_need_that_still_does_not_run_after_its_installer_is_refused_unstamped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An installer exiting 0 is not a cargo: the re-probe decides. PLANTED CONTROL: the stamp stays absent."""
    checkout, machine, _ran = _cargo_node(tmp_path, monkeypatch)
    monkeypatch.setattr(tick.Step, 'change', lambda *_a, **_kw: 0)
    assert tick.prep_build('alpha', home=tmp_path, config=machine) == 2
    assert 'lacks cargo' in capsys.readouterr().err
    assert prep.proven(checkout) == frozenset()


def test_the_login_tick_never_runs_rustup_or_cargo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ONE-LOGIN-POLLER: a tick whose environment lacks its tools stamp ASKS the job; it probes and installs nothing.

    PLANTED CONTROL: the job body itself, on the same seams, does run the installer and the probe.
    """
    checkout, machine, ran = _cargo_node(tmp_path, monkeypatch)
    (checkout / '.venv' / STAMP).write_text('k1', encoding='utf-8')  # built for the key, never proven: no TOOLS
    asked: list[str] = []
    monkeypatch.setattr(tick, 'update', lambda *_a: 0)
    monkeypatch.setattr(tick, 'env_key', lambda *_a: 'k1')

    def submit(_checkout: Path, _key: str, **kw: str) -> str:
        asked.append(kw['script'])
        return 'submitted job 7'

    assert tick.tick('alpha', home=tmp_path, config=machine, submit=submit) == 2
    assert ran == [], 'the login node ran a tool'
    assert len(asked) == 1
    assert asked[0].endswith('prep-build alpha')
    assert tick.prep_build('alpha', home=tmp_path, config=machine) == 0
    assert any('rustup' in line for line in ran)
    assert any('cargo --version' in line for line in ran)


def test_an_unlocked_native_repo_is_refused_before_the_prep_job_is_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """NATIVE-BUILD-USES-ITS-LOCK: no sbatch for a checkout whose commit tracks no Cargo.lock; the cause is named.

    PLANTED CONTROL: the same checkout with its lock tracked is asked of the job.
    """
    spec, _machine = _deployed(tmp_path, root=tmp_path.as_posix())
    asked: list[str] = []
    why: list[str | None] = ['NATIVE-BUILD-USES-ITS-LOCK: alpha tracks no rust/Cargo.lock (untracked)']
    monkeypatch.setattr(tick, 'update', lambda *_a: 0)
    monkeypatch.setattr(tick, 'declared', lambda _c: Builds(install='uv sync'))
    monkeypatch.setattr(tick, 'env_key', lambda *_a: 'k1')
    monkeypatch.setattr(tick.nativelock, 'refusal', lambda _checkout: why[0])

    def submit(_checkout: Path, _key: str, **kw: str) -> str:
        asked.append(kw['script'])
        return 'submitted job 7'

    step = tick.Step(tick.Tools(), dry=False)
    said = tick._refresh(step, spec, tmp_path, spec.repos[1], submit)
    assert 'rust/Cargo.lock (untracked)' in said
    assert asked == []
    why[0] = None
    assert 'submitted job 7' in tick._refresh(step, spec, tmp_path, spec.repos[1], submit)
    assert len(asked) == 1


def test_the_prep_build_runs_cargo_locked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The venv install (maturin through uv) runs under MATURIN_PEP517_ARGS=--locked: crates as the lock pins."""
    spec, _machine = _deployed(tmp_path, root=tmp_path.as_posix())
    seen: list[dict[str, str]] = []
    monkeypatch.setattr(steps, 'declared', lambda _c: Builds(install='uv sync'))
    monkeypatch.setattr(steps, 'env_key', lambda *_a: 'k1')
    monkeypatch.setattr(steps, '_beside', lambda _s, _n, _c, _i, env: seen.append(dict(env)) or 3)
    assert steps.build(steps.Step(steps.Tools(), dry=False), spec, tmp_path, spec.repos[1]) == 3
    assert seen[0]['MATURIN_PEP517_ARGS'] == '--locked'


_BROKEN: Final = (
    "error: missing manifest in toolchain 'stable-x86_64-unknown-linux-gnu'\n"
    'help: this may happen if the toolchain installation was interrupted\n'
)


def _broken_node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, heals: bool) -> tuple[Path, Path, list[str]]:
    """A node whose stable toolchain lost its manifest (an install cut short by a full quota); *heals* the reinstall."""
    checkout, machine, ran = _cargo_node(tmp_path, monkeypatch)
    broken = {'now': True}

    def change(step: tick.Step, _what: str, argv: list[str], **_kw: object) -> int:
        ran.append(argv[-1])
        if 'rustup toolchain uninstall' in argv[-1]:
            broken['now'] = not heals
        step.output = _BROKEN if broken['now'] else ''
        return 1 if broken['now'] and 'rustup' in argv[-1] else 0

    def runs(_sh: object, env: str, tool: str) -> bool:
        ran.append(f'{env}; {tool} --version')
        return tool != 'cargo' or not broken['now']

    monkeypatch.setattr(tick.Step, 'change', change)
    monkeypatch.setattr(tick, '_runs', runs)
    monkeypatch.setattr(tick, '_said', lambda _sh, _env, tool: _BROKEN if broken['now'] and tool == 'cargo' else '')
    return checkout, machine, ran


def test_a_broken_toolchain_is_reinstalled_once_in_the_checkout_then_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """HPC 2026-12-06: every env build failed ``missing manifest in toolchain 'stable-...'`` (a quota-cut install).

    The probe's message names the toolchain; the job uninstalls and reinstalls it IN THE CHECKOUT (its pin applies),
    re-probes, and builds. PLANTED CONTROL: a toolchain that stays broken is refused by name with its door, unstamped.
    """
    checkout, machine, ran = _broken_node(tmp_path, monkeypatch, heals=True)
    assert tick.prep_build('alpha', home=tmp_path, config=machine) == 0
    here = f'cd {shlex.quote(str(checkout))}'
    tc = 'stable-x86_64-unknown-linux-gnu'
    heal = f'{here} && rustup toolchain uninstall {tc} && rustup toolchain install {tc} --profile minimal'
    assert ran.count(heal) == 1, ran
    assert not any('sh.rustup.rs' in line for line in ran), 'a healed cargo needs no installer'
    assert prep.proven(checkout) == {'cargo'}
    assert f'broken rust toolchain {tc}' in capsys.readouterr().out

    stuck, machine, ran = _broken_node(tmp_path / 'b', monkeypatch, heals=False)
    assert tick.prep_build('alpha', home=tmp_path, config=machine) == 2
    assert sum('rustup toolchain uninstall' in line for line in ran) == 1, 'healed ONCE, never hammered'
    err = capsys.readouterr().err
    assert f'{tc} is still broken' in err
    assert 'retention --account' in err
    assert 'prep-retry --account' in err
    assert prep.proven(stuck) == frozenset()


def test_a_build_failing_on_a_broken_toolchain_heals_and_builds_once_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The env build (maturin's ``cargo metadata``) surfaces the same rustup error: the same heal, one rebuild.

    PLANTED CONTROL: a build failing for another reason is returned as is, with no reinstall.
    """
    checkout, machine, ran = _broken_node(tmp_path, monkeypatch, heals=True)
    monkeypatch.setattr(tick, '_said', lambda *_a: '')
    monkeypatch.setattr(tick, '_runs', lambda *_a: True)
    builds: list[int] = []

    def build(step: tick.Step, *_a: object) -> int:
        builds.append(1)
        healed = any('rustup toolchain uninstall' in line for line in ran)
        step.output = '' if healed else f'maturin failed\n{_BROKEN}'
        return 0 if healed else 1

    monkeypatch.setattr(tick, 'build', build)
    assert tick.prep_build('alpha', home=tmp_path, config=machine) == 0
    assert len(builds) == 2
    assert sum('rustup toolchain uninstall' in line for line in ran) == 1
    assert prep.proven(checkout) == {'cargo'}

    _other, machine, ran = _broken_node(tmp_path / 'b', monkeypatch, heals=True)
    monkeypatch.setattr(tick, '_said', lambda *_a: '')
    monkeypatch.setattr(tick, '_runs', lambda *_a: True)

    def failing(step: steps.Step, *_a: object) -> int:
        step.output = 'link error'
        return 1

    monkeypatch.setattr(tick, 'build', failing)
    assert tick.prep_build('alpha', home=tmp_path, config=machine) == 1
    assert not any('rustup toolchain uninstall' in line for line in ran)
