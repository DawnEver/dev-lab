"""THE RELOCK RUNS IN EACH FORGE'S OWN CI (user ruling D129): ``relock.yml`` renders on every repo of either forge.

Its job is the ``relock`` role, ``ci`` by default (D131): a repo whose other roles an HPC executor performs still
relocks in its forge's CI; it resolves the lock only, never syncing the repo's environment, and
pushes with the relock App's token on GitHub when its secret is set, else with the job token.
"""

from __future__ import annotations

import json

import pytest

from dev_lab.dev import ciworkflows
from dev_lab.dev.roles import Roles

_GITHUB = '[project]\nname = "x"\n'
_GITEA = '[project]\nname = "x"\n\n[tool.dev_lab.ci."review.yml"]\n'
_ALL_CI = {'merge': 'ci', 'promote': 'ci', 'prune': 'ci', 'review': 'ci', 'tests': 'ci'}


def _relock(text: str, forge: str, kinds: dict[str, str]) -> tuple[str, dict]:
    placed = ciworkflows.placed(text, 'pyproject.toml', forge, Roles.of_kinds(**kinds))
    directory, workflow = placed['relock.yml']
    return directory.as_posix(), workflow


@pytest.mark.parametrize(('forge', 'text', 'directory', 'runner'), [
    ('github', _GITHUB, '.github/workflows', 'ubuntu-latest'),
    ('gitea', _GITEA, '.gitea/workflows', 'light'),
])  # fmt: skip
def test_every_forge_renders_the_relock_on_its_own_runner(forge: str, text: str, directory: str, runner: str) -> None:
    where, workflow = _relock(text, forge, _ALL_CI)
    assert where == directory
    assert workflow['on']['schedule'], 'hourly'
    assert 'workflow_dispatch' in workflow['on'], 'the silent-relock alarm names a dispatch'
    job = workflow['jobs']['relock']
    assert job['runs-on'] == runner
    assert (job['permissions']['contents'], job['permissions']['pull-requests']) == ('write', 'write')


def test_the_relock_job_resolves_the_lock_only_and_never_syncs() -> None:
    for forge, text in (('github', _GITHUB), ('gitea', _GITEA)):
        _where, workflow = _relock(text, forge, _ALL_CI)
        steps = json.dumps(workflow['jobs']['relock']['steps'])
        assert 'dev_lab.dev.relock' in steps
        assert 'uv sync' not in steps, f'{forge}: the small runner builds no environment of the repo'
        assert '--bootstrap' not in steps


def test_only_github_dispatches_the_relock_prs_run() -> None:
    """A push or PR the job token makes starts no workflow: GitHub dispatches ci.yml; Gitea's hosts poll the PR."""
    _w, github = _relock(_GITHUB, 'github', _ALL_CI)
    _w, gitea = _relock(_GITEA, 'gitea', _ALL_CI)
    assert 'gh workflow run ci.yml' in json.dumps(github['jobs']['relock']['steps'])
    assert 'gh workflow run' not in json.dumps(gitea['jobs']['relock']['steps'])


def test_the_relock_renders_whatever_executor_the_other_roles_take() -> None:
    """The relock role defaults to ci: a family that merges on an HPC executor still relocks in CI (D129, D131)."""
    hpc = dict.fromkeys(_ALL_CI, 'hpc')
    for forge, text in (('github', _GITHUB), ('gitea', _GITEA)):
        placed = ciworkflows.placed(text, 'pyproject.toml', forge, Roles.of_kinds(**hpc))
        assert 'relock.yml' in placed, forge


def test_on_github_the_relock_app_mints_the_push_token_only_when_its_secret_is_set() -> None:
    """The job token cannot push .github/workflows/: the App's token does, falling back to the job's."""
    _w, github = _relock(_GITHUB, 'github', _ALL_CI)
    steps = github['jobs']['relock']['steps']
    (app,) = [step for step in steps if step.get('id') == 'app']
    assert app['uses'] == 'actions/create-github-app-token@v1'
    assert app['if'] == "${{ env.RELOCK_APP_ID != '' }}"
    assert github['jobs']['relock']['env']['RELOCK_APP_ID'] == '${{ secrets.RELOCK_APP_ID }}'
    ids = [step.get('id') for step in steps]
    assert ids.index('app') < ids.index('relock')
    relock = steps[ids.index('relock')]
    assert relock['env']['GITHUB_TOKEN'] == '${{ steps.app.outputs.token || github.token }}'  # noqa: S105 -- an expression


def test_the_relock_dispatches_ci_only_when_the_job_token_pushed() -> None:
    """An App token's push starts ci.yml's pull_request run itself; the job token's starts none."""
    _w, github = _relock(_GITHUB, 'github', _ALL_CI)
    (run,) = [step for step in github['jobs']['relock']['steps'] if 'gh workflow run' in step.get('run', '')]
    assert "steps.app.outputs.token == ''" in run['if']


def test_gitea_mints_no_app_token() -> None:
    _w, gitea = _relock(_GITEA, 'gitea', _ALL_CI)
    assert 'create-github-app-token' not in json.dumps(gitea['jobs']['relock']['steps'])


def test_the_relock_renders_nowhere_its_role_is_off_ci() -> None:
    """A repo binding relock off ci renders no relock.yml (D131); TAKES gives relock only ci, so a planted kind."""
    off = {**_ALL_CI, 'relock': 'hpc'}
    placed = ciworkflows.placed(_GITHUB, 'pyproject.toml', 'github', Roles.of_kinds(**off))
    assert 'relock.yml' not in placed
