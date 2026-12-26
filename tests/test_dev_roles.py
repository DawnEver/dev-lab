"""WHO PERFORMS EACH FORGE ROLE is the family's binding, read by one mechanism (toolchain D73).

Every refusal is planted beside the clean case it must not fire on, so each guard is shown able to say no. The
family layer here is a PLANTED fixture -- its cluster, accounts and hosts are invented; dev-lab names none of ours.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any, Final

import pytest
from _ops_fixtures import git
from lab_commons.config import CONFIG_ENV

from dev_lab.dev import ciworkflowshape
from dev_lab.dev.ciworkflows import placed, render
from dev_lab.dev.ciworkflowshape import role_jobs
from dev_lab.dev.rolecheck import CI_WORKFLOW, host_refusals, repo_refusals
from dev_lab.dev.roles import (
    CI,
    HOST,
    HPC,
    ROLES,
    ROLES_ENV,
    Executor,
    Roles,
    Unbound,
    accounts,
    machine_layer,
    optional_needs_at,
    optional_needs_each,
    optional_needs_from,
    optional_parts,
    producible,
    retired_keys,
    roles_at,
    roles_for,
    roles_of_url,
)
from dev_lab.dev.roles import host_refusals as role_host_refusals
from dev_lab.ops.configcheck import check_roles

ROOT: Final = Path(__file__).resolve().parents[1]
OWN: Final = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')


def _without_native(text: str) -> str:
    """*text* with its ``[tool.dev_lab.native]`` tables dropped: the wheels render on GitHub Actions only."""
    kept, inside = [], False
    for line in text.splitlines(keepends=True):
        if line.startswith('['):
            inside = line.startswith('[tool.dev_lab.native')
        if not inside:
            kept.append(line)
    return ''.join(kept)


#: This repo as a Gitea repo would declare it: no wheels, which only GitHub Actions builds (nativewheels).
OWN_GITEA: Final = _without_native(OWN)

#: A planted family layer: one cluster, a verification and a research account, two ops hosts.
FAMILY: Final = """
[hpc.clusters.alpha]
hosts = ["login.alpha.example"]
slurm_accounts = { free = { billed = false } }

[[hpc.grant]]
user = "vera"
cluster = "alpha"
slurm_account = "free"
role = "verification"

[[hpc.grant]]
user = "rhea"
cluster = "alpha"
slurm_account = "free"
role = "research"

[roles.github]
tests = "ci"
review = { host = "judgehost" }
merge = "ci"
promote = "ci"
prune = "ci"
relock = { host = "relockhost" }

