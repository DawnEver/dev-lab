r"""The shared deny registry, proved row by row -- and every refusal proved to be reachable.

WHAT A GUARD LIKE THIS CAN GET WRONG, and each one is checked below rather than read:

* A PATTERN THAT DOES NOT COMPILE. The engine fails OPEN on a bad regex, deliberately, so a typo
  there does not refuse -- it silently stops refusing while the row still reads as protection.
  consumer-a shipped exactly that: an ``allow`` of ``[/\\]``, an unterminated character class. Every
  pattern and every opening in the registry is compiled here, and the constructor compiles them too,
  so a bad one cannot reach a file at all.
* A PATTERN THAT MATCHES THE WRONG THING. Every row carries its own ``refuses`` and ``permits``
  examples, so the proof arrives WITH the row and a new rule cannot land without one. The floor
  below is over the EXAMPLES rather than over the rows: a row that carried no examples would
  otherwise pass by having nothing to check.
* A RULE WITH NO EXIT. The design's whole point. Checked twice -- the constructor refuses a remedy-
  less row, and every ``permits`` example is driven through the WHOLE registry, so a row whose exit
  is refused by a SIBLING rule fails here instead of in somebody's terminal.

THE ROWS' EXAMPLES ARE SEGMENTS, NOT SHELL LINES, and that is the honest scope: splitting a command
into what the shell will execute belongs to the JS engine and is not re-implemented in Python. What
is checked here is the anchoring a rule declares, which is the half a pattern can be wrong in.
"""

from __future__ import annotations

import re
from dataclasses import replace

import pytest

from dev_lab.dev.hooks import (
    DENY_RULES,
    MATCH_KINDS,
    PLACEHOLDER,
    DenyRule,
    Remedy,
    UnremediedRule,
    bypass_door,
    denies,
    fires,
    rules_by_id,
)

#: The floor on the row/example scan, MEASURED 2026-09-17 (7 rows, 24 refusing and 19 permitted
#: examples). Set below the measurement on purpose: a floor refuses an UNREAD registry, it is not a
#: second pin on the count -- pinning the exact number would red on every row added, which is how a
#: floor gets deleted.
ROW_FLOOR = 6
EXAMPLE_FLOOR = 30

#: A remedy of each kind the registry needs, so a row that ``needs`` one can be rendered here. These
#: are the TEST's remedies, not any repo's: what a real repo supplies is its own adoption's business.
_REMEDIES = {
    'verdict-entry-point': Remedy('verdict-entry-point', 'python -m dev_lab.dev.verify'),
    'retry-wrapper': Remedy('retry-wrapper', 'sh scripts/hooks/with-retry.sh push origin HEAD'),
    'process-tree-killer': Remedy('process-tree-killer', 'python scripts/gate/stop_sweep.py --pid <pid>'),
}


def _remedy_for(rule: DenyRule) -> Remedy | None:
    return _REMEDIES[rule.needs] if rule.needs is not None else None


def _examples() -> tuple[tuple[str, ...], tuple[str, ...]]:
    refused = tuple(text for rule in DENY_RULES for text in rule.refuses)
    permitted = tuple(text for rule in DENY_RULES for text in rule.permits)
    return refused, permitted


def test_the_registry_is_read_rather_than_assumed() -> None:
    """THE FLOOR. An empty registry and a clean one are the same result, and only one is green."""
    assert len(DENY_RULES) >= ROW_FLOOR, (
        f'the deny registry read {len(DENY_RULES)} rows, below the {ROW_FLOOR} floor: finding nothing wrong '
        f'in an unread table is vacuous rather than green.'
    )
    refused, permitted = _examples()
    assert len(refused) + len(permitted) >= EXAMPLE_FLOOR, (
        f'{len(refused) + len(permitted)} examples across the registry, below the {EXAMPLE_FLOOR} floor. A '
        f'row that carries no example is a pattern nothing exercises.'
    )
    assert len({rule.id for rule in DENY_RULES}) == len(DENY_RULES), 'two rows share an ID'


