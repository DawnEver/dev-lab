"""A live install retires the declared units and puts the access account in its declared groups.

The forge's supervisor ran under an app-named unit with two drop-ins long after ``dev-lab-supervise`` replaced it
(2026-12-07): install could add a unit but never take one away. The ops account could not read the journal: access
could narrow sudo but never grant a supplementary group.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_lab.ops import retireunits
from dev_lab.ops.access import ensure_groups
from dev_lab.ops.config import load
from dev_lab.ops.consentrole import Access
from dev_lab.ops.install import files


def _config(tmp_path: Path, tables: str) -> Path:
    path = tmp_path / 'supervise.toml'
    path.write_text(f'[ops]\nhome = "/h"\npython = "/opt/ops/bin/python"\nrepos = []\n{tables}', encoding='utf-8')
    return path


def test_a_retired_unit_is_disabled_then_its_file_and_drop_ins_removed(tmp_path: Path) -> None:
    units = tmp_path / 'etc/systemd/system'
    (units / 'old.service.d').mkdir(parents=True)
    (units / 'old.service').write_text('[Service]\n', encoding='utf-8')
    (units / 'old.service.d/x.conf').write_text('[Service]\n', encoding='utf-8')
    (units / 'kept.service').write_text('[Service]\n', encoding='utf-8')
    ran: list[list[str]] = []
    done = retireunits.retire(('old.service',), tmp_path, run=lambda argv: ran.append(argv) or 0)
    assert done == {'old.service': 'retired'}
    assert ran == [['systemctl', 'disable', '--now', 'old.service'], ['systemctl', 'daemon-reload']]
    assert not (units / 'old.service').exists()
    assert not (units / 'old.service.d').exists()
    assert (units / 'kept.service').is_file()  # the planted control: only the declared unit goes


def test_an_absent_retired_unit_is_already_gone_and_runs_nothing(tmp_path: Path) -> None:
    ran: list[list[str]] = []
    assert retireunits.retire(('old.service',), tmp_path, run=lambda argv: ran.append(argv) or 0) == {
        'old.service': 'absent'
    }
    assert ran == []


def test_a_unit_both_rendered_and_retired_is_refused(tmp_path: Path) -> None:
    config = load(
        _config(tmp_path, 'retired_units = ["dev-lab-supervise.service"]\n[ops.supervise]\nproject = "/srv"\n'),
        environ={},
    )
    with pytest.raises(ValueError, match=r'dev-lab-supervise\.service'):
        files(config)


def test_a_retired_name_that_is_not_a_unit_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match='retired_units'):
        load(_config(tmp_path, 'retired_units = ["../../etc/passwd"]\n'), environ={})


def test_the_access_account_joins_each_declared_group_once() -> None:
    ran: list[list[str]] = []
    role = Access(account='ops', groups=('systemd-journal',))
    assert ensure_groups(role, run=lambda argv: ran.append(argv) or 0) == ()
    assert ran == [['usermod', '--append', '--groups', 'systemd-journal', 'ops']]
    assert ensure_groups(Access(account='ops'), run=lambda argv: ran.append(argv) or 0) == ()
    assert len(ran) == 1  # no groups declared, nothing run


def test_a_group_that_does_not_apply_is_named() -> None:
    role = Access(account='ops', groups=('systemd-journal',))
    assert ensure_groups(role, run=lambda _argv: 6) == ('systemd-journal',)
