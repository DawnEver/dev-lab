"""THE RELEASE GATE: a dev-lab release is never carried to a host whose live config still holds a key it refuses.

User ruling 2026-12-10 (toolchain): before ``ops upgrade`` installs a target, the TARGET's strict loader loads the
host's live file. Refused, and the reviewed candidate loads: proceed, ``config apply pending``. The candidate
refuses too: nothing is installed, the refusal names the file, the key and the door (fix hosts-config first). The
workstation's ``planrun preflight`` asks the same of the reviewed ``hosts/<host>.toml`` with the granted sha's loader.

PLANTED CONTROLS: a clean live file installs with no gate line; a gate that cannot run says so and installs.
"""

from __future__ import annotations

import contextlib
import json
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest
from test_dev_planrun import CONF, HOST, PY, FakeHost, secret_here

from dev_lab.dev import planrunpreflight, planrunsteps, planrunupgrade
from dev_lab.ops import upgrade, upgradegate
from dev_lab.ops.config import OpsConfig, load
from dev_lab.ops.consent.plan import parsed

__all__ = ['secret_here']

TIP = '49bf43b17c5208cac3adeea9533a80b3058dcf19'
OLD = '6b470cd9206b0a0ef901cf2a2732b4d6ebf7242f'
LOCK = 'version = 1\n'
KEY = '[ops.forge] read_only is retired: declare each login as ...'
REPO = Path(__file__).resolve().parents[1]
#: A reviewed/live file the CURRENT loader refuses by a retired key, and the same file migrated.
RETIRED = (
    '[ops]\nhome = "/srv/ops"\npython = "/opt/dev-lab/.venv/bin/python"\n'
    '[ops.forge]\napi = "http://127.0.0.1:9000"\nadmin = "admin"\nread_only = ["reader"]\n'
)
CLEAN = '[ops]\nhome = "/srv/ops"\npython = "/opt/dev-lab/.venv/bin/python"\n'


def _host(tmp: Path) -> OpsConfig:
    path = tmp / 'supervise.toml'
    path.write_text(
        f'[ops]\nhome = "{(tmp / "home").as_posix()}"\npython = "/opt/dev-lab/.venv/bin/python"\n'
        '[ops.upgrade]\nsource = "https://forge.example/o/dev-lab.git"\n',
        encoding='utf-8',
    )
    return load(path, environ={})


def _staged(_source: str, _ref: str) -> contextlib.nullcontext[Path]:
    return contextlib.nullcontext(Path('target-src'))


def _probe(live: str, *, live_says: tuple[int, str], candidate_says: tuple[int, str]) -> upgrade.Runner:
    """``[ops] python``: the recorded commit, then the gate's two loads (live file, candidate) and clean checks."""
    commits = iter([OLD, TIP, TIP])

    def probe(argv: Sequence[str]) -> tuple[int, str]:
        if 'direct_url' in argv[-1]:
            return 0, next(commits)
        if argv[2] == upgradegate.LOADS:
            return live_says if argv[4] == live else candidate_says
        return 0, ''

    return probe


def _run(host: OpsConfig, live_says: tuple[int, str], candidate_says: tuple[int, str]) -> tuple[int, str, list]:
    installs: list[list[str]] = []
    code, said = upgrade.run(
        host,
        install=lambda argv: (installs.append(list(argv)), (0, ''))[1],
        probe=_probe(str(host.path), live_says=live_says, candidate_says=candidate_says),
        fetch=lambda _source, _ref: (TIP, LOCK),
        follow=lambda _config, _probe: '',
        candidate=lambda _config: CLEAN,
        stage=_staged,
    )
    return code, said, installs


def test_a_release_refusing_the_live_file_and_its_candidate_installs_nothing(tmp_path: Path) -> None:
    host = _host(tmp_path)
    code, said, installs = _run(host, (upgradegate.REFUSED, KEY), (upgradegate.REFUSED, KEY))
    assert code == 2
    assert not installs, 'never carried to the host'
    assert str(host.path) in said
    assert 'read_only is retired' in said
    assert 'Door: fix the key in the reviewed source (hosts-config' in said


def test_a_release_refusing_only_the_live_file_installs_and_its_candidate_lands_it(tmp_path: Path) -> None:
    host = _host(tmp_path)
    code, said, installs = _run(host, (upgradegate.REFUSED, KEY), (0, ''))
    assert code == 0, said
    assert len(installs) == 1
    assert said.startswith(f'dev-lab {OLD} -> {TIP}')


def test_a_clean_live_file_installs_with_no_gate_line(tmp_path: Path) -> None:
    """PLANTED CONTROL: nothing refused, nothing said."""
    code, said, installs = _run(_host(tmp_path), (0, ''), (0, ''))
    assert (code, said, len(installs)) == (0, f'dev-lab {OLD} -> {TIP}', 1)


def test_a_gate_the_target_loader_cannot_run_is_said_once_and_installs(tmp_path: Path) -> None:
    code, said, installs = _run(_host(tmp_path), (4, 'the target loader does not import here: X'), (0, ''))
    assert code == 0
    assert len(installs) == 1
    assert said.count('release gate unchecked') == 1


