"""An ``ops.upgrade`` subject is derived HERE, so a non-issuer upgrade step is green before the code.

The host still re-checks the tip at run.

Incident 2026-12-10: an upgrade step on forge-amd2 (not the consent issuer) could never preflight green -- its host
admits no login before the code and the issuer reads only its own host. The subject is the tip sha of the declared
``[ops.upgrade] ref`` of ``source``, which this workstation reads from hosts-config and the source itself.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from dev_lab.dev import planrun, planrunpreflight, planrunsteps, planrunupgrade, sshholdwire
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.plan import Plan, parsed

CONFIG_SOURCE = 'https://forge.example/team/host-config.git'
DEVLAB = 'https://forge.example/team/dev-lab.git'
HOST_NAME = 'worker'
HOST_TEXT = f'[ops.upgrade]\nsource = "{DEVLAB}"\nextras = ["ops"]\nref = "main"\n'
TIP = 'a' * 40
DEST = 'ops@worker.example.org'
CONF, PY = '/etc/dev-lab/supervise.toml', '/usr/bin/python3'


def _readers(text: str = HOST_TEXT, tips: Mapping[tuple[str, str], str] | None = None) -> planrunpreflight.Readers:
    tips = {(DEVLAB, 'main'): TIP} if tips is None else tips

    def read(source: str, path: str, ref: str) -> str:
        assert (source, path, ref) == (CONFIG_SOURCE, f'hosts/{HOST_NAME}.toml', 'main')
        return text

    def tip(source: str, ref: str) -> str:
        if (source, ref) not in tips:
            msg = f'{ref} not found in {source}'
            raise ValueError(msg)
        return tips[source, ref]

    def no_issuer(dest: str, action: str, argv: list[str]) -> tuple[str, str | None]:
        msg = f'the issuer reads only its own host, not {dest} ({action} {argv})'
        raise ConsentRefused(msg)

    return planrunpreflight.Readers(text=read, config_source=lambda: CONFIG_SOURCE, issued=no_issuer, tip=tip)


def test_the_subject_is_the_tip_of_the_declared_ref_of_the_declared_source() -> None:
    readers = _readers()
    assert planrunupgrade.declared_subject(f'hosts/{HOST_NAME}.toml', readers.text, CONFIG_SOURCE, readers.tip) == TIP
    moved = _readers(
        HOST_TEXT.replace('ref = "main"', 'ref = "integrate/main"'), {(DEVLAB, 'integrate/main'): 'b' * 40}
    )
    assert planrunupgrade.declared_subject(f'hosts/{HOST_NAME}.toml', moved.text, CONFIG_SOURCE, moved.tip) == 'b' * 40


def test_a_host_file_declaring_no_upgrade_names_the_cause() -> None:
    readers = _readers('[cycle]\ninterval_s = 60\n')
    with pytest.raises(ValueError, match=r'declares no \[ops.upgrade\] source'):
        planrunupgrade.declared_subject(f'hosts/{HOST_NAME}.toml', readers.text, CONFIG_SOURCE, readers.tip)


class _Down:
    def run(self, command: str, stdin: bytes | None = None) -> tuple[str, int]:
        del stdin
        msg = f'no held session ({command})'
        raise sshholdwire.HoldRefused(msg)

    def put(self, path: str, text: str) -> None:
        del path, text


def _plan(subject: str) -> Plan:
    return parsed({'hosts': [DEST], 'grants': [{'host': DEST, 'action': 'ops.upgrade', 'subject': subject}]})


def _step(*, derivable: bool = True) -> planrunsteps.Step:
    return planrunsteps.Step(('upgrade',), DEST, CONF, PY, config_host=HOST_NAME if derivable else '')


def test_an_unreachable_non_issuer_upgrade_is_green_with_its_subject_derived_here() -> None:
    """PLANTED: the same step with another granted sha blocks naming both; with no config_host it stays unread."""
    steps = planrunsteps.Steps((_step(),))
    green, lines = planrunpreflight.preflight(_plan(TIP), steps, lambda _d: _Down(), readers=_readers())
    assert green, lines
    assert any('subject derived here' in line and 'door is checked at run' in line for line in lines), lines
    green, lines = planrunpreflight.preflight(_plan('c' * 40), steps, lambda _d: _Down(), readers=_readers())
    assert not green
    assert any(f'derived here {TIP}' in line for line in lines), lines
    bare = planrunsteps.Steps((_step(derivable=False),))
    green, lines = planrunpreflight.preflight(_plan(TIP), bare, lambda _d: _Down(), readers=_readers())
    assert not green
    assert any("the host's to derive" in line for line in lines), lines


def test_config_host_is_accepted_on_an_upgrade_step(tmp_path: Path) -> None:
    path = tmp_path / 'steps.json'
    path.write_text(
        json.dumps({'config': CONF, 'python': PY, 'steps': [{'argv': ['upgrade'], 'config_host': HOST_NAME}]}),
        encoding='utf-8',
    )
    assert planrunsteps.load_steps(path, _plan(TIP)).steps[0].config_host == HOST_NAME


def test_planrun_subject_upgrade_prints_the_tip_with_no_host(capsys: pytest.CaptureFixture[str]) -> None:
    assert planrun.main(['subject', '--upgrade', HOST_NAME], readers=_readers()) == 0
    assert capsys.readouterr().out.strip() == TIP
