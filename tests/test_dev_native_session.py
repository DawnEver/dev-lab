"""Native harness identity is shared by PR, task, wall, milestone and consent mechanisms."""

from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
from types import ModuleType

import pytest
from _forge_state import FORGE
from _task_ledger import on_branch, open_task, plant_ledger

from dev_lab.dev import sessionprs, taskgate, walls
from dev_lab.dev.refspec import pushed_refs

_CODEX = 'CODEX_THREAD_ID'
_CLAUDE = 'CLAUDE_CODE_SESSION_ID'
_AGY = 'ANTIGRAVITY_CONVERSATION_ID'
_ID = 'native-session-7'


def _native() -> ModuleType:
    """Import inside the executed control: a missing contract is a call failure, not failed collection."""
    return import_module('dev_lab.dev.native_session')


@pytest.mark.parametrize('field', [_CLAUDE, _CODEX, _AGY])
def test_each_native_harness_keeps_its_actual_session_without_an_environment_alias(field: str) -> None:
    env = {field: _ID}
    assert _native().session_of(env) == _ID
    assert env == {field: _ID}, 'reading identity must not manufacture another harness environment'


def test_an_ordinary_process_has_no_native_agent_identity() -> None:
    assert _native().session_of({}) == ''
    assert _native().session_of({'LAB_SESSION': 'a-worktree-not-a-native-session'}) == ''


@pytest.mark.parametrize('value', ['', ' ', '../escape', 'x' * 129, 17, None])
def test_a_declared_but_invalid_native_identity_is_refused_not_treated_as_a_human(value: object) -> None:
    with pytest.raises(ValueError, match='native session') as refused:
        _native().session_of({_CODEX: value})
    assert 'Door:' in str(refused.value)


@pytest.mark.parametrize('claude', [_ID, 'another-native-session'])
def test_two_declared_native_harnesses_are_not_resolved_by_order_or_equal_labels(claude: str) -> None:
    with pytest.raises(ValueError, match='native session') as refused:
        _native().session_of({_CODEX: _ID, _CLAUDE: claude})
    assert 'Door:' in str(refused.value)


def test_auxiliary_codex_session_metadata_cannot_replace_its_missing_thread_identity() -> None:
    with pytest.raises(ValueError, match='native session') as refused:
        _native().session_of({'CODEX_SESSION_ID': 'auxiliary-not-the-thread'})
    assert _CODEX in str(refused.value)
    assert 'Door:' in str(refused.value)


def test_identity_refusals_do_not_echo_an_invalid_private_value() -> None:
    private_value = 'planted/private/value'
    with pytest.raises(ValueError, match='native session') as refused:
        _native().session_of({_CODEX: private_value})
    assert private_value not in str(refused.value)


@pytest.mark.parametrize('value', ['é_9.-', '𐐀' * 128, 'Ⅳ²', 'a' * 128])
def test_native_identity_preserves_unicode_and_the_exact_code_point_limit(value: str) -> None:
    assert _native().session_of({_CODEX: value}) == value


@pytest.mark.parametrize('value', ['𐐀' * 129, 'valid\n', 'e\u0301', 'x\u200b', 'role:integrator'])
def test_identity_grammar_does_not_normalize_or_accept_hidden_suffixes(value: str) -> None:
    with pytest.raises(ValueError, match='Door:'):
        _native().session_of({_CODEX: value})


def test_auxiliary_metadata_cannot_hide_a_second_harness() -> None:
    with pytest.raises(ValueError, match='ambiguous native session'):
        _native().session_of({_CLAUDE: _ID, 'CODEX_SESSION_ID': 'auxiliary'})
    with pytest.raises(ValueError, match='ambiguous native session'):
        _native().session_of({_CLAUDE: _ID, 'ANTIGRAVITY_TRAJECTORY_ID': 'auxiliary'})
    with pytest.raises(ValueError, match='native session') as refused:
        _native().session_of({'ANTIGRAVITY_TRAJECTORY_ID': 'auxiliary-not-the-conversation'})
    assert _AGY in str(refused.value)
    assert _native().session_of({_CODEX: _ID, 'CODEX_SESSION_ID': 'auxiliary'}) == _ID
    assert _native().session_of({_AGY: _ID, 'ANTIGRAVITY_TRAJECTORY_ID': 'auxiliary'}) == _ID


