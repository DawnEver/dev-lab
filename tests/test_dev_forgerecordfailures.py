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


def test_an_id_the_run_never_decided_is_listed_as_unanswered_and_an_expected_failure_is_not(monkeypatch) -> None:
    """2026-12-29: ten cells cut at their wall were left out of the list, and the head read as answered."""
    cut = Cell(Status.TIMEOUT, reason=Reason('timeout', 'timeout after 441s'))
    cells = {'t::ok': Cell(Status.OK), 't::cut': cut, 't::bad': Cell(Status.REJECTED, reason=Reason('x', 'no'))}
    body = {'sha': SHA, 'cells': {node: TestCell(cell).to_plain() for node, cell in cells.items()}}
    built = _client([f'run-{SHA}-base-r1-0.json.gz'], monkeypatch)
    monkeypatch.setattr(forgerecordfailures, '_body', lambda _client, _item: body)
    lines = forgerecordfailures.failures(built, SHA, 'base')
    assert ': 1 red and 1 UNANSWERED of 3 -- ' in lines[0]
    assert lines[1:] == ['t::bad  rejected  no', 't::cut  timeout  timeout after 441s']


def test_the_verb_prints_the_red_ids_and_names_a_missing_record(monkeypatch, capsys) -> None:
    built = _client([f'run-{SHA}-base-r1-0.json.gz'], monkeypatch)
    assert forgerecordfailures.main(['failures', SHA[:12], '--part', 'base'], client=built) == 0
    assert 't::bad  rejected  assert 1 == 2' in capsys.readouterr().out
    assert forgerecordfailures.main(['failures', 'c' * 12], client=built) == 1
    assert 'records list' in capsys.readouterr().err


def _home(files: dict[str, bytes], monkeypatch: pytest.MonkeyPatch) -> Client:
    """A client whose records home holds *files* (name: gzipped body), oldest first."""
    held = tuple(Attachment(n, name, f'https://forge/a/{n}') for n, name in enumerate(files))
    monkeypatch.setattr(forgerecordfailures, 'listing', lambda _client: held)
    bodies = {item.url: files[item.name] for item in held}
    return cast('Client', SimpleNamespace(download=bodies.__getitem__))


def _ledger(*lost: dict[str, str]) -> bytes:
    return gzip.compress(
        json.dumps({'sha': SHA, 'part': 'cargo', 'rounds': [{'round': 0, 'lost': list(lost)}]}).encode()
    )


def test_a_cargo_ledger_without_cells_is_never_read_as_the_record(monkeypatch, capsys) -> None:
    """2026-12-22: the newest file of the cargo row was its in-flight ledger, so the door printed ``'cells'``."""
    files = {f'run-{SHA}-cargo-cargo-1.json.gz': _record(), f'run-{SHA}-cargo-rounds.json.gz': _ledger()}
    built = _home(files, monkeypatch)
    found = forgerecordfailures.record_of(built, SHA[:12], 'cargo')
    assert found is not None
    assert found.name == f'run-{SHA}-cargo-cargo-1.json.gz'
    assert forgerecordfailures.main(['failures', SHA[:12], '--part', 'cargo'], client=built) == 0
    out = capsys.readouterr().out
    assert f'run-{SHA}-cargo-cargo-1.json.gz: 1 red of 2' in out
    assert 't::bad  rejected  assert 1 == 2' in out


def test_a_part_with_only_its_ledger_prints_what_its_rounds_lost(monkeypatch) -> None:
    lost = {'id': 'cargo test Cargo.toml', 'kind': 'failed', 'why': 'exited 101\npanicked at src/a.rs:3:5: boom'}
    built = _home({f'run-{SHA}-cargo-rounds.json.gz': _ledger(lost)}, monkeypatch)
    assert forgerecordfailures.record_of(built, SHA, 'cargo') is None
    lines = forgerecordfailures.failures(built, SHA[:12], 'cargo')
    assert 'in flight, no final record yet' in lines[0]
    assert f'forge run show {SHA[:12]}' in lines[0]
    assert lines[1:] == ['cargo test Cargo.toml  failed  exited 101\n    panicked at src/a.rs:3:5: boom']


def test_without_a_part_every_part_held_at_the_sha_is_read(monkeypatch) -> None:
    files = {
        f'run-{SHA}-base-r1.json.gz': _record(),
        f'run-{SHA}-cargo-cargo-1.json.gz': gzip.compress(json.dumps({'cells': {}}).encode()),
        f'run-{SHA}-femm-r1.json.gz': gzip.compress(json.dumps({'sha': SHA}).encode()),
    }
    lines = forgerecordfailures.failures(_home(files, monkeypatch), SHA[:12])
    assert lines[0].startswith(f'run-{SHA}-base-r1.json.gz: 1 red of 2')
    assert lines[2].startswith(f'run-{SHA}-cargo-cargo-1.json.gz: 0 red of 0')
    assert lines[3].endswith(f'records get run-{SHA}-femm-r1.json.gz`'), 'a shape of neither kind names its door'


def test_a_prefix_of_two_held_shas_is_refused_naming_both(monkeypatch) -> None:
    other = SHA[:12] + 'c' * 28
    files = {f'run-{SHA}-base-r1.json.gz': _record(), f'run-{other}-base-r1.json.gz': _record()}
    with pytest.raises(ValueError, match='ambiguous'):
        forgerecordfailures.failures(_home(files, monkeypatch), SHA[:12])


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
