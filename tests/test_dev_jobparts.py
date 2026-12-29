"""PARTS FROM WORKFLOW JOBS: the matrix a workflow fans out over, the absent parts, and the Actions token."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from _forge_fake import make_repo, run_git
from _forge_state import StateForge

from dev_lab.dev import (
    forgemergewaits,
    hostedjobs,
    hostedparts,
    jobparts,
    localpart,
    ostiers,
    partproducer,
    partrows,
    platformparts,
)
from dev_lab.dev.forge import NoCredential
from dev_lab.dev.forgeci import FAILED_JOB
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgestatus import CommitStatus, status_list, status_post
from dev_lab.dev.forgework import GITEA_ACTIONS_LOGIN
from dev_lab.dev.lanepolicy import FAMILY_MERGE_SYSTEMS
from dev_lab.dev.netverb import Attempt, Diagnosis, Report
from dev_lab.dev.producer import OUTCOME_VAR, Owner, delivered, full_suite_refusal, owner_of, unreachable

SHA = 'b' * 40
T0 = datetime(2026, 11, 1, tzinfo=UTC)

PYPROJECT = """
[tool.lab_commons.tests]
resources = ["femm", "windows"]
"""


@pytest.fixture(autouse=True)
def _empty_outbox(monkeypatch) -> None:
    """Every producer here is faked and queues nothing: its outbox is empty (the race test plants a held result)."""
    monkeypatch.setattr(jobparts, 'deliver_unit', lambda *_args, **_kwargs: [])


@pytest.mark.parametrize('code', [1, 2, 3, 4, -9])
def test_a_failed_collection_cannot_publish_a_partial_matrix(tmp_path: Path, monkeypatch, capsys, code: int) -> None:
    (tmp_path / 'pyproject.toml').write_text(PYPROJECT, encoding='utf-8')
    partial = 'tests/test_ok.py::test_ok\nERROR tests/test_broken.py - ImportError\n'
    monkeypatch.setattr(
        jobparts._door,
        'run',
        lambda *_args, **_kwargs: SimpleNamespace(returncode=code, stdout=partial, stderr=''),
    )
    forge = StateForge()
    monkeypatch.setattr(jobparts, 'client_for', lambda _root: forge)
    monkeypatch.setattr(jobparts, 'head_sha', lambda _root: SHA)
    assert jobparts.main(['matrix', '--root', str(tmp_path)]) == 1
    assert capsys.readouterr().out == '', 'a failed collection must not become a complete workflow manifest'
    (posted,) = status_list(forge, SHA)
    assert (posted.context, posted.state) == ('tests/base', 'error')
    assert posted.description.startswith(f'{jobparts.NO_MATRIX}: pytest collection failed')


def test_a_refused_error_post_still_says_the_collection_error_first_and_names_the_token(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """lab-commons, ai-lab: a 403 on the tests/base post hid the collection error behind a credential remedy."""
    (tmp_path / 'pyproject.toml').write_text(PYPROJECT, encoding='utf-8')

    def broken(_expression: str) -> list[str]:
        msg = "pytest collection failed with exit 2: ModuleNotFoundError: No module named 'gone'"
        raise ValueError(msg)

    def refused(*_args: object, **_kwargs: object) -> None:
        denied = Attempt(1, 403, 'Resource not accessible by integration', Diagnosis.FORGE_REFUSED)
        raise ForgeCallFailed(Report(('POST', 'statuses'), (denied,), 1))

    monkeypatch.setattr(jobparts, 'pytest_collector', lambda _root: broken)
    monkeypatch.setattr(jobparts, 'client_for', lambda _root: StateForge())
    monkeypatch.setattr(jobparts, 'head_sha', lambda _root: SHA)
    monkeypatch.setattr(jobparts, 'status_post', refused)
    assert jobparts.main(['matrix', '--root', str(tmp_path)]) == 1
    err = capsys.readouterr().err
    cause = err.index("No module named 'gone'")
    assert cause < err.index('refused'), 'the collection error comes first, the refused post after it'
    assert 'statuses: write' in err, "the refusal names the token's missing permission"


def test_no_matrix_is_a_named_merge_ready_refusal_never_an_endless_wait(tmp_path: Path, monkeypatch) -> None:
    """cc-market #29: the matrix came out empty, no part job ran, and merge-ready waited on tests/base forever."""
    (tmp_path / 'pyproject.toml').write_text(PYPROJECT, encoding='utf-8')
    forge = StateForge()
    assert 'not yet posted' in forgemergewaits.actions_wait(
        SHA, status_list(forge, SHA), systems=FAMILY_MERGE_SYSTEMS, hosted=()
    ), 'PLANTED CONTROL'

    def broken(_expression: str) -> list[str]:
        msg = 'pytest collection failed with exit 2'
        raise ValueError(msg)

    monkeypatch.setattr(jobparts, 'pytest_collector', lambda _root: broken)
    monkeypatch.setattr(jobparts, 'client_for', lambda _root: forge)
    monkeypatch.setattr(jobparts, 'head_sha', lambda _root: SHA)
    assert jobparts.main(['matrix', '--root', str(tmp_path), '--event', 'pull_request']) == 1
    waited = forgemergewaits.actions_wait(SHA, status_list(forge, SHA), systems=FAMILY_MERGE_SYSTEMS, hosted=())
    assert waited is not None
    assert 'not yet posted' not in waited
    assert jobparts.NO_MATRIX in waited


CC_MARKET = """
[tool.dev_lab.parts]
output = "output/logs"

[tool.lab_commons.tests]
produce = ["-m", "dev_lab.dev.commandpart", "{part}", "--", "node", "--test", "tests/*.test.mjs"]
"""


@pytest.mark.parametrize('event', ['pull_request', 'push'])
def test_a_command_part_repo_derives_base_without_collecting(tmp_path: Path, event: str) -> None:
    """cc-market's shape: a JS suite as the one command part; stray Python under it never decides its parts."""
    (tmp_path / 'pyproject.toml').write_text(CC_MARKET, encoding='utf-8')

    def broken(_expression: str) -> list[str]:
        msg = 'pytest collection failed with exit 2'
        raise ValueError(msg)

    found = jobparts.matrix(tmp_path, collect=broken, event=event, hosted=True)
    assert {row['part'] for row in found['include']} >= {'base'}
    (tmp_path / 'pyproject.toml').write_text(PYPROJECT, encoding='utf-8')
    with pytest.raises(ValueError, match='collection'):  # PLANTED CONTROL: a pytest repo still collects
        jobparts.matrix(tmp_path, collect=broken, event=event, hosted=True)