[roles.gitea]
tests = { hpc = "alpha", role = "verification" }
review = { host = "judgehost" }
merge = { hpc = "alpha", role = "verification" }
promote = { host = "promotehost" }
prune = { hpc = "alpha", role = "verification" }
relock = { host = "relockhost" }
"""
LAYER: Final = tomllib.loads(FAMILY)
#: Every role on CI but review, which the judge host performs: a planted GitHub repo.
GITHUB: Final = Roles.of_kinds(tests=CI, review=HOST, merge=CI, promote=CI, prune=CI)
#: No role on CI: a planted Gitea repo of the HPC.
GITEA: Final = Roles.of_kinds(tests=HPC, review=HOST, merge=HPC, promote=HOST, prune=HPC, relock=HOST)
EVERY_CI: Final = Roles.of_kinds(**dict.fromkeys(ROLES, CI))


def _layer(**changed: object) -> dict[str, Any]:
    layer = tomllib.loads(FAMILY)
    for forge, table in changed.items():
        layer['roles'][forge] = table
    return layer


# -- the reader ------------------------------------------------------------------------------------------------------


def test_each_forge_binds_its_roles_and_an_hpc_binding_resolves_through_its_grants() -> None:
    gitea = roles_for(LAYER, 'gitea', 'team/app')
    assert gitea.of('tests') == Executor(HPC, cluster='alpha', grant_role='verification')
    assert accounts(gitea.of('tests'), LAYER) == ('vera',)  # PLANTED CONTROL: rhea is research, never named
    assert gitea.of('promote') == Executor(HOST, host='promotehost')
    assert roles_for(LAYER, 'github', 'owner/lib').env() == GITHUB.env()


def test_a_repo_override_binds_one_repo_over_its_forge() -> None:
    layer = tomllib.loads(FAMILY + '\n[roles.repos."team/odd"]\ntests = "ci"\n')
    assert roles_for(layer, 'gitea', 'team/odd').kind('tests') == CI
    assert roles_for(layer, 'gitea', 'team/app').kind('tests') == HPC


def test_an_unbound_role_is_refused_naming_both_tables() -> None:
    layer = _layer(github={'tests': 'ci', 'review': 'ci', 'merge': 'ci', 'promote': 'ci'})
    with pytest.raises(Unbound, match=r'prune is unbound -- bind it in \[roles\.github\] or \[roles\.repos\."o/x"\]'):
        roles_for(layer, 'github', 'o/x').of('prune')


def test_no_roles_table_is_refused_naming_the_table_to_add() -> None:
    with pytest.raises(Unbound, match=r'declares no \[roles\]: bind every role of gitea repos in \[roles\.gitea\]'):
        roles_for({}, 'gitea', 'team/app')


@pytest.mark.parametrize(
    ('role', 'value', 'match'),
    [
        ('promote', {'hpc': 'alpha', 'role': 'verification'}, r'promote is performed by \[.ci., .host.\] alone'),
        ('tests', {'host': 'judgehost'}, r'tests is performed by \[.ci., .hpc.\] alone'),
        ('tests', {'hpc': 'alpha', 'role': 'nobody'}, r'resolves to no account: declare a \[\[hpc\.grant\]\]'),
        ('tests', {'hpc': 'beta', 'role': 'verification'}, r'resolves to no account'),
        ('tests', 'actions', r'is no binding: write "ci"'),
        ('tests', {'host': ''}, r'is no binding'),
    ],
)
def test_a_binding_its_role_cannot_take_or_the_family_cannot_resolve_is_refused(
    role: str, value: object, match: str
) -> None:
    table = dict(LAYER['roles']['gitea'])
    table[role] = value
    with pytest.raises(Unbound, match=match):
        roles_for(_layer(gitea=table), 'gitea', 'team/app').of(role)


def test_an_unknown_role_is_refused() -> None:
    table = {**LAYER['roles']['github'], 'deploy': 'ci'}
    with pytest.raises(Unbound, match=r"unknown roles \['deploy'\]"):
        roles_for(_layer(github=table), 'github', 'o/x')


def test_a_ci_job_reads_the_kinds_its_render_carried(tmp_path: Path) -> None:
    assert roles_at(tmp_path, layer={}, env={ROLES_ENV: GITEA.env()}).env() == GITEA.env()


def test_no_layer_and_nothing_carried_is_refused_naming_the_family_table(tmp_path: Path) -> None:
    with pytest.raises(Unbound, match=r'no family layer on this machine and no DEV_LAB_ROLES carried'):
        roles_at(tmp_path, layer={}, env={})
    with pytest.raises(Unbound, match=r'stale workflow.*python -m dev_lab\.dev\.ciworkflows render'):
        roles_at(tmp_path, layer={}, env={'CI': 'true'})
    with pytest.raises(Unbound) as off_ci:  # planted control: off a CI job the CI door is not named
        roles_at(tmp_path, layer={}, env={})
    assert 'ciworkflows' not in str(off_ci.value)
    with pytest.raises(Unbound, match='re-render the workflows'):
        roles_at(tmp_path, layer={}, env={ROLES_ENV: json.dumps({'tests': 'ci'})})


def test_a_checkout_is_bound_by_its_origin(tmp_path: Path) -> None:
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'remote', 'add', 'origin', 'https://forge.example/team/app.git')
    assert roles_at(tmp_path, layer=LAYER, env={}).env() == GITEA.env()  # a non-GitHub host is a Gitea forge


# -- the host duties and the hosts' lists (configcheck) ---------------------------------------------------------------


def test_a_host_binding_needs_a_host_file_carrying_the_duty() -> None:
    cards: dict[str, Any] = {
        'judgehost': {'ops': {'judge': {}}},
        'promotehost': {'ops': {'promote': {}}},
        'relockhost': {'ops': {'relock': {}}},
    }
    assert role_host_refusals(LAYER, cards) == []
    del cards['promotehost']['ops']['promote']
    del cards['relockhost']['ops']['relock']
    assert role_host_refusals(LAYER, cards) == [
        '[roles.github] relock = { host = "relockhost" }: that host carries no [ops.relock]',
        '[roles.gitea] promote = { host = "promotehost" }: that host carries no [ops.promote]',
        '[roles.gitea] relock = { host = "relockhost" }: that host carries no [ops.relock]',
    ]
    lone = role_host_refusals(LAYER, {'promotehost': {'ops': {'promote': {}}}})
    assert lone[0].endswith('no host file declares that host')


def test_every_forge_relocks_on_its_bound_host() -> None:
    """User ruling 2026-12-09 (one relock producer): GitHub alike -- the ops host's [ops.relock] duty."""
    assert roles_for(LAYER, 'gitea', 'team/app').of('relock') == Executor(HOST, host='relockhost')
    assert roles_for(LAYER, 'github', 'owner/lib').of('relock') == Executor(HOST, host='relockhost')