@pytest.mark.parametrize('rule', DENY_RULES, ids=lambda rule: rule.id)
def test_every_pattern_and_opening_compiles(rule: DenyRule) -> None:
    """The failure the ENGINE cannot report, because it fails open on it by construction."""
    re.compile(rule.pattern)
    if rule.allow is not None:
        re.compile(rule.allow)


@pytest.mark.parametrize('rule', DENY_RULES, ids=lambda rule: rule.id)
def test_every_row_fires_on_what_it_refuses(rule: DenyRule) -> None:
    """One half of the row's own proof: the shapes this rule exists to stop."""
    assert rule.refuses, f'{rule.id} names no command it refuses, so its pattern is exercised by nothing'
    missed = [text for text in rule.refuses if not fires(rule, text)]
    assert missed == [], f'{rule.id} does not fire on what it claims to refuse: {missed}'


@pytest.mark.parametrize('rule', DENY_RULES, ids=lambda rule: rule.id)
def test_every_row_lets_its_near_misses_through(rule: DenyRule) -> None:
    """The other half, and the one that matters more: a guard that refuses everything is routed around.

    Driven through the WHOLE registry rather than through the one rule, because a near-miss stopped
    by a SIBLING rule is just as refused from the terminal -- and a rule whose sanctioned spelling is
    denied elsewhere is the sealed road, reached by a different street.
    """
    assert rule.permits, f'{rule.id} names no near-miss, so nothing says its pattern is not simply always true'
    # An asks row is skipped (this one too): here its prefilter reads as a refusal, while its judge (which needs a repo)
    # admits these; the real engine, judges included, is test_dev_agenthooks' corpus.
    rules = [other for other in DENY_RULES if other.asks is None]
    denied = {text: denies(rules, text, _REMEDIES) for text in rule.permits}
    caught = {text: by for text, by in denied.items() if by is not None}
    assert caught == {}, f'{rule.id} declares these permitted and the registry refuses them: {caught}'


@pytest.mark.parametrize('rule', DENY_RULES, ids=lambda rule: rule.id)
def test_every_row_names_an_exit_and_renders_it(rule: DenyRule) -> None:
    """The design's whole point: the reason an agent reads must say what to do INSTEAD."""
    row = rule.rendered(_remedy_for(rule))
    assert row['name'] == rule.id
    assert row['matches'] in MATCH_KINDS
    assert PLACEHOLDER not in row['reason'], f'{rule.id} shipped the raw {PLACEHOLDER} token to a reader'
    assert rule.hazard in row['reason'], f'{rule.id} renders a reason that no longer states the hazard'
    remedy = _remedy_for(rule)
    if remedy is not None:
        assert remedy.command in row['reason'], f'{rule.id} renders a reason that does not name its exit'


def test_a_rule_that_needs_a_remedy_refuses_to_render_without_one() -> None:
    """A reason whose exit went missing reads exactly like one whose exit is a plain command."""
    needy = [rule for rule in DENY_RULES if rule.needs is not None]
    assert needy, 'no row needs a repo artifact, so this control is checking nothing'
    with pytest.raises(UnremediedRule, match='no exit to name'):
        needy[0].reason()
    with pytest.raises(UnremediedRule, match='answers a different question'):
        needy[0].reason(Remedy('something-else', 'do a different thing'))


def test_a_planted_remedyless_rule_is_refused() -> None:
    """THE PLANTED CONTROL, through the REAL constructor, for the rule this module exists to enforce."""
    with pytest.raises(UnremediedRule, match='seals a road with no exit'):
        DenyRule(id='PLANTED', pattern=r'\bplanted\b', hazard='it is planted', remedy='   ')
    with pytest.raises(UnremediedRule, match='leaves no'):
        DenyRule(id='PLANTED', pattern=r'x', hazard='h', remedy='do this instead', needs='a-tool')
    with pytest.raises(UnremediedRule, match='with no `needs` to fill it'):
        DenyRule(id='PLANTED', pattern=r'x', hazard='h', remedy=f'run {PLACEHOLDER}')
    clean = DenyRule(id='PLANTED', pattern=r'x', hazard='h', remedy=f'run {PLACEHOLDER}', needs='a-tool')
    assert clean.reason(Remedy('a-tool', 'the-tool --go')) == f'PLANTED: h\nrun the-tool --go\n{bypass_door("PLANTED")}'


