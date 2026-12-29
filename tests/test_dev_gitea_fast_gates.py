"""GITEA COLLABORATION v2 (user ruling 2026-11-27): the cluster owns tests/cargo, the light runner the fast gates.

(a) A Gitea commit tracking a Cargo workspace NEEDS ``tests/cargo`` -- derived at the candidate source, since no Actions
job derives it there. A cluster seat produces it through the part's own entry and items; a box seat or an Actions job
runs its own producer, ``verify --part cargo``, never the repo's pytest door. (b) forge-a1's light runner posts
security and the head gates through ``gates.yml`` (no pytest, no cargo), and the HPC serve tick then runs neither.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from _roles_fixtures import EVERY_CI, HPC_REPO, carry
from lab_commons.hpc.config import Config

from dev_lab.dev import (
    cargoargv,
    cargostep,
    cargowall,
    ciworkflows,
    forgeclaim,
    forgeschedule,
    forgeservesteps,
    forgeslurm,
    jobparts,
    partproducer,
)
from dev_lab.dev._forgebackends import GITEA, GITHUB
from dev_lab.dev.forgestatus import CommitStatus

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_lab.dev.forgework import Client


def _git(root: Path, *args: str) -> str:
    git = shutil.which('git') or 'git'
    done = subprocess.run([git, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', check=True)
    return done.stdout.strip()


def _commit(root: Path, files: dict[str, str]) -> str:
    root.mkdir(parents=True, exist_ok=True)
    if not (root / '.git').exists():
        _git(root, 'init', '-q')
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding='utf-8')
    _git(root, 'add', '-A')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '--no-verify', '-m', 'c')
    return _git(root, 'rev-parse', 'HEAD')


_RUST = {'rust/Cargo.toml': '[workspace]\nmembers = ["crates/a"]\n', 'rust/crates/a/Cargo.toml': '[package]\n'}


def test_a_commit_s_workspaces_are_read_from_git_at_that_commit(tmp_path: Path) -> None:
    """PLANTED CONTROL, both sides: the same repo before and after Rust lands; an unknown sha reads none."""
    bare = _commit(tmp_path, {'pyproject.toml': ''})
    rust = _commit(tmp_path, _RUST)
    assert cargostep.workspaces_at(tmp_path, bare) == ()
    assert cargostep.workspaces_at(tmp_path, rust) == ('rust/Cargo.toml',)
    assert cargostep.workspaces_at(tmp_path, '0' * 40) == ()
    many = _commit(tmp_path, {f'rust/crates/m{i}/Cargo.toml': '[package]\n' for i in range(12)})
    spawned: list[object] = []
    real = subprocess.run

    def counted(*args: object, **kwargs: object) -> object:
        spawned.append(args[0])
        return cast('Callable[..., object]', real)(*args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(subprocess, 'run', counted)
        assert cargostep.workspaces_at(tmp_path, many) == ('rust/Cargo.toml',)
    assert len(spawned) == 2, (
        f'13 manifests are read in ONE cat-file, not one git show each (forge queue #2059): {spawned}'
    )
    root_only = _commit(tmp_path / 'other', {'Cargo.toml': '[package]\nname = "p"\n'})
    other = tmp_path / 'other'
    spawned.clear()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(subprocess, 'run', counted)
        cargostep.prefetch(tmp_path, [bare, rust, many, '0' * 40])
        cargostep.prefetch(other, [root_only])
        held = [cargostep.workspaces_at(tmp_path, sha) for sha in (bare, rust, many)]
        held.append(cargostep.workspaces_at(other, root_only))
    assert held == [(), ('rust/Cargo.toml',), ('rust/Cargo.toml',), ('Cargo.toml',)], 'prefetch answers as the read'
    assert len(spawned) <= 8, f'at most four git processes per prefetch whatever the sha count, none per ask: {spawned}'
    assert cargostep.items(tmp_path, rust) == [
        {'manifest': 'rust/Cargo.toml', 'command': command, 'node': f'cargo {command} rust/Cargo.toml'}
        for command in cargostep.COMMANDS
    ]
    # v1 #1 (62854): lab_commons.hpc keys every collected entry item by its 'node'; one without it killed the gather
    expected = {'manifest': 'rust/Cargo.toml', 'command': 'doc', 'node': 'cargo doc rust/Cargo.toml'}
    assert expected in cargostep.items(tmp_path, rust)


@pytest.mark.parametrize(
    ('backend', 'files', 'cargo'),
    [(GITEA, _RUST, True), (GITEA, {'pyproject.toml': ''}, False), (GITHUB, _RUST, False)],
    ids=['gitea-with-rust', 'gitea-without-rust', 'github-matrix-derives-it'],
)
def test_the_candidate_source_derives_cargo_for_a_gitea_rust_commit_alone(
    tmp_path: Path, backend: object, files: dict[str, str], *, cargo: bool
) -> None:
    sha = _commit(tmp_path, files)
    needed = forgeschedule._with_cargo(tmp_path, cast('Client', SimpleNamespace(backend=backend)), sha, ['base'])
    assert needed == (['base', cargostep.PART] if cargo else ['base'])


def _status(state: str, description: str) -> CommitStatus:
    return CommitStatus(context='tests/cargo', state=state, description=description, url='')


def test_the_cluster_submits_the_cargo_part_with_its_own_entry_and_items(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """lab-commons pr/toolchain/arch-part-entry: the cargo part's items are cargostep's, never pytest ids.

    PLANTED CONTROL: a pytest part is submitted with neither, so lab-commons collects its pytest ids.
    """
    seen: list[Any] = []
    monkeypatch.setattr(forgeslurm, 'vocabulary_at', lambda _root, _sha: None)
    monkeypatch.setattr(forgeslurm, 'seat_builds', lambda _root, _sha: None)
    monkeypatch.setattr(cargowall, 'cold_priced', lambda _part, builds, _root, _sha: builds)  # its own test pins it
    monkeypatch.setattr(forgeslurm, 'scoped_files', lambda _root, _run: None)
    # this kit's lab-commons predates RunSpec.entry/items (arch-part-entry): the spec's keywords are what is pinned
    monkeypatch.setattr(forgeslurm, 'RunSpec', lambda **kw: SimpleNamespace(**{'entry': '', 'items': '', **kw}))
    monkeypatch.setattr(forgeslurm, 'submit_run', lambda spec, *_a, **_k: seen.append(spec) or {'rounds': []})
    cluster = forgeslurm.SlurmCluster(tmp_path, cast('Any', SimpleNamespace(grants=[])), Config(), lambda _g: None)
    for part in (cargostep.PART, 'base'):
        run: Any = SimpleNamespace(
            sha='a' * 40, repo_url='https://g/o/r.git', collect='', platform=part, scope='', ref='pr/x', request=''
        )
        cluster.submit(run)
    cargo, base = seen
    assert (cargo.entry, cargo.items) == ('dev_lab.dev.cargostep:run_item', 'dev_lab.dev.cargostep:items')
    assert (base.entry, base.items) == ('', '')


def test_the_cargo_item_runs_one_command_and_a_red_returns_naming_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: a red RETURNS its exit and reason (REJECTED, a decided red) naming the run.

    #2003: the item's output is captured (:func:`~dev_lab.dev._cargo_failures.item_result`) so the record names a
    failing test, not a bare ``exited N``; no cargo raises. #2032: clippy runs ``--message-format=json``, so the
    red is one JSON finding and the raise names its ``<lint>@<file>`` cell.
    """
    finding = {
        'code': {'code': 'clippy::unwrap_used'},
        'level': 'error',
        'message': 'used `unwrap()`',
        'rendered': 'error: used `unwrap()`',
        'spans': [{'file_name': 'src/lib.rs', 'is_primary': True}],
    }
    output = json.dumps({'reason': 'compiler-message', 'message': finding})
    seen: list[list[str]] = []
    monkeypatch.setattr(cargostep.shutil, 'which', lambda name: f'/bin/{name}')

    def spawn(argv: list[str], *, cwd: Path, keep: Path, wall_s: float) -> tuple[int, str]:
        del cwd, keep, wall_s
        seen.append(argv)
        return 101, output

    monkeypatch.setattr(cargostep, 'spawn_captured', spawn)
    failed = cargostep.run_item({'manifest': 'rust/Cargo.toml', 'command': 'clippy'})
    node = 'cargo clippy rust/Cargo.toml'
    said = (
        f'{node} exited 101: 1 finding(s): clippy::unwrap_used@src/lib.rs\n'
        'clippy::unwrap_used@src/lib.rs -- error: used `unwrap()`'
    )
    failures = {f'{node}::clippy::unwrap_used@src/lib.rs': 'error: used `unwrap()`'}
    reason = {'kind': 'finding', 'text': said}
    assert failed == {
        'exit': 101,
        'node': node,
        'reason': reason | {'kind': failed['reason']['kind']},
        'failures': failures,
    }
    assert failed['reason']['text'] == said
    assert seen == [cargoargv.argv('/bin/cargo', 'rust/Cargo.toml', 'clippy')]
    monkeypatch.setattr(cargostep.shutil, 'which', lambda _name: None)
    with pytest.raises(FileNotFoundError, match='no cargo'):
        cargostep.run_item({'manifest': 'rust/Cargo.toml', 'command': 'test'})


