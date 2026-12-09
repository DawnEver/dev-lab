"""NO-BACKUP-COPIES refuses a copy landing under output/ or scratch/, never a name that merely contains the word."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from dev_lab.dev import agenthooks
from dev_lab.dev._deny_nobackup_row import NO_BACKUP_COPIES
from dev_lab.dev.hook_adoption import HookAdoption, render

PATTERN = re.compile(str(NO_BACKUP_COPIES['pattern']))
WORD = 'scr' + 'atch'


@pytest.mark.parametrize(
    'command',
    [
        f'git worktree add .claude/worktrees/{WORD}-discard-names-its-cause origin/pr/toolchain/{WORD}-discard-x',
        f'git -C C:/r/dev-lab worktree add .claude/worktrees/{WORD}-discard -B pr/toolchain/{WORD}-discard origin/x',
        f'git worktree add .claude/worktrees/fix-x -b pr/toolchain/{WORD}-clear-door',
        'git worktree add .claude/worktrees/output-format-fix -b pr/toolchain/output-format-fix',
    ],
)
def test_a_name_holding_the_word_is_no_backup_destination(command: str) -> None:
    assert not PATTERN.search(command)


@pytest.mark.parametrize(
    'command',
    [
        f'git worktree add {WORD}/base_tree HEAD',
        f'git -C ../repo worktree add D:/repo/{WORD}/lane main',
        'git worktree add output/logs/26/11/23/bisect HEAD~3',
    ],
)
def test_a_tree_landing_under_the_root_is_still_refused(command: str) -> None:
    assert PATTERN.search(command)


@pytest.fixture(scope='module')
def rules(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The row alone, rendered as a repo ships it: no earlier row's refusal masks its verdict."""
    path = tmp_path_factory.mktemp('rules') / 'deny-rules.json'
    shipped = json.loads(render(HookAdoption(app_name='suite', remedies={})))
    path.write_text(json.dumps([row for row in shipped if row['name'] == NO_BACKUP_COPIES['id']]), encoding='utf-8')
    return path


def _refused_by_the_row(command: str, rules: Path) -> bool:
    reason = agenthooks.decide(command, rules)
    return reason is not None and 'NO-BACKUP-COPIES' in reason


@pytest.mark.parametrize(
    'command',
    [
        (
            'git -C C:/r/dev-lab worktree add .claude/worktrees/discard-names-its-cause '
            f'-B pr/toolchain/{WORD}-discard-names-its-cause origin/pr/toolchain/{WORD}-discard-names-its-cause'
        ),
        f"printf 'git worktree add into {WORD}/ or output/ is refused\\n' | gh issue create --body-file -",
        f"gh issue create --body-file - <<'BODY'\nThe row: git worktree add under {WORD}/x or output/y.\nBODY",
        f"python -m dev_lab.dev.forge issue create --body-file - <<'BODY'\ngit worktree add under {WORD}/x\nBODY",
        f'gh issue create --title t --body "git worktree add never lands under {WORD}/x"',
        f"echo 'git clone . {WORD}/base' | python -m dev_lab.dev.forge issue comment 9 --body-file -",
    ],
)
def test_the_real_engine_judges_only_the_destination(command: str, rules: Path) -> None:
    """A branch name or a piped body's prose is no destination: the REAL engine lets it through."""
    assert not _refused_by_the_row(command, rules), command


@pytest.mark.parametrize('command', [str(c) for c in NO_BACKUP_COPIES['refuses']])  # type: ignore[union-attr]
def test_the_real_engine_still_refuses_a_real_destination(command: str, rules: Path) -> None:
    assert _refused_by_the_row(command, rules), command