def test_a_planted_uncompilable_pattern_is_refused() -> None:
    r"""The `[/\\]` incident, as a control: an unterminated class must never reach a shipped file."""
    with pytest.raises(ValueError, match='does not compile'):
        DenyRule(id='PLANTED', pattern=r'[/\\', hazard='h', remedy='do this')
    with pytest.raises(ValueError, match='does not compile'):
        DenyRule(id='PLANTED', pattern=r'x', hazard='h', remedy='do this', allow=r'(unclosed')
    with pytest.raises(ValueError, match='does not compile'):
        Remedy('a-tool', 'the-tool', allow=r'[/\\')


def test_a_planted_bad_declaration_is_refused() -> None:
    """The ID and the anchoring are a closed vocabulary, so a typo cannot quietly widen a rule."""
    with pytest.raises(ValueError, match='UPPER-CASE slug'):
        DenyRule(id='planted', pattern='x', hazard='h', remedy='do this')
    with pytest.raises(ValueError, match='is not one of'):
        DenyRule(id='PLANTED', pattern='x', hazard='h', remedy='do this', matches='anywhere')
    with pytest.raises(ValueError, match='REPO-RELATIVE'):
        Remedy('a-tool', 'the-tool', path='C:/abs/tool.sh')


def test_the_anchoring_a_row_declares_is_the_anchoring_it_gets() -> None:
    """A 'command' rule names the command; an 'argument' rule names an option wherever it appears."""
    command = DenyRule(id='PLANTED', pattern=r'\bstash\b', hazard='h', remedy='do this')
    argument = DenyRule(id='PLANTED', pattern=r'--force\b', hazard='h', remedy='do this', matches='argument')
    assert fires(command, 'stash something')
    assert not fires(command, 'echo "stash something"'), 'a command rule must not fire on a mention'
    assert fires(argument, 'some-tool --force'), 'an argument rule is searched anywhere in the segment'


def test_an_opening_is_what_turns_a_hit_into_a_pass() -> None:
    """`denies` is the reachability question, and an `allow` is the only thing that answers it yes."""
    rule = DenyRule(id='PLANTED', pattern=r'\btool\b', hazard='h', remedy=f'use {PLACEHOLDER}', needs='a-tool')
    assert denies((rule,), 'tool --go') == 'PLANTED'
    opened = {'PLANTED': Remedy('a-tool', 'tool --sanctioned', allow=r'--sanctioned\b')}
    assert denies((rule,), 'tool --sanctioned', opened) is None
    assert denies((rule,), 'tool --go', opened) == 'PLANTED', 'the opening must not open the rule generally'


def test_the_lookup_is_the_registry_itself() -> None:
    """The keyed view an adoption resolves against really covers every row."""
    assert set(rules_by_id(DENY_RULES)) == {rule.id for rule in DENY_RULES}


def test_a_subagent_row_carries_its_scope_into_the_engine_file() -> None:
    """The scope is DATA the engine reads; a row that dropped it would refuse the main session too."""
    row = rules_by_id(DENY_RULES)['SUBAGENT-NO-PUSH']
    assert row.scope == 'subagent'
    assert row.rendered()['scope'] == 'subagent'
    assert 'scope' not in rules_by_id(DENY_RULES)['GIT-STASH'].rendered(), 'an unscoped row grew a scope'


def test_a_planted_unknown_scope_is_refused() -> None:
    """A closed vocabulary: the engine reads an unknown scope as no scope, which would widen the rule."""
    with pytest.raises(ValueError, match='scope'):
        DenyRule(id='PLANTED', pattern='x', hazard='h', remedy='do this', scope='lane')


def test_a_scoped_row_binds_only_its_own_scope() -> None:
    """The Python reading agrees with the engine: the main session is not judged by a subagent row."""
    assert denies(DENY_RULES, 'SKIP=ruff git commit -m x', scope='subagent') == 'SUBAGENT-NO-PUSH'
    assert denies(DENY_RULES, 'SKIP=ruff git commit -m x') is None


