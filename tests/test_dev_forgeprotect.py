"""FORGE-PROTECTION-DECLARED: the declaration, the contexts derived from the workflows, and both backends' plans.

Every backend test drives an in-memory forge (:mod:`_protect_fakes`) and asserts on what it was asked to write; every
planted control is a declaration or a live rule that must NOT read as clean.
"""

from __future__ import annotations

import os
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from _protect_fakes import GITEA_TEXT, GITHUB_TEXT, INTEGRATOR, FakeGitea, FakeGitHub, refused
from lab_commons.config import CONFIG_ENV

from dev_lab.dev import _protect_gitea, forgeprotect
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgecli import NOUNS, Door
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgeprotect import INTEGRATION, TRUNK, apply, declaration_from, plan, required_contexts, targets
from dev_lab.dev.netverb import Attempt, Diagnosis, Report

GITHUB = Forge('github.com', 'owner', 'alpha')
GITEA = Forge('gitea.example', 'owner', 'alpha')
#: The protection table's header: a case appends its key right under it (no placement line exists since D73).
_TABLE = '[tool.dev_lab.protection]' + chr(10)
JUDGED = '[tool.dev_lab.review]\njudge_login = "review-bot"\n'


# -- the declaration -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('text', 'said'),
    [
        (INTEGRATOR, 'declares no forges'),
        (GITEA_TEXT.replace(_TABLE, _TABLE + 'extra = 1\n'), 'unknown key'),
        # a RETIRED key names its migration, never "unknown key": measured 2026-11-22, four repos still declared
        # `producer` and the refusal named no door, so none of them could be planned or applied
        (
            GITEA_TEXT.replace(_TABLE, _TABLE + 'producer = "hpc"\n'),
            r'protection\] producer` is retired .* \[roles\.<forge>\]',
        ),
        (INTEGRATOR + '[tool.dev_lab.protection.forges."gitea.example"]\npromote = ["p"]\n', 'names no breakglass'),
        (INTEGRATOR + '[tool.dev_lab.protection.forges."gitea.example"]\nbreakglass = "b"\nwho = 1\n', 'unknown'),
        (GITEA_TEXT.replace(_TABLE, _TABLE + 'approvals = 1\n'), 'the judge is advisory'),
        ((GITEA_TEXT + JUDGED).replace(_TABLE, _TABLE + 'approvals = -1\n'), 'below zero'),
    ],
)
def test_a_declaration_that_cannot_mean_anything_is_refused(text: str, said: str) -> None:
    """PLANTED: each declaration would render a rule nobody decided, or one no merge could ever satisfy."""
    with pytest.raises(ValueError, match=said):
        declaration_from(text, 'pyproject.toml')


def test_a_judge_reviewed_repo_requires_no_approval_since_the_judge_is_advisory() -> None:
    integration, trunk = targets(GITEA_TEXT + JUDGED, 'p', GITEA)
    assert (integration.approvals, integration.approver) == (0, '')
    assert (trunk.approvals, trunk.approver) == (0, '')


def test_a_serve_reviewed_repo_requires_no_approval() -> None:
    integration, _ = targets(GITEA_TEXT, 'p', GITEA)
    assert (integration.approvals, integration.approver) == (0, '')


def test_the_branches_and_identities_come_from_their_one_declaration() -> None:
    integration, trunk = targets(GITEA_TEXT.replace('integrate/main', 'next'), 'p', GITEA)
    assert (integration.role, integration.branch, integration.bypass, integration.pushers) == (
        INTEGRATION,
        'next',
        ('breakglass-bot',),
        (),
    )
    assert (trunk.role, trunk.branch, trunk.pushers) == (TRUNK, 'main', ('promote-bot',))  # fmt: skip


def test_a_one_branch_repo_has_one_rule_and_it_is_the_integration_rule() -> None:
    """A repo whose trunk IS its integration branch takes its changes by pull request merge: that is its one rule.

    PLANTED: rendering the trunk's rule too would write two rules for one branch, and the trunk's (no pull request
    merge, the base part required) would refuse every merge the forge decided.
    """
    one = GITEA_TEXT.replace('integration = "integrate/main"', 'trunk = "main"\nintegration = "main"')
    (rule,) = targets(one, 'p', GITEA)
    assert (rule.role, rule.branch, rule.via_pull_request, rule.pushers) == (INTEGRATION, 'main', True, ())
    assert rule.contexts == required_contexts(one, 'p', GITEA)[INTEGRATION]
    assert len(targets(GITEA_TEXT, 'p', GITEA)) == 2, 'PLANTED CONTROL: two branches keep two rules'


