"""READY BY A TAP: ``forge pr ready N --via telegram`` redeems the user's approval of the CURRENT head, then readies.

The approval and the redeem are doubles (the tap door itself: ``test_ops_consent_tap``); the evidence is the
subject asked for, the redeem, the forge's PR and the audit comment.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from _forge_state import StateForge

from dev_lab.dev import forgedraft
from dev_lab.dev.forgedraft import READY_ACTION, NotReady, tap_ready
from dev_lab.ops.consent.credential import ConsentRefused

SHA = 'a' * 40


def _current(_root: object, _client: object, _pull: object) -> tuple[str, ...]:
    return ()


def _forge() -> tuple[StateForge, int]:
    forge = StateForge()
    return forge, forge.add_pull('pr/x', 'integrate/main', title='WIP: add x', sha=SHA)


def test_an_approved_head_is_redeemed_readied_and_audited() -> None:
    forge, number = _forge()
    asked: list[dict[str, object]] = []
    redeemed: list[tuple[str, dict[str, Any]]] = []

    def approve(request: dict[str, object]) -> tuple[Path, str]:
        asked.append(request)
        return Path('cred-1.json'), 'telegram:4242'

    pull = tap_ready(forge, number, root=Path(), judge=_current, approve=approve,
                     redeem=lambda ident, **kw: redeemed.append((ident, kw)))  # fmt: skip
    subject = f'{forge.repo}#{number}@{SHA}'
    assert asked == [{'action': READY_ACTION, 'subject': subject, 'params': {}}]
    assert redeemed == [('cred-1', {'action': READY_ACTION, 'subject': subject})]
    assert not pull.draft
    assert (
        'approved in Telegram by telegram:4242 at head aaaaaaaaaaaa (consent credential cred-1)'
        in (forge.comments[number][-1]['body'])
    )


def test_a_head_that_moved_after_the_approval_is_refused_before_the_redeem() -> None:
    forge, number = _forge()
    redeemed: list[str] = []

    def approve(_request: dict[str, object]) -> tuple[Path, str]:
        forge.pulls[number]['head']['sha'] = 'b' * 40  # a push while the user was tapping
        return Path('cred-1.json'), 'telegram:4242'

    with pytest.raises(NotReady, match='head moved'):
        tap_ready(forge, number, root=Path(), judge=_current, approve=approve,
                  redeem=lambda ident, **_kw: redeemed.append(ident))  # fmt: skip
    assert redeemed == []
    assert forge.pulls[number]['title'].startswith('WIP:')


def test_a_denied_approval_leaves_the_draft_and_names_it() -> None:
    forge, number = _forge()

    def approve(_request: dict[str, object]) -> tuple[Path, str]:
        msg = 'tap request abc was DENIED in Telegram: nothing granted'
        raise ConsentRefused(msg)

    code = forgedraft.main(['ready', str(number), '--via', 'telegram'], judge=_current, cwd=Path(), client=forge,
                           approve=approve)  # fmt: skip
    assert code == 1
    assert forge.pulls[number]['title'].startswith('WIP:')