def test_a_github_repo_with_no_relock_binding_is_refused_naming_the_door() -> None:
    """No forge defaults its relock: GitHub's relock.yml is retired (user ruling 2026-12-09)."""
    table = {role: value for role, value in LAYER['roles']['github'].items() if role != 'relock'}
    with pytest.raises(Unbound, match=r'relock is unbound -- bind it in \[roles\.github\].*carries \[ops\.relock\]'):
        roles_for(_layer(github=table), 'github', 'owner/lib').of('relock')


def test_a_gitea_repo_with_no_relock_binding_is_refused_naming_the_door() -> None:
    table = {role: value for role, value in LAYER['roles']['gitea'].items() if role != 'relock'}
    with pytest.raises(Unbound, match=r'relock is unbound -- bind it in \[roles\.gitea\].*carries \[ops\.relock\]'):
        roles_for(_layer(gitea=table), 'gitea', 'team/app').of('relock')


def test_a_reader_asking_one_role_never_resolves_an_unbound_other() -> None:
    """Measured 2026-12-07: ``forge queue`` (a read asking ``tests``) exited 1 because ``relock`` was unbound.

    PLANTED CONTROL: asking the unbound role itself still refuses, naming its door.
    """
    table = {role: value for role, value in LAYER['roles']['gitea'].items() if role != 'relock'}
    roles = roles_for(_layer(gitea=table), 'gitea', 'team/app')
    assert roles.kind('tests') == HPC
    with pytest.raises(Unbound, match='relock is unbound'):
        roles.kind('relock')


@pytest.mark.parametrize(('forge', 'repo'), [('gitea', 'team/app'), ('github', 'owner/lib')])
def test_a_relock_on_ci_is_refused_on_every_forge(forge: str, repo: str) -> None:
    table = {**LAYER['roles'][forge], 'relock': 'ci'}
    with pytest.raises(Unbound, match=r"relock is performed by \['host'\] alone"):
        roles_for(_layer(**{forge: table}), forge, repo).of('relock')