def test_a_forge_the_declaration_does_not_name_is_refused() -> None:
    """PLANTED: a repo mirrored onto a forge it declares nothing for has no bypass identity there."""
    with pytest.raises(ValueError, match=r'names no "github\.com"'):
        targets(GITEA_TEXT, 'p', GITHUB)


# -- the contexts, derived from the rendered workflows ---------------------------------------------------------------


def test_a_forge_whose_workflows_post_the_decision_requires_it_and_every_base_row() -> None:
    derived = required_contexts(GITHUB_TEXT, 'p', GITHUB)
    assert derived == {
        INTEGRATION: ('tests/merge-ready',),
        TRUNK: ('tests/base', 'tests/base@macos', 'tests/base@windows'),
    }


def test_the_trunk_never_requires_a_hand_part() -> None:
    """User ruling 2026-11-10: a part a declared resource derives (``tests/windows``, a vendor tool's) is tested later.

    Requiring it on the trunk would hold every promotion whenever its host is away (lab-commons declares
    ``resources = ["windows"]``). PLANTED CONTROL: the base part's rows are still required.
    """
    declared = GITHUB_TEXT + '[tool.lab_commons.tests]\nresources = ["windows", "vendortool"]\n'
    trunk = required_contexts(declared, 'p', GITHUB)[TRUNK]
    assert trunk == required_contexts(GITHUB_TEXT, 'p', GITHUB)[TRUNK]
    assert 'tests/windows' not in trunk
    assert 'tests/vendortool' not in trunk
    assert {'tests/base', 'tests/base@windows'} <= set(trunk), 'PLANTED CONTROL'


def test_a_served_forge_requires_nothing_on_integration_and_its_base_on_the_trunk() -> None:
    """User ruling 2026-11-12 (RED-INTEGRATION-MERGES): the serve host decides integration; only the trunk is green."""
    assert required_contexts(GITEA_TEXT, 'p', GITEA) == {
        INTEGRATION: (),
        TRUNK: ('tests/base',),
    }


def test_a_repo_declaring_its_merge_checks_requires_them_on_integration() -> None:
    """User ruling 2026-11-12: the declared merge check is the forge's own refusal too, so no web-UI merge skips it.

    PLANTED CONTROL: a repo declaring none requires nothing there (the served rule above).
    """
    check = 'check / check (pull_request)'
    declared = GITEA_TEXT.replace(
        'integration = "integrate/main"', f'integration = "integrate/main"\nmerge_checks = ["{check}"]'
    )
    assert required_contexts(declared, 'p', GITEA)[INTEGRATION] == (check,)
    assert required_contexts(GITEA_TEXT, 'p', GITEA)[INTEGRATION] == ()


def test_a_judged_repo_requires_no_review_status() -> None:
    """The judge's verdict is a PR review, never a ``tests/review`` status: requiring one would hold every merge."""
    assert 'tests/review' not in required_contexts(GITEA_TEXT + JUDGED, 'p', GITEA)[INTEGRATION]


def test_a_workflow_on_the_other_forge_is_not_this_forge_s_context() -> None:
    """GitHub's ci.yml posts ``tests/merge-ready`` on GitHub only; a Gitea mirror of the repo is served."""
    text = GITHUB_TEXT + '[tool.dev_lab.protection.forges."gitea.example"]\nbreakglass = "b"\n'
    assert required_contexts(text, 'p', GITEA)[INTEGRATION] == ()
    assert required_contexts(text, 'p', GITHUB)[INTEGRATION] == ('tests/merge-ready',)  # PLANTED CONTROL


# -- GitHub: rulesets ------------------------------------------------------------------------------------------------


def test_github_creates_one_enforced_ruleset_per_branch_and_then_holds_it() -> None:
    forge = FakeGitHub()
    wanted = targets(GITHUB_TEXT, 'p', GITHUB)
    assert [step.subject for step in plan(forge, GITHUB, wanted)] == [
        'integration integrate/main: ruleset "dev-lab integration" absent -> create',
        'trunk main: ruleset "dev-lab trunk" absent -> create',
    ]
    assert apply(forge, GITHUB, wanted) == []
    integration, trunk = (one for one in forge.rulesets.values())
    assert integration['enforcement'] == 'active'
    assert integration['bypass_actors'] == [
        {'actor_id': 5, 'actor_type': 'RepositoryRole', 'bypass_mode': 'pull_request'}
    ]
    assert {rule['type'] for rule in integration['rules']} == {
        'deletion', 'non_fast_forward', 'required_status_checks', 'pull_request'}  # fmt: skip
    assert 'pull_request' not in {rule['type'] for rule in trunk['rules']}
    assert plan(forge, GITHUB, wanted) == []