@pytest.mark.parametrize(
    'command',
    [
        'sh scripts/hooks/with-retry.sh push origin main',
        'sh C:/w/sib/scripts/hooks/with-retry.sh push origin integrate/main',
        'git -C ../sib merge --ff-only lane/x',
    ],
)
def test_main_session_publishes_and_a_subagent_is_still_refused(command: str) -> None:
    """MAIN-SESSION-PUBLISHES: the doors the allow rows open are free to a main session, never a subagent.

    An ASKING row (HOOKS-ARE-WIRED) reads as refused on its prefilter here; its module judges the tree, so it is not
    a pattern this test can open (test_dev_hook_admit drives it).
    """
    patterned = tuple(rule for rule in DENY_RULES if rule.asks is None)
    assert denies(patterned, command) is None
    if 'push' in command:
        assert denies(DENY_RULES, command, scope='subagent') == 'SUBAGENT-NO-PUSH'


@pytest.mark.parametrize(
    ('command', 'rule'),
    [
        ('sh C:/w/sib/scripts/hooks/with-retry.sh push --force origin main', 'PUSH-FORCE'),
        ('git -C ../sib push origin +main', 'PUSH-FORCE'),
        ('git -C ../sib push origin --delete lane/x', 'PUSH-REMOTE-DELETE'),
        ('sh scripts/hooks/with-retry.sh push origin :lane/x', 'PUSH-REMOTE-DELETE'),
    ],
)
def test_a_main_session_force_push_or_remote_delete_stays_refused(command: str, rule: str) -> None:
    """The planted control: an allow row admits the glob, the deny row still decides first."""
    assert denies(DENY_RULES, command) == rule


@pytest.mark.parametrize(
    ('command', 'rule'),
    [
        ('git reset --hard origin/main', 'GIT-RESET'),
        ('git -C .claude/worktrees/lane reset HEAD~1', 'GIT-RESET'),
        ('git commit -am "wip"', 'GIT-STAGE-EVERYTHING'),
        ('git add -A', 'GIT-STAGE-EVERYTHING'),
        ('git add -u src/', 'GIT-STAGE-EVERYTHING'),
        ('git stash', 'GIT-STASH'),
        ('git commit --amend', 'GIT-COMMIT-AMEND'),
    ],
)
def test_the_shared_checkout_rewrites_are_each_refused_by_a_row(command: str, rule: str) -> None:
    """SHARED-CHECKOUT's `never reset/amend/stash/-a/-A/-u` is a mechanism, not prose; staging a PATH is the control."""
    assert denies(DENY_RULES, command, _REMEDIES) == rule
    assert denies(DENY_RULES, 'git add src/a.py tests/test_a.py', _REMEDIES) is None


# --------------------------------------------------------------------------------------------
# HINTS -- a row that SPEAKS and never refuses (toolchain plan P3)
#
# A guard is judged by its measured fire and false-positive rate: a style or speed finding with no
# irreversible harm behind it refused hundreds of calls and was routed around, so it is said instead.

#: The rows that hint rather than refuse, as a NAMED SET: a count would not say which row changed severity.
HINT_ROWS = frozenset(
    {'BARE-PYTHON', 'HARNESS-OUTPUT-IS-NO-RECORD', 'NETWORK-VERB', 'RECURSIVE-GREP', 'WORKTREE-BASE-IS-EXPLICIT'}
)


def test_the_hint_rows_are_a_named_set() -> None:
    assert {rule.id for rule in DENY_RULES if rule.severity == 'hint'} == HINT_ROWS


def test_a_hint_row_fires_and_never_refuses() -> None:
    """PLANTED CONTROL: the same row at ``deny`` refuses the same segment."""
    rule = rules_by_id(DENY_RULES)['RECURSIVE-GREP']
    segment = rule.refuses[0]
    assert fires(rule, segment)
    assert denies((rule,), segment) is None
    assert denies((replace(rule, severity='deny'),), segment) == rule.id


