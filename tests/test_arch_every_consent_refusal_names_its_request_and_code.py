"""Every consent-gated refusal prints, in the same message, the request to run AND the step that spends the code.

User ruling D605: a refusal that needs the user's consent but says only "needs approval" stalled two review seats for
three hours -- the seat could neither ask nor proceed. A deny row whose hazard or remedy speaks of consent, a TOTP or
the user's code therefore names its request door (a preflight, a request file, a plan, ``sshhold open``) and its code
step (the READY-then-code door -- the command says READY, only then ask for the code -- or the user's
``approve <code>``). A code on argv (``--code <code>``) is retired: it reached ssh/the issuer past its 30 s step, so
READY-then-code is the only TOTP path (78a5d48a).
"""

from __future__ import annotations

import re

import pytest

from dev_lab.dev.hooks import DENY_RULES, DenyRule

#: A row is consent-gated when its words ask for the user's consent or code.
_GATED = re.compile(r"consent|TOTP|user's code|ask the user for the (?:cluster )?code|approve <code>", re.IGNORECASE)
_REQUEST = re.compile(r'preflight|\brequest\b|request\.json|\bplan\b|sshhold open|task request')
_CODE_STEP = re.compile(r'READY: only then ask for the code|approve <code>')


def problems(rule_id: str, hazard: str, remedy: str) -> list[str]:
    """What one consent-gated row leaves out; empty when it is not gated or names both steps."""
    if not _GATED.search(f'{rule_id} {hazard} {remedy}'):
        return []
    found = [] if _REQUEST.search(remedy) else [f'{rule_id}: names no request to run (preflight / request / plan)']
    return found + (
        []
        if _CODE_STEP.search(remedy)
        else [f'{rule_id}: names no code step (it says READY: only then ask for the code)']
    )


GATED = [rule for rule in DENY_RULES if _GATED.search(f'{rule.id} {rule.hazard} {rule.remedy}')]


def test_the_consent_gated_rows_are_found() -> None:
    assert {'CONSENT-CODE-FROM-THE-USER', 'USER-FROZEN-FILES', 'CI-CRON-NEEDS-CONSENT'} <= {r.id for r in GATED}


@pytest.mark.parametrize('rule', GATED, ids=lambda rule: rule.id)
def test_every_consent_refusal_names_its_request_and_its_code_step(rule: DenyRule) -> None:
    assert problems(rule.id, rule.hazard, rule.remedy) == []


def test_a_bare_needs_approval_is_convicted() -> None:
    """PLANTED CONTROL: the shape that stalled the seats fails both counts."""
    assert len(problems('ENV-NEEDS-CONSENT', 'the env must be refreshed.', 'This needs user consent.')) == 2
