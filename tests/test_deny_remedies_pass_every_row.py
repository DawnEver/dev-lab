"""Every deny row's door is admitted by every OTHER row -- the cross test #1351 lacked.

#1351: ``cargo run --release --bin <heavy>`` was refused by BOXED-CARGO (door: ``cargobox -- cargo ...``) and by a
consumer's NO-LOCAL-HEAVY (door: a forge request). The two refusals named contradictory doors, and the BOXED-CARGO
door, spelled with the very command it refused, passed every row and ran the heavy bin on a workstation. Each row's
own ``permits`` were checked across the registry (``tests/test_dev_hooks.py``); its REMEDY never was.

Two checks, both over the shared registry plus the NO-LOCAL-HEAVY row the kit renders into a consumer
(:func:`dev_lab.dev.heavyguard.heavy_rules`, its prefilter read as the workstation's refusal):

* every command a remedy names (a ``{python}``/``{door}``/``git`` spelling, ``<placeholders>`` filled) passes every
  other row in the remedy row's own scope -- a door no row refuses;
* a WRAPPER door (``... -- cargo <command>``, ``... -- git <verb>``) wrapping a command another row refuses is still
  refused by that row: a door is never the road around a sibling's refusal.

An ``asks`` row is judged by a module that needs a repo, so here only its prefilter is known; the shared asks rows are
left out, as in the near-miss test of ``tests/test_dev_hooks.py``. NO-LOCAL-HEAVY is kept: on a workstation its judge
refuses everything its prefilter names.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from dev_lab.dev._deny_forge_rows import VENV_PYTHONS
from dev_lab.dev.heavyguard import heavy_rules
from dev_lab.dev.hooks import DENY_RULES, DenyRule, denies

_PYTHON = VENV_PYTHONS[0]

#: Where a door starts inside a remedy's prose.
_START = re.compile(r'\{python\}|\{door\}|`python\b|\bgit (?=[a-z])')
#: Where it ends: a quote mark, a clause break, an alternative.
_END = re.compile(r'`|;|\s\(|\)|,\s|\s+or\s|\s+then\s|\.\s|\.$|\|')

#: Spellings a remedy names as what NOT to do, by row: prose, never a door.
_NOT_DOORS = {('ARCHIVE-IS-NO-STORE', 'git merge -s ours'): 'the remedy says "never `-s ours`"'}


def _doors(remedy: str) -> tuple[str, ...]:
    """Every command *remedy* names, its interpreter spelled and each ``<placeholder>`` filled with ``x``."""
    found = []
    for hit in _START.finditer(remedy):
        text = _END.split(remedy[hit.start() :].lstrip('`'))[0]
        text = re.sub(r'^(?:\{python\}|\{door\}|python)', _PYTHON, text)
        text = re.sub(r'\s*\[[^\]]*\]', '', re.sub(r'<[^>]*>?', 'x', text)).strip()
        found.append(text)
    return tuple(found)


def _heavy_row(root: Path) -> DenyRule:
    """The NO-LOCAL-HEAVY row a consumer declaring a module, a script and a bin renders."""
    (root / 'pyproject.toml').write_text(
        '[tool.dev_lab.heavy]\nmodules = ["pkg.drive"]\nscripts = ["ex/run.py"]\nbins = ["optimizer"]\n',
        encoding='utf-8',
    )
    return heavy_rules(root)[0]


@pytest.fixture(scope='module')
def rows(tmp_path_factory: pytest.TempPathFactory) -> tuple[DenyRule, ...]:
    """The judged rows: the shared registry's pattern rows and the rendered NO-LOCAL-HEAVY row."""
    return (*(rule for rule in DENY_RULES if rule.asks is None), _heavy_row(tmp_path_factory.mktemp('heavy')))


def test_the_extraction_reads_doors() -> None:
    """PLANTED CONTROL: the doors of a known remedy, and a floor so an extraction finding nothing is not green."""
    assert _doors('Run it: {door} -m a.b -- cargo <command> [args...] (or {python} -m c -- <paths>); x.') == (
        f'{_PYTHON} -m a.b -- cargo x',
        f'{_PYTHON} -m c -- x',
    )
    assert sum(len(_doors(rule.remedy)) for rule in DENY_RULES) >= 40


def test_every_remedy_passes_every_other_row(rows: tuple[DenyRule, ...]) -> None:
    refused = {
        (rule.id, door): by
        for rule in rows
        for door in _doors(rule.remedy)
        if (rule.id, door) not in _NOT_DOORS
        and (by := denies([o for o in rows if o.id != rule.id], door, scope=rule.scope))
    }
    assert refused == {}, f'a remedy names a door another row refuses ((row, door): refusing row): {refused}'


def test_a_wrapper_door_is_no_road_around_a_sibling(rows: tuple[DenyRule, ...]) -> None:
    """A command two rows refuse, re-spelled through one row's wrapper door, is still refused by the other."""
    wrappers = {
        rule.id: door.rsplit(' -- ', 1)[0]
        for rule in rows
        for door in _doors(rule.remedy)
        if re.search(r' -- (?:cargo|git) x$', door)
    }
    assert {'BOXED-CARGO'} <= set(wrappers), wrappers
    escaped = {
        (row_id, command, other.id)
        for rule in rows
        for command in rule.refuses
        for row_id, wrapper in wrappers.items()
        if denies([o for o in rows if o.id == row_id], command)
        for other in rows
        if other.id != row_id and denies([other], command) and not denies([other], f'{wrapper} -- {command}')
    }
    assert escaped == set(), f'(wrapper row, command, row its door routes around): {sorted(escaped)}'
