"""A Gitea repo's relock is the ``[ops.relock]`` duty of the ops host its family binds (user ruling D139).

Each pass runs the CI job's own verb (``python -m dev_lab.dev.relock``) in a fresh checkout of the integration tip,
under the host's work dir and temp prefix, with the promote credential; a failure is an alert, never quiet.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import cast

import pytest
from _ops_fixtures import config, git, origin
from lab_commons.temp import TEMP_PREFIX

from dev_lab.ops import hostverbs, install
from dev_lab.ops.config import OpsConfig
from dev_lab.ops.relock import Outcome, credential_overlay, run


def _host(tmp_path: Path, repos: list[str]) -> OpsConfig:
    listed = ', '.join(f'"{url}"' for url in repos)
    return config(tmp_path, [], extra=f'[ops.relock]\nrepos = [{listed}]\n')


def test_the_relock_verb_runs_in_a_checkout_of_the_integration_tip(tmp_path: Path) -> None:
    url, tip = origin(tmp_path)
    host = _host(tmp_path, [url])
    seen: list[tuple[list[str], Path, str, str]] = []

    def verb(argv: list[str], tree: Path) -> tuple[int, str]:
        seen.append((argv, tree, git(tree, 'rev-parse', 'HEAD'), (tree / 'x').read_text(encoding='utf-8')))
        return 0, '[relock] relocked integrate/main'

    [outcome] = run(host, relock=verb)
    [(argv, tree, head, text)] = seen
    assert argv == ['-I', '-m', 'dev_lab.dev.relock', '--root', str(tree)], 'the CI job runs the same verb'
    assert (head, text) == (tip, 'x'), 'a working checkout of origin/<integration>'
    assert tree.parent.name.startswith(TEMP_PREFIX), 'under the declared temp prefix'
    assert host.home in tree.parents, "in the ops host's work dir"
    assert not tree.exists(), 'the checkout is removed after the pass'
    assert outcome == Outcome('alpha', 'relocked', '[relock] relocked integrate/main')


def test_the_checkout_pushes_with_the_promote_credential(tmp_path: Path) -> None:
    url, _ = origin(tmp_path)
    host = _host(tmp_path, [url])
    helpers: list[str] = []
    run(host, relock=lambda _argv, tree: (helpers.append(git(tree, 'config', 'credential.helper')), (0, ''))[1])
    assert host.promote is not None
    assert helpers == [f'store --file={host.promote.credentials}']


def test_a_failing_relock_is_a_failure_naming_what_it_said(tmp_path: Path) -> None:
    url, _ = origin(tmp_path)
    [outcome] = run(_host(tmp_path, [url]), relock=lambda _argv, _tree: (1, 'the push lost its lease'))
    assert (outcome.state, outcome.detail) == ('failed', 'relock exit 1: the push lost its lease')


def test_one_failing_repo_does_not_stop_the_next(tmp_path: Path) -> None:
    url, _ = origin(tmp_path)
    missing = (tmp_path / 'forge' / 'owner' / 'gone.git').as_uri()
    outcomes = run(_host(tmp_path, [missing, url]), relock=lambda _argv, _tree: (0, ''))
    assert [outcome.state for outcome in outcomes] == ['failed', 'relocked']


def test_a_host_without_the_duty_is_refused_naming_it(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r'enables no \[ops\.relock\]'):
        run(config(tmp_path, []))


def test_the_duty_needs_the_promote_identity(tmp_path: Path) -> None:
    path = tmp_path / 'supervise.toml'
    path.write_text(f'[ops]\nhome = "{tmp_path.as_posix()}"\npython = "py"\n[ops.relock]\nrepos = []\n', 'utf-8')
    from dev_lab.ops.config import load  # noqa: PLC0415

    with pytest.raises(ValueError, match=r'declare \[ops\.promote\]'):
        load(path, environ={})


def test_every_failure_is_alerted(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: a relocked repo alerts nothing."""
    alerted: list[tuple[str, str]] = []
    passes = [Outcome('a', 'failed', 'relock exit 1: red'), Outcome('b', 'relocked', 'ok')]
    monkeypatch.setattr(hostverbs.relock, 'run', lambda _config: passes)
    monkeypatch.setattr(hostverbs, 'alert', lambda _config, title, detail: alerted.append((title, detail)))
    assert hostverbs.relock_verb(cast('OpsConfig', None)) == 1
    assert alerted == [('relock FAILED a', 'relock exit 1: red')]


def test_install_renders_the_hourly_relock_unit_as_the_promote_user(tmp_path: Path) -> None:
    host = _host(tmp_path, [])
    rendered = install.files(host)
    service = rendered[f'etc/systemd/system/{install.UNIT}-relock.service']
    timer = rendered[f'etc/systemd/system/{install.UNIT}-relock.timer']
    assert 'User=promote' in service
    assert ' relock' in service
    assert 'OnCalendar=hourly' in timer


def test_a_failure_leads_with_its_cause_before_the_tail(tmp_path: Path) -> None:
    """forge-a1 2026-12-07: the alert showed only the tail -- the drift alarm -- and cut off the RelockFailed cause."""
    url, _ = origin(tmp_path)
    said = (
        '::error title=relock failed::the integrate/main lock could not be relocked: uv pip install exited 1\n'
        + 'noise\n' * 200
        + 'Moved past the bound (2 days): ai-lab (29 behind)'
    )
    [outcome] = run(_host(tmp_path, [url]), relock=lambda _argv, _tree: (1, said))
    assert outcome.detail.startswith(
        'relock exit 1: the integrate/main lock could not be relocked: uv pip install exited 1 -- tail: '
    )
    assert outcome.detail.endswith('Moved past the bound (2 days): ai-lab (29 behind)')


def test_every_git_the_verb_starts_reads_the_promote_credential(tmp_path: Path) -> None:
    """forge-a1 2026-12-07: uv fetched a private dependency from its cache, outside the clone: no credential."""
    env = {'PATH': os.environ['PATH'], **credential_overlay('/srv/creds')}
    elsewhere = tmp_path / 'not-a-clone'
    elsewhere.mkdir()
    argv = [shutil.which('git') or 'git', 'config', '--get', 'credential.helper']
    said = subprocess.run(argv, cwd=elsewhere, env=env, capture_output=True, text=True, check=True)
    assert said.stdout.strip() == 'store --file=/srv/creds'
