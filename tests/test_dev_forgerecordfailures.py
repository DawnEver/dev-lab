"""A FAILED PART NAMES ITS TESTS and its door reads every red id from its run record."""

from __future__ import annotations

import gzip
import json
from types import SimpleNamespace
from typing import cast

import pytest
from lab_commons.hpc.testcells import TestCell
from lab_commons.outcomes import Cell, Reason, Status

from dev_lab.dev import forgecli, forgerecordfailures, forgerecords
from dev_lab.dev.forgerecords import Attachment
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.forgework import Client
from dev_lab.dev.sessionpoll import red_line

SHA = 'b' * 40


def _record() -> bytes:
    cells = {
        't::ok': TestCell(Cell(Status.OK)).to_plain(),
        't::bad': TestCell(Cell(Status.REJECTED, reason=Reason('x', 'assert 1 == 2'))).to_plain(),
    }
    return gzip.compress(json.dumps({'sha': SHA, 'cells': cells}).encode())


def _client(names: list[str], monkeypatch: pytest.MonkeyPatch) -> Client:
    """A client whose records home holds *names*; the last one is a record with one red id."""
    held = tuple(Attachment(n, name, f'https://forge/a/{n}') for n, name in enumerate(names))
    monkeypatch.setattr(forgerecordfailures, 'listing', lambda _client: held)
    newest = f'https://forge/a/{len(names) - 1}'
    return cast('Client', SimpleNamespace(download=lambda url: _record() if url == newest else b''))


def test_the_door_prints_every_red_id_of_the_newest_record_of_the_part(monkeypatch) -> None:
    names = [f'run-{SHA}-femm-r1-0.json.gz', f'run-{SHA}-base-r1-1.json.gz', f'run-{SHA}-base-r2-2.json.gz']
    built = _client(names, monkeypatch)
    lines = forgerecordfailures.failures(built, SHA[:12], 'base')
    assert lines[0].startswith(f'run-{SHA}-base-r2-2.json.gz: 1 red of 2 -- https://forge/a/2')
    assert lines[1:] == ['t::bad  rejected  assert 1 == 2']
    with pytest.raises(LookupError, match='records list'):
        forgerecordfailures.failures(built, 'c' * 12, 'base')


def test_the_verb_prints_the_red_ids_and_names_a_missing_record(monkeypatch, capsys) -> None:
    built = _client([f'run-{SHA}-base-r1-0.json.gz'], monkeypatch)
    assert forgerecordfailures.main(['failures', SHA[:12], '--part', 'base'], client=built) == 0
    assert 't::bad  rejected  assert 1 == 2' in capsys.readouterr().out
    assert forgerecordfailures.main(['failures', 'c' * 12], client=built) == 1
    assert 'records list' in capsys.readouterr().err


def test_a_failed_part_event_line_names_its_record_and_the_verb() -> None:
    failed = CommitStatus('tests/base', 'failure', 'scope=full ran=3 hands=- failing=1: t::bad', 'https://forge/a/2')
    line = red_line(SHA, failed)
    assert line.endswith(
        f'failing=1: t::bad -- door: record https://forge/a/2; python -m dev_lab.dev.forge records failures '
        f'{SHA[:12]} --part base'
    )
    assert red_line(SHA, CommitStatus('review/x', 'failure', 'no', '')) == 'review/x failure no'


def test_forge_records_failures_routes_to_this_module_and_other_verbs_stay_the_records(monkeypatch) -> None:
    monkeypatch.setattr(forgerecordfailures, 'main', lambda _argv: 7)
    monkeypatch.setattr(forgerecords, 'main', lambda _argv: 8)
    assert (forgecli.NOUNS['records'](['failures', 'abc']), forgecli.NOUNS['records'](['list'])) == (7, 8)