def test_a_planned_upgrade_the_gate_refuses_spends_no_credential(tmp_path: Path) -> None:
    host = _host(tmp_path)
    redeemed: list[str] = []
    code, said = upgrade.planned(
        host,
        TIP,
        redeem=lambda _credential, sha: redeemed.append(sha),
        credential=object(),
        install=lambda _argv: (0, ''),
        probe=_probe(str(host.path), live_says=(upgradegate.REFUSED, KEY), candidate_says=(upgradegate.REFUSED, KEY)),
        fetch=lambda _source, _ref: (TIP, LOCK),
        candidate=lambda _config: RETIRED,
        stage=_staged,
    )
    assert code == 2
    assert 'credential not spent' in said
    assert not redeemed


def _head_src(tmp: Path) -> Path:
    """The checkout's committed ``src``, archived as the gate archives a target."""
    return upgradegate.archived(['git', '-C', str(REPO)], 'HEAD', tmp)


def test_the_target_loader_refuses_a_retired_key_by_name(tmp_path: Path) -> None:
    """The real staged loader, a real interpreter: the exit code tells a refusal from an unloadable target."""
    src = _head_src(tmp_path / 'tree')
    live = tmp_path / 'live.toml'
    live.write_text(RETIRED, encoding='utf-8')
    said = upgradegate.target_loads(sys.executable, src, live, upgrade.run_check, structure=True)
    assert said.refused, said
    assert 'read_only is retired' in said.said
    live.write_text(CLEAN, encoding='utf-8')
    assert upgradegate.target_loads(sys.executable, src, live, upgrade.run_check, structure=True) == (
        upgradegate.Verdict()
    )


SHA = 'c' * 40
UPGRADE = {'host': HOST, 'action': 'ops.upgrade', 'subject': SHA}


def _preflight(tmp: Path, reviewed: str, *, config_host: str = 'forge-a1') -> tuple[bool, list[str]]:
    host = FakeHost()
    host.doors |= {('upgrade', '--sha')}
    host.subjects['upgrade'] = SHA
    host.upgrade_probe = ('3.14.2\nrebuilds\n', 0)
    src = _head_src(tmp / 'tree')
    read: list[tuple[str, str, str]] = []
    readers = planrunpreflight.Readers(
        text=lambda source, path, ref: (read.append((source, path, ref)), reviewed)[1],
        config_source=lambda: 'https://forge.example/o/hosts-config.git',
        target=lambda _sha: contextlib.nullcontext(src),
    )
    step = planrunsteps.Step(('upgrade', '--sha', SHA), HOST, CONF, PY, config_host=config_host)
    plan = parsed({'hosts': [HOST], 'grants': [UPGRADE]})
    green, lines = planrunpreflight.preflight(plan, planrunsteps.Steps((step,)), lambda _dest: host, readers=readers)
    if config_host:
        assert read == [('https://forge.example/o/hosts-config.git', f'hosts/{config_host}.toml', 'main')]
    return green, lines


def test_preflight_blocks_an_upgrade_whose_release_refuses_the_reviewed_host_file(tmp_path: Path) -> None:
    green, lines = _preflight(tmp_path, RETIRED)
    assert not green
    assert 'BLOCKED -- release cccccccccccc refuses the reviewed hosts/forge-a1.toml' in lines[1]
    assert 'read_only is retired' in lines[1]
    assert lines[-1] == planrunpreflight.BLOCKED


def test_preflight_is_green_when_the_release_loads_the_reviewed_host_file(tmp_path: Path) -> None:
    """PLANTED CONTROL: the same step over the migrated file."""
    green, lines = _preflight(tmp_path, CLEAN)
    assert green, lines
    assert lines[-1].startswith('preflight: green, every door checked')


def test_an_upgrade_step_naming_no_config_host_is_listed_unchecked(tmp_path: Path) -> None:
    green, lines = _preflight(tmp_path, CLEAN, config_host='')
    assert green, lines
    assert 'the step names no config_host' in lines[-1]


def test_a_steps_file_may_name_config_host_on_an_upgrade_step(tmp_path: Path) -> None:
    plan = parsed({'hosts': [HOST], 'grants': [UPGRADE]})
    path = tmp_path / 'steps.json'
    steps = {'config': CONF, 'python': PY, 'steps': [{'argv': ['upgrade', '--sha', SHA], 'config_host': 'forge-a1'}]}
    path.write_text(json.dumps(steps), encoding='utf-8')
    assert planrunsteps.load_steps(path, plan).steps[0].config_host == 'forge-a1'


@pytest.mark.parametrize('sha', ['0' * 40])
def test_a_sha_this_checkout_lacks_is_unchecked_never_guessed(sha: str) -> None:
    blocker, unchecked = planrunupgrade.config_refused('forge-a1', sha, text=lambda: CLEAN)
    assert blocker is None
    assert unchecked.startswith(f'whether {sha[:12]} loads hosts/forge-a1.toml (unread here:')