_RUNNER_DOOR = '[tool.lab_commons.tests]\nproduce = ["scripts/gate/runner.py", "measure", "--part", "{part}"]\n'


def test_a_box_seat_runs_the_cargo_part_s_own_producer_never_the_repo_s_pytest_door(tmp_path: Path) -> None:
    """Live 2026-11-28 (a consumer's Gitea forge): ``tests/cargo`` ran the repo's declared pytest door.

    ``runner.py measure --part cargo`` selects pytest need-set ``cargo``, collects nothing and is released
    ``inconclusive (exit 3) -- no part``; requeued, claimed again: no merge could land. The cargo part is dev-lab's
    own (T8), so whatever door a repo declares, it runs ``verify --part cargo`` (:func:`cargostep.produce`).

    PLANTED CONTROL: a pytest part on the same seat keeps the declared door.
    """
    sha = _commit(tmp_path, {'pyproject.toml': _RUNNER_DOOR, **_RUST})

    def argv_of(part: str) -> tuple[str, ...]:
        work = forgeclaim.Work(ref='pr/x', sha=sha, platform=part, state=forgeclaim.OPEN)
        return partproducer.work_producer(tmp_path, work, hpc=False).argv

    assert argv_of(cargostep.PART) == ('-m', 'dev_lab.dev.verify', '--part', cargostep.PART)
    assert argv_of('base') == ('scripts/gate/runner.py', 'measure', '--part', 'base')


