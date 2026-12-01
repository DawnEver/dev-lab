"""AGENT-POLICY: one table of doors, and every rendering derived from it (user ruling 2026-11-07)."""

from __future__ import annotations

import importlib
import re

import pytest

from dev_lab.dev._deny_subagent_row import PUBLISHING_MODULES
from dev_lab.dev._policy_door import REVIEW_STATE_VERBS
from dev_lab.dev._ready_approval import approval_refusals
from dev_lab.dev.agentpolicy import MAIN, POLICY, SUBAGENT, USER, Door, exits_of, module_verbs
from dev_lab.dev.autodoors import claude_rows
from dev_lab.dev.automode import INTENTS, spelled_commands
from dev_lab.dev.doorrows import INTERPRETERS
from dev_lab.dev.hooks import DENY_RULES, rules_by_id

_RULES = rules_by_id(DENY_RULES)
#: The two rows derived from the MAIN doors, by subject (:mod:`dev_lab.dev._deny_subagent_row`).
_SUBAGENT_ROWS = ('SUBAGENT-NO-PUSH', 'MAIN-ONLY-DOOR')


def _spelled(door: Door) -> str:
    return f'{INTERPRETERS[0]} {" ".join(door.argv[1:])} 12 --why x'


def test_every_door_says_what_it_is_for_once_in_prose() -> None:
    intents = [door.intent for door in POLICY]
    assert len(intents) == len(set(intents)), 'one string per door: two doors sharing one are one door'
    assert spelled_commands(intents) == ()
    assert {door.actor for door in POLICY} == {MAIN, SUBAGENT, USER}


def test_every_python_door_names_a_module_that_exists() -> None:
    for door in POLICY:
        if door.argv[:2] == ('python', '-m'):
            importlib.import_module(door.argv[2])


def test_the_forge_write_remedy_names_every_door_it_is_the_exit_of() -> None:
    """The defect the table ends: the hand-copied remedy said `pr create|close`, omitting ready, draft (and close)."""
    exits = exits_of('FORGE-WRITE-VIA-CLI', 'dev_lab.dev.forge')
    assert (
        exits == 'issue create|comment|close|label, pr create|ready|draft|hold|release|close|edit|continue|retarget, '
        'review carry'
    )
    assert exits in _RULES['FORGE-WRITE-VIA-CLI'].remedy


@pytest.mark.parametrize('door', [door for door in POLICY if door.actor == MAIN and door.argv[:1] == ('python',)])
def test_a_main_door_is_refused_to_a_subagent(door: Door) -> None:
    """The subagent rows are DERIVED from the MAIN rows: a door added there is refused to a subagent, by ONE row.

    Which one is its SUBJECT: a publishing module's door is SUBAGENT-NO-PUSH's, every other MAIN-ONLY-DOOR's.
    """
    fired = [name for name in _SUBAGENT_ROWS if re.match(f'(?:{_RULES[name].pattern})', _spelled(door))]
    assert fired == ['SUBAGENT-NO-PUSH' if door.argv[2] in PUBLISHING_MODULES else 'MAIN-ONLY-DOOR'], door.argv


@pytest.mark.parametrize('door', [door for door in POLICY if door.actor == SUBAGENT and door.argv])
def test_a_subagent_door_is_not_refused_to_a_subagent(door: Door) -> None:
    """PLANTED CONTROL for the derivation: it refuses the main session's doors, not every door of a module."""
    for name in _SUBAGENT_ROWS:
        assert not re.match(f'(?:{_RULES[name].pattern})', _spelled(door)), (name, door.argv)


def test_a_user_door_renders_no_allow_row_and_no_intent() -> None:
    users = [door for door in POLICY if door.actor == USER]
    assert users, 'a floor: making a login host a serve host is the user`s'
    assert ('dev_lab.dev.hpcaccount', 'deploy') in {door.argv[2:] for door in users}
    rows = claude_rows()
    for door in users:
        assert door.allow_lines == ()
        assert door.intent not in INTENTS
        assert not any(row.endswith(f' {" ".join(door.argv[1:])} *)') for row in rows)


def test_each_granted_main_door_of_the_ruling_is_in_the_table() -> None:
    """User ruling 2026-11-07, item 2: the doors the main session is granted."""
    forge = module_verbs(MAIN)['dev_lab.dev.forge']
    for verb in (
        ('pr', 'create'),
        ('pr', 'ready'),
        ('pr', 'draft'),
        ('pr', 'breakglass'),
        ('breakglass', 'open'),
        ('review', 'takeover'),
        ('security', 'release'),
    ):
        assert verb in forge, verb
    assert ('promote',) in module_verbs(MAIN)['dev_lab.dev.integrate']
    # 2026-11-13: `forge sync` merges, relocks and commits LOCALLY and never pushes, so it is every agent's --
    # a subagent refused it could not take integration into its own lane.
    assert ('sync',) in module_verbs(SUBAGENT)['dev_lab.dev.forge']
    assert ('sync',) not in forge
    granted = {door.argv[2:] for door in POLICY if door.actor != USER and door.argv[:2] == ('python', '-m')}
    assert {('dev_lab.dev.forge', 'queue'), ('dev_lab.dev.forge', 'status', 'list')} <= granted
    assert ('dev_lab.dev.hook_install', '--install') in granted


