"""An install run as root on the live host enables the units it rendered (issue #557).

Account, package and sshd steps stay the operator's; a follow timer rendered but left disabled died at reboot.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from dev_lab.ops import enableunits, hostverbs
from dev_lab.ops.caddy import Caddy, loaded, reload_step
from dev_lab.ops.install import Rendered
from dev_lab.ops.pgroles import Postgres

if TYPE_CHECKING:
    from dev_lab.ops.config import OpsConfig

STEPS = (
    'id dev-lab || useradd --system dev-lab',
    'systemctl daemon-reload',
    'systemctl enable --now dev-lab-ops-upgrade-follow.timer',
    'apt-get install -y libpam-oath',
    'sshd -t && systemctl reload ssh',
    'systemctl daemon-reload',
    'systemctl enable --now dev-lab-supervise.service',
)


def test_the_rendered_units_are_enabled_and_the_rest_is_left_to_the_operator() -> None:
    units, rest = enableunits.split(STEPS)
    assert units == ('dev-lab-ops-upgrade-follow.timer', 'dev-lab-supervise.service')
    # the planted control: account, package and auth-surface steps are never run by install
    assert rest == (
        'id dev-lab || useradd --system dev-lab',
        'apt-get install -y libpam-oath',
        'sshd -t && systemctl reload ssh',
    )


def test_enabling_reloads_once_then_enables_each_unit() -> None:
    ran: list[list[str]] = []
    failed = enableunits.enable(('a.timer', 'b.service'), run=lambda argv: ran.append(argv) or 0)
    assert failed == ()
    assert ran == [['systemctl', 'daemon-reload'],
                   ['systemctl', 'enable', '--now', 'a.timer'],
                   ['systemctl', 'enable', '--now', 'b.service']]  # fmt: skip


def test_a_unit_that_does_not_enable_is_named_not_swallowed() -> None:
    failed = enableunits.enable(('a.timer', 'b.service'), run=lambda argv: 1 if 'b.service' in argv else 0)
    assert failed == ('b.service',)


def _as_root_install(monkeypatch, root: Path, postgres: Postgres | None = None) -> list[tuple[str, ...]]:
    enabled: list[tuple[str, ...]] = []
    monkeypatch.setattr(hostverbs.sys, 'platform', 'linux')
    monkeypatch.setattr(hostverbs.os, 'geteuid', lambda: 0, raising=False)
    monkeypatch.setattr(hostverbs.install, 'install', lambda *_a, **_k: Rendered({}, STEPS))
    monkeypatch.setattr(hostverbs.enableunits, 'enable', lambda units: enabled.append(tuple(units)) or ())
    assert (
        hostverbs.install_verb(
            cast(
                'OpsConfig', SimpleNamespace(postgres=postgres, gitea=None, access=None, caddy=None, retired_units=())
            ),
            root,
        )
        == 0
    )
    return enabled


def test_install_as_root_on_the_live_host_enables_its_units(monkeypatch) -> None:
    assert _as_root_install(monkeypatch, Path('/')) == [
        ('dev-lab-ops-upgrade-follow.timer', 'dev-lab-supervise.service')
    ]


def test_install_into_a_staging_root_enables_nothing(monkeypatch, tmp_path: Path) -> None:
    assert _as_root_install(monkeypatch, tmp_path) == []


def test_declared_pg_roles_are_ensured_on_the_live_host_and_printed_elsewhere(
    monkeypatch, tmp_path: Path, capsys
) -> None:
    """PLANTED CONTROL: only the live host as root runs the ensure; a staging root only prints it."""
    declared = Postgres(roles={'supervisor': ('pg_monitor',)})
    ensured: list[Postgres] = []
    monkeypatch.setattr(hostverbs.pgroles, 'ensure', lambda postgres: ensured.append(postgres) or True)
    _as_root_install(monkeypatch, tmp_path, declared)
    assert ensured == []
    assert 'runuser -u postgres -- psql' in capsys.readouterr().out
    _as_root_install(monkeypatch, Path('/'), declared)
    assert ensured == [declared]
    assert 'ensured' in capsys.readouterr().out


def test_the_live_install_loads_the_caddyfile_it_wrote_and_an_invalid_one_stays_owed(tmp_path: Path, capsys) -> None:
    """2026-12-25: a consented reinstall settled ``installed`` while the route it wrote answered as before."""
    caddy = Caddy(allow=('198.51.100.0/24',))
    live = tmp_path / 'etc/caddy/Caddyfile'
    live.parent.mkdir(parents=True)
    live.write_text('a.example {\n}\n', encoding='utf-8')
    owed = ('sshd -t && systemctl reload ssh', reload_step(caddy))
    codes, ran = {'caddy': 1}, []

    def run(argv: list[str]) -> int:
        ran.append(argv)
        return codes.get(argv[0], 0)

    assert loaded(caddy, tmp_path, owed, run) == owed, 'a refused file is still owed'
    assert ran == [['caddy', 'validate', '--config', '/etc/caddy/Caddyfile']], 'a refused file is never loaded'
    stamp = live.with_name('Caddyfile.reloaded-sha256')
    assert not stamp.exists()
    codes.clear()
    assert loaded(caddy, tmp_path, owed, run) == owed[:1]
    assert ran[-1] == ['systemctl', 'reload', 'caddy']
    assert stamp.read_text(encoding='utf-8').split()[0] == hashlib.sha256(live.read_bytes()).hexdigest()
    assert capsys.readouterr().out.count('reloaded  caddy') == 1
    ran.clear()
    assert loaded(caddy, tmp_path, owed[:1], run) == owed[:1]
    assert ran == [], 'PLANTED CONTROL: nothing owed, nothing run'
