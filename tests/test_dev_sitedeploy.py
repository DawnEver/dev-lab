"""A SITE DEPLOY IS OPT-IN: ``[tool.dev_lab.deploy]`` renders ``deploy.yml``; no declaration, no file.

The rendered bytes are pinned by the ``github_overrides`` render golden; these pin the behavior and the refusals.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from _roles_fixtures import EVERY_CI, carry

from dev_lab.dev import ciworkflows, sitedeploy
from dev_lab.dev.ciworkflows import workflows

_PLAIN = '[project]\nname = "site"\n'
_DECLARED = (
    _PLAIN
    + """
[tool.dev_lab.deploy]
target = "cloudflare-assets"
build = ["python scripts/build.py --backend backend", "python scripts/check.py"]
directory = "output/site"

[tool.dev_lab.deploy.checkouts.backend]
repository = "https://forge.example/owner/backend.git"
rev = "0123456789abcdef0123456789abcdef01234567"
token = "BACKEND_READ_TOKEN"
bootstrap = true
"""
)


def _repo(tmp_path: Path, text: str) -> Path:
    (tmp_path / 'pyproject.toml').write_text(text, encoding='utf-8')
    return tmp_path


@pytest.fixture(autouse=True)
def _github(monkeypatch: pytest.MonkeyPatch) -> None:
    carry(monkeypatch, EVERY_CI)
    monkeypatch.setattr(ciworkflows, 'repo_forge', lambda _root: 'github')


def test_an_undeclared_repo_renders_no_deploy_and_its_promote_dispatches_none_PLANTED(tmp_path: Path) -> None:
    rendered = workflows(_repo(tmp_path, _PLAIN))
    assert sitedeploy.WORKFLOW not in rendered
    assert 'deploy.yml' not in json.dumps(rendered['ci.yml']['jobs']['promote'])


def test_a_declared_deploy_runs_on_the_trunk_alone_one_at_a_time(tmp_path: Path) -> None:
    flow = workflows(_repo(tmp_path, _DECLARED))[sitedeploy.WORKFLOW]
    assert flow['on'] == {'push': {'branches': ['main']}, 'workflow_dispatch': {}}
    assert flow['concurrency'] == {'group': 'deploy', 'cancel-in-progress': False}
    assert flow['jobs']['deploy']['if'] == "${{ github.ref == 'refs/heads/main' }}"
    assert flow['permissions'] == {'contents': 'read'}


def test_the_trunk_is_the_declared_one(tmp_path: Path) -> None:
    text = _DECLARED + '\n[tool.dev_lab.integrator]\ntrunk = "release"\nintegration = "integrate/main"\n'
    flow = workflows(_repo(tmp_path, text))[sitedeploy.WORKFLOW]
    assert flow['on']['push']['branches'] == ['release']


def test_the_steps_set_up_like_ci_check_out_the_pin_build_then_deploy_with_the_secrets(tmp_path: Path) -> None:
    steps = workflows(_repo(tmp_path, _DECLARED))[sitedeploy.WORKFLOW]['jobs']['deploy']['steps']
    runs = [step.get('run', '') for step in steps]
    sync = next(i for i, run in enumerate(runs) if run.startswith('uv sync --frozen'))
    fetch = next(i for i, step in enumerate(steps) if step.get('env', {}).get('WHERE') == 'backend')
    assert steps[fetch]['env']['REV'] == '0123456789abcdef0123456789abcdef01234567'
    assert 'secrets.BACKEND_READ_TOKEN' in steps[fetch]['env']['TOKEN']
    assert runs[fetch + 1] == 'uv run --no-sync python -m dev_lab.dev.dep --bootstrap backend'
    assert runs[fetch + 2 : fetch + 4] == [
        'uv run --no-sync python scripts/build.py --backend backend',
        'uv run --no-sync python scripts/check.py',
    ]
    deploy = steps[-1]
    assert sync < fetch < len(steps) - 1
    assert deploy['working-directory'] == 'output/site'
    assert 'wrangler@4 deploy' in deploy['run']
    assert deploy['env'] == {name: f'${{{{ secrets.{name} }}}}' for name in sitedeploy.SECRETS}


def test_the_promote_job_dispatches_the_deploy_on_the_trunk_after_promoting(tmp_path: Path) -> None:
    promote = workflows(_repo(tmp_path, _DECLARED))['ci.yml']['jobs']['promote']
    runs = [step.get('run', '') for step in promote['steps']]
    at = next(i for i, run in enumerate(runs) if 'dev_lab.dev.integrate promote' in run)
    assert runs[at + 1] == 'gh workflow run deploy.yml --repo "$GITHUB_REPOSITORY" --ref main'
    assert promote['permissions']['actions'] == 'write'


@pytest.mark.parametrize(
    ('old', 'new', 'named'),
    [
        ('target = "cloudflare-assets"', 'target = "ftp"', 'target'),
        ('target = "cloudflare-assets"\n', '', 'target'),
        ('build = [', 'build = "x"\nunused = [', 'build'),
        ('directory = "output/site"', 'directory = "../site"', 'directory'),
        ('directory = "output/site"', 'directory = "output/site"\non = "trunk"', "unknown key 'on'"),
        ('rev = "0123456789abcdef0123456789abcdef01234567"', 'rev = "main"', 'rev'),
        ('repository = "https://', 'repository = "git@', 'repository'),
        ('token = "BACKEND_READ_TOKEN"', 'token = "${{ x }}"', 'token'),
        ('bootstrap = true', 'bootstrap = "yes"', 'bootstrap'),
        ('[tool.dev_lab.deploy.checkouts.backend]', '[tool.dev_lab.deploy.checkouts."../up"]', 'checkouts.../up'),
    ],
)
def test_a_malformed_declaration_is_refused_naming_the_key(old: str, new: str, named: str) -> None:
    assert old in _DECLARED
    with pytest.raises(ValueError, match=r'\[tool\.dev_lab\.deploy\]') as refused:
        sitedeploy.deploy_workflow(_DECLARED.replace(old, new, 1), 'pyproject.toml')
    assert named in str(refused.value)
