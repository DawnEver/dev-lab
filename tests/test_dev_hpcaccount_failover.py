"""ONE DECLARATION, EVERY LOGIN NODE (user rulings 2026-12-05): the probe picks the live node; one node owns the cron.

PLANTED CONTROLS: a node that authenticates but never answers counts as dead; both alive, the first declared wins;
a second node's tick is refused while the owner's stamp is fresh and takes over once it is stale; a research
deploy writes no scheduled line and names the ruling; an HPC clone refuses a commit naming the read-only ruling.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from lab_commons.hpc.cluster import Runner, Unreachable
from lab_commons.hpc.grants import Grant

from dev_lab.dev.hpcaccount import cronowner, deploy, fleet, transport
from dev_lab.dev.hpcaccount.checkout import READ_ONLY, read_only
from dev_lab.dev.hpcaccount.spec import Deployment
from dev_lab.dev.hpcaccount.steps import RESEARCH_NO_CRON, Step, Tools

_GIT = shutil.which('git') or 'git'
_GRANT = Grant(user='u', hosts=('hpclogin01.example', 'hpclogin02.example'), slurm_account='a', cluster_name='ada')


@pytest.fixture(autouse=True)
def _reach(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transport, 'require', lambda _dest: None)


def test_a_dead_first_node_hands_the_account_to_the_second() -> None:
    asked: list[str] = []
    alive = {'u@hpclogin02.example'}
    assert transport.live_host(_GRANT, answers=lambda d: asked.append(d) or d in alive) == 'hpclogin02.example'
    assert asked == ['u@hpclogin01.example', 'u@hpclogin02.example']


def test_both_alive_the_first_declared_wins_every_time() -> None:
    assert {transport.live_host(_GRANT, answers=lambda _d: True) for _ in range(3)} == {'hpclogin01.example'}


def test_no_node_answering_is_refused_naming_each() -> None:
    with pytest.raises(Unreachable, match=r'hpclogin01\.example, u@hpclogin02\.example'):
        transport.live_host(_GRANT, answers=lambda _d: False)


def test_a_node_that_authenticates_but_never_answers_is_dead(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transport, 'held', lambda _d: False)

    def silent(dest: str, _timeout: float) -> Runner:
        def run(command: str, _stdin: str | None = None) -> str:
            if dest.endswith('01.example'):
                raise subprocess.TimeoutExpired(command, transport.PROBE_S)
            return 'ok\n'

        return run

    monkeypatch.setattr(transport, '_ssh', silent)
    assert transport.live_host(_GRANT) == 'hpclogin02.example'


def test_a_layer_naming_no_host_is_reached_on_the_probed_node() -> None:
    target = fleet._checked(_GRANT, {'root': '/r/src'}, 'layer', 'declare it')
    assert not isinstance(target, str)
    assert target.host == ''
    picked = fleet._live(_GRANT, target, lambda _g: 'hpclogin02.example')
    assert not isinstance(picked, str)
    assert picked.host == 'hpclogin02.example'


def test_the_cron_owner_stamp_lets_one_node_tick(tmp_path: Path) -> None:
    stamp = cronowner.stamp_of(tmp_path / 'tick.lock')
    assert cronowner.claim(stamp, 'hpclogin01', now=1000.0, stale_after=900.0) == ''
    refused = cronowner.claim(stamp, 'hpclogin02', now=1300.0, stale_after=900.0)
    assert 'owned by hpclogin01' in refused, 'PLANTED CONTROL: a second node never ticks beside a live owner'
    assert cronowner.claim(stamp, 'hpclogin01', now=1600.0, stale_after=900.0) == ''
    assert cronowner.claim(stamp, 'hpclogin02', now=2600.0, stale_after=900.0) == '', 'a silent owner is taken over'
    assert stamp.read_text(encoding='utf-8').split()[0] == 'hpclogin02'


def test_a_research_deploy_refuses_a_scheduled_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    spec = Deployment('', tmp_path.as_posix(), '3.13', (), role='research')
    step = Step(Tools(crontab=('false',)), dry=True)
    assert deploy._cron(step, spec, tmp_path, {}, serves=False, slurm=(), setup=()) == 2
    assert RESEARCH_NO_CRON in capsys.readouterr().err


def test_an_hpc_clone_refuses_a_commit(tmp_path: Path) -> None:
    clone = tmp_path / 'clone'
    who = ('-c', 'user.name=t', '-c', 'user.email=t@invalid')
    subprocess.run([_GIT, 'init', '-q', str(clone)], check=True)
    assert read_only(Step(Tools(git=(_GIT,)), dry=False), tmp_path / 'home', clone) == 0
    done = subprocess.run(
        [_GIT, '-C', str(clone), *who, 'commit', '-q', '--allow-empty', '-m', 'x'],
        capture_output=True, text=True, encoding='utf-8', check=False,
    )  # fmt: skip
    assert done.returncode != 0, 'PLANTED CONTROL: the read-only clone took a commit'
    assert READ_ONLY in done.stderr
