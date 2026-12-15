"""What becomes of a request status (user ruling D525): carried onto a moved head, expired, and the old issues drained.

A request is ONE ``request/<producer>`` status on its PR head, so nothing piles up to close; what remains is a head
that moves on (its waiting and failed requests follow it), a deadline that passes, and the issues older kits opened.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from _forge_state import StateForge

from dev_lab.dev._forge_records import PullRequest
from dev_lab.dev.forgeclaim import REFUSED_AT_COMMIT, Claim
from dev_lab.dev.forgerequest import TESTS, request_context, request_line
from dev_lab.dev.forgerequestreap import MIGRATED, carry_requests, expire
from dev_lab.dev.forgestatus import status_history, status_list, status_post
from dev_lab.dev.forgetidy import Hygiene, tidy

BASE = 'integrate/main'
FEAT = 'pr/task/feat'
OLD, NEW = 'a' * 40, 'b' * 40
NOW = datetime(2026, 12, 5, 12, tzinfo=UTC)
CLAIM = Claim('G', 'alice', NOW + timedelta(hours=6))


def _pull(forge: StateForge, head: str) -> PullRequest:
    number = forge.add_pull(FEAT, BASE, sha=head)
    return PullRequest(number, 't', 'open', '', 'u', 'a', FEAT, BASE, head_sha=head)


def _post(forge: StateForge, sha: str, producer: str, state: str, said: str) -> None:
    status_post(forge, sha, context=request_context(producer), state=state, description=said)  # type: ignore[arg-type]


def _posts(forge: StateForge, sha: str) -> list[tuple[str, str, str]]:
    return [(one['context'], one['status'], one['description']) for one in forge.statuses.get(sha, [])]


def test_a_head_change_carries_waiting_and_failed_requests_but_not_settled_ones() -> None:
    """A pending-unclaimed and a failed request follow the PR's new head, their asker lines verbatim.

    PLANTED CONTROL: a succeeded, a claimed and a refused request stay on the old head; a second carry posts nothing.
    """
    forge = StateForge()
    waiting = request_line('bob', ('tests/test_a.py',))
    _post(forge, OLD, TESTS, 'pending', waiting)
    for producer in ('femm', 'done', 'held', 'refused'):
        _post(forge, OLD, producer, 'pending', 'asked by bob')
    _post(forge, OLD, 'femm', 'failure', 'request failed: exit 1 on host-g')
    _post(forge, OLD, 'done', 'success', 'request done: exit 0 on host-g')
    _post(forge, OLD, 'held', 'pending', CLAIM.description())
    _post(forge, OLD, 'refused', 'error', f'{REFUSED_AT_COMMIT} commits no uv.lock')
    pull = _pull(forge, NEW)
    lines = carry_requests(forge, pull, OLD)  # type: ignore[arg-type]
    assert _posts(forge, NEW) == [
        (request_context('femm'), 'pending', 'asked by bob'),
        (request_context(TESTS), 'pending', waiting),
    ]
    assert lines == [
        f'carried request/femm of PR #{pull.number} from {OLD[:12]} to {NEW[:12]}',
        f'carried request/tests of PR #{pull.number} from {OLD[:12]} to {NEW[:12]}',
    ]
    again = carry_requests(forge, pull, OLD)  # type: ignore[arg-type]
    assert again == [], 'idempotent: the new head already carries them'
    assert carry_requests(forge, pull, NEW) == [], 'an unmoved head carries nothing'  # type: ignore[arg-type]
    assert carry_requests(forge, pull, '') == [], 'a head never seen before carries nothing'  # type: ignore[arg-type]


def test_an_unclaimed_request_past_its_deadline_is_settled_error_once() -> None:
    """``until`` bounds the wait: past it an unclaimed request is refused at its commit as ``no room``.

    PLANTED CONTROL: one still within its deadline, and a claimed one past it, are left alone.
    """
    forge = StateForge()
    _post(forge, OLD, 'late', 'pending', request_line('bob', deadline=NOW - timedelta(minutes=1)))
    _post(forge, OLD, 'early', 'pending', request_line('bob', deadline=NOW + timedelta(minutes=1)))
    _post(forge, OLD, 'held', 'pending', request_line('bob', deadline=NOW - timedelta(minutes=1)))
    _post(forge, OLD, 'held', 'pending', CLAIM.description())
    lines = expire(forge, OLD, status_history(forge, OLD), NOW)  # type: ignore[arg-type]
    assert lines == [f'expired request/late at {OLD[:12]}: unclaimed at its deadline']
    latest = {one.context: one for one in status_list(forge, OLD)}  # type: ignore[arg-type]
    assert latest[request_context('late')].state == 'error'
    assert latest[request_context('late')].description.startswith(f'{REFUSED_AT_COMMIT} no room: unclaimed')
    assert latest[request_context('early')].state == 'pending'
    assert latest[request_context('held')].description == CLAIM.description()
    assert expire(forge, OLD, status_history(forge, OLD), NOW) == [], 'settled once'  # type: ignore[arg-type]


def test_an_undated_request_waiting_past_its_classs_starve_bound_is_settled_error_once() -> None:
    """Toolchain 2026-12-14: an ask with no ``until`` waited forever; ``starve_after`` of ``request`` bounds it.

    PLANTED CONTROLS: the same ask within the bound, a claimed one past it, and no bound at all are left alone.
    """
    forge = StateForge()
    _post(forge, OLD, 'stale', 'pending', request_line('bob'))
    _post(forge, OLD, 'held', 'pending', request_line('bob'))
    _post(forge, OLD, 'held', 'pending', CLAIM.description())
    asked = status_history(forge, OLD)[0].created  # type: ignore[arg-type]
    assert asked is not None
    bound = timedelta(hours=6)
    within = expire(forge, OLD, status_history(forge, OLD), asked + bound, undated=bound)  # type: ignore[arg-type]
    assert within == [], 'within the bound it waits'
    later = asked + bound + timedelta(minutes=30)
    assert expire(forge, OLD, status_history(forge, OLD), later) == [], 'no bound: it waits'  # type: ignore[arg-type]
    lines = expire(forge, OLD, status_history(forge, OLD), later, undated=bound)  # type: ignore[arg-type]
    assert lines == [f'expired request/stale at {OLD[:12]}: unclaimed 6.5 h, past the 6 h starve_after bound']
    latest = {one.context: one for one in status_list(forge, OLD)}  # type: ignore[arg-type]
    assert latest[request_context('stale')].state == 'error'
    assert latest[request_context('stale')].description.startswith(f'{REFUSED_AT_COMMIT} no room: unclaimed 6.5 h')
    assert latest[request_context('held')].description == CLAIM.description()
    assert expire(forge, OLD, status_history(forge, OLD), later, undated=bound) == [], 'settled once'  # type: ignore[arg-type]


def test_the_drain_closes_every_open_request_issue_once_naming_the_migration() -> None:
    """D525: no host reads a request issue any more; each open one is closed ONCE, its comment naming why.

    PLANTED CONTROL: an issue without the label stays open, and a second pass closes nothing.
    """
    forge = StateForge()
    asked = [forge.add_issue(f'request tests at {n}', labels=[{'name': 'forge:request'}]) for n in range(3)]
    other = forge.add_issue('a human question')
    lines = tidy(forge, Hygiene())
    assert [forge.issues_by_number[n]['state'] for n in asked] == ['closed'] * 3
    assert forge.issues_by_number[other]['state'] == 'open'
    for number in asked:
        (said,) = [c['body'] for c in forge.comments[number]]
        assert said == f'Closed by `forge tidy`: {MIGRATED}. Reopen to undo.'
    assert lines[:3] == [f'close #{n} {forge.issues_by_number[n]["title"]!r}: {MIGRATED}' for n in asked]
    assert tidy(forge, Hygiene()) == ['nothing to close']
