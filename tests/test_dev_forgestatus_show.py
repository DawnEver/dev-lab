"""``forge status show``: a verdict line answers "is it green"; the reds it names answer "why not".

The record behind a part is attached to the forge and its URL is the status's ``target_url``
(:mod:`dev_lab.dev.forgerecords`); this verb reads it back and prints the failing node ids.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Iterator
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from _forge_fake import Loopback, Recorder, answer, client, serve

from dev_lab.dev._forgebackends import GITEA
from dev_lab.dev._forgestatus_record import record
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgestatus import CommitStatus, known_reds, status_show

if TYPE_CHECKING:
    from http.server import ThreadingHTTPServer

    from dev_lab.dev.forgework import Client

_SHA = 'a' * 40
_RECORD_URL = 'https://forge.example.org/attachments/record.json.gz'


class _Client:
    """The reads ``status show`` makes: the status list, the record behind one, and the records home's listing.

    *home* is the records home's assets (``None``: the repository has no records home); each asset's url downloads
    *record*.
    """

    backend = GITEA
    repo = '/api/v1/repos/o/r'
    forge = SimpleNamespace(host='forge.example.org', identity='forge.example.org/o/r')

    def __init__(
        self, statuses: list[dict[str, Any]], record: dict[str, Any] | None, home: list[dict[str, Any]] | None = None
    ) -> None:
        self._statuses = statuses
        self._record = record
        self._home = home
        self.downloads: list[str] = []

    def call(self, method: str, path: str) -> list[dict[str, Any]]:
        assert method == 'GET'
        where = path.split('?', maxsplit=1)[0]
        if where.endswith('/issues'):
            return [] if self._home is None else [{'number': 7, 'title': 'run records'}]
        if where.endswith('/issues/7/assets'):
            return self._home or []
        assert where.endswith(f'/statuses/{_SHA}'), path
        return self._statuses

    def download(self, url: str) -> bytes:
        self.downloads.append(url)
        assert self._record is not None, f'{url} was asked for with no record planted'
        return gzip.compress(json.dumps(self._record).encode('utf-8'))


def _status(state: str, description: str = 'scope=full ran=3 hands=-', url: str = _RECORD_URL) -> dict[str, Any]:
    return {'id': 1, 'context': 'tests/base', 'status': state, 'description': description, 'target_url': url}


def _cells(**outcomes: str) -> dict[str, Any]:
    """One plain cell per node; a status that is not OK owes a reason, as :class:`Cell` enforces."""
    return {
        node: {
            'status': status,
            'evidence': 'observed',
            **({} if status == 'ok' else {'reason': {'kind': 'fail', 'text': ''}}),
        }
        for node, status in outcomes.items()
    }


def test_a_green_part_prints_its_verdict_and_fetches_no_record() -> None:
    client = _Client([_status('success')], None)
    assert status_show(client, _SHA) == ('tests/base  success  scope=full ran=3 hands=-',)
    assert client.downloads == [], 'a PASS needs no reason, so the record is not fetched'


def test_a_red_part_names_the_failing_tests_from_its_record() -> None:
    """PLANTED both ways: the same part with every cell OK prints no failing line."""
    cells = _cells(**{'tests/test_a.py::test_a': 'ok', 'tests/test_b.py::test_b': 'error'})
    red = _Client([_status('failure')], {'cells': cells})
    lines = status_show(red, _SHA)
    assert lines[0].startswith('tests/base  failure')
    assert '  not ok: 1 of 2 test(s)' in lines
    assert any(line.startswith('  - tests/test_b.py::test_b') for line in lines)
    assert any(line.endswith(_RECORD_URL) for line in lines)

    green_cells = _Client([_status('failure')], {'cells': _cells(**{'tests/test_a.py::test_a': 'ok'})})
    assert '  not ok: 0 of 1 test(s)' in status_show(green_cells, _SHA)


_DOOR = f'python -m dev_lab.dev.forge run show {_SHA}'
_SEARCHED = f'the records home of forge.example.org/o/r holds no run-{_SHA}-base-<req>.json.gz'


def test_a_part_with_no_record_names_each_lookup_that_found_nothing() -> None:
    """2026-12-17: a seat read "no record is attached" and could not tell where it was looked for.

    PLANTED CONTROL: the same status with a record on the home reads it (the test below).
    """
    client = _Client([_status('error', url='')], None, home=[])
    said = (
        f'  no record: the status names none, and {_SEARCHED} (a final record or the in-flight ledger); door: {_DOOR}'
    )
    assert said in status_show(cast('Client', client), _SHA)
    assert client.downloads == []


def test_a_context_that_is_no_part_searches_no_records_home() -> None:
    """Live 2026-12-17: ``slurm/cargo`` was looked up as ``run-<sha>-slurm/cargo-<req>.json.gz``."""
    client = _Client([{**_status('failure', url=''), 'context': 'slurm/cargo'}], None, home=None)
    said = (
        f'  no record: the status names none, and slurm/cargo is no tests/<part> the records home names; door: {_DOOR}'
    )
    assert said in status_show(cast('Client', client), _SHA)


def test_a_record_on_the_records_home_is_read_when_the_status_names_none() -> None:
    url = 'https://forge.example.org/attachments/0001'
    home = [
        {'id': 1, 'name': f'run-{"c" * 40}-base-1.json.gz', 'browser_download_url': 'elsewhere'},
        {'id': 2, 'name': f'run-{_SHA}-workstation-1.json.gz', 'browser_download_url': 'other-part'},
        {'id': 3, 'name': f'run-{_SHA}-base-20261217-1.json.gz', 'browser_download_url': url},
    ]
    client = _Client([_status('failure', url='')], {'cells': _cells(**{'tests/test_a.py::test_a': 'error'})}, home)
    lines = status_show(cast('Client', client), _SHA)
    assert client.downloads == [url], 'only this sha and part, fetched through the authenticated client'
    assert '  not ok: 1 of 1 test(s)' in lines
    assert f'  record: {url}' in lines


def test_the_merge_gates_known_reds_read_only_an_attached_record() -> None:
    """The merge gate reads every unsettled status each tick; a records-home listing per status is not its read.

    PLANTED CONTROL: ``status show`` reads the same home record (the test above).
    """
    home = [{'id': 3, 'name': f'run-{_SHA}-base-20261217-1.json.gz', 'browser_download_url': 'home-record'}]
    client = _Client([_status('failure', url='')], {'cells': _cells(**{'tests/test_a.py::test_a': 'error'})}, home)
    assert known_reds(cast('Client', client), _SHA) == {'tests/base': frozenset()}
    assert client.downloads == []


def test_an_in_flight_ledger_on_the_home_names_what_its_rounds_lost() -> None:
    url = 'https://forge.example.org/attachments/0002'
    home = [{'id': 4, 'name': f'run-{_SHA}-base-rounds.json.gz', 'browser_download_url': url}]
    lost = {'id': 'tests/test_a.py::test_a', 'kind': 'oom', 'why': 'killed at 2048 MB'}
    ledger = {'sha': _SHA, 'part': 'base', 'rounds': [{'round': 0, 'job_ids': ['1'], 'lost': [lost]}]}
    lines = status_show(cast('Client', _Client([_status('error', url='')], ledger, home)), _SHA)
    assert f'  no final record: its in-flight ledger {url} lost 1 id(s)' in lines
    assert '  - tests/test_a.py::test_a  oom  killed at 2048 MB' in lines


def test_a_red_line_carries_the_reason_its_record_names() -> None:
    """Live 2026-12-17: ``cargo clippy rust/Cargo.toml  rejected`` said nothing of why.

    PLANTED CONTROL: an empty reason adds no line.
    """
    cells = {
        'cargo clippy rust/Cargo.toml': {
            'status': 'rejected',
            'evidence': 'observed',
            'reason': {
                'kind': 'exit',
                'text': 'error[E0425]: cannot find value\ncargo clippy rust/Cargo.toml: exit 101',
            },
        },
        **_cells(**{'tests/test_b.py::test_b': 'error'}),
    }
    lines = status_show(cast('Client', _Client([_status('failure')], {'cells': cells})), _SHA)
    at = lines.index('  - cargo clippy rust/Cargo.toml  rejected')
    assert lines[at + 1 : at + 3] == (
        '      error[E0425]: cannot find value',
        '      cargo clippy rust/Cargo.toml: exit 101',
    )
    after = lines.index('  - tests/test_b.py::test_b  error')
    assert lines[after + 1].startswith('  record: ')


def test_one_part_can_be_asked_for_by_name() -> None:
    statuses = [_status('success'), {**_status('failure'), 'context': 'tests/workstation', 'id': 2}]
    client = _Client(statuses, {'cells': _cells(**{'tests/test_c.py::test_c': 'error'})})
    lines = status_show(client, _SHA, part='tests/workstation')
    assert len([line for line in lines if '  ' not in line[:2]]) == 1
    assert lines[0].startswith('tests/workstation  failure')
    assert status_show(client, _SHA, part='tests/connection') == (f'{_SHA[:12]} carries no tests/connection status',)


def test_an_unreadable_record_names_the_url_instead_of_failing() -> None:
    class Broken(_Client):
        def download(self, url: str) -> bytes:
            msg = 'the attachment is gone'
            raise OSError(msg)

    lines = status_show(Broken([_status('failure')], None), _SHA)
    assert any('could not be read' in line and _RECORD_URL in line for line in lines)


_BASE = 'b' * 40
_BASE_URL = 'https://forge.example.org/attachments/base.json.gz'


class _Pair(_Client):
    """A head and its base (the integration tip), each with its own record."""

    def __init__(self, head: dict[str, Any], base: dict[str, Any]) -> None:
        super().__init__([_status('failure')], head)
        self._base = base

    def call(self, method: str, path: str) -> list[dict[str, Any]]:
        assert method == 'GET'
        if path.split('?', maxsplit=1)[0].endswith(f'/statuses/{_BASE}'):
            return [_status('failure', url=_BASE_URL)]
        return super().call(method, path)

    def download(self, url: str) -> bytes:
        if url == _BASE_URL:
            return gzip.compress(json.dumps(self._base).encode('utf-8'))
        return super().download(url)


def test_against_the_integration_tip_each_red_is_labeled_inherited_or_new() -> None:
    """2026-11-13: an agent could not tell the reds it inherited from the ones it made. PLANTED: one of each."""
    head = {'cells': _cells(**{'tests/test_a.py::test_a': 'error', 'tests/test_b.py::test_b': 'error'})}
    base = {'cells': _cells(**{'tests/test_a.py::test_a': 'error', 'tests/test_b.py::test_b': 'ok'})}
    lines = status_show(_Pair(head, base), _SHA, against=_BASE)
    assert lines[0] == f'against {_BASE[:12]}: reds it carries too are inherited'
    assert '  against the base: 1 inherited, 1 new' in lines
    assert any(line.startswith('  - tests/test_a.py::test_a') and line.endswith('  inherited') for line in lines)
    assert any(line.startswith('  - tests/test_b.py::test_b') and line.endswith('  NEW') for line in lines)


def test_the_known_reds_of_a_tip_are_its_not_ok_nodes_per_part() -> None:
    base = {'cells': _cells(**{'tests/test_a.py::test_a': 'error', 'tests/test_b.py::test_b': 'ok'})}
    assert known_reds(_Pair({}, base), _BASE) == {'tests/base': frozenset({'tests/test_a.py::test_a'})}


def test_a_part_whose_target_is_a_run_page_fetches_no_record() -> None:
    """Live 2026-11-13: an ``error`` part targets its Actions RUN PAGE, and fetching that HTML as a record read 406.

    PLANTED CONTROL: the record URL in the same position is fetched (the test above), so the skip is the target's.
    """
    page = 'https://github.com/o/r/actions/runs/43481529255'
    client = _Client([_status('error', 'unreachable: the box is held class=scheduling', url=page)], None, home=[])
    lines = status_show(cast('Client', client), _SHA)
    assert client.downloads == [], 'a run page is not a record'
    target = f'its target {page} is no attachment'
    said = f'  no record: {target}, and {_SEARCHED} (a final record or the in-flight ledger); door: {_DOOR}'
    assert said in lines


_GITEA_ATTACHMENT = 'https://forge.example.org/attachments/0b6f2d4e-1c2a-4f7e-9d3b-5a6c7e8f9a0b'


def test_a_gitea_attachment_without_the_record_suffix_is_read_as_the_record() -> None:
    """Live 2026-12-15: a Gitea attachment URL ends in its uuid, not ``.json.gz``, and was called no record at all.

    PLANTED CONTROL: the run page above, in the same position, is still fetched as nothing.
    """
    cells = _cells(**{'tests/test_a.py::test_a': 'error'})
    client = _Client([_status('failure', url=_GITEA_ATTACHMENT)], {'cells': cells})
    lines = status_show(cast('Client', client), _SHA)
    assert client.downloads == [_GITEA_ATTACHMENT]
    assert '  not ok: 1 of 1 test(s)' in lines
    assert not any('no record is attached' in line for line in lines)


def test_an_attached_record_that_is_not_a_run_record_names_where_it_is_and_the_door() -> None:
    class NotGzip(_Client):
        def download(self, url: str) -> bytes:
            self.downloads.append(url)
            return b'<html>not a record</html>'

    lines = status_show(cast('Client', NotGzip([_status('failure', url=_GITEA_ATTACHMENT)], None)), _SHA)
    said = [line for line in lines if _GITEA_ATTACHMENT in line]
    assert len(said) == 1
    assert said[0].startswith(f'  the record is attached at {_GITEA_ATTACHMENT} but could not be read as a run record')
    assert said[0].endswith(f'door: python -m dev_lab.dev.forge run show {_SHA}')
    assert not any('no record is attached' in line for line in lines)


_SIGN_IN = b"""<!DOCTYPE html>
<html lang="en-US"><head><title>Sign In - Gitea: Git with a cup of tea</title></head>
<body><form class="ui form" action="/user/login" method="post"><button>Sign In</button></form></body></html>"""


def test_a_sign_in_page_is_named_an_auth_failure_never_a_record() -> None:
    """Live 2026-12-17: an unauthenticated read of a Gitea attachment answers the SIGN-IN page with 200.

    PLANTED CONTROL: any other HTML page stays "could not be read as a run record" (the test above).
    """

    class SignIn(_Client):
        def download(self, url: str) -> bytes:
            self.downloads.append(url)
            return _SIGN_IN

    lines = status_show(cast('Client', SignIn([_status('failure', url=_GITEA_ATTACHMENT)], None)), _SHA)
    said = [line for line in lines if _GITEA_ATTACHMENT in line]
    assert len(said) == 1
    assert said[0].startswith(f'  the record at {_GITEA_ATTACHMENT} answered the forge SIGN-IN page')
    assert 'scopes repository (read and write), issue (read and write), user (read)' in said[0]
    assert '-m dev_lab.dev.forge auth login' in said[0]
    assert 'could not be read as a run record' not in said[0]


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    yield from serve()


_FORGE = Forge('forge.example.org', 'o', 'r')


@pytest.mark.parametrize(
    'target',
    [
        'https://attacker.example/x.json.gz',
        'http://forge.example.org/attachments/x.json.gz',
        'https://forge.example.org.attacker.example/attachments/x',
    ],
)
def test_a_record_target_off_this_forge_is_refused_by_name_and_never_fetched(server, target: str) -> None:
    """Review of #2079: a status targeting another host made ``status show`` send that host the forge token.

    PLANTED CONTROL: a target on the forge's own host is fetched, with the credential (the test below).
    """
    transport = Loopback(server)
    read = record(CommitStatus('tests/base', 'failure', '', target), client(_FORGE, transport), _SHA)
    assert read == f'  record target {target} is not on this forge (forge.example.org); not fetched; door: {_DOOR}'
    assert (transport.asked, Recorder.received) == ([], [])


def test_a_record_target_on_this_forge_is_fetched_with_the_credential(server) -> None:
    transport = Loopback(server)
    answer('GET', '/attachments/x.json.gz', (200, {'k': 1}))
    target = 'https://forge.example.org/attachments/x.json.gz'
    record(CommitStatus('tests/base', 'failure', '', target), client(_FORGE, transport), _SHA)
    assert transport.asked == ['forge.example.org']
    assert Recorder.received[-1]['headers']['Authorization'] == 'token T'