def test_a_hosts_list_is_the_binding_or_refused(tmp_path: Path) -> None:
    family = tmp_path / 'family.toml'
    family.write_text(FAMILY, encoding='utf-8')
    judge = tmp_path / 'judgehost.toml'
    promote = tmp_path / 'promotehost.toml'
    judge.write_text('[ops.judge]\nrepos = ["https://forge.example/team/app"]\n', encoding='utf-8')
    promote.write_text('[ops]\nrepos = ["https://forge.example/team/app.git"]\n[ops.promote]\n', encoding='utf-8')
    relock = tmp_path / 'relockhost.toml'
    relock.write_text('[ops.relock]\nrepos = ["https://forge.example/team/app.git"]\n', encoding='utf-8')
    assert check_roles(family, [judge, promote, relock]) == []
    promote.write_text('[ops]\nrepos = ["https://github.com/owner/lib.git"]\n[ops.promote]\n', encoding='utf-8')
    relock.write_text('[ops.relock]\nrepos = ["https://github.com/owner/lib.git"]\n', encoding='utf-8')
    assert check_roles(family, [judge, promote, relock]) == [
        (
            'promotehost: [ops] repos lists https://github.com/owner/lib.git, whose promote the family binds to '
            '"ci": the binding is the source'
        ),
    ], 'a GitHub repo relocks on its bound host too (user ruling 2026-12-09)'


# -- the retired placements --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('text', 'key'),
    [
        ('[tool.dev_lab.protection]\nproducer = "hpc"\n', 'protection] producer'),
        ('[tool.dev_lab.review]\nwhere = "judge"\n', 'review] where'),
        ('[tool.dev_lab.ci."merge.yml"]\n', 'ci] merge.yml'),
    ],
)
def test_a_repo_declaring_a_placement_is_refused_with_its_migration(text: str, key: str) -> None:
    (found,) = retired_keys(text, 'x')
    assert f'`[tool.dev_lab.{key}` is retired' in found
    assert '[roles.' in found


def test_this_repo_declares_no_placement() -> None:
    """PLANTED CONTROL for the refusals above: dev-lab's own pyproject is clean."""
    assert retired_keys(OWN, 'dev-lab') == []


# -- the render -------------------------------------------------------------------------------------------------------


def test_a_gitea_repo_off_ci_renders_no_workflow() -> None:
    """D77: the judge prepares its own bundle, so a Gitea repo of the HPC and a judge renders no lifecycle workflow.

    Nor a relock, on any forge: its ops host relocks it (user rulings D139, 2026-12-09).

    PLANTED CONTROL: the same Gitea repo with every role on the forge's CI renders, and GitHub's ``ci.yml`` does.
    """
    assert set(placed(OWN_GITEA, 'x', 'gitea', GITEA)) == set()
    assert 'relock.yml' not in placed(OWN_GITEA, 'x', 'gitea', EVERY_CI), 'a Gitea repo carries no relock workflow'
    assert 'relock.yml' not in placed(OWN, 'x', 'github', EVERY_CI), 'nor a GitHub repo (user ruling 2026-12-09)'
    assert placed(OWN_GITEA, 'x', 'gitea', EVERY_CI), 'PLANTED CONTROL: on the forge CI the same Gitea repo renders'
    assert CI_WORKFLOW in placed(OWN, 'x', 'github', GITHUB)


def test_a_retired_workflow_still_declared_is_refused_by_name() -> None:
    """FORMATS-MIGRATE-ONCE: a repo still declaring the judge's old prepare workflow is told to delete it."""
    stale = OWN + '\n[tool.dev_lab.ci."review-prepare.yml"]\nforge = "github"\n'
    with pytest.raises(ValueError, match=r'retired workflow -- review-prepare.yml: the judge fetches each head'):
        placed(stale, 'x', 'github', GITHUB)
    assert 'review-prepare.yml' not in placed(OWN, 'x', 'github', GITHUB)  # PLANTED CONTROL: clean, it renders


def test_every_rendered_workflow_carries_the_kinds_its_job_reads() -> None:
    rendered = placed(OWN, 'x', 'github', GITHUB)
    assert CI_WORKFLOW in rendered
    wheels = {
        ciworkflowshape.WHEELS_WORKFLOW,
        ciworkflowshape.VENDOR_WHEELS_WORKFLOW,
    }  # bound to no role: built on Actions everywhere
    assert {flow['env'][ROLES_ENV] for name, (_, flow) in rendered.items() if name not in wheels} == {GITHUB.env()}
    assert all(ROLES_ENV not in render(rendered[name][1]) for name in wheels & set(rendered)), 'no wheel job reads it'


