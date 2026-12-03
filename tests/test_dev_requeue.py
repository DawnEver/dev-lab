"""ONE RETRY POLICY PER OWNER CLASS, ONLY ON THE NEWEST HEAD (:mod:`dev_lab.dev.requeue`; user ruling 2026-11-16).

An environment or scheduling release on a ref's newest head is requeued up to its :data:`RETRIES` count; the same
release on a superseded head stays settled; ``class=code`` never requeues. Each positive carries its planted control.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dev_lab.dev.forgeclaim import DONE, OPEN, Claim, assess
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.producer import RETRYABLE, Owner, owned
from dev_lab.dev.requeue import RETRIES, SPACING, newest_head, requeued

NOW = datetime(2026, 11, 16, tzinfo=UTC)
CONTEXT = 'tests/base'


def _released(*descriptions: str) -> list[CommitStatus]:
    return [CommitStatus(CONTEXT, 'error', one, '', index) for index, one in enumerate(descriptions)]


def test_every_class_has_one_policy_and_code_never_retries() -> None:
    assert set(RETRIES) == set(Owner), 'one policy per class'
    assert RETRIES[Owner.CODE] == 0
    assert RETRIES[Owner.ENVIRONMENT] > 0
    assert RETRIES[Owner.SCHEDULING] > 0


@pytest.mark.parametrize('owner', [Owner.ENVIRONMENT, Owner.SCHEDULING, Owner.PART_REFUSAL])
def test_a_bounded_class_on_the_newest_head_requeues_to_its_limit(owner: Owner) -> None:
    """PLANTED CONTROL: one release past the table count settles."""
    released = owned(owner, 'released: the box gave up')
    limit = RETRIES[owner]
    assert requeued(_released(*[released] * limit), newest=True, now=NOW)
    assert not requeued(_released(*[released] * (limit + 1)), newest=True, now=NOW), (
        'CONTROL: past its limit it settles'
    )


@pytest.mark.parametrize('owner', [Owner.ENVIRONMENT, Owner.SCHEDULING, Owner.PART_REFUSAL])
def test_the_same_release_on_a_superseded_head_stays_settled(owner: Owner) -> None:
    """PLANTED CONTROL: the identical history on the newest head is requeued."""
    history = _released(owned(owner, 'released: the box gave up'))
    assert not requeued(history, newest=False, now=NOW)
    assert requeued(history, newest=True, now=NOW), 'CONTROL: the newest head requeues it'


@pytest.mark.parametrize('newest', [True, False], ids=['newest', 'superseded'])
def test_code_never_requeues(*, newest: bool) -> None:
    assert not requeued([CommitStatus(CONTEXT, 'failure', 'scope=full ran=3', '', 0)], newest=newest, now=NOW)
    assert not requeued(_released(owned(Owner.CODE, 'released: a defect of the commit')), newest=newest, now=NOW)
    assert not requeued(_released('released: something'), newest=newest, now=NOW), 'an unowned error'


def test_a_retryable_release_stays_open() -> None:
    assert requeued(_released(f'{RETRYABLE} -- this host had no room'), newest=True, now=NOW)


def test_newest_head_is_the_tip_and_no_tip_is_no_head() -> None:
    assert newest_head('a' * 40, 'a' * 40)
    assert not newest_head('a' * 40, 'b' * 40), 'CONTROL: a moved ref'
    assert not newest_head('a' * 40, ''), 'CONTROL: a gone ref'


def test_assess_requeues_only_a_vouched_newest_head() -> None:
    """``assess`` derives from :func:`requeued`: unvouched (the default), a scheduling release stays DONE."""
    history = _released(owned(Owner.SCHEDULING, 'released: the box killed it'))
    me = Claim('G', 'alice', NOW)
    assert assess(history, CONTEXT, me=me, now=NOW, newest=True)[0] == OPEN
    assert assess(history, CONTEXT, me=me, now=NOW)[0] == DONE, 'CONTROL: a superseded head'


def _at(owner: Owner, *ages: timedelta) -> list[CommitStatus]:
    released = owned(owner, 'released: inconclusive (exit 3) -- no part')
    return [CommitStatus(CONTEXT, 'error', released, '', index, created=NOW - age) for index, age in enumerate(ages)]


def test_an_environment_release_waits_its_spacing_so_one_outage_cannot_spend_every_retry() -> None:
    """One outage cannot spend every environment retry.

    Measured 2026-12-01: heads released at 20:22, 20:36 and 20:51Z -- every 15 min tick re-claimed them into the
    same broken environment, so all its retries were spent inside one 45 min outage and the head settled for good.

    PLANTED CONTROL: past its spacing the same history is claimed again; the nth retry waits n spacings.
    """
    spacing = SPACING[Owner.ENVIRONMENT]
    assert spacing >= timedelta(minutes=30), 'longer than a deploy window and two ticks'
    fresh = _at(Owner.ENVIRONMENT, timedelta(minutes=14))
    assert not requeued(fresh, newest=True, now=NOW), 'one tick later: still inside the outage'
    assert requeued(_at(Owner.ENVIRONMENT, spacing), newest=True, now=NOW), 'CONTROL: due after its spacing'
    second = _at(Owner.ENVIRONMENT, 3 * spacing, spacing)
    assert not requeued(second, newest=True, now=NOW), 'the second retry waits two spacings'
    assert requeued(_at(Owner.ENVIRONMENT, 3 * spacing, 2 * spacing), newest=True, now=NOW)
    assert requeued(_released(owned(Owner.ENVIRONMENT, 'released: x')), newest=True, now=NOW), 'no forge time: due'


def test_a_spaced_release_is_open_once_due_never_settled_by_assess() -> None:
    me = Claim('G', 'alice', NOW)
    early = _at(Owner.ENVIRONMENT, timedelta(minutes=1))
    assert assess(early, CONTEXT, me=me, now=NOW, newest=True)[0] == DONE
    later = NOW + SPACING[Owner.ENVIRONMENT]
    assert assess(early, CONTEXT, me=me, now=later, newest=True)[0] == OPEN, 'CONTROL: the same history, due'