@pytest.mark.parametrize('contents', [None, '{', '{}', '[]'])
def test_a_missing_or_corrupt_identity_catalog_never_turns_into_a_human_bypass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, contents: str | None
) -> None:
    native = _native()
    monkeypatch.setattr(native, '__file__', str(tmp_path / 'native_session.py'))
    if contents is not None:
        (tmp_path / 'native_session.json').write_text(contents, encoding='utf-8')
    with pytest.raises(ValueError, match=r'native session catalog[^\n]*\nDoor:'):
        native.session_of({})


def test_the_pr_door_records_the_codex_thread_in_its_own_existing_journal() -> None:
    opened = sessionprs.record_opened(FORGE, 7, branch='pr/native', sha='a' * 40, env={_CODEX: _ID})
    assert opened is not None, 'a successful native Codex PR must not disappear from session tracking'
    [(key, recorded)] = sessionprs.rows(_ID).items()
    assert key == f'{FORGE.identity}#7'
    assert recorded == opened
    assert (recorded.forge, recorded.number, recorded.branch, recorded.sha) == (FORGE, 7, 'pr/native', 'a' * 40)
    assert sessionprs.rows('another-native-session') == {}


def test_the_same_pr_door_does_not_invent_an_agent_for_an_ordinary_process() -> None:
    assert sessionprs.record_opened(FORGE, 7, env={}) is None


def _required_on(root: Path, branch: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / 'pyproject.toml').write_text('[tool.dev_lab.task]\nrequired = true\n', encoding='utf-8')
    return on_branch(root, branch)


def test_the_required_task_gate_applies_to_codex_too(tmp_path: Path) -> None:
    refusal = taskgate.refusal(_required_on(tmp_path / 'repo', 'main'), env={_CODEX: _ID})
    assert refusal is not None
    assert taskgate.RULE in refusal
    assert '/task open' in refusal


def test_a_push_that_only_deletes_publishes_no_work_so_the_task_gate_does_not_judge_it(tmp_path: Path) -> None:
    """A deletion publishes nothing, so no task can be asked of it.

    MEASURED in a consumer (2026-12-01): `branchprune delete` of a LANDED branch, run from integrate/main, was
    refused by `task-bound`.
    """
    root = _required_on(tmp_path / 'repo', 'main')
    zero, sha = '0' * 40, 'c' * 40
    deletion = pushed_refs([f'(delete) {zero} refs/heads/pr/done/x {sha}'])
    assert taskgate.refusal(root, env={_CODEX: _ID}, pushed=deletion) is None
    publishing = pushed_refs([f'refs/heads/main {sha} refs/heads/main {zero}'])
    assert taskgate.refusal(root, env={_CODEX: _ID}, pushed=deletion + publishing) is not None


def test_a_task_branch_admits_the_native_codex_session(tmp_path: Path) -> None:
    open_task(plant_ledger(), 'native-task')
    assert taskgate.refusal(_required_on(tmp_path / 'repo', 'pr/native-task/x'), env={_CODEX: _ID}) is None


def test_wall_records_carry_the_codex_thread_not_an_empty_claude_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(_CODEX, _ID)
    path = walls.record(tmp_path, rule='PLANTED-NATIVE-WALL', remedy=True, command='a planted command')
    [line] = path.read_text(encoding='utf-8').splitlines()
    recorded = json.loads(line)
    assert recorded['session'] == _ID
    assert 'a planted command' not in line
    assert recorded['remedy_present'] is True


def test_the_required_task_gate_applies_to_antigravity_too(tmp_path: Path) -> None:
    env = {_AGY: _ID, 'ANTIGRAVITY_TRAJECTORY_ID': 't-1'}
    open_task(plant_ledger(), 'native-task')
    refusal = taskgate.refusal(_required_on(tmp_path / 'repo', 'main'), env=env)
    assert refusal is not None
    assert taskgate.RULE in refusal
    assert '/task open' in refusal
    assert taskgate.refusal(_required_on(tmp_path / 'repo', 'pr/native-task/x'), env=env) is None