def test_a_mix_of_executors_no_workflow_can_hold_is_refused() -> None:
    mixed = Roles.of_kinds(tests=HPC, review=HOST, merge=CI, promote=CI, prune=CI)
    with pytest.raises(ValueError, match=r'needs .*whose role \[.tests.\] is not on ci here'):
        placed(OWN, 'x', 'github', mixed)


def test_a_job_naming_no_role_is_refused() -> None:
    with pytest.raises(ValueError, match=r"job 'x' names role = None"):
        role_jobs({'jobs': {'x': {'steps': []}}}, GITHUB, 'w')


def test_a_step_renders_only_where_its_own_role_is_on_ci() -> None:
    job = {'role': 'promote', 'steps': [{'name': 'promote'}, {'name': 'sweep', 'role': 'prune'}]}
    roles = Roles.of_kinds(tests=CI, review=CI, merge=CI, promote=CI, prune=HPC)
    kept = role_jobs({'jobs': {'promote': job}}, roles, 'w')
    assert [step['name'] for step in kept['jobs']['promote']['steps']] == ['promote']
    assert 'role' not in kept['jobs']['promote']


# -- the repo checks (rolecheck) --------------------------------------------------------------------------------------


def _repo(tmp_path: Path, text: str, roles: Roles, *, rendered: bool = True) -> Path:
    root = tmp_path / 'repo'
    root.mkdir(parents=True)
    (root / 'pyproject.toml').write_text(text, encoding='utf-8')
    if rendered:
        for name, (directory, workflow) in placed(text, str(root), 'github', roles).items():
            (root / directory).mkdir(parents=True, exist_ok=True)
            (root / directory / name).write_text(render(workflow), encoding='utf-8')
    return root


def test_a_planted_clean_ci_repo_is_not_refused(tmp_path: Path) -> None:
    assert repo_refusals(_repo(tmp_path, OWN, GITHUB), 'github', GITHUB) == []


def test_a_workflow_nothing_renders_is_refused(tmp_path: Path) -> None:
    root = _repo(tmp_path, OWN_GITEA, GITEA, rendered=False)
    assert repo_refusals(root, 'gitea', GITEA) == []
    (root / '.gitea' / 'workflows').mkdir(parents=True)
    (root / '.gitea' / 'workflows' / 'stray.yml').write_text('{}\n', encoding='utf-8')
    assert [line for line in repo_refusals(root, 'gitea', GITEA) if 'stray.yml' in line and 'nothing renders' in line]


def test_a_github_repo_whose_tests_are_off_ci_is_refused(tmp_path: Path) -> None:
    """GITHUB-TESTS-ON-ACTIONS at the repo: tests bound to a cluster on github.com is refused, naming the door.

    PLANTED CONTROL: the same binding on a Gitea repo is no such refusal.
    """
    root = _repo(tmp_path, OWN_GITEA, GITEA, rendered=False)
    refused = [line for line in repo_refusals(root, 'github', GITEA) if 'GITHUB-TESTS-ON-ACTIONS' in line]
    assert refused, refused
    assert '[tool.dev_lab.parts] hosted' in refused[0]
    assert not [line for line in repo_refusals(root, 'gitea', GITEA) if 'GITHUB-TESTS-ON-ACTIONS' in line]


def test_a_ci_repo_without_its_rendered_ci_is_refused(tmp_path: Path) -> None:
    root = _repo(tmp_path, OWN, GITHUB)
    (root / '.github' / 'workflows' / CI_WORKFLOW).unlink()
    assert [line for line in repo_refusals(root, 'github', GITHUB) if CI_WORKFLOW in line and 'not rendered' in line]


