"""The integrator is a SESSION role: a consent credential for this session, verified offline, adds verification reach.

Planted controls, each beside its refusal: a research-host session without the credential is refused a verification
account and the same session holding one is allowed; an expired credential, another session's, or one signed by
another key grants nothing; a host whose reach is empty is refused even with a valid credential.
"""

from __future__ import annotations

import json
import sys
import time
import types
import uuid
from pathlib import Path
from typing import Any

import pytest
from _task_ledger import on_branch, open_task, plant_ledger
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from lab_commons.hpc.grants import ACCESS_RULE, AccessRefused, load_grants

from dev_lab.dev import hoststrength, taskledger
from dev_lab.dev.consentguard import state_dir
from dev_lab.dev.hpcaccount import session as hpcsession
from dev_lab.dev.hpcaccount.division import granted
from dev_lab.ops.consent.actions import ACTIONS
from dev_lab.ops.consent.credential import params_hash, public_text, sign

_KEY = Ed25519PrivateKey.generate()
_TABLE = {'public_key': public_text(_KEY.public_key())}
_NOW = 1_800_000_000.0
_SESSION = 'session-a'
_VERIFIER = 'dev_lab_test_hpcsession_verifier'


def _credential(
    home: Path, *, subject: str = _SESSION, expires: float = _NOW + 3600, key: Ed25519PrivateKey = _KEY
) -> None:
    fields = {
        'id': str(uuid.uuid4()), 'action': hpcsession.ACTION, 'subject': subject, 'params': {},
        'params_hash': params_hash({}), 'scope': ACTIONS[hpcsession.ACTION].scope, 'cap': None, 'plan': None,
        'issued': expires - 3600, 'expires': expires, 'issuer': 'test',
    }  # fmt: skip
    target = state_dir(home)
    target.mkdir(parents=True, exist_ok=True)
    (target / f'{fields["id"]}.json').write_text(json.dumps(sign(fields, key)), encoding='utf-8')


def _held(home: Path, session: str = _SESSION) -> frozenset[str]:
    return hpcsession.held(session=session, home=home, now=_NOW, table=_TABLE)


_TASK = 'integrator'


def _task_checkout(root: Path, slug: str = _TASK, *, authority: str = 'a1b2c3', status: str = 'open') -> str:
    """Task *slug* in this machine's one ledger, as the user's task-open writes it; its task id."""
    del root
    return open_task(plant_ledger(), slug, authority=authority, status=status)


def _allocate(task: str) -> None:
    """Task *task* (``<slug>@<authority>``) holds the integrator role as its standing allocation (D207, D256)."""
    _roles(task.split('@', 1)[0], 'roles: ["integrator"]')