def test_an_actions_job_runs_the_cargo_part_s_own_producer_never_the_repo_s_pytest_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hosted cargo row (dev-lab#1033) runs the same producer a box seat does.

    PLANTED CONTROL: a pytest part's job keeps the declared door.
    """
    sha = _commit(tmp_path, {'pyproject.toml': _RUNNER_DOOR, **_RUST})
    ran: list[list[str]] = []
    real = jobparts._door.run  # one module object: the declaration is read through it with git, at the sha

    def run(argv: list[str], **kwargs: object) -> object:
        if Path(argv[0]).stem == 'git':
            return real(argv, **cast('dict[str, Any]', kwargs))
        ran.append(argv[1:])
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(jobparts, 'head_sha', lambda _root: sha)
    monkeypatch.setattr(jobparts._door, 'run', run)
    monkeypatch.setattr(jobparts, 'deliver_unit', lambda *_a: ())
    monkeypatch.setattr(jobparts, 'reads_settled', lambda *_a: True)
    for part in (cargostep.PART, 'base'):
        jobparts.produce(tmp_path, part, cast('Client', None), env={})
    assert ran == [
        ['-m', 'dev_lab.dev.verify', '--part', cargostep.PART],
        ['scripts/gate/runner.py', 'measure', '--part', 'base'],
    ]


def _gitea_repo(root: Path, layer: str = '') -> Path:
    (root / 'pyproject.toml').write_text('[tool.dev_lab.ci."review.yml"]\n' + layer, encoding='utf-8')
    return root


def _heavy_words(workflow: dict[str, Any]) -> set[str]:
    text = json.dumps(workflow)
    return {word for word in ('pytest', 'cargo', 'dev_lab.dev.verify', 'jobparts') if word in text}


def test_the_gates_workflow_runs_the_fast_gates_on_light_and_never_pytest_or_cargo(tmp_path: Path) -> None:
    gates = ciworkflows.workflows(_gitea_repo(tmp_path))[ciworkflows.GATES]
    (job,) = gates['jobs'].values()
    assert job['runs-on'] == ciworkflows.LIGHT
    assert set(gates['on']) == {'pull_request_target'}, 'the BASE workflow runs: a PR cannot post its own gates'
    runs = '\n'.join(step.get('run', '') for step in job['steps'])
    for gate in ('ruff" check', 'ruff" format --check', 'typos', 'ciworkflows check', 'headgate run', 'security run'):
        assert gate in runs, gate
    assert _heavy_words(gates) == set()


def test_the_heavy_word_detector_says_no_on_a_planted_pytest_step(tmp_path: Path) -> None:
    """PLANTED CONTROL for the test above: a layer slipping pytest and cargo into the gates job is caught."""
    layer = '[tool.dev_lab.ci."gates.yml".jobs.gates.env]\nSLIPPED = "uv run pytest && cargo test"\n'
    gates = ciworkflows.workflows(_gitea_repo(tmp_path, layer))[ciworkflows.GATES]
    assert _heavy_words(gates) == {'pytest', 'cargo'}


def test_the_merger_follows_the_gates_workflow_too(tmp_path: Path) -> None:
    rendered = ciworkflows.workflows(_gitea_repo(tmp_path))
    assert 'Gates' in rendered['merge.yml']['on']['workflow_run']['workflows']


def test_light_gates_is_a_gitea_repo_whose_merge_is_on_ci(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL, both sides: merge bound to the HPC executor renders no gates, so the serve keeps them."""
    root = _gitea_repo(tmp_path)
    carry(monkeypatch, EVERY_CI)
    assert ciworkflows.light_gates(root)
    carry(monkeypatch, HPC_REPO)
    assert not ciworkflows.light_gates(root)
    github = tmp_path / 'gh'
    github.mkdir()
    (github / 'pyproject.toml').write_text('[tool.dev_lab.ci."ci.yml"]\n', encoding='utf-8')
    carry(monkeypatch, EVERY_CI)
    assert not ciworkflows.light_gates(github)


@pytest.mark.parametrize('light', [True, False])
def test_the_serve_tick_runs_security_and_head_gates_only_without_the_light_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, light: bool
) -> None:
    calls: dict[str, Any] = {}
    monkeypatch.setattr(forgeservesteps.ciworkflows, 'light_gates', lambda _root: light)
    monkeypatch.setattr(forgeservesteps, 'observe', lambda *_a, **_k: [])
    monkeypatch.setattr(forgeservesteps, 'load_policy', lambda _root: SimpleNamespace(integration='integrate/main'))

    def ticked(*_a: object, **kw: object) -> object:
        calls['head_gates'] = kw['head_gates']
        return SimpleNamespace(lines=(), said=())

    monkeypatch.setattr(forgeservesteps, 'integration_tick', ticked)
    monkeypatch.setattr(forgeservesteps, 'ready_when_current', lambda *_a, **_k: [])
    monkeypatch.setattr(forgeservesteps, 'upper_ready', lambda *_a, **_k: [])
    monkeypatch.setattr(forgeservesteps, 'security_step', lambda *_a, **_k: calls.setdefault('security', True))
    for name in ('break_glass', 'scarce_red', 'sync_alarms', 'idle_drafts', 'orphans', 'late_reviews'):
        monkeypatch.setattr(forgeservesteps, name, lambda *_a, **_k: [])
    monkeypatch.setattr(forgeservesteps, 'forge_now', lambda _b: None)
    monkeypatch.setattr(forgeservesteps, 'declared_wait', lambda _r: None)
    said: list[str] = []
    forgeservesteps.prompt(tmp_path, 'o/r', cast('Client', None), say=said.append, alarm=lambda _a: None, host='h')
    assert calls['head_gates'] is not light
    assert calls.get('security', False) is not light
    assert any('light runner' in line for line in said) is light