def test_a_ci_repo_declaring_what_only_the_hpc_queue_reads_is_refused(tmp_path: Path) -> None:
    root = _repo(tmp_path, OWN + '\n[tool.lab_commons.schedule]\nprior_cost = "1 h"\n', GITHUB)
    assert [line for line in repo_refusals(root, 'github', GITHUB) if 'tool.lab_commons.schedule' in line]


def test_a_required_part_no_executor_posts_is_refused(tmp_path: Path) -> None:
    text = OWN.replace('[tool.dev_lab.parts]\n', '[tool.dev_lab.parts]\nrequired = ["jmag"]\n', 1)
    root = _repo(tmp_path, text, GITHUB)
    found = [line for line in repo_refusals(root, 'github', GITHUB) if 'tests/jmag has no producer' in line]
    assert found
    assert 'declare them in [tool.dev_lab.parts] hosted (GITHUB-TESTS-ON-ACTIONS)' in found[0]


def test_a_catalogued_program_marker_outside_optional_needs_is_refused(tmp_path: Path) -> None:
    """D524 on D510: a vendor program never runs in a forge part, so its marker is a local need, naming the door.

    The programs are the lab-commons tool catalogue's names (jmag among them); an OS marker or a name the catalogue
    does not hold is no program. PLANTED CONTROL: the same marker declared an optional need is not refused.
    """
    planted = OWN.replace('resources = ["hostsconfig"]\n', 'resources = ["jmag", "solverx", "windows"]\n', 1)
    root = _repo(tmp_path, planted, GITHUB)
    refused = [line for line in repo_refusals(root, 'github', GITHUB) if 'D510' in line]
    door = (
        f'{root / "pyproject.toml"}: [tool.lab_commons.tests] resources names jmag, a catalogued third-party program '
        '(lab_commons.tools) -- add jmag to [tool.dev_lab.parts] optional_needs (D510: a vendor program never runs '
        'in a forge part)'
    )
    assert refused == [door]
    local = planted.replace('[tool.dev_lab.parts]\n', '[tool.dev_lab.parts]\noptional_needs = ["jmag"]\n', 1)
    (root / 'pyproject.toml').write_text(local, encoding='utf-8')
    assert not [line for line in repo_refusals(root, 'github', GITHUB) if 'D510' in line]


def test_a_retired_keys_is_one_of_the_repo_refusals(tmp_path: Path) -> None:
    root = _repo(tmp_path, OWN, GITHUB)
    assert repo_refusals(root, 'github', GITHUB) == []  # PLANTED CONTROL
    planted = OWN.replace('[tool.dev_lab.review]\n', '[tool.dev_lab.review]\nwhere = "judge"\n')
    (root / 'pyproject.toml').write_text(planted, encoding='utf-8')
    assert [line for line in repo_refusals(root, 'github', GITHUB) if 'review] where` is retired' in line]


def test_a_serve_table_on_a_host_that_is_no_hpc_account_is_refused() -> None:
    assert host_refusals('ws.toml', {'serve': {'parts': 'needs-a-resource'}, 'dev': {}})
    assert host_refusals('ada.toml', {'serve': {}, 'deploy': {'host': 'h'}}) == []
    assert host_refusals('ws.toml', {'dev': {}}) == []


def test_an_optional_part_is_named_and_still_producible_where_offered() -> None:
    optional = optional_needs_from('[tool.dev_lab.parts]\noptional_needs = ["jmag", "windows"]\n')
    rows = ['base', 'jmag', 'jmag+windows', 'heavy', 'base@windows']
    assert optional_parts(rows, optional) == {'jmag', 'jmag+windows'}
    assert producible(HPC, 'heavy', hosted=(), optional=optional)
    assert not producible(HPC, 'jmag', hosted=(), optional=optional)
    assert producible(CI, 'base@windows', hosted=(), optional=optional)
    assert not producible(CI, 'heavy', hosted=(), optional=optional)


# -- where a machine's binding is read (machine_layer) ---------------------------------------------------------------