def test_github_classic_protection_is_a_second_rule_and_is_deleted() -> None:
    forge = FakeGitHub(classic={'main': {'enforce_admins': {'enabled': False},
                                         'required_status_checks': {'contexts': ['tests/base']}}})  # fmt: skip
    wanted = targets(GITHUB_TEXT, 'p', GITHUB)
    said = [step.subject for step in plan(forge, GITHUB, wanted)]
    assert 'trunk main: classic branch protection is a second, undeclared rule -> delete' in said
    apply(forge, GITHUB, wanted)
    assert forge.classic == {}
    assert ('DELETE', '/repos/owner/alpha/branches/main/protection', None) in forge.writes


@pytest.mark.parametrize(
    ('drift', 'named'),
    [
        (lambda rs: rs | {'enforcement': 'evaluate'}, 'enforcement'),
        (
            lambda rs: (
                rs
                | {
                    'bypass_actors': [
                        *rs['bypass_actors'],
                        {'actor_id': 4, 'actor_type': 'RepositoryRole', 'bypass_mode': 'always'},
                    ]
                }
            ),
            'bypass',
        ),
        (lambda rs: rs | {'rules': [r for r in rs['rules'] if r['type'] != 'required_status_checks']}, 'contexts'),
        (lambda rs: rs | {'conditions': {'ref_name': {'include': ['~ALL'], 'exclude': []}}}, 'branches'),
    ],
)
def test_github_drift_in_any_enforced_fact_is_named(drift, named: str) -> None:
    """PLANTED: a ruleset loosened by hand (evaluate-only, a second bypass, a check dropped) is not as declared."""
    forge = FakeGitHub()
    wanted = targets(GITHUB_TEXT, 'p', GITHUB)
    apply(forge, GITHUB, wanted)
    forge.rulesets[1] = drift(forge.rulesets[1])
    steps = plan(forge, GITHUB, wanted)
    assert [step.subject for step in steps] == [
        'integration integrate/main: ruleset "dev-lab integration" differs -> update'
    ]
    assert any(line.startswith(f'{named}:') for line in steps[0].lines), steps[0].lines
    assert apply(forge, GITHUB, wanted) == []


def test_github_bypass_actors_a_credential_cannot_read_are_said_as_unanswered() -> None:
    """GitHub omits bypass actors for a non-admin: UNREADABLE, never read as an empty (and so drifted) list."""
    forge = FakeGitHub()
    wanted = targets(GITHUB_TEXT, 'p', GITHUB)
    apply(forge, GITHUB, wanted)
    forge.admin = False
    lines = [line for step in plan(forge, GITHUB, wanted) for line in step.lines]
    assert lines
    assert all('the forge did not answer' in line for line in lines), lines


def test_github_strays_of_this_door_are_deleted_and_any_other_ruleset_is_left() -> None:
    forge = FakeGitHub(rulesets={7: {'name': 'dev-lab old-role', 'rules': []}, 8: {'name': 'tags', 'rules': []}})
    apply(forge, GITHUB, targets(GITHUB_TEXT, 'p', GITHUB))
    assert sorted(one['name'] for one in forge.rulesets.values()) == ['dev-lab integration', 'dev-lab trunk', 'tags']


@pytest.mark.parametrize(
    ('forges', 'said'),
    [
        ('[tool.dev_lab.protection.forges."github.com"]\nbreakglass = "breakglass-bot"\n', 'never a login'),
        ('[tool.dev_lab.protection.forges."github.com"]\nbreakglass = "role:owner"\n', 'never a login'),
        ('[tool.dev_lab.protection.forges."github.com"]\nbreakglass = "app:x"\n', 'never a login'),
        ('[tool.dev_lab.protection.forges."github.com"]\nbreakglass = "role:admin"\npromote = ["p"]\n', 'job token'),
    ],
)
def test_github_refuses_an_identity_a_ruleset_cannot_name(forges: str, said: str) -> None:
    """PLANTED: a login GitHub would silently not bypass with -- refused before any call."""
    forge = FakeGitHub()
    with pytest.raises(ValueError, match=said):
        plan(forge, GITHUB, targets(INTEGRATOR + '[tool.dev_lab.ci."ci.yml"]\n' + forges, 'p', GITHUB))
    assert forge.writes == []


