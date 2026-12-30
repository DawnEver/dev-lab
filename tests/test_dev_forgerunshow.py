"""A CLUSTER RUN PUBLISHES WHAT IT LEARNED; ``forge run show <sha>`` reads it from the forge alone.

User ruling 2026-10-31: never depend on ssh to learn what a verdict did; the cluster being unreachable is normal.
The forge's records home is an in-memory store here; the reader is run with every subprocess refused, so a
reader that reached for ssh (or any shell) would fail.
"""

from __future__ import annotations

import dataclasses
import gzip
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NoReturn, cast

import pytest

from dev_lab.dev import forgerunpost, forgerunshow, forgerunstate
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgecli import NOUNS, Door
from dev_lab.dev.forgerecordkeep import sha_of
from dev_lab.dev.forgerecords import Attachment
from dev_lab.dev.forgework import Client

SHA = 'e' * 40
OOM = {'id': 'a.py::hog', 'kind': 'out_of_memory', 'peak_mb': 4102.2, 'wall_s': 28.0, 'why': 'killed out of memory'}
SLOW = {'id': 'b.py::slow', 'kind': 'timeout', 'peak_mb': None, 'wall_s': 3600.0, 'why': 'cut by the shard wall'}
BAD = {'id': 'c.py::bad', 'kind': 'rejected', 'peak_mb': 300.0, 'wall_s': 3.5, 'why': 'assert 1 == 2'}


class _Home:
    """The records home: name -> bytes, newest last; a client downloads by url = name."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    def put(self, _client: object, name: str, content: bytes) -> Attachment:
        self.files.pop(name, None)
        self.files[name] = content
        return Attachment(len(self.files), name, name)

    def listing(self, _client: object) -> tuple[Attachment, ...]:
        return tuple(Attachment(n, name, name) for n, name in enumerate(self.files))

    def client(self) -> Client:
        """A duck-typed forge client: what the ledger's reader and writer ask of one."""
        return cast('Client', SimpleNamespace(download=self.files.__getitem__, forge=Forge('forge.example', 'o', 'r')))


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch) -> _Home:
    store = _Home()
    monkeypatch.setattr(forgerunshow, 'replace_named', store.put)
    monkeypatch.setattr(forgerunshow, 'listing', store.listing)
    return store


@pytest.fixture
def no_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED: every subprocess is refused, so ssh (or any shell) in the reader raises."""

    def refused(*_a: object, **_k: object) -> NoReturn:
        msg = 'the reader spawned a process: it must read the forge only'
        raise AssertionError(msg)

    monkeypatch.setattr(subprocess, 'Popen', refused)
    monkeypatch.setattr(subprocess, 'run', refused)


class _Cluster:
    def __init__(self, rounds: list[dict[str, Any]]) -> None:
        self.state_rounds = rounds

    def rounds(self, _run: forgerunstate.Run) -> list[dict[str, Any]]:
        return list(self.state_rounds)

    def handed(self, _run: forgerunstate.Run) -> dict[str, str]:
        return {}


def _run() -> forgerunstate.Run:
    return forgerunstate.Run('https://f/o/r.git', SHA, 'integrate/main', 'tests', '/out', 'owner', platform='base')


def _publish(home: _Home, monkeypatch: pytest.MonkeyPatch, rounds: list[dict[str, Any]]) -> tuple[Any, list[Any], int]:
    monkeypatch.setattr(forgerunpost, 'step', dataclasses.replace)
    return forgerunshow.publish_rounds(home.client(), _run(), _Cluster(rounds), lambda _l: None, 'tag')


@pytest.mark.usefixtures('no_shell')
def test_a_round_with_an_oom_a_timeout_and_a_failure_publishes_all_three(
    home: _Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    rounds = [{'job_ids': ['11'], 'lost': [OOM, SLOW, BAD]}, {'job_ids': ['12']}]  # round 1 still running
    run, lost, folded = _publish(home, monkeypatch, rounds)
    assert (run.rounds_posted, lost, folded) == (1, [OOM, SLOW, BAD], 1)
    assert forgerunshow.rerun_words(lost, folded) == '1 red, 2 without an answer over 1 round', 'a red never runs again'
    assert forgerunshow.RERUN.search(f'running 1/2; {forgerunshow.rerun_words(lost, folded)}')
    shown = '\n'.join(forgerunshow.show(home.client(), SHA))
    assert 'base: in flight' in shown
    assert 'round 0: 3 lost' in shown
    for loss in (OOM, SLOW, BAD):
        assert loss['id'] in shown
    for said in ('out_of_memory', 'peak 4102 MB', 'wall 28 s', 'timeout', 'wall 3600 s', 'rejected', 'assert 1 == 2'):
        assert said in shown


@pytest.mark.usefixtures('no_shell')
def test_a_clean_round_publishes_no_failure(home: _Home, monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: the same path over a clean round names no id."""
    run, lost, _ = _publish(home, monkeypatch, [{'job_ids': ['11'], 'lost': []}])
    assert (run.rounds_posted, lost) == (1, [])
    assert not forgerunshow.RERUN.search('running 1/1 done 0/1')
    assert forgerunshow.show(home.client(), SHA) == [f'{SHA[:12]}:', 'base: in flight', '  round 0: clean']