@pytest.mark.parametrize(
    ('code', 'output', 'expected'),
    [(0, 'tests/test_ok.py::test_ok\n', ['tests/test_ok.py::test_ok']), (0, '', []), (5, 'no tests collected\n', [])],
)
def test_a_complete_or_empty_collection_retains_its_original_ids(
    tmp_path: Path, monkeypatch, code, output, expected
) -> None:
    monkeypatch.setattr(
        jobparts._door,
        'run',
        lambda *_args, **_kwargs: SimpleNamespace(returncode=code, stdout=output, stderr=''),
    )
    assert jobparts.pytest_collector(tmp_path)('windows') == expected


def test_a_no_tests_exit_with_partial_ids_is_not_an_empty_collection(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        jobparts._door,
        'run',
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=5,
            stdout='tests/test_ok.py::test_ok\n',
            stderr='',
        ),
    )
    with pytest.raises(ValueError, match='collection'):
        jobparts.pytest_collector(tmp_path)('')


def test_a_failed_collection_names_pytests_own_error(tmp_path: Path, monkeypatch) -> None:
    """The refusal carries the cause -- pytest's error lines -- not only a hint to rerun collection."""
    output = (
        'tests/test_ok.py::test_ok\n'
        '==================================== ERRORS ====================================\n'
        '_____________ ERROR collecting tests/test_moved.py _____________\n'
        "E   ImportError: cannot import name 'gone' from 'pkg.mod'\n"
        '=========================== short test summary info ============================\n'
        'ERROR tests/test_moved.py\n'
        '!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!\n'
    )
    monkeypatch.setattr(
        jobparts._door,
        'run',
        lambda *_args, **_kwargs: SimpleNamespace(returncode=2, stdout=output, stderr=''),
    )
    with pytest.raises(ValueError, match='collection') as refused:
        jobparts.pytest_collector(tmp_path)('')
    assert "ImportError: cannot import name 'gone' from 'pkg.mod'" in str(refused.value)
    assert 'ERROR tests/test_moved.py' in str(refused.value)


def test_a_failed_collection_without_error_lines_names_its_stderr_tail(tmp_path: Path, monkeypatch) -> None:
    """A usage error (exit 4) prints no ERROR summary; its stderr is the cause."""
    monkeypatch.setattr(
        jobparts._door,
        'run',
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=4, stdout='', stderr='ERROR: usage: pytest\npytest: error: unrecognized arguments: --bogus\n'
        ),
    )
    with pytest.raises(ValueError, match='unrecognized arguments: --bogus'):
        jobparts.pytest_collector(tmp_path)('')


@pytest.mark.parametrize('disabled', ['autoload', 'explicit'])
def test_a_family_manifest_requires_actual_guard_nodes_even_when_plugin_loading_is_disabled(
    tmp_path: Path, monkeypatch, disabled: str
) -> None:
    root = make_repo(tmp_path, 'https://forge.example.org/team/app.git')
    (root / 'pyproject.toml').write_text(
        '[tool.lab_commons.tests]\nresources = []\n[tool.dev_lab.layout]\nmodule_unit = "code"\nmodule_limit = 300\n',
        encoding='utf-8',
    )
    (root / 'test_subject.py').write_text('def test_subject():\n    pass\n', encoding='utf-8')
    run_git(root, 'add', 'pyproject.toml', 'test_subject.py')
    if disabled == 'autoload':
        monkeypatch.setenv('PYTEST_DISABLE_PLUGIN_AUTOLOAD', '1')
        arguments = ()
    else:
        monkeypatch.delenv('PYTEST_DISABLE_PLUGIN_AUTOLOAD', raising=False)
        arguments = ('-p', 'no:dev_lab_family')
    with pytest.raises(ValueError, match=r'required.*family|family.*required'):
        jobparts.pytest_collector(root, arguments)('')