def test_github_an_unreadable_classic_protection_raises_rather_than_reading_as_none() -> None:
    """A 403 is not "no classic protection": only a 404 says the rule is absent."""

    class Forbidden(FakeGitHub):
        def answer(self, method: str, path: str, body: dict[str, Any] | None) -> object:
            if '/branches/' in path:
                raise refused(403, 'forbidden')
            return super().answer(method, path, body)

    with pytest.raises(ForgeCallFailed):
        plan(Forbidden(), GITHUB, targets(GITHUB_TEXT, 'p', GITHUB))


# -- Gitea: branch protections ---------------------------------------------------------------------------------------

#: The acme-consumer rules as clicked by hand on 2026-11-04 (read from the forge's database, read-only).
_HAND_SET = {
    'main': {'enable_push': True, 'enable_push_whitelist': True,
             'push_whitelist_usernames': ['user-a-admin', 'promote-bot'], 'enable_merge_whitelist': True,
             'merge_whitelist_usernames': ['user-a-admin'], 'enable_force_push': False,
             'enable_bypass_allowlist': False, 'block_admin_merge_override': True, 'required_approvals': 0},
    'integrate/main': {'enable_push': False, 'enable_bypass_allowlist': True,
                       'bypass_allowlist_usernames': ['breakglass-bot'], 'block_on_rejected_reviews': True,
                       'dismiss_stale_approvals': True, 'required_approvals': 0},
}  # fmt: skip


def test_gitea_names_every_hand_set_difference_and_apply_removes_them() -> None:
    forge = FakeGitea(protections={name: dict(rule) for name, rule in _HAND_SET.items()})
    wanted = targets(GITEA_TEXT, 'p', GITEA)
    steps = {step.subject: step.lines for step in plan(forge, GITEA, wanted)}
    trunk = steps['trunk main: branch protection differs -> update']
    assert (
        "push_whitelist_usernames: live=['promote-bot', 'user-a-admin'] declared=['breakglass-bot', 'promote-bot']"
        in trunk
    )
    assert 'block_admin_merge_override: live=True declared=False' in trunk
    integration = steps['integration integrate/main: branch protection differs -> update']
    assert any(line.startswith('status_check_contexts: the forge did not answer') for line in integration)
    assert apply(forge, GITEA, wanted) == []
    assert forge.protections['main']['bypass_allowlist_usernames'] == ['breakglass-bot']
    assert ('PATCH', '/api/v1/repos/owner/alpha/branch_protections/integrate%2Fmain') in {w[:2] for w in forge.writes}


def test_gitea_creates_an_absent_rule_and_reads_its_nulls_as_empty_lists() -> None:
    """Gitea answers ``null`` for every empty list: read as ``[]``, never as drift after a clean apply."""
    forge = FakeGitea()
    wanted = targets(GITEA_TEXT + JUDGED, 'p', GITEA)
    assert len(plan(forge, GITEA, wanted)) == 2  # FLOOR: an empty forge is never clean
    assert apply(forge, GITEA, wanted) == []
    integration = forge.protections['integrate/main']
    assert (integration['enable_push'], integration['approvals_whitelist_username']) == (False, [])
    assert forge.protections['main']['merge_whitelist_usernames'] == []


def test_gitea_refuses_a_github_actor_as_its_bypass() -> None:
    text = INTEGRATOR + '[tool.dev_lab.protection.forges."gitea.example"]\nbreakglass = "role:admin"\n'
    with pytest.raises(ValueError, match='names a login'):
        plan(FakeGitea(), GITEA, targets(text, 'p', GITEA))


def test_gitea_leaves_a_rule_for_an_undeclared_branch_alone() -> None:
    forge = FakeGitea(protections={'release/*': {'enable_push': False}})
    apply(forge, GITEA, targets(GITEA_TEXT, 'p', GITEA))
    assert forge.protections['release/*'] == {'enable_push': False}


