"""A request closes once nothing waits on it: superseded on its ref, its ref finished, or its verdict posted.

The flood this closes (a consumer forge, 2026-12-04): 138 open request issues, 12 of them for the current head of an
open PR -- each push opened one more and nothing closed the last.
"""

from __future__ import annotations

from _forge_state import StateForge

from dev_lab.dev.forgeclaim import REFUSED_AT_COMMIT
from dev_lab.dev.forgerequest import TESTS, UNIT, parse_ref, request_body, request_context
from dev_lab.dev.forgerequestreap import close_superseded, superseded
from dev_lab.dev.forgetidy import Hygiene, tidy

LABEL = 'forge:request'
BASE = 'integrate/main'
FEAT = 'pr/task/feat'
A, B, C, D, E, F = (ch * 40 for ch in 'abcdef')
ALL = Hygiene()


def _ask(forge: StateForge, sha: str, *, ref: str = FEAT, producer: str = TESTS, paths: tuple[str, ...] = ()) -> int:
    body = request_body(producer, sha, paths or ('tests/test_a.py',), ref=ref)
    return forge.add_issue(f'request {producer} at {sha[:12]}', body, labels=[{'name': LABEL}])


def _open(forge: StateForge) -> list[int]:
    return sorted(n for n, raw in forge.issues_by_number.items() if raw['state'] == 'open')


def _said(forge: StateForge, number: int) -> str:
    return '\n'.join(c['body'] for c in forge.comments[number])


def test_a_request_names_its_ref_by_its_ref_line_else_by_its_provenance_stamp() -> None:
    assert parse_ref(request_body(TESTS, A, ref='pr/x/y')) == 'pr/x/y'
    assert parse_ref(f'[WS5 · codex · pr/x/z]\n\n{request_body(TESTS, A)}') == 'pr/x/z'
    assert parse_ref(f'[WS5 · codex]\n\n{request_body(TESTS, A)}') == '', 'a stamp of a detached head names none'
    assert parse_ref(request_body(TESTS, A)) == ''


def test_only_the_newest_request_per_ref_and_producer_stays_open_and_a_duplicate_goes() -> None:
    forge = StateForge()
    old = _ask(forge, A)
    dup = _ask(forge, B)
    newest = _ask(forge, B)
    other_ref = _ask(forge, C, ref='pr/task/other')
    unit_old = _ask(forge, D, producer=UNIT, paths=('unit-1',))
    unit_new = _ask(forge, E, producer=UNIT, paths=('unit-2',))
    sibling = _ask(forge, B, paths=('tests/test_b.py',))
    why = {number: cause for number, (_newer, cause) in superseded(tuple(forge.issues_by_number.values())).items()}
    assert why == {
        old: f'superseded by #{sibling} at {B[:12]}: a newer {TESTS} request on {FEAT}',
        dup: f'duplicate of #{newest}: the same {TESTS} request at {B[:12]}',
    }
    assert {newest, other_ref, unit_old, unit_new, sibling}.isdisjoint(why), 'a unit is its own job, never a version'


def test_tidy_does_not_treat_the_publishing_checkout_as_the_requested_ref() -> None:
    forge = StateForge()
    forge.add_pull(FEAT, BASE, sha=C)
    stamp = f'[WS5 · codex · {FEAT}]\n\n'
    first = _ask(forge, A, ref='', paths=('tests/test_a.py',))
    second = _ask(forge, B, ref='', paths=('tests/test_b.py',))
    for number in (first, second):
        forge.issues_by_number[number]['body'] = stamp + forge.issues_by_number[number]['body']
    current = _ask(forge, C)
    tidy(forge, ALL, integration=BASE)
    assert _open(forge) == [first, second, current]


def test_publishing_a_newer_request_closes_the_older_ones_on_its_ref_naming_the_newer() -> None:
    forge = StateForge()
    older = [_ask(forge, A), _ask(forge, B)]
    kept = _ask(forge, C, ref='pr/task/other')
    newest = _ask(forge, D)
    lines = close_superseded(forge, newest, LABEL)
    assert _open(forge) == [kept, newest]
    for number in older:
        assert f'superseded by #{newest} at {D[:12]}' in _said(forge, number)
    assert len(lines) == 2


