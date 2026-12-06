"""HOOK-BYPASS (user ruling 2026-12-03): one deny row, one target, a window, only by the user's TOTP grant.

Each refusal below has its planted control: the granted rule on the granted target is admitted, and audited.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from _ops_fixtures import NOW, RFC_KEY, code
from lab_commons.hostenv import HOME_ENV
from test_ops_consent_door import Wire

from dev_lab.dev import hookbypassdoor, walls
from dev_lab.dev.agenthooks import engine_path, run_engine
from dev_lab.dev.hook_adoption import HookAdoption, render
from dev_lab.dev.hookbypass import ACTION, MAX_HOURS, covers, request_of, subject_problem
from dev_lab.dev.hookbypassdoor import bypass_grant, held
from dev_lab.dev.hooks import DENY_RULES, NEVER_BYPASSED, bypass_door, denies, rules_by_id
from dev_lab.ops.consent.actions import ACTIONS
from dev_lab.ops.consent.client import SUBJECTS, preflight
from dev_lab.ops.consent.credential import ConsentRefused, public_text
from dev_lab.ops.consent.issuer import Issuer, keygen

RULE = 'HPC-THROUGH-THE-DOOR'
TARGET = 'ezxmw9@hpclogin01'
SUBJECT = f'{RULE}:{TARGET}'
COMMAND = f'ssh {TARGET} squeue -u ezxmw9'
#: One row per class the ruling names that never bypasses: publish, merge, delete/destructive, credentials.
NEVER_CLASSES = ('SUBAGENT-NO-PUSH', 'PUSH-FORCE', 'FORGE-WRITE-VIA-CLI', 'RECURSIVE-DELETE', 'GIT-RESET', 'GIT-STASH',
                 'GIT-COMMIT-AMEND', 'CONSENT-CODE-FROM-THE-USER')  # fmt: skip


@pytest.fixture
def issuer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Issuer:
    monkeypatch.setenv(HOME_ENV, str(tmp_path / 'home'))
    (tmp_path / 'totp').write_text(RFC_KEY + '\n', encoding='utf-8')
    keygen(tmp_path / 'consent.key')
    found = Issuer(tmp_path / 'totp', tmp_path / 'consent.key', tmp_path / 'state', 'test', lambda: NOW)
    monkeypatch.setattr(hookbypassdoor, 'public_key', found.public)
    return found


def _hold(issuer: Issuer, tmp_path: Path, subject: str = SUBJECT, hours: float = 2.0) -> str:
    """One granted credential held in the consent state, as ``consent grant`` leaves it; its id."""
    credential = issuer.issue(request_of(subject, hours), code(0))
    store = tmp_path / 'home' / 'state' / 'consent'
    store.mkdir(parents=True, exist_ok=True)
    (store / f'{credential["id"]}.json').write_text(json.dumps(credential), encoding='utf-8')
    return str(credential['id'])


def _ledger_lines(root: Path) -> list[dict[str, Any]]:
    path = walls.ledger(root)
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.is_file() else []


def test_a_live_grant_admits_exactly_the_scoped_command_and_audits_it(issuer: Issuer, tmp_path: Path) -> None:
    granted = _hold(issuer, tmp_path)
    found = bypass_grant(RULE, COMMAND, root=tmp_path, session='s1', now=NOW + 60)
    assert found is not None
    assert found.id == granted
    line = _ledger_lines(tmp_path)[-1]
    assert (line['rule'], line['subject'], line['bypassed_by'], line['session'], line['command']) == (
        RULE, SUBJECT, granted, 's1', COMMAND,
    )  # fmt: skip
    assert walls.open_walls(tmp_path, 's1') == ()  # an audited admission is never a wall


def test_another_host_is_refused(issuer: Issuer, tmp_path: Path) -> None:
    _hold(issuer, tmp_path)
    for other in ('ssh ezxmw9@hpclogin02 squeue', 'ssh ezxmw9@hpclogin01x ls', 'ssh x.ezxmw9@hpclogin01 ls'):
        assert bypass_grant(RULE, other, root=tmp_path, session='s1', now=NOW + 60) is None
    assert bypass_grant(RULE, COMMAND, root=tmp_path, session='s1', now=NOW + 60) is not None  # the control


def test_another_rule_is_refused(issuer: Issuer, tmp_path: Path) -> None:
    _hold(issuer, tmp_path)
    assert bypass_grant('REMOTE-WRITE-THROUGH-A-DOOR', COMMAND, root=tmp_path, session='s1', now=NOW + 60) is None
    assert not covers(SUBJECT, 'PUSH-FORCE', f'git push --force {TARGET}')


def test_an_expired_grant_is_refused_at_decision_time(issuer: Issuer, tmp_path: Path) -> None:
    _hold(issuer, tmp_path, hours=1.0)
    assert held(NOW + 3500)  # the control: inside the window
    assert held(NOW + 3601) == []
    assert bypass_grant(RULE, COMMAND, root=tmp_path, session='s1', now=NOW + 3601) is None
    assert _ledger_lines(tmp_path) == []


def test_a_never_bypassable_rule_is_refused_at_preflight(issuer: Issuer, tmp_path: Path) -> None:
    table = {'endpoint': 'consent@forge', 'public_key': public_text(issuer.public())}
    for rule in NEVER_CLASSES:
        assert rule in NEVER_BYPASSED
        assert 'never bypassable' in subject_problem(f'{rule}:origin')
        assert SUBJECTS[ACTION](f'{rule}:origin') == subject_problem(f'{rule}:origin')  # the lazy door delegates
        with pytest.raises(ConsentRefused, match='never bypassable'):
            preflight({'action': ACTION, 'subject': f'{rule}:origin', 'params': {}, 'ttl': 3600.0}, table=table,
                      send=Wire(issuer), home=tmp_path, now=NOW)  # fmt: skip
        with pytest.raises(ValueError, match='never bypassable'):
            request_of(f'{rule}:origin', 1)
    preflight(request_of(SUBJECT, 2), table=table, send=Wire(issuer), home=tmp_path, now=NOW)  # the control


def test_every_never_row_is_a_real_rule_and_the_window_is_bounded() -> None:
    known = rules_by_id(DENY_RULES)
    assert set(NEVER_BYPASSED) <= set(known)
    assert not any(known[rule].bypassable for rule in NEVER_BYPASSED)
    assert ACTIONS[ACTION].max_ttl == MAX_HOURS * 3600
    with pytest.raises(ValueError, match='--hours'):
        request_of(SUBJECT, MAX_HOURS + 1)
    assert subject_problem(f'{RULE}:')
    assert subject_problem('NO-SUCH-RULE:x')


def test_a_bypassable_refusal_names_the_door_and_a_never_row_does_not() -> None:
    known = rules_by_id(DENY_RULES)
    assert bypass_door(RULE) in known[RULE].reason()
    assert 'hookbypassdoor preflight' not in known['PUSH-FORCE'].reason()
    assert known[RULE].rendered()['bypass'] == 'true'
    assert 'bypass' not in known['PUSH-FORCE'].rendered()


def test_the_python_engine_asks_the_grant_only_for_the_granted_rule() -> None:
    def asked(rule: str, segment: str) -> bool:
        return covers(SUBJECT, rule, segment)

    assert denies(DENY_RULES, COMMAND) == RULE
    assert denies(DENY_RULES, COMMAND, granted=asked) is None
    assert denies(DENY_RULES, 'ssh ezxmw9@hpclogin02 ls', granted=asked) == RULE
    assert denies(DENY_RULES, 'git push --force origin x', granted=lambda _rule, _segment: True) == 'PUSH-FORCE'


def test_the_shipped_engine_refusal_names_the_door(tmp_path: Path) -> None:
    rules = tmp_path / 'deny-rules.json'
    rules.write_text(render(HookAdoption(app_name='probe', remedies={},
                                         declared_absent=frozenset(r.id for r in DENY_RULES if r.needs))),
                     encoding='utf-8')  # fmt: skip
    said = run_engine(engine_path(), COMMAND, rules, cwd=tmp_path, live_run=False, assume_wired=True)
    assert said is not None
    assert said.startswith(f'{RULE}:')
    assert f'hookbypassdoor preflight {RULE}:<host-or-target>' in said
