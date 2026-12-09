"""NO-BACKUP-COPIES refuses a copy landing under output/ or scratch/, never a name that merely contains the word."""

from __future__ import annotations

import re

import pytest

from dev_lab.dev._deny_nobackup_row import NO_BACKUP_COPIES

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
