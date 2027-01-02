"""EACH LANDING DOOR STAMPS (D220): the merge decision, the integration tick and both break-glass landings stamp."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import _ir_fixture_repo
import lab_commons.launch as _door
import pytest

from dev_lab.dev import forgeintegration, forgemergeready, stampedland
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgemergeready import NotMerged
from dev_lab.dev.forgework import PullRequest
from dev_lab.dev.netverb import Report
from dev_lab.ops import breakglassforge
from dev_lab.ops.breakglassforge import ClientForge, merge_at

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

GIT = shutil.which('git') or 'git'
BRANCH = 'integrate/main'
STAMPED = 'landed as abc with IR-Schema-Version: 0.2.0 (MAJOR)'
DECLARED = '[tool.dev_lab.ir_schema]\nversion_file = "ir/VERSION"\n'


def _git(root: Path, *args: str) -> str:
    done = _door.run([GIT, '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@t', *args], check=True,
                     capture_output=True, text=True, encoding='utf-8', timeout=60)  # fmt: skip
    return done.stdout.strip()


def _pull() -> PullRequest:
    return cast('PullRequest', SimpleNamespace(number=7, head='pr/t/integration', base=BRANCH, head_sha='b' * 40))


class _Fake:
    token = str(7)

    def pr_view(self, _number: int) -> SimpleNamespace:
        return SimpleNamespace(merged=False, labels=())


def _client() -> Client:
    return cast('Client', _Fake())


def test_the_merge_decision_lands_a_due_stamp_itself_and_never_asks_the_forge_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / 'pyproject.toml').write_text(DECLARED, encoding='utf-8')
    asked: list[dict[str, object]] = []
    monkeypatch.setattr(forgemergeready, 'land_pull', lambda *_a, **k: asked.append(k) or STAMPED)
    monkeypatch.setattr(forgemergeready, 'merge', lambda *_a, **_k: pytest.fail('the forge merge API was asked'))
    monkeypatch.setattr(
        forgemergeready, 'declared_branchset', lambda _r: SimpleNamespace(is_ephemeral=lambda _b: False)
    )
    monkeypatch.setattr(forgemergeready, '_cleaned', lambda *_a: 'folds: none')
    said = forgemergeready.land(tmp_path, _client(), _pull(), 'Merge', 'ready')
    assert said == f'ready; merged, {STAMPED}; folds: none'
    assert asked == [{'head': 'b' * 40, 'base': BRANCH, 'message': 'Merge'}]


def test_the_merge_decision_leaves_a_repo_with_no_version_file_to_the_forge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / 'pyproject.toml').write_text('[project]\nname = "x"\n', encoding='utf-8')
    monkeypatch.setattr(forgemergeready, 'land_pull', lambda *_a, **_k: pytest.fail('nothing to stamp here'))
    assert forgemergeready._stamped(tmp_path, _client(), _pull(), 'Merge') == ''


def test_a_stamp_the_forge_refuses_leaves_the_pr_open_naming_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / 'pyproject.toml').write_text(DECLARED, encoding='utf-8')

    def refused(*_a: object, **_k: object) -> str:
        msg = 'integrate/main did not take the merge of bbbbbbbbbbbb: git said: protected branch'
        raise OSError(msg)

    monkeypatch.setattr(forgemergeready, 'land_pull', refused)
    with pytest.raises(NotMerged, match=r'NOT merged -- its IR version stamp could not land: .*protected branch'):
        forgemergeready._stamped(tmp_path, _client(), _pull(), 'Merge')


def test_the_integration_tick_lands_through_the_one_stamped_landing(monkeypatch: pytest.MonkeyPatch) -> None:
    landed: list[tuple[str, str, str]] = []
    viewed = PullRequest(7, 't', 'open', '', '', 'a', 'pr/t/integration', BRANCH, head_sha='c' * 40)
    child = forgeintegration.Child('pr/t/integration', 'b' * 40, cast('Client', SimpleNamespace(
        backend=forgeintegration.GITEA, pr_view=lambda _n: viewed)), pr=7)  # fmt: skip
    found = SimpleNamespace(ready=True, unreviewed='', message='Merge', missing=())
    monkeypatch.setattr(forgeintegration, 'judged', lambda *_a, **_k: found)
    monkeypatch.setattr(forgeintegration, 'review_turn', lambda *_a: '')
    monkeypatch.setattr(forgeintegration, 'roles_at', lambda _r: SimpleNamespace(kind=lambda _m: 'forge'))
    monkeypatch.setattr(forgeintegration, 'land', lambda _r, _c, p, m, s: landed.append((p.head_sha, m, s)) or STAMPED)
    policy = cast('forgeintegration.Policy', SimpleNamespace(pr_merges_since='2026-01-01', integration=BRANCH))
    said = forgeintegration.settle(Path(), child, policy, forgeintegration.Feedback('t', 'pending', 's'))
    assert landed == [('b' * 40, 'Merge', f'landed into `{BRANCH}`')]  # the judged head, never the re-read one
    assert STAMPED in said.text


def test_break_glass_whole_head_landing_stamps_when_due(monkeypatch: pytest.MonkeyPatch) -> None:
    door = ClientForge('https://forge.example/o/r.git', str(7))
    monkeypatch.setattr(breakglassforge.Client, 'pr_view', lambda _self, _n: _pull())
    monkeypatch.setattr(breakglassforge, 'manifest_at', lambda *_a: DECLARED)
    monkeypatch.setattr(breakglassforge, 'merge_branchset', lambda *_a: SimpleNamespace(is_ephemeral=lambda _b: False))
    monkeypatch.setattr(breakglassforge, 'land_pull', lambda *_a, **_k: STAMPED)
    monkeypatch.setattr(breakglassforge, 'merge', lambda *_a, **_k: pytest.fail('the forge merge API was asked'))
    assert door.merge(7, head='b' * 40, message='Merge') == STAMPED


@pytest.mark.parametrize(('schema', 'version'), [(True, '0.1.1'), (False, '0.1.0')], ids=['schema', 'no-schema'])
def test_break_glass_at_landing_stamps_a_schema_change_and_only_that(
    tmp_path: Path, *, schema: bool, version: str
) -> None:
    root = _ir_fixture_repo.build(tmp_path / 'repo')
    (root / 'ir' / 'VERSION').write_text('0.1.0\n', encoding='utf-8', newline='\n')
    _git(root, 'init', '-q', '-b', BRANCH)
    _git(root, 'add', '-A')
    _git(root, 'commit', '-q', '-m', 'base')
    widgets = root / 'ir' / 'widgets.toml'
    if schema:
        polished = widgets.read_text(encoding='utf-8').replace('"anodized"]', '"anodized", "polished"]')
        widgets.write_text(polished, encoding='utf-8')
    else:
        (root / 'notes.txt').write_text('not IR\n', encoding='utf-8')
        _git(root, 'add', 'notes.txt')
    _git(root, 'commit', '-qam', 'landed')
    sha = _git(root, 'rev-parse', 'HEAD')
    origin = tmp_path / 'origin.git'
    _door.run([GIT, 'init', '-q', '--bare', str(origin)], check=True, capture_output=True, timeout=60)
    _git(root, 'push', '-q', str(origin), f'{sha}~1:refs/heads/{BRANCH}', f'{sha}:refs/pull/7/head')
    tip = merge_at(str(origin), '', 7, sha=sha, integration=BRANCH, message='Merge #7\n\nLanded: ' + sha)
    assert _git(origin, 'rev-parse', BRANCH) == tip
    assert _git(origin, 'show', f'{tip}:ir/VERSION') == version
    assert ('IR-Schema-Version: 0.1.1 (MINOR)' in _git(origin, 'log', '-1', '--format=%B', tip)) is schema


@pytest.mark.parametrize(('allowed', 'closed'), [(True, False), (False, True)])
def test_a_pushed_landing_the_forge_will_not_mark_merged_closes_its_request(
    monkeypatch: pytest.MonkeyPatch, *, allowed: bool, closed: bool
) -> None:
    """2027-01-02: a batch was on the trunk, its page stood open and the comment said NOT merged."""
    said: list[str] = []

    def call(_verb: str, _path: str, _body: object) -> None:
        if not allowed:
            raise ForgeCallFailed(Report(('POST', 'merge'), (), 1))

    client = SimpleNamespace(call=call, repo='/r', pr_view=lambda _number: SimpleNamespace(state='open'))
    monkeypatch.setattr(stampedland, 'pr_close', lambda _client, number, why: said.append(f'{number} {why}'))
    stampedland._record_merged(cast('Any', client), 7, 'c' * 40, 'integrate/main')
    assert [line.startswith(f'7 landed on integrate/main as {"c" * 40}') for line in said] == [True] * closed