def test_a_door_row_is_one_literal_per_interpreter_layout() -> None:
    door = next(door for door in POLICY if door.argv[2:] == ('dev_lab.dev.integrate', 'promote'))
    assert door.allow_lines == tuple(f'Bash({head} -m dev_lab.dev.integrate promote *)' for head in INTERPRETERS)


def test_an_unknown_actor_or_runner_or_an_empty_intent_is_refused() -> None:
    with pytest.raises(ValueError, match='actor'):
        Door(('python', '-m', 'x'), 'anyone', 'x')
    with pytest.raises(ValueError, match='runner'):
        Door(('bash', 'x'), MAIN, 'x')
    with pytest.raises(ValueError, match='intent'):
        Door(('python', '-m', 'x'), MAIN, ' ')


def test_the_ruled_permissions_of_2026_11_07_are_main_doors() -> None:
    """User ruling 2026-11-07 (permissions, item 2): ssh through the named doors; toggling a workflow."""
    main = {door.argv for door in POLICY if door.actor == MAIN}
    assert ('gh', 'workflow', 'enable') in main
    assert ('gh', 'workflow', 'disable') in main
    assert ('python', '-m', 'dev_lab.dev.hpcaccount', 'deploy-fleet') in main
    assert ('python', '-m', 'dev_lab.dev.opsserver') in main
    rows = claude_rows()
    assert 'Bash(gh workflow enable *)' in rows
    assert 'Bash(gh workflow disable *)' in rows


@pytest.mark.parametrize('door', [door for door in POLICY if door.actor == MAIN and door.argv[:1] == ('gh',)])
def test_a_main_gh_door_is_refused_to_a_subagent(door: Door) -> None:
    """A forge-client door the main session alone holds is refused to a subagent, derived from the same rows."""
    assert re.match(f'(?:{_RULES["SUBAGENT-NO-PUSH"].pattern})', f'{" ".join(door.argv)} ci.yml -R o/r'), door.argv


def test_a_gh_read_is_not_refused_to_a_subagent() -> None:
    """PLANTED CONTROL: only the main session's gh doors are refused, not the client."""
    assert not re.match(f'(?:{_RULES["SUBAGENT-NO-PUSH"].pattern})', 'gh workflow list -R o/r')


def _door(argv: tuple[str, ...]) -> Door:
    return next(door for door in POLICY if door.argv == argv)


def test_the_user_gives_the_code_and_the_main_session_runs_the_grant() -> None:
    """User ruling 2026-11-08: only the user provides the code; the main session runs the grant with it."""
    grant = _door(('python', '-m', 'dev_lab.ops.consent', 'grant'))
    assert grant.actor == MAIN
    assert 'the user supplied' in grant.intent
    assert grant.intent in INTENTS


def test_a_break_glass_merge_waives_the_tests_and_names_their_state() -> None:
    """User ruling 2026-11-11: a wave merge needs no green test; what it waived is named, never hidden."""
    merge = _door(('python', '-m', 'dev_lab.dev.forge', 'pr', 'breakglass'))
    assert 'only after' not in merge.intent
    assert all(phrase in merge.intent for phrase in ('AND its tests', 'test state at merge time', 'audit'))


@pytest.mark.parametrize(
    'phrase',
    [
        'regenerable caches',  # a declared server's disk maintenance
        'first hand deploy',  # a fleet account the fleet deploy refuses
        'Publishing this session',  # a pr branch of a family repository to its origin
        'relock',  # sync and re-render of family files after the siblings move
    ],
)
def test_the_integrator_s_standing_work_is_an_intent(phrase: str) -> None:
    """The integrator's sanctioned work is declared, so the classifier judges it against a stated purpose."""
    assert any(phrase in intent for intent in INTENTS), phrase


def test_a_subagent_reads_the_held_sessions_but_never_runs_on_one() -> None:
    """2026-11-20: a fleet subagent was refused ``sshhold status`` -- a local read of which sessions are held.

    PLANTED CONTROL: ``sshhold run`` stays the main session's: a command on the session the user authenticated with
    their code cannot be judged read-only from its text.
    """
    pattern = f'(?:{_RULES["MAIN-ONLY-DOOR"].pattern})'
    assert _door(('python', '-m', 'dev_lab.dev.sshhold', 'status')).actor == SUBAGENT
    assert not re.match(pattern, f'{INTERPRETERS[0]} -m dev_lab.dev.sshhold status')
    assert re.match(pattern, f'{INTERPRETERS[0]} -m dev_lab.dev.sshhold run u@h "uptime"')


def test_d299_the_review_state_rows_render_only_with_their_before_merge_guard() -> None:
    """D299: the ``pr ready``/``pr draft`` allow rows land TOGETHER with the guard ``pr ready`` applies.

    PLANTED CONTROL: the same door without its guard is refused at construction, so its row cannot render alone.
    """
    guarded = {door.argv: door for door in POLICY if door.argv in REVIEW_STATE_VERBS}
    assert set(guarded) == set(REVIEW_STATE_VERBS)
    assert {door.guard for door in guarded.values()} == {approval_refusals}
    rows = claude_rows(())
    for door in guarded.values():
        assert set(door.allow_lines) <= set(rows), f'{door.argv}: the granted row is rendered'
        with pytest.raises(ValueError, match='D299'):
            Door(door.argv, door.actor, door.intent, door.deny)
    assert Door((*_FORGE_PR, 'view'), MAIN, 'x').guard is None, 'control: only review-state doors need a guard'


_FORGE_PR = ('python', '-m', 'dev_lab.dev.forge', 'pr')
