"""``service restart|show``: one DECLARED unit restarted under one consent, its state and cause kept (2026-12-11).

forge-a1's Gitea stalled ~45 min and no ops verb restarted it; the evidence here is what the verb runs (a fake
runner), what it refuses before a credential is spent, and the before/after state and diagnosis it prints.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from dev_lab.ops import servicehealth, servicerestart
from dev_lab.ops.config import OpsConfig, load
from dev_lab.ops.consent.actions import ACTIONS, read_answer
from dev_lab.ops.consent.credential import ConsentRefused

_GITEA = '[ops.gitea]\nservice = "gitea"\napi = "http://127.0.0.1:3000"\n[ops.gitea.app_ini.server]\nX = 1\n'


def _config(tmp: Path, gitea: str = _GITEA) -> OpsConfig:
    path = tmp / 'host.toml'
    path.write_text(
        f'[ops]\nhome = "{(tmp / "home").as_posix()}"\npython = "/opt/ops/bin/python"\nrepos = []\n{gitea}',
        encoding='utf-8',
    )
    return load(path, environ={})


class _Host:
    """A fake host: ``systemctl show`` answers from a state that a restart moves, every argv recorded."""

    def __init__(self, *, restart_code: int = 0) -> None:
        self.ran: list[list[str]] = []
        self.pid = 100
        self.restart_code = restart_code

    def __call__(self, argv: Sequence[str]) -> tuple[int, str]:
        self.ran.append(list(argv))
        if argv[:2] == ['systemctl', 'show']:
            return 0, (f'ActiveState=active\nMainPID={self.pid}\nMemoryCurrent=7000000000\nNRestarts=0\n'
                       'ControlGroup=/system.slice/gitea.service\n')  # fmt: skip
        if argv[:2] == ['systemctl', 'restart']:
            self.pid = 200
            return self.restart_code, ''
        if argv[0] == 'journalctl':
            return 0, 'Dec 11 gitea[100]: context deadline exceeded\n'
        return 1, ''


_FILES = {
    '/proc/meminfo': 'MemTotal:        8000000 kB\nMemAvailable:     100000 kB\n',
    '/proc/loadavg': '9.50 8.00 7.00 3/400 1234\n',
    '/proc/pressure/memory': 'some avg10=40.00 avg60=35.00 avg300=20.00 total=1\nfull avg10=30.00 avg60=25.00 '
    'avg300=10.00 total=1\n',
    '/sys/fs/cgroup/system.slice/gitea.service/memory.pressure': 'some avg10=50.00 avg60=45.00 avg300=30.00 '
    'total=1\nfull avg10=40.00 avg60=33.00 avg300=20.00 total=1\n',
}


def _read(path: str) -> str:
    if path not in _FILES:
        raise FileNotFoundError(path)
    return _FILES[path]


def _slow(url: str) -> tuple[float, str]:
    return 30.0, f'timed out: {url}'


def test_the_declared_units_are_the_gitea_service_and_the_units_install_renders(tmp_path: Path) -> None:
    assert servicehealth.declared_units(_config(tmp_path)) == ('gitea',)
    assert servicehealth.declared_units(_config(tmp_path, gitea='')) == ()


def test_an_undeclared_unit_is_refused_before_the_credential_is_spent(tmp_path: Path) -> None:
    spent: list[str] = []
    host = _Host()
    with pytest.raises(servicerestart.RestartRefused, match=r'sshd is not a unit this host declares.*gitea'):
        servicerestart.restart(_config(tmp_path), 'sshd', redeem=lambda _c, s: spent.append(s), credential={},
                               run=host, read=_read, fetch=_slow)  # fmt: skip
    assert spent == []
    assert ['systemctl', 'restart', 'sshd'] not in host.ran


def test_a_refused_credential_restarts_nothing(tmp_path: Path) -> None:
    host = _Host()

    def refuse(_credential: object, _subject: str) -> None:
        msg = 'expired'
        raise ConsentRefused(msg)

    with pytest.raises(ConsentRefused):
        servicerestart.restart(_config(tmp_path), 'gitea', redeem=refuse, credential={}, run=host, read=_read,
                               fetch=_slow)  # fmt: skip
    assert not any(argv[:2] == ['systemctl', 'restart'] for argv in host.ran)


def test_a_consented_restart_keeps_the_state_before_and_after_and_the_diagnosis(tmp_path: Path) -> None:
    spent: list[str] = []
    code, lines = servicerestart.restart(_config(tmp_path), 'gitea', redeem=lambda _c, s: spent.append(s),
                                         credential={}, run=_Host(), read=_read, fetch=_slow)  # fmt: skip
    said = '\n'.join(lines)
    assert code == 0
    assert spent == ['gitea']
    assert 'before: ActiveState=active MainPID=100 MemoryCurrent=7000000000 NRestarts=0' in said
    assert 'after: ActiveState=active MainPID=200' in said
    assert 'context deadline exceeded' in said  # the journal tail
    assert 'memory 7000000000 B of 8192000000 B (85%)' in said
    assert 'load 9.50 8.00 7.00' in said
    assert 'cgroup memory pressure: some avg10=50.00' in said
    assert 'api http://127.0.0.1:3000/api/v1/version: 30.00 s (timed out' in said


def test_a_failed_restart_is_a_failure_and_still_says_the_state(tmp_path: Path) -> None:
    code, lines = servicerestart.restart(_config(tmp_path), 'gitea', redeem=lambda _c, _s: None, credential={},
                                         run=_Host(restart_code=1), read=_read, fetch=_slow)  # fmt: skip
    assert code == 1
    assert any(line.startswith('after:') for line in lines)
    assert any('systemctl restart gitea exited 1' in line for line in lines)


def test_the_subject_is_the_unit_and_an_undeclared_one_stands_refused(tmp_path: Path) -> None:
    config = _config(tmp_path)
    assert read_answer(servicerestart.subject(config, 'gitea')) == ('gitea', None)
    unit, standing = read_answer(servicerestart.subject(config, 'sshd'))
    assert unit == 'sshd'
    assert standing is not None
    assert 'not a unit this host declares' in standing


def test_the_action_is_a_registry_row_read_on_its_host() -> None:
    row = ACTIONS[servicerestart.ACTION]
    assert servicerestart.ACTION == 'ops.service.restart'
    assert row.reads == ('service', 'restart')
    assert not row.rederives


def test_probe_findings_name_a_stalled_gitea(tmp_path: Path) -> None:
    found = servicehealth.findings(_config(tmp_path), run=_Host(), read=_read, fetch=_slow)
    keys = {finding.key for finding in found}
    assert keys == {'service|gitea|api', 'service|gitea|pressure'}
    assert all('service restart --unit gitea' in finding.detail for finding in found)


def test_a_healthy_gitea_has_no_finding(tmp_path: Path) -> None:
    calm = dict(_FILES)
    calm['/sys/fs/cgroup/system.slice/gitea.service/memory.pressure'] = (
        'some avg10=0.00 avg60=0.00 avg300=0.00 total=1\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=1\n'
    )
    found = servicehealth.findings(_config(tmp_path), run=_Host(), read=lambda path: calm.get(path) or _read(path),
                                   fetch=lambda _u: (0.05, '200'))  # fmt: skip
    assert found == []


def test_no_gitea_declared_no_finding(tmp_path: Path) -> None:
    assert servicehealth.findings(_config(tmp_path, gitea=''), run=_Host(), read=_read, fetch=_slow) == []