def test_gitea_without_an_admin_reads_what_a_reader_may_and_names_the_rest_unanswered() -> None:
    held = FakeGitea()
    apply(held, GITEA, targets(GITEA_TEXT, 'p', GITEA))
    reader = FakeGitea(protections=held.protections, admin=False)
    steps = plan(reader, GITEA, targets(GITEA_TEXT, 'p', GITEA))
    # PLANTED CONTROL: a forge holding the declaration exactly is still never "as declared" to a reader.
    assert len(steps) == 2
    assert all(_protect_gitea.READ_IN_PART in step.subject for step in steps)
    lines = [line for step in steps for line in step.lines]
    assert any(line.startswith('bypass_allowlist_usernames: the forge did not answer') for line in lines)
    assert not any(line.startswith('status_check_contexts') for line in lines)  # read, and as declared


def test_gitea_without_an_admin_names_a_readable_drift_and_an_unprotected_branch() -> None:
    reader = FakeGitea(protections={'main': {'enable_status_check': False, 'required_approvals': 0}}, admin=False)
    steps = {step.subject: step.lines for step in plan(reader, GITEA, targets(GITEA_TEXT, 'p', GITEA))}
    trunk = next(lines for subject, lines in steps.items() if subject.startswith('trunk main'))
    assert 'enable_status_check: live=False declared=True' in trunk
    assert any(subject.startswith('integration integrate/main: branch protection absent') for subject in steps)


def test_gitea_without_an_admin_refuses_to_write_and_names_the_host_door() -> None:
    reader = FakeGitea(admin=False)
    with pytest.raises(PermissionError, match=re.escape('forge protect apply --repo owner/alpha')):
        apply(reader, GITEA, targets(GITEA_TEXT, 'p', GITEA))
    assert reader.writes == []


def test_gitea_any_other_refusal_of_the_list_still_raises() -> None:
    with pytest.raises(ForgeCallFailed):
        plan(FakeGitea(down=True), GITEA, targets(GITEA_TEXT, 'p', GITEA))


def test_the_door_is_the_forge_noun() -> None:
    door = NOUNS['protect']
    assert isinstance(door, Door)
    assert door.target() is forgeprotect.main


# -- a GitHub App judge ------------------------------------------------------------------------------------------------

APP_JUDGED = '[tool.dev_lab.review]\njudge_app = 5619495\n'


def test_a_judged_repo_requires_no_judge_check_and_no_approval_on_either_forge() -> None:
    """User ruling 2026-11-11: the judge is advisory on both forges -- it reviews, and no rule waits on it."""
    hub, _ = targets(GITHUB_TEXT + APP_JUDGED, 'p', GITHUB)
    assert (hub.judge_app, hub.approvals, hub.approver) == (0, 0, '')
    tea, _ = targets(GITEA_TEXT + JUDGED, 'p', GITEA)
    assert (tea.judge_app, tea.approvals, tea.approver) == (0, 0, '')
    for text in (GITEA_TEXT + JUDGED, GITHUB_TEXT + APP_JUDGED):
        with pytest.raises(ValueError, match='the judge is advisory'):
            declaration_from(text.replace(_TABLE, _TABLE + 'approvals = 1\n'), 'p')


def test_github_bypasses_every_declared_actor_an_app_beside_the_admin_role() -> None:
    """The ops App and the admin role are both bypass actors: ``breakglass`` may be a list, rendered in order."""
    text = INTEGRATOR + '[tool.dev_lab.protection.forges."github.com"]\nbreakglass = ["app:4242", "role:admin"]\n'
    forge = FakeGitHub()
    apply(forge, GITHUB, targets(text, 'p', GITHUB))
    actors = [(one['actor_type'], one['actor_id']) for one in next(iter(forge.rulesets.values()))['bypass_actors']]
    assert actors == [('Integration', 4242), ('RepositoryRole', 5)]
    assert plan(forge, GITHUB, targets(text, 'p', GITHUB)) == []


def test_gitea_refuses_more_than_one_bypass_login() -> None:
    text = INTEGRATOR + '[tool.dev_lab.protection.forges."gitea.example"]\nbreakglass = ["a-bot", "b-bot"]\n'
    with pytest.raises(ValueError, match='one login'):
        plan(FakeGitea(), GITEA, targets(text, 'p', GITEA))


# -- a refused write says why ------------------------------------------------------------------------------------------

