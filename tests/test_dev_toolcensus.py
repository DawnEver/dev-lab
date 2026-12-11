"""The tool census measures every checked tool on a seat and diffs it against what the machine declares.

THE MEASURED CASE (a workstation, 2026-11-30): SIMBA is declared with 5 seats but the probe finds nothing, while MATLAB
R2025b and ngspice are present and undeclared. The probe and the machine file are fakes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from lab_commons.compute.serves import NEEDS_A_RESOURCE
from lab_commons.compute.toolchecks import Check

from dev_lab.dev import toolcensus

if TYPE_CHECKING:
    from dev_lab.dev.forgehosts import HostCard

NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)
ok = lambda _p: (True, 'install complete')  # noqa: E731


def _found(path: str, version: str) -> Check:
    return Check(lambda: ('PATH', Path(path)), lambda _p: ('read', version), ok, heavy=True)


def _missing() -> Check:
    return Check(lambda: None, lambda _p: None, ok, heavy=True)


CHECKS = {
    'simba': _missing(),
    'matlab': _found('C:/MATLAB/R2025b/bin/matlab.exe', 'R2025b'),
    'ngspice': _found('C:/Spice64/bin/ngspice.exe', '45'),
    'jmag': Check(
        lambda: None, lambda _p: ('read', '25.1'), ok, heavy=True, within=lambda home: ('home', home / 'designer.exe')
    ),
}
CAPABILITIES = {'simba': {'seats': 5}, 'jmag': {'seats': 3}, 'workstation': {}}
VENDORS = {'jmag': {'home': 'D:/Program Files/JMAG-Designer25.1', 'seats': 3}}


def _census() -> toolcensus.Census:
    declared = toolcensus.declarations(CAPABILITIES, VENDORS)
    return toolcensus.Census(declared, toolcensus.measure(CHECKS, declared, now=NOW))


def test_ws1_diff_names_the_declared_absent_and_the_present_undeclared() -> None:
    census = _census()
    assert census.declared_absent() == ('simba',)
    assert census.present_undeclared() == ('matlab', 'ngspice')


def test_a_declared_vendor_home_is_probed_within_it() -> None:
    census = _census()
    assert census.found['jmag'].present
    assert census.found['jmag'].location == Path('D:/Program Files/JMAG-Designer25.1/designer.exe')


def test_seats_are_set_against_the_evidence() -> None:
    rows = {row[0]: row for row in _census().seats()}
    assert rows['simba'][1:] == ('5', 'absent')
    assert rows['jmag'][1:] == ('3', '25.1')


def test_text_and_json_carry_the_diff() -> None:
    census = _census()
    text = census.text()
    assert 'declared but not present: simba' in text
    assert 'present but not declared: matlab, ngspice' in text
    assert 'R2025b' in text
    raw = census.json()
    assert raw['declared_absent'] == ['simba']
    assert raw['tools']['matlab']['present'] is True


def test_main_prints_and_posts_only_when_asked() -> None:
    posted: list[toolcensus.Census] = []

    def post(census: toolcensus.Census) -> str:
        posted.append(census)
        return 'updated'

    kw = {'read': lambda: (CAPABILITIES, VENDORS), 'checks': CHECKS, 'now': lambda: NOW, 'post': post}
    assert toolcensus.main([], **kw) == 0
    assert posted == []
    assert toolcensus.main(['--post', '--json'], **kw) == 0
    assert posted[0].present_undeclared() == ('matlab', 'ngspice')


def test_the_card_carries_the_probe_and_the_diff() -> None:
    card: HostCard = toolcensus.card(_census(), host='seat', login='alice', platform='windows', ticked=NOW.isoformat())
    assert card.host == 'seat'
    assert card.tools['simba']['present'] is False
    assert card.facts['census']['present_undeclared'] == ['matlab', 'ngspice']
    assert card.serves == NEEDS_A_RESOURCE  # with every tool withheld: a census card claims nothing
    assert set(card.withholds) >= set(CHECKS)
    assert card.supply == {}


def test_a_vendor_home_holding_nothing_is_named_and_the_tool_still_found(tmp_path: Path) -> None:
    """MEASURED 2026-11-30: the declared JMAG-Designer25.1 home is a husk; 25.2 is registered elsewhere."""
    real = tmp_path / 'JMAG-Designer25.2' / 'designer.exe'
    checks = {
        'jmag': Check(
            lambda: ('registry', real), lambda _p: ('read', '25.2'), ok, heavy=True, within=lambda _home: None
        )
    }
    declared = toolcensus.declarations({}, {'jmag': {'home': str(tmp_path / 'JMAG-Designer25.1')}})
    census = toolcensus.Census(declared, toolcensus.measure(checks, declared, now=NOW))
    assert census.found['jmag'].present
    assert census.stale_homes() == (f'jmag home {tmp_path / "JMAG-Designer25.1"} (found: {real})',)
