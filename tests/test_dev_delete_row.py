r"""RECURSIVE-DELETE: a raw recursive delete is REFUSED through the REAL engine, and its near-misses are not.

INCIDENT 2026-10-27: an agent hand-built a delete list from ``git worktree list`` and ran
``Remove-Item -LiteralPath "\\\\?\\<path>" -Recurse -Force`` over it; one entry was a MAIN checkout,
deleted with its ``.git``, unpushed work and ``output/``, past the recycle bin. The door that decides
deletability (``branchset --apply`` -> ``reclaim``, which refuses a main checkout) existed and was
bypassed because no row refused the raw verb. Both shells are judged: the engine reads Bash and PowerShell.
"""

from __future__ import annotations

import importlib
import inspect
import re
from pathlib import Path

import pytest

from dev_lab.dev import agenthooks, disclosure
from dev_lab.dev.hook_adoption import HookAdoption, render
from dev_lab.dev.hooks import DENY_RULES, rules_by_id


@pytest.fixture(scope='module')
def rules(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The registry rendered exactly as a repo ships it."""
    path = tmp_path_factory.mktemp('rules') / 'deny-rules.json'
    path.write_text(render(HookAdoption(app_name='suite', remedies={})), encoding='utf-8')
    return path


@pytest.mark.parametrize(
    'command',
    [
        'rm -rf .claude/worktrees/lane',
        'rm -fr ../consumer-a',
        'rm -r src',
        'rm -R build',
        'rm --recursive --force C:/work/repo',
        'rm -v -r -f "C:/work/my repo"',
        'cd .. && rm -rf consumer-a',
        'Remove-Item -LiteralPath "\\\\?\\C:\\work\\consumer-a" -Recurse -Force',
        'Remove-Item C:\\work\\repo -Recurse',
        'remove-item -recurse -force C:\\work\\repo',
        'Remove-Item -Path C:\\work\\repo -r',
        'Remove-Item -Rec -Force $tree',
        'rm -Recurse -Force C:\\work\\repo',
        'rmdir /s /q C:\\work\\repo',
        'rd /S C:\\work\\repo',
        'cmd /c rmdir /s /q C:\\work\\repo',
        'cmd.exe /c "rd /s /q C:\\work\\repo"',
        'git worktree remove .claude/worktrees/lane',
        'git worktree remove --force C:/work/consumer-a',
        'git -C C:/work/repo worktree remove --force x',
        'git clean -fdx',
        'git clean -fd',
        'git clean -x -f',
        'python -c "import shutil; shutil.rmtree(\'C:/work/repo\')"',
        'python -c "import shutil;shutil.rmtree(r\'C:\\work\\repo\', ignore_errors=True)"',
        'rm -rf /tmp/../home/me/repo',
        'xargs rm -rf',
        'git worktree list --porcelain | xargs rm -r',
        'find . -name lane | xargs rm -rf',
        'Get-Content list.txt | Remove-Item -Recurse -Force',
        'Get-ChildItem C:/work | Remove-Item -Recurse',
        'rm -rf',
        'rm -rf "/tmp/a b/../../home/me/repo"',
        'rm -rf "/tmp/x y"',
        'rm -rf /tmp/x/..',
        'rm -rf /tmp/probe C:/work/repo',
        'git clean -fX',
        'git clean -f --directory',
        'git clean -fd; git log -n 1',
        'git clean -fd && echo --dry-run',
        'git clean -df',
        'git clean -xf',
        'git clean -fdq',
        'git clean -Xf',
    ],
)
def test_a_recursive_delete_is_refused_with_its_doors(rules: Path, command: str) -> None:
    """REFUSAL-NAMES-THE-REMEDY: the branchset door, and asking the user for anything else."""
    reason = agenthooks.decide(command, rules)
    assert reason is not None, f'not refused: {command!r}'
    assert 'RECURSIVE-DELETE' in reason, reason
    assert 'dev_lab.dev.branchset --apply' in reason
    assert 'ask the user' in reason


@pytest.mark.parametrize(
    'command',
    [
        'rm -rf /tmp/probe',
        'rm -rf "$TEMP/probe"',
        'rm -rf $TMPDIR/probe-1',
        'rmdir /s /q %TEMP%\\probe',
        'Remove-Item -Recurse -Force $env:TEMP\\probe',
        'Remove-Item -LiteralPath "D:\\profiles\\me\\AppData\\Local\\Temp\\probe" -Recurse -Force',
        'rm -rf output/logs/26/10/27',
        'Remove-Item -Recurse output\\cache',
        'rm -rf C:/work/repo/output/logs/26',
        'rm notes.txt',
        'rm -f build.log',
        'Remove-Item -Force file.txt',
        'rmdir empty-dir',
        'rd empty-dir',
        'git worktree list --porcelain',
        'git clean -n',
        'git clean -and',
        'git clean -fdx --dry-run',
        'rm -rf /tmp/a /tmp/b',
        'git clean -f',
        'git commit -m "refuse rm -rf and Remove-Item -Recurse"',
        'grep -n "shutil.rmtree" src/a.py',
    ],
)
def test_a_scratch_target_or_a_non_recursive_delete_is_permitted(rules: Path, command: str) -> None:
    """System temp and `output/` are regenerable scratch; a single file or an empty dir is not a tree."""
    reason = agenthooks.decide(command, rules)
    assert reason is None or 'RECURSIVE-DELETE' not in reason, f'{command!r}: {reason}'


def test_the_refusal_is_progressive_and_universal() -> None:
    """INJECTED-TEXT-IS-PROGRESSIVE, and it needs nothing from a repo: it ships everywhere."""
    rule = rules_by_id(DENY_RULES)['RECURSIVE-DELETE']
    root = Path(__file__).resolve().parents[1]
    assert 'recursive-delete' in disclosure.anchors((root / disclosure.REFUSALS_DOC).read_text(encoding='utf-8'))
    assert rule.needs is None
    assert rule.rendered().get('severity', 'deny') != 'hint'


def test_the_refusal_names_the_scratch_door_and_what_follows_an_approval() -> None:
    """A scratch/ pile has a door; anything else needs the user, and the row says who acts once they approve."""
    rule = rules_by_id(DENY_RULES)['RECURSIVE-DELETE']
    section = (Path(__file__).resolve().parents[1] / disclosure.REFUSALS_DOC).read_text(encoding='utf-8')
    section = section.split('\n## RECURSIVE-DELETE\n', 1)[1].split('\n## ', 1)[0]
    for text in (rule.remedy, section):
        assert 'dev_lab.dev.scratch clear' in text
        assert 'approv' in text


def test_an_unlanded_lane_names_the_discard_door_never_a_move_under_output() -> None:
    """User ruling 2026-11-13: an approved unlanded lane's door is ``branchset --discard``, never output/.

    WORKTREES-STAY-INSIDE refuses moving a worktree under output/, so the move-under-output exit names that exclusion.
    """
    rule = rules_by_id(DENY_RULES)['RECURSIVE-DELETE']
    section = (Path(__file__).resolve().parents[1] / disclosure.REFUSALS_DOC).read_text(encoding='utf-8')
    section = section.split('\n## RECURSIVE-DELETE\n', 1)[1].split('\n## ', 1)[0]
    for text in (rule.remedy, section):
        assert 'dev_lab.dev.branchset --discard <branch> --approved' in text
        assert 'never a worktree' in text


def test_an_approved_delete_is_staged_in_scratch_never_under_output() -> None:
    """D104: output/ holds no code or checkout (OUTPUT-HOLDS-NO-CODE), so the approved-delete exit is scratch clear."""
    rule = rules_by_id(DENY_RULES)['RECURSIVE-DELETE']
    section = (Path(__file__).resolve().parents[1] / disclosure.REFUSALS_DOC).read_text(encoding='utf-8')
    section = section.split('\n## RECURSIVE-DELETE\n', 1)[1].split('\n## ', 1)[0]
    for text in (rule.remedy, section):
        assert 'scratch clear <NAME> --yes' in text
        assert 'moves the approved path under `output/`' not in text


def test_an_archived_tree_branch_or_detached_names_the_remove_door() -> None:
    """Wall 2026-11-17: ``--discard`` takes a BRANCH, so a detached tree had no door; ``worktrees --remove`` is it."""
    rule = rules_by_id(DENY_RULES)['RECURSIVE-DELETE']
    section = (Path(__file__).resolve().parents[1] / disclosure.REFUSALS_DOC).read_text(encoding='utf-8')
    section = section.split('\n## RECURSIVE-DELETE\n', 1)[1].split('\n## ', 1)[0]
    for text in (rule.remedy, section):
        assert 'dev_lab.dev.worktrees --remove <name>' in text
        assert 'detached' in text


def test_a_whole_redundant_clone_names_the_clone_door() -> None:
    """Wall 2026-11-19: a whole redundant clone outside the checkout had no exit; ``cloneremove`` is it."""
    rule = rules_by_id(DENY_RULES)['RECURSIVE-DELETE']
    section = (Path(__file__).resolve().parents[1] / disclosure.REFUSALS_DOC).read_text(encoding='utf-8')
    section = section.split('\n## RECURSIVE-DELETE\n', 1)[1].split('\n## ', 1)[0]
    for text in (rule.remedy, section):
        assert 'dev_lab.dev.cloneremove <path> --approved' in text


@pytest.mark.parametrize(
    'command', ['rm -rf src/optimi_lab.egg-info', 'Remove-Item -Recurse -Force src\\pkg.egg-info\\']
)
def test_an_egg_info_build_artifact_is_permitted(rules: Path, command: str) -> None:
    """Issue #995: a bootstrap's `<pkg>.egg-info` is a regenerable build artifact."""
    reason = agenthooks.decide(command, rules)
    assert reason is None or 'RECURSIVE-DELETE' not in reason, f'{command!r}: {reason}'


@pytest.mark.parametrize(
    'command',
    ['rm -rf src', 'rm -rf src/egg-info-notes', 'rm -rf src/pkg.egg-info/../..', 'rm -rf src/pkg.egg-info src'],
)
def test_a_non_artifact_is_refused(rules: Path, command: str) -> None:
    """PLANTED CONTROL: the egg-info permission opens nothing else (the doc, not the remedy, names it: #1020)."""
    reason = agenthooks.decide(command, rules)
    assert reason is not None, f'not refused: {command!r}'
    assert 'RECURSIVE-DELETE' in reason


def test_the_egg_info_permission_is_named_in_the_doc_not_the_remedy() -> None:
    """An egg-info delete is never refused, so it is no door a refusal names; the doc says it is permitted."""
    rule = rules_by_id(DENY_RULES)['RECURSIVE-DELETE']
    section = (Path(__file__).resolve().parents[1] / disclosure.REFUSALS_DOC).read_text(encoding='utf-8')
    section = section.split('\n## RECURSIVE-DELETE\n', 1)[1].split('\n## ', 1)[0]
    assert '.egg-info' in section
    assert '.egg-info' not in str(rule.remedy)


def _dead_doors(remedy: str) -> list[str]:
    """Every ``dev_lab.dev.<module> <word>...`` the remedy names whose module or flag/subcommand does not exist."""
    dead = []
    for module, words in re.findall(r'dev_lab\.dev\.(\w+)((?:\s+(?:--)?[a-z][\w-]*)*)', remedy):
        try:
            source = inspect.getsource(importlib.import_module(f'dev_lab.dev.{module}'))
        except ImportError:
            dead.append(module)
            continue
        dead += [f'{module} {word}' for word in words.split() if word not in source]
    return dead


def test_every_door_the_remedy_names_is_real() -> None:
    """O46: a wall naming a door that does not exist teaches nothing; each module and flag it names must resolve."""
    remedy = str(rules_by_id(DENY_RULES)['RECURSIVE-DELETE'].remedy)
    assert _dead_doors(remedy) == []
    # Planted control: a missing flag and a missing module are both caught.
    assert _dead_doors('dev_lab.dev.worktrees --no-such-flag; dev_lab.dev.no_such_module --x') == [
        'worktrees --no-such-flag',
        'no_such_module',
    ]


def test_one_unused_tree_has_a_narrow_door_whatever_its_head() -> None:
    """O26: ``git worktree remove`` is refused, so the remedy names the single-tree door for a tree on a branch too."""
    rule = rules_by_id(DENY_RULES)['RECURSIVE-DELETE']
    assert 'one tree, on a branch or detached: dev_lab.dev.worktrees --remove <name>' in rule.remedy