@pytest.mark.parametrize(
    ('field', 'agent'), [(_CLAUDE, 'claude'), (_CODEX, 'codex'), (_AGY, 'agy')], ids=['claude', 'codex', 'agy']
)
def test_each_agents_environment_is_its_identity_agent_colon_native_id(field: str, agent: str) -> None:
    """User design 2026-11-29: ``<agent>:<native id>``. PLANTED CONTROL: a human shell has none, never a guess."""
    assert _native().identity_of({field: _ID}) == f'{agent}:{_ID}'
    assert _native().split(f'{agent}:{_ID}') == (agent, _ID)
    assert _native().identity_of({}) == ''
    assert _native().current({_CODEX: _ID, _CLAUDE: _ID}) == '', 'a reader gets no identity for an ambiguous one'
    with pytest.raises(ValueError, match='Door:'):
        _native().identity_of({_CODEX: _ID, _CLAUDE: _ID})


@pytest.mark.parametrize('identity', ['native-session-7', 'human:native-session-7', 'claude:', 'claude:a b'])
def test_a_value_that_is_not_an_identity_is_refused_by_name(identity: str) -> None:
    with pytest.raises(ValueError, match='not a session identity') as refused:
        _native().split(identity)
    assert 'Door:' in str(refused.value)


# Two native ids whose sha256 shares its first six hex (7dd7ce): the planted collision.
_TWIN_A, _TWIN_B = 'native-109', 'native-3276'


def test_the_display_name_is_machine_agent_and_a_six_hex_suffix() -> None:
    shown = _native().display_name(f'codex:{_TWIN_A}', 'box-1')
    assert shown == 'box-1 \u00b7 codex \u00b7 7dd7ce'


def test_a_suffix_collision_extends_the_suffix_only_while_it_collides() -> None:
    """PLANTED CONTROL: a live peer that does not collide leaves the six-hex suffix as it is."""
    a, b = f'claude:{_TWIN_A}', f'codex:{_TWIN_B}'
    assert _native().display_name(a, 'm', among=[a, b]).endswith(' \u00b7 7dd7ce2')
    assert _native().display_name(b, 'm', among=[a, b]).endswith(' \u00b7 7dd7ced')
    assert _native().display_name(a, 'm', among=[a, f'claude:{_ID}']).endswith(' \u00b7 7dd7ce')


def test_the_machine_is_the_one_the_machine_file_declares_before_any_fallback() -> None:
    """PLANTED CONTROL: with no declared host, the harness's machine name answers."""
    declared = {'devhost': {'host': 'ws-declared'}}
    assert _native().machine_name({'HARNESS_MACHINE': 'h'}, live=declared) == 'ws-declared'
    assert _native().machine_name({'HARNESS_MACHINE': 'h'}, live={}) == 'h'


def test_whoami_prints_the_identity_and_its_derived_display(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """PLANTED CONTROL: a human shell is told it has no session, by name, with its door."""
    native = _native()
    monkeypatch.setattr(native.machineconfig, 'machine', lambda: {'devhost': {'host': 'box-1'}})
    assert native.main(['whoami'], env={_AGY: _TWIN_A}) == 0
    record = json.loads(capsys.readouterr().out)
    assert record == {
        'identity': f'agy:{_TWIN_A}', 'agent': 'agy', 'native': _TWIN_A, 'machine': 'box-1',
        'display': 'box-1 \u00b7 agy \u00b7 7dd7ce',
    }  # fmt: skip
    assert native.main(['whoami'], env={}) == 1
    said = capsys.readouterr().err
    assert 'no native harness session' in said
    assert 'Door:' in said


def test_the_catalog_declares_each_agent_its_keys_payload_and_the_display_rule() -> None:
    """The ONE table claude-code-config's session identity derives from (.claude/hooks/native_session.json)."""
    catalog = json.loads(Path(str(_native().__file__)).with_suffix('.json').read_text(encoding='utf-8'))
    rows = {row['agent']: row for row in catalog['harnesses']}
    assert rows['claude']['primary'] == _CLAUDE
    assert rows['codex']['primary'] == _CODEX
    assert rows['codex']['auxiliary'] == ['CODEX_SESSION_ID']
    assert rows['agy']['primary'] == _AGY
    assert rows['claude']['payload'] == ['session_id']
    assert catalog['identity'] == {'separator': ':'}
    assert catalog['display'] == {'hash': 'sha256', 'suffix_hex': 6, 'separator': ' \u00b7 '}