def test_required_family_checks_do_not_acquire_the_union_of_resource_probe_markers(tmp_path: Path, monkeypatch) -> None:
    root = make_repo(tmp_path, 'https://forge.example.org/team/app.git')
    (root / 'pyproject.toml').write_text(
        '[tool.lab_commons.tests]\nresources = ["windows", "linux"]\n'
        '[tool.dev_lab.layout]\nmodule_unit = "code"\nmodule_limit = 300\n'
        '[tool.pytest.ini_options]\n',  # the sandbox is its own pytest root, not the enclosing checkout
        encoding='utf-8',
    )
    (root / 'test_subject.py').write_text(
        'import pytest\n\ndef test_plain():\n    pass\n\n@pytest.mark.windows\ndef test_windows():\n    pass\n',
        encoding='utf-8',
    )
    run_git(root, 'add', '.')
    run_git(root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.org', 'commit', '-qm', 'fixture')
    monkeypatch.setenv('PYTEST_DISABLE_PLUGIN_AUTOLOAD', '1')
    collect = jobparts.pytest_collector(root, ('-p', 'dev_lab.pytest_family'))
    plain, windows = 'test_subject.py::test_plain', 'test_subject.py::test_windows'
    required = set(collect('')) - {plain, windows}
    assert required, 'the actual collection must retain its required family checks'
    owned = localpart.owners(root, 'HEAD', (), collect)
    assert owned[plain] == 'base'
    assert owned[windows] == 'windows'
    assert {owned[node] for node in required} == {'base'}, 'required checks are not a business resource union'


@pytest.mark.parametrize(
    ('part', 'runs_on'),
    [
        ('base', 'ubuntu-latest'),
        ('windows', 'windows-latest'),
        ('linux', 'ubuntu-latest'),
        ('macos', 'macos-latest'),
        ('femm+windows', None),
        ('femm', None),
    ],
)
def test_a_part_runs_on_a_hosted_runner_only_when_it_needs_no_more_than_an_os(part: str, runs_on: object) -> None:
    """User ruling 2026-11-11: GitHub wires Actions alone -- no self-hosted runner a workstation registers."""
    assert jobparts.runner_for(part) == runs_on


def test_a_heavy_part_is_kept_and_off_the_github_gate_and_a_secret_hosted_or_os_part_is_on_it() -> None:
    declared = {'live': hostedparts.Hosted(('live',))}
    parts = ['base', 'base@windows', 'windows', 'live', 'femm', 'femm+windows']
    assert jobparts.off_gate(parts, declared) == {'femm', 'femm+windows'}
    assert jobparts.rows('femm', 'push', {}) == [], 'no row: nothing posts it absent, no job waits on a workstation'


def test_the_matrix_is_every_need_set_the_collection_derives_and_base_always(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text(PYPROJECT, encoding='utf-8')
    carrying = {'': ['t::a', 't::w', 't::fw'], 'femm': ['t::fw'], 'windows': ['t::w', 't::fw']}
    found = jobparts.matrix(tmp_path, collect=carrying.__getitem__, event='pull_request', changed=['README.md'])
    assert found == {
        'include': [
            {'part': 'base', 'runs-on': 'ubuntu-latest'},
            *({'part': 'windows', 'runs-on': 'windows-latest', 'shard': f'{i}/4'} for i in range(1, 5)),
        ]
    }, 'D178: no platform path -- base on linux alone; an OS part keeps its OS, split into its shards (D179)'
    nothing = jobparts.matrix(tmp_path, collect=lambda _expression: [], event='pull_request', changed=[])
    assert [row['part'] for row in nothing['include']] == ['base'], 'base is always wanted'


def _parts(found: dict[str, list[dict[str, object]]]) -> list[object]:
    """The distinct parts of a matrix, in order: its shards are one part."""
    return list(dict.fromkeys(row['part'] for row in found['include']))


def test_a_row_splits_into_its_os_shards_and_a_repo_declares_its_own_counts(tmp_path: Path) -> None:
    """D179: windows and macos legs fan out across 4 runners by default, linux stays one; a repo overrides one OS."""
    (tmp_path / 'pyproject.toml').write_text(PYPROJECT, encoding='utf-8')
    found = jobparts.matrix(tmp_path, collect=lambda e: [] if e else ['t::a'], event='schedule', hosted=True)
    shards = [(row['part'], row.get('shard')) for row in found['include']]
    assert shards[0] == ('base', None), 'linux is one shard: no shard key'
    assert [shard for part, shard in shards if part == 'base@windows'] == ['1/4', '2/4', '3/4', '4/4']
    assert [shard for part, shard in shards if part == 'base@macos'] == ['1/4', '2/4', '3/4', '4/4']
    own = PYPROJECT + '\n[tool.dev_lab.parts]\nshards = { windows = 1, macos = 2 }\n'
    (tmp_path / 'pyproject.toml').write_text(own, encoding='utf-8')
    found = jobparts.matrix(tmp_path, collect=lambda e: [] if e else ['t::a'], event='schedule', hosted=True)
    assert [(row['part'], row.get('shard')) for row in found['include']] == [
        ('base', None), ('base@macos', '1/2'), ('base@macos', '2/2'), ('base@windows', None)
    ]  # fmt: skip


_EVERY_OS = ['base', 'base@macos', 'base@windows', 'macos', 'windows']


@pytest.mark.parametrize(
    ('event', 'changed', 'rows'),
    [
        ('pull_request', ['docs-src/dev/integration.md'], ['base', 'macos', 'windows']),
        ('pull_request', ['src/dev_lab/dev/heavybox.py'], _EVERY_OS),
        ('pull_request', None, _EVERY_OS),
        ('push', ['docs-src/dev/integration.md'], _EVERY_OS),
        ('workflow_dispatch', None, _EVERY_OS),
        ('schedule', [], _EVERY_OS),
    ],
)
def test_an_os_free_part_runs_on_every_os_of_the_event_and_an_os_part_keeps_its_one_os(
    tmp_path: Path, event: str, changed: list[str] | None, rows: list[str]
) -> None:
    """D178: a pull request runs linux alone unless it touches a platform path (or its change is unknown).

    The nightly schedule and the promotion dispatch run every OS. An OS part keeps its one OS.
    """
    declared = '[tool.lab_commons.tests]\nresources = ["macos", "windows"]\n'
    (tmp_path / 'pyproject.toml').write_text(declared, encoding='utf-8')
    carrying = {'': ['t::a', 't::m', 't::w'], 'macos': ['t::m'], 'windows': ['t::w']}
    found = jobparts.matrix(tmp_path, collect=carrying.__getitem__, event=event, hosted=True, changed=changed)
    assert _parts(found) == rows
    runner = {row['part']: row['runs-on'] for row in found['include']}
    assert (runner['macos'], runner['windows']) == ('macos-latest', 'windows-latest'), 'an OS part keeps its OS'
    platform = ostiers.touches_platform(changed, ostiers.FAMILY_PLATFORM_PATHS)
    expected = {jobparts.HOSTED_RUNNERS[system] for system in jobparts.systems_for(event, platform=platform)}
    assert {runner[row] for row in rows if row.startswith('base')} == expected


def test_a_row_of_another_os_is_refused_here(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text(PYPROJECT, encoding='utf-8')
    here = partrows.this_platform()
    elsewhere = next(system for system in ('linux', 'windows') if system != here)
    assert localpart.part_selection(tmp_path, f'base@{here}') == localpart.part_selection(tmp_path, 'base')
    with pytest.raises(ValueError, match=f'base@{elsewhere} is the {elsewhere} row of base'):
        localpart.part_selection(tmp_path, f'base@{elsewhere}')


def test_the_matrix_command_prints_json_a_workflow_reads_with_fromjson(tmp_path: Path, monkeypatch, capsys) -> None:
    (tmp_path / 'pyproject.toml').write_text(PYPROJECT, encoding='utf-8')
    monkeypatch.setattr(jobparts, 'pytest_collector', lambda _root: lambda expression: [] if expression else ['t::a'])
    assert jobparts.main(['matrix', '--root', str(tmp_path), '--event', 'pull_request']) == 0
    found = json.loads(capsys.readouterr().out)
    assert _parts(found) == ['base', 'base@macos', 'base@windows'], 'no --changed-from: the change is unknown, so wide'
    assert found['include'][0] == {'part': 'base', 'runs-on': 'ubuntu-latest'}


def test_every_expected_part_with_no_settled_status_is_posted_pending_absent_and_a_settled_one_is_left() -> None:
    """ABSENT IS A STATE, NOT A FAILURE (D50-1, consumer #124) -- and promote still refuses: absent is not PASS."""
    forge = StateForge()
    for context, state in (('tests/base', 'success'), ('tests/windows', 'pending')):
        forge.call(
            'POST',
            f'{forge.repo}/statuses/{SHA}',
            {'context': context, 'state': state, 'description': 'scope=full ran=1 hands=-'},
        )
    forge.call(
        'POST',
        f'{forge.repo}/statuses/{SHA}',
        {'context': 'tests/base@macos', 'state': 'success', 'description': 'scope=full ran=1 hands=-'},
    )
    rows = ('base', 'base@macos', 'base@windows', 'windows', 'femm+windows')
    said = jobparts.absent(forge, SHA, {'include': [{'part': name, 'runs-on': 'x'} for name in rows]}, now=T0)
    latest = {status.context: status.state for status in status_list(forge, SHA)}
    assert latest == {
        'tests/base': 'success',
        'tests/base@macos': 'success',
        'tests/base@windows': 'pending',
        'tests/windows': 'pending',
        'tests/femm+windows': 'pending',
    }
    assert 'failure' not in latest.values(), 'no test failed, so nothing reads red'
    assert [line.split(':')[0] for line in said] == ['tests/base@windows', 'tests/femm+windows', 'tests/windows']
    parts, problems = platformparts.parts_of(status_list(forge, SHA))
    assert set(parts) == {'base', 'base@macos'}, 'an absent row is never read as a settled part; a settled one is'
    assert len(problems) == 3
    judged = platformparts.standing(status_list(forge, SHA), head=SHA)
    assert judged.result.name == 'INCONCLUSIVE', 'promote reads every row absent judged, and refuses'


def test_an_absent_row_keeps_the_time_it_went_absent() -> None:
    """A second ``absent`` run posts nothing new: the row still says since when it has stood absent."""
    forge = StateForge()
    expected = {'include': [{'part': 'base@windows', 'runs-on': 'x'}]}
    jobparts.absent(forge, SHA, expected, now=T0)
    jobparts.absent(forge, SHA, expected, now=datetime(2026, 11, 3, tzinfo=UTC))
    (status,) = status_list(forge, SHA)
    assert status.state == 'pending'
    assert status.description == f'{jobparts.ABSENT} since 2026-11-01T00:00:00Z'


def test_inside_github_actions_the_job_token_is_the_credential_on_github_only(tmp_path: Path) -> None:
    """PLANTED CONTROL: the same variables outside Actions, or on a gitea remote, are never read."""
    empty = tmp_path / 'empty-gitconfig'
    empty.write_text('[credential]\n\thelper = "!f() { :; }; f"\n', encoding='utf-8')
    store = {'GIT_CONFIG_GLOBAL': str(empty), 'GIT_CONFIG_SYSTEM': str(tmp_path / 'absent')}
    actions = {**store, 'GITHUB_ACTIONS': 'true', 'GITHUB_TOKEN': 'job-token'}
    (tmp_path / 'hub').mkdir()
    (tmp_path / 'tea').mkdir()
    hub = make_repo(tmp_path / 'hub', 'https://github.com/o/r.git')
    client = client_for(hub, env=actions)
    assert (client.token, client.refresh) == ('job-token', None)
    # who the job writes as is asked of the forge (D11): test_dev_forgework's whoami test, over a loopback
    with pytest.raises(NoCredential):
        client_for(hub, env={**store, 'GITHUB_TOKEN': 'job-token'})
    with pytest.raises(NoCredential):
        client_for(make_repo(tmp_path / 'tea', 'https://forge.example.org/o/r.git'), env=actions)


def test_inside_gitea_actions_the_job_token_is_the_credential_on_gitea_only(tmp_path: Path) -> None:
    """Gitea's runner sets GITEA_ACTIONS=true beside GITHUB_ACTIONS=true; its job writes as its Actions user.

    PLANTED CONTROL: the same variables against a github.com remote, or without GITEA_ACTIONS, read the store.
    """
    empty = tmp_path / 'empty-gitconfig'
    empty.write_text('[credential]\n\thelper = "!f() { :; }; f"\n', encoding='utf-8')
    store = {'GIT_CONFIG_GLOBAL': str(empty), 'GIT_CONFIG_SYSTEM': str(tmp_path / 'absent')}
    actions = {**store, 'GITHUB_ACTIONS': 'true', 'GITEA_ACTIONS': 'true', 'GITHUB_TOKEN': 'job-token'}
    (tmp_path / 'hub').mkdir()
    (tmp_path / 'tea').mkdir()
    tea = make_repo(tmp_path / 'tea', 'http://127.0.0.1:9000/o/r.git')
    client = client_for(tea, env=actions)
    assert (client.token, client.refresh, client.username) == ('job-token', None, GITEA_ACTIONS_LOGIN)
    with pytest.raises(NoCredential):
        client_for(tea, env={**actions, 'GITEA_ACTIONS': ''})
    with pytest.raises(NoCredential):
        client_for(make_repo(tmp_path / 'hub', 'https://github.com/o/r.git'), env=actions)


def test_hosted_keeps_only_the_parts_a_hosted_runner_produces(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text(PYPROJECT, encoding='utf-8')
    carrying = {'': ['t::a', 't::fw'], 'femm': ['t::fw'], 'windows': ['t::fw']}
    found = jobparts.matrix(tmp_path, collect=lambda expression: carrying[expression], event='push', hosted=True)
    assert _parts(found) == ['base', 'base@macos', 'base@windows']


@pytest.mark.parametrize(('row', 'other'), [('base', 'femm'), ('base@windows', 'base'), ('base@macos', 'base@windows')])
def test_produce_hands_the_row_the_producing_marker_of_its_own_context_at_sha(
    tmp_path: Path, monkeypatch, row: str, other: str
) -> None:
    """An OS-qualified row (``base@windows``) is admitted under the context verify checks; another row is not."""
    sha = 'a' * 40
    seen: dict[str, object] = {}

    def run(argv: list[str], **kwargs: object) -> SimpleNamespace:
        if argv[:2] == ['git', 'rev-parse']:
            return SimpleNamespace(stdout=f'{sha}\n', returncode=0)
        seen.update(kwargs)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(jobparts._door, 'run', run)
    monkeypatch.setattr(partproducer, 'producer_argv', lambda _root, part, *, sha: ['-m', 'x', part, sha])
    forge = StateForge()
    status_post(forge, sha, context=platformparts.part_context(row), state='success', description='scope=full')
    assert jobparts.produce(tmp_path, row, forge) == 0
    env = seen['env']
    assert full_suite_refusal('verify', env, platformparts.part_context(row)) is None
    assert full_suite_refusal('verify', env, platformparts.part_context(other)) is not None, 'planted control'


def test_an_unproduced_resource_has_no_row_and_a_declared_one_keeps_its_row(tmp_path: Path) -> None:
    """User ruling 2026-10-30: no job, so no ``absent`` failure, for a part the repo declares it does not produce."""
    declared = '[tool.lab_commons.tests]\nresources = ["workstation"]\n'
    carrying = {'': ['t::a', 't::w'], 'workstation': ['t::w']}
    (tmp_path / 'pyproject.toml').write_text(declared, encoding='utf-8')
    unproduced = declared + '\n[tool.dev_lab.parts]\nunproduced = ["workstation"]\n'
    (tmp_path / 'pyproject.toml').write_text(unproduced, encoding='utf-8')
    found = jobparts.matrix(tmp_path, collect=carrying.__getitem__, event='push')
    assert [row['part'] for row in found['include'] if not row['part'].startswith('base')] == []


HOSTED = """
[tool.lab_commons.tests]
resources = ["live", "workstation"]

[tool.dev_lab.parts]
hosted = { live = { tasks = ["live"] } }
"""


@pytest.mark.parametrize(('event', 'live_rows'), [('push', 1), ('workflow_dispatch', 1), ('pull_request', 0)])
def test_a_hosted_part_gets_one_push_only_linux_row_carrying_only_its_secrets(
    tmp_path: Path, event: str, live_rows: int
) -> None:
    """User decision 10-30: a declared part runs on ONE hosted linux row, push-only like macos (D84)."""
    (tmp_path / 'pyproject.toml').write_text(HOSTED, encoding='utf-8')
    carrying = {'': ['t::a', 't::l', 't::w'], 'live': ['t::l'], 'workstation': ['t::w']}
    rows = jobparts.matrix(tmp_path, collect=carrying.__getitem__, event=event)['include']
    live = [row for row in rows if row['part'].startswith('live')]
    assert live == [{'part': 'live', 'runs-on': 'ubuntu-latest', 'secrets': ['AI_LAB_KEYS_LIVE']}][:live_rows]
    others = [row for row in rows if not row['part'].startswith('live')]
    assert all('secrets' not in row for row in others), 'no other row carries a secret'
    assert all(row['part'] != 'workstation' for row in others), 'an undeclared resource part is off the gate'
    generic = jobparts.matrix(tmp_path, collect=carrying.__getitem__, event=event, hosted=True)['include']
    assert all(not row['part'].startswith('live') for row in generic), 'its own job produces it, not the matrix'


@pytest.mark.parametrize(
    'declaration',
    [
        'hosted = { femm = { tasks = ["live"] } }',
        'hosted = { live = { tasks = ["live; echo"] } }',
        'hosted = { live = { tasks = ["Live"] } }',
        'hosted = { live = { tasks = [] } }',
        'hosted = { live = { tasks = ["live"], secrets = ["K"] } }',
        'hosted = { live = { secrets = ["K"], setup = "x" } }',
        'hosted = { live = { tasks = ["live"] } }\nunproduced = ["live"]',
        'hosted = { live = {} }',
        'hosted = { live = { setup = "" } }',
        'hosted = { live = { setup = ["apt-get install x"] } }',
        'hosted = { live = { setup = "x", runner = "ubuntu-latest" } }',
        'hosted = { live = { cache = { path = "c", key = "k" } } }',
        'hosted = { live = { setup = "x", cache = "c" } }',
        'hosted = { live = { setup = "x", cache = { path = "c" } } }',
        'hosted = { live = { setup = "x", cache = { path = "", key = "k" } } }',
        "hosted = { live = { setup = 'x', cache = { path = 'c', key = \"k's\" } } }",
        'hosted = { live = { setup = "x", cache = { path = "c", key = "k", ttl = 1 } } }',
    ],
)
def test_a_hosted_declaration_naming_no_resource_a_bad_secret_or_an_unproduced_part_is_refused(
    declaration: str,
) -> None:
    text = f'[tool.lab_commons.tests]\nresources = ["live"]\n[tool.dev_lab.parts]\n{declaration}\n'
    with pytest.raises(platformparts.UndeclaredPart, match=r"part '(live|femm)'") as refused:
        hostedparts.hosted_parts(text)
    assert 'setup = "<shell command>"' in str(refused.value), 'the refusal names the fix: the accepted shape'
    assert hostedparts.hosted_parts(HOSTED) == {'live': hostedparts.Hosted(('live',))}
    cached = 'hosted = { live = { setup = "x", cache = { path = "c", key = "k" } } }'
    assert hostedparts.hosted_parts(text.replace(declaration, cached))['live'].cache == hostedparts.Cache('c', 'k'), (
        'PLANTED CONTROL: the well-formed cache is read'
    )
    assert hostedparts.Hosted(('live', 'pr-review')).secrets == ('AI_LAB_KEYS_LIVE', 'AI_LAB_KEYS_PR_REVIEW')


SETUP_ONLY = """
[tool.lab_commons.tests]
resources = ["linux", "live"]

[tool.dev_lab.parts]
hosted = { linux = { setup = "sudo apt-get install -y xvfb" }, live = { tasks = ["live"] } }
"""


@pytest.mark.parametrize('event', ['pull_request', 'push'])
def test_a_secretless_hosted_part_runs_on_every_event_and_one_with_secrets_stays_off_pull_requests(
    tmp_path: Path, event: str
) -> None:
    """Secrets are the ONLY reason a hosted part skips a pull request; a setup alone withholds nothing.

    PLANTED CONTROL: ``live`` names a task (a secret) and still has no pull request row.
    """
    assert hostedparts.hosted_parts(SETUP_ONLY) == {
        'linux': hostedparts.Hosted(setup='sudo apt-get install -y xvfb'),
        'live': hostedparts.Hosted(('live',)),
    }
    (tmp_path / 'pyproject.toml').write_text(SETUP_ONLY, encoding='utf-8')
    carrying = {'': ['t::a', 't::x', 't::l'], 'linux': ['t::x'], 'live': ['t::l']}
    rows = jobparts.matrix(tmp_path, collect=carrying.__getitem__, event=event)['include']
    hosted = {row['part']: row for row in rows if row['part'] in {'linux', 'live'}}
    assert hosted['linux'] == {'part': 'linux', 'runs-on': 'ubuntu-latest', 'secrets': []}
    assert ('live' in hosted) is (event != 'pull_request'), 'PLANTED CONTROL: a secret keeps it off a PR'
    generic = jobparts.matrix(tmp_path, collect=carrying.__getitem__, event=event, hosted=True)['include']
    assert 'linux' not in [row['part'] for row in generic], 'its own job, with its setup, produces it'


def test_a_pull_request_merge_gate_never_waits_on_a_hosted_part() -> None:
    """A hosted part has no pull request row, so merge-ready never waits on it; the full run still produces it.

    PLANTED CONTROL: the same head with ``tests/base`` red still waits.
    """
    handed = [CommitStatus('tests/base', 'success', 'scope=full ran=3 hands=live:2', '')]
    assert forgemergewaits.parts_wait('hosted', handed, systems=FAMILY_MERGE_SYSTEMS, hosted=()) is None
    red = [CommitStatus('tests/base', 'failure', 'scope=full ran=3 hands=live:2', '')]
    assert forgemergewaits.parts_wait('hosted', red, systems=FAMILY_MERGE_SYSTEMS, hosted=()) is not None, (
        'PLANTED CONTROL'
    )


def test_merge_ready_requires_a_hosted_part_another_part_hands_to() -> None:
    """dev-lab#1024: document-lab#92 merged with hosted ``tests/corpus`` red because base ``hands=corpus:140``.

    A hosted part a pull request's own job produces is base's peer: it gates, and red it is decided once it ran (D166).
    PLANTED CONTROL: the same statuses with ``corpus`` not hosted (an unproduced part) waive it, as before.
    """
    hosting = 'scope=full ran=3 hands=corpus:140'
    statuses = [
        CommitStatus('tests/base', 'success', hosting, ''),
        CommitStatus('tests/corpus', 'failure', 'scope=full ran=140 hands=-', ''),
    ]
    held = forgemergewaits.parts_wait('h', statuses, systems=FAMILY_MERGE_SYSTEMS, hosted={'corpus'})
    assert held is not None
    assert 'FAIL' in held, held
    assert 'corpus' not in forgemergewaits.hand_parts(statuses, systems=FAMILY_MERGE_SYSTEMS, hosted={'corpus'})
    ran = forgemergewaits.decided_as_ran(statuses, systems=FAMILY_MERGE_SYSTEMS, hosted={'corpus'})
    assert forgemergewaits.parts_wait('h', ran, systems=FAMILY_MERGE_SYSTEMS, hosted={'corpus'}) is None, (
        'a red that ran is decided: no wait for integration (D166)'
    )
    assert forgemergewaits.parts_wait('h', statuses, systems=FAMILY_MERGE_SYSTEMS, hosted=()) is None, (
        'PLANTED CONTROL: unproduced is waived'
    )


def test_a_pull_request_produces_a_hosted_part_with_no_secret_and_not_manual() -> None:
    """:func:`hostedparts.pull_request_parts` names what a PR's run produces; a secret or ``manual`` part is not."""
    assert hostedparts.pull_request_parts(SETUP_ONLY) == {'linux'}, 'live names a task, so a secret'
    manual = SETUP_ONLY.replace('xvfb" }', 'xvfb", manual = true }')
    assert hostedparts.pull_request_parts(manual) == set(), 'a manual part runs on a dispatch alone'


_RUN_ENV = {'GITHUB_SERVER_URL': 'https://github.com', 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_RUN_ID': '7'}


def _producing(monkeypatch, child: object, forge: StateForge | None = None) -> StateForge:
    """A ``produce`` of ``base@windows`` whose producer is *child* (given the env and the forge); the forge."""
    forge = forge or StateForge()
    monkeypatch.setattr(jobparts.time, 'sleep', lambda _s: None)

    def run(argv: list[str], **kwargs: object) -> SimpleNamespace:
        if argv[:2] == ['git', 'rev-parse']:
            return SimpleNamespace(stdout=f'{SHA}\n', returncode=0)
        return SimpleNamespace(returncode=child(kwargs['env'], forge))

    monkeypatch.setattr(jobparts._door, 'run', run)
    monkeypatch.setattr(partproducer, 'producer_argv', lambda _root, part, *, sha: ['-m', 'x', part, sha])
    return forge


def test_a_producer_that_exits_unreachable_posts_its_row_error_naming_why_never_leaves_it_absent(
    tmp_path: Path, monkeypatch
) -> None:
    """claude-code-config #6 (2026-11-13): the windows job exited unreachable and its row read pending for hours."""

    def npm_missing(env: dict[str, str], _forge: object) -> int:
        monkeypatch.setenv(OUTCOME_VAR, env[OUTCOME_VAR])
        return unreachable("cannot run 'npm': [WinError 2]", Owner.ENVIRONMENT)

    forge = _producing(monkeypatch, npm_missing)
    assert jobparts.produce(tmp_path, 'base@windows', forge, env=_RUN_ENV) == 4
    (status,) = status_list(forge, SHA)
    assert (status.context, status.state) == ('tests/base@windows', 'error')
    assert status.description.startswith("unreachable: cannot run 'npm': [WinError 2]"), status.description
    assert owner_of(status.state, status.description) is Owner.ENVIRONMENT, "not the author's red"
    assert status.url == 'https://github.com/o/r/actions/runs/7'


@pytest.mark.parametrize(
    ('code', 'said'), [(1, 'exited 1 (FAIL) but posted no part'), (3, 'inconclusive'), (9, 'crashed (exit 9)')]
)
def test_a_producer_that_ends_without_a_part_posts_its_row_error_naming_its_exit(
    tmp_path: Path, monkeypatch, code: int, said: str
) -> None:
    forge = _producing(monkeypatch, lambda _env, _forge: code)
    assert jobparts.produce(tmp_path, 'base@windows', forge, env={}) == code
    (status,) = status_list(forge, SHA)
    assert status.state == 'error'
    assert said in status.description


@pytest.mark.parametrize('verdict', ['success', 'failure'])
def test_a_producer_that_posted_its_part_is_left_as_it_posted(tmp_path: Path, monkeypatch, verdict: str) -> None:
    """PLANTED CONTROL: a settled part is never overwritten by the job's error."""

    def posts(_env: dict[str, str], forge: StateForge) -> int:
        status_post(forge, SHA, context='tests/base@windows', state=verdict, description='scope=full ran=1')
        return 0 if verdict == 'success' else 1

    forge = _producing(monkeypatch, posts)
    jobparts.produce(tmp_path, 'base@windows', forge, env={})
    assert [s.state for s in status_list(forge, SHA)] == [verdict]


@pytest.mark.parametrize('conclusion', sorted(FAILED_JOB))
def test_a_row_whose_job_concluded_failed_with_no_record_is_error_naming_the_job_not_absent(conclusion: str) -> None:
    """A job that crashed before posting anything FAILED; reading it absent (pending) is what hid #6's red."""
    forge = StateForge()
    url = 'https://github.com/o/r/actions/runs/7/job/9'
    jobs = {'tests/base@windows': jobparts.Job(conclusion, url)}
    expected = {'include': [{'part': 'base@windows', 'runs-on': 'x'}, {'part': 'base', 'runs-on': 'x'}]}
    said = jobparts.absent(forge, SHA, expected, jobs=jobs, now=T0)
    latest = {s.context: s for s in status_list(forge, SHA)}
    failed = latest['tests/base@windows']
    assert failed.state == 'error'
    assert f'concluded {conclusion}' in failed.description
    assert failed.url == url
    assert any(url in line for line in said)
    assert latest['tests/base'].state == 'pending', 'PLANTED CONTROL: a row with no concluded job stays absent'


def test_a_row_whose_job_succeeded_or_that_holds_an_error_is_never_written_over() -> None:
    """2026-12-29: a pass posted at 15:28:53 was not listed at 15:29:05; ``absent`` over it refused a green landing.

    PLANTED CONTROL: a row whose job never ran is absent; an error a job posted is never re-absented.
    """
    forge = StateForge()
    jobs = {'tests/base': jobparts.Job('success', 'u'), 'tests/base@macos': jobparts.Job('skipped', 'v')}
    status_post(forge, SHA, context='tests/base@windows', state='error', description='unreachable: x class=network')
    expected = {'include': [{'part': one, 'runs-on': 'x'} for one in ('base', 'base@windows', 'base@macos')]}
    said = jobparts.absent(forge, SHA, expected, jobs=jobs, now=T0)
    latest = {s.context: s.state for s in status_list(forge, SHA)}
    assert latest == {'tests/base@macos': 'pending', 'tests/base@windows': 'error'}
    assert any('tests/base: its job succeeded' in line for line in said)


def test_a_shard_produces_its_record_alone_and_posts_nothing_not_even_an_error(tmp_path: Path, monkeypatch) -> None:
    """D179: a slice is no part; its job's exit is its producer's, and partshards composes the one part."""
    seen: dict[str, str] = {}

    def child(env: dict[str, str], _forge: StateForge) -> int:
        seen.update({key: env[key] for key in (ostiers.SHARD_VAR, ostiers.RECORDS_VAR)})
        return 3

    forge = _producing(monkeypatch, child)
    assert jobparts.produce(tmp_path, 'base@windows', forge, env={}, shard='2/4', records='R') == 3
    assert seen == {ostiers.SHARD_VAR: '2/4', ostiers.RECORDS_VAR: 'R'}
    assert not status_list(forge, SHA), 'a shard never posts its row: a sibling may still be running'


def test_a_failed_shard_job_names_its_row_and_outranks_a_sibling_that_succeeded() -> None:
    listed = {
        'jobs': [
            {'name': 'tests/base@windows shard 1/2', 'conclusion': 'success', 'html_url': 'u1'},
            {'name': 'tests/base@windows shard 2/2', 'conclusion': 'failure', 'html_url': 'u2'},
        ]
    }
    client = SimpleNamespace(repo='r', call=lambda *_a, **_k: listed)
    assert jobparts.run_jobs(client, '7') == {'tests/base@windows': jobparts.Job('failure', 'u2')}


def test_run_jobs_reads_the_concluded_jobs_by_name_and_an_unreadable_run_is_none() -> None:
    asked: list[str] = []

    def call(method: str, path: str, *_a: object, **_k: object) -> object:
        asked.append(f'{method} {path}')
        return {
            'jobs': [
                {'name': 'tests/base@windows', 'conclusion': 'failure', 'html_url': 'u1'},
                {'name': 'tests/base', 'conclusion': None, 'html_url': 'u2'},
            ]
        }

    client = SimpleNamespace(repo='repos/o/r', call=call)
    assert jobparts.run_jobs(client, '7') == {'tests/base@windows': jobparts.Job('failure', 'u1')}
    assert asked == ['GET repos/o/r/actions/runs/7/jobs?per_page=100']
    assert jobparts.run_jobs(client, '') == {}

    def refused(*_a: object, **_k: object) -> object:
        raise ForgeCallFailed(Report(('GET', 'jobs'), (Attempt(1, 403, 'forbidden', Diagnosis.FORGE_REFUSED),), 1))

    assert jobparts.run_jobs(SimpleNamespace(repo='r', call=refused), '7') == {}


MANUAL = """
[tool.lab_commons.tests]
resources = ["live"]

[tool.dev_lab.parts]
hosted = { live = { tasks = ["live"], manual = true } }
"""


@pytest.mark.parametrize(
    ('event', 'live_rows'), [('workflow_dispatch', 1), ('schedule', 0), ('push', 0), ('pull_request', 0)]
)
def test_a_manual_hosted_part_runs_only_on_a_manual_dispatch(tmp_path: Path, event: str, live_rows: int) -> None:
    """User ruling D66 (2026-11-18): ai-lab's live part (real provider calls) leaves the nightly; a dispatch runs it.

    PLANTED CONTROL: the same declaration without ``manual`` has its row on the nightly ``schedule``.
    """
    (tmp_path / 'pyproject.toml').write_text(MANUAL, encoding='utf-8')
    carrying = {'': ['t::a', 't::l'], 'live': ['t::l']}
    rows = jobparts.matrix(tmp_path, collect=carrying.__getitem__, event=event)['include']
    assert len([row for row in rows if row['part'] == 'live']) == live_rows
    (tmp_path / 'pyproject.toml').write_text(MANUAL.replace(', manual = true', ''), encoding='utf-8')
    nightly = jobparts.matrix(tmp_path, collect=carrying.__getitem__, event='schedule')['include']
    assert [row['part'] for row in nightly if row['part'] == 'live'] == ['live'], 'PLANTED CONTROL'


def test_a_manual_hosted_part_is_off_the_gate_and_its_job_runs_only_on_a_dispatch() -> None:
    declared = hostedparts.hosted_parts(MANUAL)
    assert declared == {'live': hostedparts.Hosted(('live',), manual=True)}
    assert jobparts.off_gate(['base', 'live'], declared) == {'live'}
    assert jobparts.off_gate(['base', 'live'], {'live': hostedparts.Hosted(('live',))}) == set(), 'PLANTED CONTROL'
    workflow = {'jobs': {'part': {'steps': [{'run': 'x'}, {'run': 'produce ${{ matrix.part }}'}]}}}
    job = hostedjobs.hosted_jobs(workflow, declared)['jobs']['part-live']
    assert "needs.parts.outputs.event == 'workflow_dispatch'" in job['if']


def test_a_manual_flag_that_is_not_a_boolean_is_refused() -> None:
    text = MANUAL.replace('manual = true', 'manual = "yes"')
    with pytest.raises(platformparts.UndeclaredPart, match='manual'):
        hostedparts.hosted_parts(text)


def test_a_producer_whose_result_is_held_has_it_delivered_and_never_posts_error_over_it(
    tmp_path: Path, monkeypatch
) -> None:
    """The lab-commons nightly race (2026-11-18): the pass waited in the outbox and the job posted error first."""
    held: list[tuple[str, str]] = []

    def deliver(_root: Path, forge: StateForge, sha: str, context: str) -> list[str]:
        held.append((sha, context))
        status_post(forge, sha, context=context, state='success', description='scope=full ran=1')
        return [f'status: {context}=success on {sha[:12]}']

    monkeypatch.setattr(jobparts, 'deliver_unit', deliver)
    forge = _producing(monkeypatch, lambda _env, _forge: 0)
    assert jobparts.produce(tmp_path, 'base@windows', forge, env={}) == 0
    assert held == [(SHA, 'tests/base@windows')], 'the job delivers its own unit before it reads the forge'
    assert [s.state for s in status_list(forge, SHA)] == ['success'], 'no error over its own pass'


class _LaggingForge(StateForge):
    """A forge whose status LIST misses everything for its first *lag* reads, as GitHub's lags its POST."""

    def __init__(self, lag: int) -> None:
        super().__init__()
        self.lag = lag

    def call(self, method: str, path: str, *args: object, **kwargs: object) -> object:
        if method == 'GET' and '/statuses' in path and self.lag > 0:
            self.lag -= 1
            return []
        return super().call(method, path, *args, **kwargs)


@pytest.mark.parametrize(
    ('lag', 'states'), [(jobparts.SETTLE_READS - 1, ['success']), (jobparts.SETTLE_READS, ['error'])]
)
def test_a_part_the_list_shows_late_is_read_back_and_never_overwritten_with_error(
    tmp_path: Path, monkeypatch, lag: int, states: list[str]
) -> None:
    """dev-lab run 44917070995: tests/base posted success, the next read missed it and the job posted error over it.

    PLANTED CONTROL: a list that stays blind past the bound still ends in the named error, never a silent pass.
    """

    def posts(_env: dict[str, str], forge: _LaggingForge) -> int:
        status_post(forge, SHA, context='tests/base@windows', state='success', description='scope=full ran=1')
        forge.lag = lag
        return 0

    forge = _producing(monkeypatch, posts, _LaggingForge(0))
    assert jobparts.produce(tmp_path, 'base@windows', forge, env={}) == (0 if states == ['success'] else 1)
    assert [s.state for s in status_list(forge, SHA)] == states


def test_a_part_its_producer_declares_delivered_is_never_overwritten_however_long_the_list_lags(
    tmp_path: Path, monkeypatch
) -> None:
    """The producer KNOWS it delivered: the job trusts that word, never only the forge's lagging list.

    dev-lab #1880 (2026-12-10): tests/base posted success at 20:28:30, the list stayed blind past the bound and
    the job posted error over it at 20:28:41.
    """

    def posts(env: dict[str, str], forge: _LaggingForge) -> int:
        status_post(forge, SHA, context='tests/base@windows', state='success', description='scope=full ran=1')
        monkeypatch.setenv(OUTCOME_VAR, env[OUTCOME_VAR])
        delivered('tests/base@windows')
        forge.lag = jobparts.SETTLE_READS * 10
        return 0

    forge = _LaggingForge(0)
    _producing(monkeypatch, posts, forge)
    assert jobparts.produce(tmp_path, 'base@windows', forge, env={}) == 0
    forge.lag = 0
    assert [s.state for s in status_list(forge, SHA)] == ['success']


def _rust_repo(root: Path, *, workspace: bool) -> Path:
    """A git checkout with the femm/windows vocabulary; with *workspace*, a tracked Cargo ``[workspace]``."""
    root.mkdir()
    (root / 'pyproject.toml').write_text(PYPROJECT, encoding='utf-8')
    if workspace:
        (root / 'rust').mkdir()
        (root / 'rust' / 'Cargo.toml').write_text('[workspace]\nmembers = []\n', encoding='utf-8')
    run_git(root, 'init', '-q')
    run_git(root, 'add', '-A')
    run_git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'x')
    return root


@pytest.mark.parametrize('event', ['pull_request', 'push'])
def test_a_rust_workspace_gets_one_hosted_cargo_row_and_a_repo_without_rust_none(tmp_path: Path, event: str) -> None:
    """dev-lab#1033: the cargo part (fmt --check, clippy at the lint rows, test) is produced by an Actions job.

    PLANTED CONTROL: the same checkout without a tracked workspace derives no cargo row.
    """
    rust = _rust_repo(tmp_path / 'rust', workspace=True)
    plain = _rust_repo(tmp_path / 'plain', workspace=False)
    collect = {'': ['t::a'], 'femm': [], 'windows': []}.__getitem__
    found = jobparts.matrix(rust, collect=collect, event=event, hosted=True)['include']
    assert [row for row in found if row['part'].startswith('cargo')] == [{'part': 'cargo', 'runs-on': 'ubuntu-latest'}]
    assert jobparts.off_gate(['cargo'], {}) == frozenset(), 'the cargo part is on the GitHub gate'
    without = jobparts.matrix(plain, collect=collect, event=event, hosted=True)['include']
    assert not [row for row in without if row['part'].startswith('cargo')]


def test_the_cargo_part_is_a_merge_condition_never_a_hand_part() -> None:
    """dev-lab#1033: a hosted job produces tests/cargo, so merge-ready waits on it as on tests/base."""
    hands = 'scope=full ran=3 hands=cargo:3,windows:2'
    statuses = [CommitStatus(context='tests/base', state='success', description=hands, url='')]
    assert forgemergewaits.hand_parts(statuses, systems=(), hosted=()) == {'windows'}, 'windows outside merge_systems'