@pytest.mark.usefixtures('no_shell')
def test_the_tests_a_run_leaves_to_another_part_are_counted_by_need(
    home: _Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-26: a need added to seven cases took their tests out of the reds, and no report said they never ran."""
    left = {'d.py::net': 'learn', 'd.py::coil': 'learn', 'e.py::field': 'femm'}
    monkeypatch.setattr(_Cluster, 'handed', lambda _self, _run: left)
    _publish(home, monkeypatch, [{'job_ids': ['11'], 'lost': []}])
    said = ['  not run here, needs learn: 2', '  not run here, needs femm: 1']
    assert forgerunshow.show(home.client(), SHA)[2:4] == said, 'in flight'
    record = {'sha': SHA, 'rounds': [], 'cells': {}, 'handed': left}
    home.files[f'run-{SHA}-base-20261227.json.gz'] = gzip.compress(json.dumps(record).encode())
    assert forgerunshow.show(home.client(), SHA)[1:4] == ['base: finished', *said]


def test_a_round_is_published_once(home: _Home, monkeypatch: pytest.MonkeyPatch) -> None:
    rounds = [{'job_ids': ['11'], 'lost': [OOM]}]
    run, _, _ = _publish(home, monkeypatch, rounds)
    home.files.clear()
    again, _, _ = forgerunshow.publish_rounds(home.client(), run, _Cluster(rounds), lambda _l: None, 'tag')
    assert (again.rounds_posted, home.files) == (1, {}), 'an unchanged round count posts nothing'


@pytest.mark.usefixtures('no_shell')
def test_the_final_record_wins_over_the_ledger_and_names_the_failing_ids(home: _Home) -> None:
    forgerunshow.ledger(home.client(), SHA, 'base', [{'job_ids': ['11'], 'lost': [OOM]}], {})
    cells = {
        'a.py::hog': {'status': 'out_of_memory', 'reason': {'kind': 'out_of_memory', 'text': 'alone at 64000 MB'}},
        'c.py::bad': {'status': 'rejected', 'reason': {'kind': 'assertion', 'text': 'assert 1 == 2'}},
        'd.py::fine': {'status': 'ok'},
        'e.py::known': {
            'status': 'rejected',
            'reason': {'kind': 'expected', 'text': 'residual'},
            'expectation': {'status': 'rejected', 'why': 'residual'},
        },
        'f.py::gpu': {'status': 'unavailable', 'reason': {'kind': 'resource', 'text': 'no gpu'}},
    }
    record = {'sha': SHA, 'rounds': [{'job_ids': ['11'], 'lost': [OOM]}, {'job_ids': ['12'], 'lost': []}]}
    home.files[f'run-{SHA}-base-20261031.json.gz'] = gzip.compress(json.dumps({**record, 'cells': cells}).encode())
    shown = forgerunshow.show(home.client(), SHA)
    assert shown[1] == 'base: finished'
    assert '  round 1: clean' in shown
    assert '  final: 2 failing' in shown
    finals = shown[shown.index('  final: 2 failing') + 1 :]
    assert [line.split()[1] for line in finals] == ['a.py::hog', 'c.py::bad'], 'xfail, ok and resource skip never fail'


@pytest.mark.usefixtures('no_shell')
def test_a_sha_with_nothing_published_names_the_home_it_read_and_the_door(home: _Home) -> None:
    home.files[f'run-{"f" * 40}-base-1.json.gz'] = b''
    (said,) = forgerunshow.show(home.client(), SHA)
    assert said.startswith(f'{SHA[:12]}: nothing published on the records home of forge.example/o/r')
    assert '--repo <its checkout>' in said, 'a run of another repository names how to read it'


@pytest.mark.usefixtures('no_shell')
def test_a_short_sha_reads_the_run_it_names(home: _Home) -> None:
    forgerunshow.ledger(home.client(), SHA, 'base', [{'job_ids': ['11'], 'lost': [OOM]}], {})
    home.files[f'run-{"f" * 40}-base-rounds.json.gz'] = b''  # PLANTED: another sha, never read
    shown = forgerunshow.show(home.client(), SHA[:7])
    assert shown[:2] == [f'{SHA[:12]}:', 'base: in flight']
    assert OOM['id'] in '\n'.join(shown)


def test_an_ambiguous_short_sha_is_refused_naming_each_match(home: _Home) -> None:
    other = 'e' * 7 + 'a' * 33
    for sha in (SHA, other):
        forgerunshow.ledger(home.client(), sha, 'base', [{'job_ids': ['11'], 'lost': []}], {})
    with pytest.raises(ValueError, match='ambiguous') as refused:
        forgerunshow.show(home.client(), 'eeeeeee')
    assert SHA[:12] in str(refused.value)
    assert other[:12] in str(refused.value)


def test_the_ledger_is_pruned_with_its_sha() -> None:
    assert sha_of(forgerunshow.ledger_name(SHA, 'base')) == SHA


def test_run_show_is_a_forge_noun() -> None:
    door = NOUNS['run']
    assert isinstance(door, Door)
    assert door.target() is forgerunshow.main
    assert Path(forgerunshow.__file__).name == 'forgerunshow.py'
