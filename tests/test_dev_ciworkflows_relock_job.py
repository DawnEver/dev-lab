"""A GITHUB REPO RELOCKS IN GITHUB ACTIONS (user rulings D129, D131); A GITEA REPO CARRIES NO RELOCK WORKFLOW (D139).

``relock.yml`` is the ``relock`` role's job, ``ci`` by default on GitHub: a repo whose other roles an HPC executor
performs still relocks in Actions; it resolves the lock only, never syncing the repo's environment, and pushes with
the relock App's token when its secret is set, else with the job token. A Gitea repo's relock is its ops host's
``[ops.relock]`` duty (:mod:`dev_lab.ops.relock`), running the same verb.
"""

from __future__ import annotations

import json

from dev_lab.dev import ciworkflows
from dev_lab.dev.roles import Roles

_GITHUB = '[project]\nname = "x"\n'
_GITEA = '[project]\nname = "x"\n\n[tool.dev_lab.ci."review.yml"]\n'
_ALL_CI = {'merge': 'ci', 'promote': 'ci', 'prune': 'ci', 'review': 'ci', 'tests': 'ci'}


def _relock(kinds: dict[str, str]) -> dict:
    placed = ciworkflows.placed(_GITHUB, 'pyproject.toml', 'github', Roles.of_kinds(**kinds))
    directory, workflow = placed['relock.yml']
    assert directory.as_posix() == '.github/workflows'
    return workflow


def test_github_renders_the_hourly_relock_on_actions() -> None:
    workflow = _relock(_ALL_CI)
    assert workflow['on']['schedule'], 'hourly'
    assert 'workflow_dispatch' in workflow['on'], 'the silent-relock alarm names a dispatch'
    job = workflow['jobs']['relock']
    assert job['runs-on'] == 'ubuntu-latest'
    assert (job['permissions']['contents'], job['permissions']['pull-requests']) == ('write', 'write')


def test_a_gitea_repo_renders_no_relock_whatever_its_binding() -> None:
    """User ruling D139: Gitea repos carry no workflow for the relock, even every other role on CI."""
    for relock in ('ci', 'host'):
        placed = ciworkflows.placed(_GITEA, 'pyproject.toml', 'gitea', Roles.of_kinds(**_ALL_CI, relock=relock))
        assert 'relock.yml' not in placed, relock
        assert placed, 'PLANTED CONTROL: the same Gitea repo renders its CI review'


def test_the_relock_job_resolves_the_lock_only_and_never_syncs() -> None:
    steps = json.dumps(_relock(_ALL_CI)['jobs']['relock']['steps'])
    assert 'dev_lab.dev.relock' in steps
    assert 'uv sync' not in steps, 'the small runner builds no environment of the repo'
    assert '--bootstrap' not in steps


def test_the_relock_renders_whatever_executor_the_other_roles_take() -> None:
    """The relock role defaults to ci on GitHub: a family that merges on an HPC executor still relocks in CI."""
    hpc = dict.fromkeys(_ALL_CI, 'hpc')
    assert 'relock.yml' in ciworkflows.placed(_GITHUB, 'pyproject.toml', 'github', Roles.of_kinds(**hpc))


def test_the_relock_app_mints_the_push_token_only_when_its_secret_is_set() -> None:
    """The job token cannot push .github/workflows/: the App's token does, falling back to the job's."""
    github = _relock(_ALL_CI)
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
    github = _relock(_ALL_CI)
    (run,) = [step for step in github['jobs']['relock']['steps'] if 'gh workflow run' in step.get('run', '')]
    assert "steps.app.outputs.token == ''" in run['if']


def test_the_relock_renders_nowhere_its_role_is_off_ci() -> None:
    """A repo binding relock to a host renders no relock.yml (D131, D139)."""
    off = {**_ALL_CI, 'relock': 'host'}
    placed = ciworkflows.placed(_GITHUB, 'pyproject.toml', 'github', Roles.of_kinds(**off))
    assert 'relock.yml' not in placed