def test_a_hint_renders_its_severity_and_a_refusal_carries_none() -> None:
    by_id = rules_by_id(DENY_RULES)
    assert by_id['RECURSIVE-GREP'].rendered()['severity'] == 'hint'
    assert 'severity' not in by_id['PUSH-FORCE'].rendered(), 'a refusal is the engine default and renders none'


def test_an_unknown_severity_raises() -> None:
    rule = rules_by_id(DENY_RULES)['PUSH-FORCE']
    with pytest.raises(ValueError, match='severity'):
        replace(rule, severity='warn')


#: The rows whose pattern only prefilters and a module judges, as a NAMED SET.
ASKING_ROWS = {
    'TRACKED-CITES-NO-EPHEMERAL': 'dev_lab.dev.journaldoor',
    'USER-FROZEN-FILES': 'dev_lab.dev.frozen',
    'MACHINE-FILE-IS-RENDERED': 'dev_lab.dev.machineguard',
    'WRITES-STAY-IN-THE-TREE': 'dev_lab.dev.writeroots',
    'RECORDS-NEVER-LAND-IN-SCRATCH': 'dev_lab.dev.scratchrecords',
    'HOOKS-ARE-WIRED': 'dev_lab.dev.hook_install',
    'MAIN-CHECKOUT-STAYS-ON-INTEGRATION': 'dev_lab.dev.mainstays',
    'SESSION-WORKTREE-CAP': 'dev_lab.dev.sessionworktreeguard',
}


def test_the_asking_rows_are_a_named_set_and_render_their_judge() -> None:
    assert {rule.id: rule.asks for rule in DENY_RULES if rule.asks is not None} == ASKING_ROWS
    by_id = rules_by_id(DENY_RULES)
    assert by_id['TRACKED-CITES-NO-EPHEMERAL'].rendered()['asks'] == 'dev_lab.dev.journaldoor'
    assert 'asks' not in by_id['PUSH-FORCE'].rendered(), 'a row judged by its pattern names no judge'


@pytest.mark.parametrize(
    'asks', ['dev_lab.dev.no_such_judge', 'dev_lab.no_such_pkg.judge', 'os.path', 'dev_lab.dev.journaldoor; rm x']
)
def test_an_asks_naming_no_dev_lab_module_raises(asks: str) -> None:
    """The engine fails OPEN when the module it asks is absent, so a typo would admit every call: refused HERE.

    PLANTED CONTROL: the registry's own judge constructs (the named-set test above).
    """
    with pytest.raises(ValueError, match='names no dev_lab module'):
        replace(rules_by_id(DENY_RULES)['PUSH-FORCE'], asks=asks)


#: A consumer's OUTPUT-REDIRECT-IS-DATED row (its own ``deny-rules.json``) refuses a
#: redirection into ``output/`` that is not ``output/logs/<yy>/<mm>/<dd>/<kind>/<name>``. That row lives
#: in the consumer, so the whole-registry near-miss test above cannot see it; a permit this kit renders
#: into the consumer must still be one the consumer's own row lets through.
_UNDATED_OUTPUT_REDIRECT = re.compile(r'>>?\s*["\']?output[/\\](?!logs[/\\]\d\d[/\\]\d\d[/\\]\d\d[/\\][^/\\\s]+[/\\])')


@pytest.mark.parametrize('rule', DENY_RULES, ids=lambda rule: rule.id)
def test_no_permit_redirects_into_undated_output(rule: DenyRule) -> None:
    """A planted control: ``echo x > output/a.bak`` is the shape this test exists to refuse."""
    assert _UNDATED_OUTPUT_REDIRECT.search('echo x > output/a.bak')
    assert not _UNDATED_OUTPUT_REDIRECT.search('git log > output/logs/26/11/20/merge/log.txt')
    undated = [text for text in rule.permits if _UNDATED_OUTPUT_REDIRECT.search(text)]
    assert undated == [], f'{rule.id} permits a redirection a consumer refuses as OUTPUT-REDIRECT-IS-DATED: {undated}'