#: GitHub's answer to a ruleset requiring a check from an App not installed on the repository (2026-11-11).
INVALID_APP = (
    '{"message":"Validation Failed","errors":["Invalid rule \'required_status_checks\': Invalid parameter '
    'required_status_checks: Invalid integration ids"],'
    '"documentation_url":"https://docs.github.com/rest/repos/rules#create-a-repository-ruleset","status":"422"}'
)


def test_a_refused_write_names_the_app_a_target_requires_a_check_from() -> None:
    failed = ForgeCallFailed(Report(('POST', 'x'), (Attempt(1, 422, INVALID_APP, Diagnosis.FORGE_REFUSED),), 3))
    wanted = [replace(one, judge_app=5619495) for one in targets(GITHUB_TEXT, 'p', GITHUB)]
    text = ' '.join(forgeprotect.refusal(failed, wanted))
    assert '422' in text
    assert 'Invalid integration ids' in text
    assert '5619495' in text
    assert 'install' in text


def test_a_refusal_without_an_app_fault_names_no_app() -> None:
    failed = ForgeCallFailed(
        Report(('POST', 'x'), (Attempt(1, 422, '{"message":"nope"}', Diagnosis.FORGE_REFUSED),), 3)
    )
    lines = forgeprotect.refusal(failed, targets(GITHUB_TEXT, 'p', GITHUB))
    assert 'nope' in '\n'.join(lines)
    assert 'install' not in '\n'.join(lines)


def test_a_final_refusal_s_message_carries_the_status_and_every_error_the_forge_named() -> None:
    failed = ForgeCallFailed(Report(('POST', 'x'), (Attempt(1, 422, INVALID_APP, Diagnosis.FORGE_REFUSED),), 3))
    assert 'the forge answered 422: Validation Failed' in str(failed)
    assert 'Invalid integration ids' in str(failed)


def test_a_rejected_review_never_blocks_and_the_admin_can_still_merge_by_hand() -> None:
    """A review only advises (2026-11-11) and an administrator keeps a hand rescue (2026-11-13).

    PLANTED: every rendered Gitea rule must say False for both, on the trunk and on integration.
    """
    for target in targets(GITEA_TEXT, 'p', GITEA):
        rule = _protect_gitea.body(target)
        assert rule['block_on_rejected_reviews'] is False, target
        assert rule['block_admin_merge_override'] is False, target


# -- the trunk's emergency bypass (user ruling D105) ------------------------------------------------------------------


def test_github_breakglass_bypasses_always_on_the_trunk_and_only_by_pull_request_on_integration() -> None:
    """PLANTED both ways: the trunk's actor pushes past the parts; integration's still only merges a pull request."""
    text = (
        INTEGRATOR
        + '[tool.dev_lab.protection.forges."github.com"]'
        + chr(10)
        + 'breakglass = ["app:4242", "role:admin"]'
        + chr(10)
    )
    integration, trunk = (forgeprotect._protect_github.ruleset(one) for one in targets(text, 'p', GITHUB))
    modes = {(one['actor_type'], one['bypass_mode']) for one in trunk['bypass_actors']}
    assert modes == {('Integration', 'always'), ('RepositoryRole', 'pull_request')}  # a human role never pushes past
    assert {one['bypass_mode'] for one in integration['bypass_actors']} == {'pull_request'}
    assert 'non_fast_forward' in {rule['type'] for rule in trunk['rules']}  # a bypass never forces


def test_gitea_breakglass_login_joins_the_trunk_push_whitelist_only() -> None:
    integration, trunk = (_protect_gitea.body(one) for one in targets(GITEA_TEXT, 'p', GITEA))
    assert trunk['push_whitelist_usernames'] == ['breakglass-bot', 'promote-bot']
    assert integration['push_whitelist_usernames'] == []
    assert trunk['enable_force_push'] is False