def _flood() -> tuple[StateForge, dict[str, int]]:
    forge = StateForge()
    forge.add_pull('pr/task/merged', BASE, sha=B)
    forge.pulls[max(forge.pulls)] |= {'state': 'closed', 'merged': True}
    forge.add_pull('pr/task/refused', BASE, sha=C)
    forge.pulls[max(forge.pulls)] |= {'state': 'closed'}
    forge.add_pull(FEAT, BASE, sha=F)
    forge.add_pull('pr/task/moved', BASE, sha=C)
    forge.branches['pr/task/no-pr'] = False
    named = {
        'superseded': _ask(forge, A),
        'merged': _ask(forge, B, ref='pr/task/merged'),
        'refused_pr': _ask(forge, C, ref='pr/task/refused'),
        'gone': _ask(forge, D, ref='pr/task/deleted'),
        'passed': _ask(forge, E, ref='pr/task/no-pr'),
        'failed': _ask(forge, A, ref='', paths=('tests/test_f.py',)),
        'refused_sha': _ask(forge, D, ref='', paths=('tests/test_r.py',)),
        'released': _ask(forge, C, ref='', paths=('tests/test_e.py',)),
        'current': _ask(forge, F),
        'moved': _ask(forge, B, ref='pr/task/moved', paths=('tests/test_m.py',)),
    }
    for key, state, said in (
        ('passed', 'success', 'request done: exit 0 on h'),
        ('failed', 'failure', 'request failed: exit 1 on h'),
        ('refused_sha', 'error', f'{REFUSED_AT_COMMIT} commits no uv.lock'),
        ('released', 'error', 'released: the host went away'),
    ):
        sha = forge.issues_by_number[named[key]]['body'].split('sha = "')[1][:40]
        forge.call('POST', f'{forge.repo}/statuses/{sha}', {
            'state': state, 'context': request_context(named[key]), 'description': said,
        })  # fmt: skip
    return forge, named


def test_tidy_closes_every_request_nothing_waits_on_and_says_why_on_each() -> None:
    forge, named = _flood()
    lines = tidy(forge, ALL, integration=BASE)
    states = {key: forge.issues_by_number[n]['state'] for key, n in named.items()}
    assert states == {
        'superseded': 'closed',
        'merged': 'closed',
        'refused_pr': 'closed',
        'gone': 'closed',
        'passed': 'closed',
        'failed': 'closed',
        'refused_sha': 'closed',
        'released': 'open',  # a released run is queued again: no verdict yet
        'current': 'open',  # the head of an open PR, unjudged: the one request still wanted
        'moved': 'closed',
    }
    assert f'superseded by #{named["current"]} at {F[:12]}' in _said(forge, named['superseded'])
    assert f'its pull request #{min(forge.pulls)} into {BASE} was merged' in _said(forge, named['merged'])
    assert 'was closed unmerged' in _said(forge, named['refused_pr'])
    moved = max(forge.pulls)
    assert f'superseded: its pull request #{moved} head moved on to {C[:12]}' in _said(forge, named['moved'])
    assert 'its branch pr/task/deleted is gone from origin' in _said(forge, named['gone'])
    assert f'its verdict is posted: {request_context(named["passed"])} success' in _said(forge, named['passed'])
    assert f'failure at {A[:12]} -- request failed: exit 1 on h' in _said(forge, named['failed'])
    assert 'commits no uv.lock' in _said(forge, named['refused_sha'])
    assert any('reopen to undo' in _said(forge, n).lower() for n in named.values())
    assert tidy(forge, ALL, integration=BASE) == ['nothing to close'], lines


def test_a_dry_run_lists_each_request_it_would_close_and_why_and_writes_nothing() -> None:
    forge, named = _flood()
    lines = tidy(forge, ALL, integration=BASE, dry_run=True)
    assert f"would close #{named['gone']} 'request tests at {D[:12]}': its branch pr/task/deleted is gone" in '\n'.join(
        lines
    )
    assert len(lines) == 8
    assert all(raw['state'] == 'open' for raw in forge.issues_by_number.values())
    assert not any(forge.comments[n] for n in named.values())