def _on_task(root: Path, slug: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The session works in a checkout on a head of task *slug*: the one thing that says which task it works on."""
    on_branch(root, f'pr/{slug}/x')
    monkeypatch.chdir(root)


def _holder(home: Path, session: str = _SESSION) -> str | None:
    return hpcsession.holder(session=session, home=home, now=_NOW, table=_TABLE)


def test_a_session_on_a_granted_tasks_branch_holds_the_role(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    task = _task_checkout(tmp_path / 'repo')
    _allocate(task)
    _on_task(tmp_path / 'repo', 'elsewhere', monkeypatch)
    assert _held(tmp_path) == frozenset(), 'planted control: a granted task gives a session on no open task nothing'
    _on_task(tmp_path / 'repo', _TASK, monkeypatch)
    assert _held(tmp_path) == {hpcsession.INTEGRATOR}
    assert _holder(tmp_path) == f'task {task} (roles)', 'status names the identity that holds it'


def _roles(slug: str, line: str) -> None:
    """Task *slug*'s TASK.md gains *line* in its front matter, as ``task roles`` writes it under the user's grant."""
    head = taskledger.ledger() / slug / 'TASK.md'
    front, sep, body = head.read_text(encoding='utf-8').partition('\n---\n')
    head.write_text(f'{front}\n{line}{sep}{body}', encoding='utf-8')


def test_a_task_allocated_the_role_holds_it_with_no_credential(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """D207: the integrator and toolchain tasks hold the role as a STANDING allocation, never a weekly credential.

    Measured 2026-12-18: the serving workstation went offline, its sessions' credentials expired, and both tasks on
    the remaining one were refused the verification accounts although the user had allocated the role to them.
    """
    task = _task_checkout(tmp_path / 'repo')
    other = _task_checkout(tmp_path / 'repo', 'other-task')
    _on_task(tmp_path / 'repo', _TASK, monkeypatch)
    assert _held(tmp_path) == frozenset(), 'planted control: no credential and no roles field, no role'
    _roles('other-task', 'roles: ["integrator"]')
    assert _held(tmp_path) == frozenset(), "another task's allocation grants nothing here"
    _roles(_TASK, 'roles: ["reader"]')
    assert _held(tmp_path) == frozenset(), 'a role word that is not the integrator grants nothing'
    _roles(_TASK, 'roles: ["integrator"]')
    assert _held(tmp_path) == {hpcsession.INTEGRATOR}
    assert _holder(tmp_path) == f'task {task} (roles)', 'status names the allocation that holds it'
    checkout = on_branch(tmp_path / 'repo', f'pr/{_TASK}/landing')
    assert hpcsession.role_checkout(checkout) == f'task {task} (roles)'
    assert other


def test_a_closed_tasks_allocation_grants_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _task_checkout(tmp_path / 'repo', status='closed')
    _roles(_TASK, 'roles: ["integrator"]')
    _on_task(tmp_path / 'repo', _TASK, monkeypatch)
    assert _held(tmp_path) == frozenset()
    assert taskledger.roles_of(taskledger.ledger(), f'{_TASK}@a1b2c3') == frozenset()


def test_a_session_credential_still_names_the_session(tmp_path: Path) -> None:
    _credential(tmp_path)
    assert _holder(tmp_path) == f'session {_SESSION}'


def test_a_task_credential_is_retired_and_a_request_without_a_session_names_the_task_door() -> None:
    """D256: a task's standing role is granted only through ``task roles``; no consent action grants it."""
    assert 'TASK_ACTION' not in hpcsession.__all__
    with pytest.raises(ValueError, match='request roles <task> integrator'):
        hpcsession.request('')
    with pytest.raises(SystemExit):
        hpcsession.main(['request', '--task', _TASK])
    assert hpcsession.request(_SESSION)['action'] == hpcsession.ACTION  # planted control


def test_the_role_is_held_only_by_a_valid_credential_for_this_session(tmp_path: Path) -> None:
    assert _held(tmp_path) == frozenset(), 'no credential: no role'
    _credential(tmp_path)
    assert _held(tmp_path) == {hpcsession.INTEGRATOR}
    assert _held(tmp_path, 'session-b') == frozenset(), "another session's credential grants this one nothing"
    assert _held(tmp_path, '') == frozenset(), 'no session id: no role'


def test_an_expired_or_foreign_credential_grants_nothing(tmp_path: Path) -> None:
    _credential(tmp_path, expires=_NOW - 3600)
    _credential(tmp_path, key=Ed25519PrivateKey.generate())
    _credential(tmp_path, subject='session-b')
    assert _held(tmp_path) == frozenset()
    _credential(tmp_path)  # planted control: a valid one beside them
    assert _held(tmp_path) == {hpcsession.INTEGRATOR}


def test_the_action_is_registered_with_a_bounded_lifetime() -> None:
    row = ACTIONS[hpcsession.ACTION]
    assert row.max_ttl <= 24 * 3600, 'a session role is never a standing grant'
    assert hpcsession.request(_SESSION)['subject'] == _SESSION
    with pytest.raises(ValueError, match='one session, never a machine'):
        hpcsession.request('')


def _declared(reach: list[str]) -> dict[str, Any]:
    return {
        'reach': reach,
        'session_reach': {hpcsession.INTEGRATOR: ['verification']},
        'session_verifier': f'{_VERIFIER}:roles',
        'clusters': {'c': {'hosts': ['h'], 'slurm_accounts': {'free': {'billed': False}}}},
        'grant': [
            {'user': 'res', 'cluster': 'c', 'slurm_account': 'free', 'role': 'research'},
            {'user': 'ver', 'cluster': 'c', 'slurm_account': 'free', 'role': 'verification'},
        ],
    }


@pytest.fixture
def verifier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The declared verifier: :func:`hpcsession.held` over *tmp_path*'s consent state, for :data:`_SESSION`."""
    monkeypatch.setitem(sys.modules, _VERIFIER, types.SimpleNamespace(roles=lambda: _held(tmp_path)))
    return tmp_path


def test_a_research_host_session_reaches_verification_only_with_the_credential(verifier: Path) -> None:
    with pytest.raises(AccessRefused, match=rf'{ACCESS_RULE}.*integrator session role'):
        load_grants(_declared(['research'])).grant('ver')
    _credential(verifier)
    assert load_grants(_declared(['research'])).grant('ver').role == 'verification'


def test_a_host_reaching_nothing_is_refused_even_with_the_credential(verifier: Path) -> None:
    _credential(verifier)
    with pytest.raises(AccessRefused, match=ACCESS_RULE):
        load_grants(_declared([]))


def test_the_production_verifier_reads_this_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv('CLAUDE_CODE_SESSION_ID', raising=False)
    assert hpcsession.roles() == frozenset(), 'no session id in the environment: no role, nothing read'
    assert time.time() > 0


def test_the_task_is_read_from_the_working_directory_branch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    task = _task_checkout(tmp_path / 'repo')
    on_branch(tmp_path / 'repo', 'main')
    assert taskledger.task_of(tmp_path / 'repo') is None, 'planted control: no task head yet'
    _on_task(tmp_path / 'repo', _TASK, monkeypatch)
    assert taskledger.task_of(Path.cwd()) == task


@pytest.mark.parametrize('field', ['CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'ANTIGRAVITY_CONVERSATION_ID'])
def test_a_native_session_needs_its_own_valid_signed_role(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    monkeypatch.setenv(field, _SESSION)
    assert hpcsession.held(home=tmp_path, now=_NOW, table=_TABLE) == frozenset()
    _credential(tmp_path)
    assert hpcsession.held(home=tmp_path, now=_NOW, table=_TABLE) == {'integrator'}
    assert hpcsession.holder(home=tmp_path, now=_NOW, table=_TABLE) == f'session {_SESSION}'


def test_another_sessions_signed_credential_does_not_authorize_the_codex_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv('CODEX_THREAD_ID', _SESSION)
    _credential(tmp_path, subject='another-session')
    assert hpcsession.held(home=tmp_path, now=_NOW, table=_TABLE) == frozenset()


def test_the_role_request_uses_the_actual_codex_thread_without_creating_a_credential(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv('CODEX_THREAD_ID', _SESSION)
    assert hpcsession.main(['request', '--hours', '24']) == 0
    request = json.loads(capsys.readouterr().out)
    assert request == {'action': hpcsession.ACTION, 'subject': _SESSION, 'ttl': 24 * 3600}


def test_a_child_proves_the_task_by_the_parents_checkout_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A child in a detached worktree naming no task holds the role by the checkout its parent passed, nothing else."""
    task = _task_checkout(tmp_path / 'repo')
    _allocate(task)
    on_branch(tmp_path / 'repo', f'pr/{_TASK}/x')
    detached = tmp_path / 'detached'
    detached.mkdir()
    monkeypatch.chdir(detached)
    monkeypatch.delenv(hpcsession.CHECKOUT_ENV, raising=False)
    assert _held(tmp_path) == frozenset(), 'planted control: a detached worktree names no task'
    assert 'no role checkout was passed' in hpcsession.looked_for(_SESSION)
    monkeypatch.setenv(hpcsession.CHECKOUT_ENV, str(tmp_path / 'repo'))
    assert _holder(tmp_path) == f'task {task} (roles)'
    assert 'the role checkout' in hpcsession.looked_for(_SESSION)
    elsewhere = tmp_path / 'elsewhere'
    on_branch(elsewhere, 'pr/no-such-task/x')
    monkeypatch.setenv(hpcsession.CHECKOUT_ENV, str(elsewhere))
    assert _held(tmp_path) == frozenset(), 'a passed checkout whose branch names no open task grants nothing'


def test_a_passed_checkout_still_needs_a_valid_grant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    task = _task_checkout(tmp_path / 'repo')
    on_branch(tmp_path / 'repo', f'pr/{_TASK}/x')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(hpcsession.CHECKOUT_ENV, str(tmp_path / 'repo'))
    assert _held(tmp_path) == frozenset(), 'no allocation: the child cannot self-claim by naming a path'
    _allocate(task)
    assert _held(tmp_path) == {hpcsession.INTEGRATOR}


def test_an_unreached_account_refusal_names_both_doors(verifier: Path) -> None:
    """HPC-ACCESS-BY-ROLE names the session-role door and the machine-declaration door, not the rule alone."""
    with pytest.raises(AccessRefused) as refused:
        granted(load_grants(_declared(['research'])), 'ver')
    said = str(refused.value)
    assert ACCESS_RULE in said
    assert 'pr/<task>/*' in said
    assert 'python -m dev_lab.dev.hpcaccount.session status' in said
    assert 'hosts-config [dev] hpc' in said
    assert verifier.exists()


def test_a_checkout_on_a_granted_tasks_branch_is_a_role_checkout(tmp_path: Path) -> None:
    """A checkout whose branch names a granted task is a role checkout, whoever asks.

    Issue 2026-12-11: reclaim removed the integrator's checkout (pr/integrator/landing, at main) and the role went
    with it; the remover reads the binding here, so it can name the checkout and keep it.
    """
    task = _task_checkout(tmp_path / 'repo')
    checkout = on_branch(tmp_path / 'repo', f'pr/{_TASK}/landing')

    def bound() -> str:
        return hpcsession.role_checkout(checkout)

    assert bound() == '', 'planted control: no grant, no role checkout'
    _allocate(task)
    assert bound() == f'task {task} (roles)'
    assert hpcsession.role_checkout(tmp_path / 'absent') == ''


def test_an_unreached_account_refusal_names_the_machines_reaching_its_role(
    verifier: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal says WHERE the account's role is reached: each hosts-config host declaring it in [dev] hpc."""
    hosts = tmp_path / 'hosts-config' / 'hosts'
    hosts.mkdir(parents=True)
    (hosts / 'G.toml').write_text('[dev]\nhpc = ["research"]\n', encoding='utf-8')
    (hosts / 'V1.toml').write_text('[dev]\nhpc = ["verification", "research"]\n', encoding='utf-8')
    monkeypatch.setattr(hoststrength, 'hosts_clone', lambda: hosts.parent)
    with pytest.raises(AccessRefused) as refused:
        granted(load_grants(_declared(['research'])), 'ver')
    assert "to role 'verification' (run the read there): V1" in str(refused.value)
    monkeypatch.setattr(hoststrength, 'hosts_clone', lambda: None)
    with pytest.raises(AccessRefused) as unread:
        granted(load_grants(_declared(['research'])), 'ver')
    assert 'names no hosts-config clone' in str(unread.value)
    assert verifier.exists()


def test_a_session_on_the_declared_integration_branch_works_on_the_integrator_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The integrator task maintains the integration branch, so a checkout on it inherits that task's grant (D207)."""
    task = _task_checkout(tmp_path / 'repo')
    _allocate(task)
    repo = on_branch(tmp_path / 'repo', 'integrate/main')
    monkeypatch.chdir(repo)
    assert _held(tmp_path) == frozenset(), 'planted control: a repo declaring no integration branch names no task'
    (repo / 'pyproject.toml').write_text('[tool.dev_lab.integrator]\nintegration = "integrate/main"\n', 'utf-8')
    assert _holder(tmp_path) == f'task {task} (roles)'
    on_branch(repo, 'main')
    assert _held(tmp_path) == frozenset(), 'planted control: another branch is not the integration branch'


def test_a_role_checkout_on_another_tasks_branch_is_named_with_its_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A role checkout on another task's branch is named: where, its branch, its task, and the door.

    The 2026-12-17 wall: DEV_LAB_ROLE_CHECKOUT named an old worktree on another task's branch, and the refusal said
    neither where the role was read nor that the checkout's branch is not the integrator's.

    PLANTED control: the same role checkout moved onto the integration branch proves the integrator task as before.
    """
    task = _task_checkout(tmp_path / 'repo')
    _allocate(task)
    other = _task_checkout(tmp_path / 'repo', 'other-task')
    stale = on_branch(tmp_path / 'stale', 'pr/other-task/x')
    (stale / 'pyproject.toml').write_text('[tool.dev_lab.integrator]\nintegration = "integrate/main"\n', 'utf-8')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(hpcsession.CHECKOUT_ENV, str(stale))
    assert _held(tmp_path) == frozenset()
    said = hpcsession.looked_for(_SESSION)
    assert str(stale) in said, 'where the role was read'
    assert 'pr/other-task/x' in said, 'the branch it is on'
    assert f'{other}, not the integrator task {task}' in said, 'the task it resolved, said to be the wrong one'
    assert f'Door: point {hpcsession.CHECKOUT_ENV} at a checkout of integrate/main' in said
    assert f'or unset {hpcsession.CHECKOUT_ENV}' in said
    on_branch(stale, 'integrate/main')
    assert _holder(tmp_path) == f'task {task} (roles)', (
        'planted control: a role checkout on the integration branch proves it'
    )
    assert 'not the integrator task' not in hpcsession.looked_for(_SESSION)


def test_the_role_belongs_to_the_session_across_family_repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """B159: the ledger is global, so the integrator task's allocation holds in EVERY family repo, not one checkout's.

    PLANTED control: the same two repos with the allocation absent grant nothing in either.
    """
    task = _task_checkout(tmp_path / 'a')
    repo_a = on_branch(tmp_path / 'a', f'pr/{_TASK}/integration')
    repo_b = on_branch(tmp_path / 'b', 'integrate/main')
    (repo_b / 'pyproject.toml').write_text('[tool.dev_lab.integrator]\nintegration = "integrate/main"\n', 'utf-8')
    for repo in (repo_a, repo_b):
        monkeypatch.chdir(repo)
        assert _held(tmp_path) == frozenset(), f'planted control: no allocation, no role in {repo.name}'
    _allocate(task)
    for repo in (repo_a, repo_b):
        monkeypatch.chdir(repo)
        assert _holder(tmp_path) == f'task {task} (roles)', f'the allocation holds in {repo.name}'


def test_an_integrator_task_without_its_allocation_is_refused_with_the_roles_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B159: an integrator task without ``roles:`` is refused naming the cause and the allocation's door.

    Its TASK.md lacked ``roles:`` (the retired weekly credential was its only grant), and the refusal named the task as
    if it were looked for and found, with no door to the allocation.

    PLANTED control: once allocated, the refusal text carries no door.
    """
    task = _task_checkout(tmp_path / 'repo')
    _on_task(tmp_path / 'repo', _TASK, monkeypatch)
    assert _held(tmp_path) == frozenset()
    said = hpcsession.looked_for(_SESSION)
    assert f'task {task} holds no roles: field' in said, 'the cause: the allocation is absent'
    assert f'Door: python -m dev_lab.dev.task request roles {_TASK} integrator' in said, 'the door to the allocation'
    assert 'python -m dev_lab.dev.hpcaccount.session request' in said, 'or the session door'
    _allocate(task)
    assert 'Door:' not in hpcsession.looked_for(_SESSION)