def test_a_family_of_n_repos_renders_n_trunk_protections_each_from_its_own_declaration() -> None:
    """PLANTED: a repo whose declaration names no row for its forge is said refused, never silently dropped."""
    rows = {
        'alpha': {'remote': 'https://github.com/owner/alpha.git', 'branch': 'integrate/main'},
        'beta': {'remote': 'https://github.com/owner/beta.git', 'branch': 'integrate/main'},
        'gamma': {'remote': 'https://gitea.example/owner/gamma.git', 'branch': 'integrate/main'},
        'stray': {'remote': 'https://gitea.example/owner/stray.git', 'branch': 'main'},
    }
    app = INTEGRATOR + '[tool.dev_lab.protection.forges."github.com"]' + chr(10) + 'breakglass = ["app:4242"]' + chr(10)
    texts = {'alpha': app, 'beta': app, 'gamma': GITEA_TEXT, 'stray': app}
    members = forgeprotect.family(rows, lambda remote, _branch: texts[remote.rsplit('/', 1)[1][:-4]])
    assert [m.name for m in members] == ['alpha', 'beta', 'gamma', 'stray']
    *served, stray = members
    assert 'names no "gitea.example"' in stray.refused
    trunks = [next(t for t in m.targets if t.role == TRUNK) for m in served]
    assert len(trunks) == 3
    for member, trunk in zip(served, trunks, strict=True):
        if member.forge is not None and member.forge.host == 'github.com':
            assert {a['bypass_mode'] for a in forgeprotect._protect_github.ruleset(trunk)['bypass_actors']} == {
                'always'
            }
        else:
            assert 'breakglass-bot' in _protect_gitea.body(trunk)['push_whitelist_usernames']


def _family_layer(tmp_path: Path, repos: str) -> None:
    """Make the machine file name a family file that holds *repos* (the ``[family_repos]`` table's text, or none)."""
    (tmp_path / 'family.toml').write_text(repos, encoding='utf-8')
    machine = Path(os.environ[CONFIG_ENV])
    machine.write_text(f'[family]\nsource = "{tmp_path.as_posix()}"\n', encoding='utf-8')


def test_the_family_verb_reads_its_repos_from_the_family_layer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The machine file only POINTS at the family file (``[family] source``): the repos are read through that layer.

    Measured 2026-11-22: ``protect plan --family`` answered "the machine file holds no [family_repos]" on a machine
    whose file agreed with its render -- it read the raw file, which never holds that table, so the family was
    never planned, checked or applied by this verb. PLANTED: a family layer with no table is still refused.
    """
    row = 'gamma = { remote = "https://gitea.example/owner/gamma.git", branch = "integrate/main" }'
    _family_layer(tmp_path, f'[family_repos]\n{row}\n')
    planned: list[tuple[str, str, tuple[str, ...]]] = []

    def one(verb: str, client: str, wanted: tuple[forgeprotect.Target, ...]) -> int:
        planned.append((verb, client, tuple(target.branch for target in wanted)))
        return 0

    monkeypatch.setattr(forgeprotect, 'client_for', lambda _root, url='': url)
    monkeypatch.setattr(forgeprotect, 'manifest_at', lambda _client, _branch: GITEA_TEXT)
    monkeypatch.setattr(forgeprotect, '_one', one)
    assert forgeprotect.main(['plan', '--family', '--root', str(tmp_path)]) == 0
    assert planned == [('plan', 'https://gitea.example/owner/gamma.git', ('integrate/main', 'main'))]
    _family_layer(tmp_path, '')
    assert forgeprotect.main(['plan', '--family', '--root', str(tmp_path)]) == 2
    assert 'declares no [family_repos]' in capsys.readouterr().err


# -- the receive-side creation rule (PROPOSED, D218): rendered from the one list pre-push P6 judges ---------------

_BRANCHES = "[tool.dev_lab.branchset]\ntrunk = 'main'\nsessions = ['integrate/main']\n"
_ONE_PR = '[tool.dev_lab.integrator]\nintegration = "integrate/main"\ntrunk = "main"\npr_heads = "integration"\n'


def test_a_one_pr_per_task_repo_renders_its_creatable_heads_and_nothing_else() -> None:
    heads = forgeprotect.creation_heads(_BRANCHES + _ONE_PR, 'pyproject.toml')
    assert heads == ('integrate/main', 'main', 'pr/*/integration', 'pr/*/integration-*', 'pr/relock')


def test_a_repo_declaring_no_pr_heads_renders_the_family_default_rule_and_any_renders_none() -> None:
    """D103: integration-only is the family default; only a repo declaring ``pr_heads = "any"`` leaves heads open."""
    undeclared = _BRANCHES + _ONE_PR.replace('pr_heads = "integration"\n', '')
    assert forgeprotect.creation_heads(undeclared, 'p') == forgeprotect.creation_heads(_BRANCHES + _ONE_PR, 'p')
    opted_out = _BRANCHES + _ONE_PR.replace('"integration"\n', '"any"\n')
    assert forgeprotect.creation_heads(opted_out, 'p') == (), 'PLANTED: the declared opt-out renders no rule'
