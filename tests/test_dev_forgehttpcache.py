"""``dev_lab.dev.forgehttpcache`` -- GitHub reads against a REAL loopback server: the SERVER is the evidence."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from http.server import ThreadingHTTPServer

import pytest
from _forge_fake import Loopback, Recorder, answer, serve

from dev_lab.dev import forgehttpcache
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehttpcache import HttpCache, cache_for, tally
from dev_lab.dev.forgememo import remembering
from dev_lab.dev.forgework import Client

GITHUB = Forge('github.com', 'o', 'r')
GITEA = Forge('forge.example.org', 'o', 'r')
_PULLS = '/repos/o/r/pulls?state=open'


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    yield from serve()


def _client(server: ThreadingHTTPServer, forge: Forge = GITHUB, clock: list[float] | None = None) -> Client:
    made = Client(forge, 'T', transport=Loopback(server), sleep=lambda _s: None)
    made.http_cache = cache_for('api.github.com', forge.owner, forge.repo)
    if clock is not None:
        made.http_cache.clock = lambda: clock[0]
    return made


def _gets() -> list[dict]:
    return [r for r in Recorder.received if r['method'] == 'GET']


def test_a_repeated_read_within_the_ttl_is_answered_without_a_request_even_by_another_process(server) -> None:
    answer('GET', _PULLS, (200, [{'number': 1}]))
    assert _client(server).call('GET', _PULLS) == [{'number': 1}]
    assert _client(server).call('GET', _PULLS) == [{'number': 1}]  # a second client: another process's cache view
    assert len(_gets()) == 1


def test_an_expired_read_is_conditional_and_a_304_answers_the_held_body(server) -> None:
    clock = [1000.0]
    Recorder.etags[_PULLS] = 'W/"abc"'
    answer('GET', _PULLS, (200, [{'number': 1}]))
    client = _client(server, clock=clock)
    client.call('GET', _PULLS)
    clock[0] += forgehttpcache.TTL_S + 1
    assert client.call('GET', _PULLS) == [{'number': 1}]
    gets = _gets()
    assert len(gets) == 2
    assert 'If-None-Match' not in gets[0]['headers']
    assert gets[1]['headers']['If-None-Match'] == 'W/"abc"'


def test_a_write_expires_the_repositorys_answers_so_the_next_read_asks_again(server) -> None:
    Recorder.etags[_PULLS] = '"v1"'
    answer('GET', _PULLS, (200, [{'number': 1}]), (200, [{'number': 1}, {'number': 2}]))
    answer('PATCH', '/repos/o/r/pulls/1', (200, {'number': 1}))
    client = _client(server)
    client.call('GET', _PULLS)
    client.call('PATCH', '/repos/o/r/pulls/1', {'base': 'x'})
    Recorder.etags[_PULLS] = '"v2"'
    assert client.call('GET', _PULLS) == [{'number': 1}, {'number': 2}]
    assert _gets()[1]['headers']['If-None-Match'] == '"v1"'


def test_an_exhausted_budget_refuses_by_name_with_the_reset_and_sends_nothing(server) -> None:
    reset = time.time() + 1800
    Recorder.sent = {'X-RateLimit-Remaining': '0', 'X-RateLimit-Reset': str(int(reset))}
    answer('GET', '/repos/o/r/issues/1', (200, {'number': 1}))
    client = _client(server)
    client.call('GET', '/repos/o/r/issues/1')
    with pytest.raises(ForgeCallFailed, match='rate limit') as refused:
        client.call('GET', '/repos/o/r/issues/2')
    assert time.strftime('%Y-%m-%dT%H:%M', time.gmtime(reset)) in str(refused.value)
    assert len(Recorder.received) == 1


def test_gitea_is_never_cached(server) -> None:
    answer('GET', '/api/v1/repos/o/r/pulls', (200, []))
    client = Client(GITEA, 'T', transport=Loopback(server), sleep=lambda _s: None)
    client.call('GET', '/api/v1/repos/o/r/pulls')
    client.call('GET', '/api/v1/repos/o/r/pulls')
    assert len(_gets()) == 2


def test_every_request_and_every_cached_answer_is_one_call_log_line_that_tally_ranks(server) -> None:
    answer('GET', _PULLS, (200, []))
    client = _client(server)
    client.call('GET', _PULLS)
    client.call('GET', _PULLS)
    day = next((forgehttpcache.cache_root() / 'calls').glob('*.jsonl'))
    rows = [json.loads(line) for line in day.read_text(encoding='utf-8').splitlines()]
    assert [row['kind'] for row in rows] == ['sent', 'ttl']
    assert rows[0]['route'] == '/repos/o/r/pulls'
    assert tally(rows) == [(rows[0]['by'], 'GET /repos/o/r/pulls', 1, 1)]


def test_the_route_generalizes_numbers_and_shas() -> None:
    sha = 'a' * 40
    assert forgehttpcache.route(f'/repos/o/r/commits/{sha}/statuses?page=2') == '/repos/o/r/commits/<sha>/statuses'
    assert forgehttpcache.route('/repos/o/r/pulls/12/files') == '/repos/o/r/pulls/<n>/files'


def test_a_cache_entry_older_than_the_last_write_is_not_fresh(tmp_path) -> None:
    clock = [10.0]
    cache = HttpCache(tmp_path, 'api.github.com', clock=lambda: clock[0])
    cache.store('/x', b'[]', '')
    held = cache.held('/x')
    assert held is not None
    assert cache.fresh(held)
    clock[0] = 11.0
    cache.expire()
    assert not cache.fresh(held)


def test_the_hearers_tick_reads_each_path_once_across_its_sessions(server) -> None:
    answer('GET', '/api/v1/repos/o/r/pulls', (200, []))
    built = remembering(lambda forge: Client(forge, 'T', transport=Loopback(server), sleep=lambda _s: None))
    built(GITEA).call('GET', '/api/v1/repos/o/r/pulls')
    built(GITEA).call('GET', '/api/v1/repos/o/r/pulls')
    assert len(_gets()) == 1


def test_every_request_sent_to_gitea_is_a_call_log_line_though_never_cached(server) -> None:
    answer('GET', '/api/v1/repos/o/r/pulls', (200, []))
    client = Client(GITEA, 'T', transport=Loopback(server), sleep=lambda _s: None)
    client.call('GET', '/api/v1/repos/o/r/pulls')
    client.call('GET', '/api/v1/repos/o/r/pulls')
    day = next((forgehttpcache.cache_root() / 'calls').glob('*.jsonl'))
    rows = [json.loads(line) for line in day.read_text(encoding='utf-8').splitlines()]
    assert [(row['kind'], row['status'], row['route']) for row in rows] == [
        ('sent', 200, '/api/v1/repos/o/r/pulls')
    ] * 2
    assert len(_gets()) == 2, 'PLANTED CONTROL: logged, still never cached'