def _machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    machine = tmp_path / 'machine.toml'
    machine.write_text(text, encoding='utf-8')
    monkeypatch.setenv(CONFIG_ENV, str(machine))


def test_a_rendered_machine_file_carrying_the_family_inline_binds_the_roles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dev machine or HPC account renders the family's tables INTO its machine file and declares no [family]."""
    _machine(tmp_path, monkeypatch, FAMILY)
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'remote', 'add', 'origin', 'https://forge.example/team/app.git')
    assert roles_at(tmp_path, env={}).env() == GITEA.env()


def test_an_ops_host_reads_the_family_file_its_machine_file_points_at(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    family = tmp_path / 'family.toml'
    family.write_text(FAMILY, encoding='utf-8')
    _machine(tmp_path, monkeypatch, f'[family]\nsource = "{family.as_posix()}"\n')
    assert roles_of_url('https://forge.example/team/app.git', env={}).env() == GITEA.env()


def test_a_machine_with_no_roles_reads_no_layer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: grants without [roles] are no binding -- the reader falls to the carried kinds, else refuses."""
    _machine(tmp_path, monkeypatch, '[hpc.clusters.c]\nhosts = ["login.example"]\n')
    assert machine_layer() == {}
    with pytest.raises(Unbound, match='no family layer on this machine'):
        roles_of_url('https://forge.example/team/app.git', env={})


def test_a_worktree_is_named_by_its_origin_not_its_path(tmp_path: Path) -> None:
    """A worktree lives at <repo>/.claude/worktrees/<name>: its repo is origin's, never `worktrees/<name>`."""
    tree = tmp_path / '.claude' / 'worktrees' / 'lane'
    tree.mkdir(parents=True)
    git(tree, 'init', '-q')
    git(tree, 'remote', 'add', 'origin', 'https://forge.example/team/app.git')
    with pytest.raises(Unbound, match=r'^team/app: no family layer') as refused:
        roles_at(tree, layer={}, env={})
    assert 'worktrees/lane' not in str(refused.value)


def test_a_checkout_with_no_origin_is_still_named_by_its_path(tmp_path: Path) -> None:
    """PLANTED CONTROL: with no remote to read, the path names the repo (a CI job's checkout reads carried kinds)."""
    tree = tmp_path / 'team' / 'app'
    tree.mkdir(parents=True)
    with pytest.raises(Unbound, match=r'^team/app: no family layer'):
        roles_at(tree, layer={}, env={})


def test_the_unbound_refusal_names_the_render_door_for_a_rendered_machine(tmp_path: Path) -> None:
    """A dev machine whose file predates [roles] heals by re-rendering it, not by hand-declaring [family]."""
    with pytest.raises(Unbound, match=r'devhost render --write'):
        roles_at(tmp_path, layer={}, env={})


def test_optional_needs_of_every_commit_come_from_one_batch_read_as_each_read_alone(tmp_path: Path) -> None:
    """v1 2026-12-08: two git processes per candidate for its pyproject (7 s of a queue read); now one for all.

    PLANTED CONTROLS: a commit with no pyproject, an unknown sha and a malformed declaration each name no need.
    """
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'config', 'user.email', 't@t')
    git(tmp_path, 'config', 'user.name', 't')
    (tmp_path / 'x').write_text('x', encoding='utf-8')
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-q', '-m', 'bare')
    bare = git(tmp_path, 'rev-parse', 'HEAD')
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.parts]\noptional_needs = ["jmag"]\n', encoding='utf-8')
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-q', '-m', 'declared')
    declared = git(tmp_path, 'rev-parse', 'HEAD')
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.parts]\noptional_needs = 3\n', encoding='utf-8')
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-q', '-m', 'malformed')
    malformed = git(tmp_path, 'rev-parse', 'HEAD')
    unknown = 'f' * 40
    shas = [bare, declared, malformed, unknown]
    each = optional_needs_each(tmp_path, shas)
    assert each == {sha: optional_needs_at(tmp_path, sha) for sha in shas}
    assert each[declared] == frozenset({'jmag'})