def test_an_unreadable_gates_render_keeps_the_gates_on_the_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_root: Path) -> bool:
        msg = 'no family layer'
        raise ValueError(msg)

    monkeypatch.setattr(forgeservesteps.ciworkflows, 'light_gates', broken)
    said: list[str] = []
    assert forgeservesteps.gates_on_light(Path(), say=said.append) is False
    assert 'no family layer' in said[0]


def test_a_repo_gated_by_its_merge_checks_renders_no_gates_workflow(tmp_path: Path) -> None:
    """PLANTED CONTROL, both sides: a repo declaring ``merge_checks`` renders no gates.yml.

    They replace the head gates and security as the merge's wait (user ruling 2026-11-12), so the gates job posts
    nothing the merge reads -- and a lockless manifest cannot install its door; the merger follows only the PR's
    own checks.
    """
    assert ciworkflows.GATES in ciworkflows.workflows(_gitea_repo(tmp_path))
    manifest = tmp_path / 'manifest'
    manifest.mkdir()
    layer = '[tool.dev_lab.integrator]\ntrunk = "main"\nintegration = "main"\nmerge_checks = ["check / check"]\n'
    rendered = ciworkflows.workflows(_gitea_repo(manifest, layer))
    assert ciworkflows.GATES not in rendered
    assert 'Gates' not in json.dumps(rendered.get('merge.yml', {}))


def test_a_stale_rendered_gates_file_is_drift_whose_door_is_the_render(tmp_path: Path) -> None:
    """PLANTED CONTROL: the gates.yml an earlier render left is named stale (not hand-written); a render removes it."""
    layer = '[tool.dev_lab.integrator]\ntrunk = "main"\nintegration = "main"\nmerge_checks = ["check / check"]\n'
    root = _gitea_repo(tmp_path, layer)
    ciworkflows.write(root)
    stale = root / ciworkflows.WORKFLOW_DIRS['gitea'] / ciworkflows.GATES
    stale.write_text(f'{ciworkflows.STAMP}\n{{}}\n', encoding='utf-8')
    (said,) = ciworkflows.drift(root)
    assert said.startswith(str(stale))
    assert 're-render' in said
    ciworkflows.write(root)
    assert not stale.exists()
    assert ciworkflows.drift(root) == []
