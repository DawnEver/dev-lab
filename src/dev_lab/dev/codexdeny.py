"""The deny registry rendered for Codex: ``prefix_rule(..., decision = "forbidden")``, and its declared gaps.

MEASURED 2026-11-16: Codex carried 0 of the registry's refusing rows, so every shape the Claude Code engine
refuses ran unjudged under Codex. Codex execpolicy matches an argv PREFIX (each position one token or a list of
alternatives), so a row renders only where its refused shapes share a prefix that no near-miss and no family door
starts with -- :mod:`tests.test_dev_codexdeny` holds both directions. Every other refusing row is a GAP with its
reason, stated in the rendered file too; a hint never refuses, so it is never forbidden.

The rows' regexes stay the one source of what is refused; this table is the prefix each one admits as a Codex
rule, checked against the row's own ``refuses`` and ``permits``. ``python -m dev_lab.dev.autodoors --write``
writes the file beside the doors file (:data:`dev_lab.dev.autodoors.CODEX_RULES_REL`).
"""

from __future__ import annotations

import json
from typing import Final

from dev_lab.dev._deny_cicron_row import MODULE as _HPCACCOUNT
from dev_lab.dev._deny_cicron_row import refused_verbs
from dev_lab.dev.disclosure import details_for
from dev_lab.dev.hooks import DENY_RULES, rules_by_id
from dev_lab.dev.venvpath import CANDIDATE_RELATIVE_PATHS

__all__ = ['CODEX_DENY_REL', 'FORBIDDEN', 'GAPS', 'codex_deny_rules']

CODEX_DENY_REL: Final = '.codex/rules/family-denies.rules'

type Token = str | tuple[str, ...]
type Prefix = tuple[Token, ...]

_PYTHON: Final = ('python', 'python3', *('/'.join(parts) for parts in CANDIDATE_RELATIVE_PATHS))

#: Rule ID -> the argv prefixes Codex forbids for it.
FORBIDDEN: Final[dict[str, tuple[Prefix, ...]]] = {
    'BARE-TEST-INVOCATION': (('pytest',), (_PYTHON, '-m', 'pytest')),
    'FORGE-WRITE-VIA-CLI': (
        ('gh', ('issue', 'pr'), ('create', 'comment', 'close', 'merge', 'edit', 'reopen', 'review', 'delete')),
        ('tea', ('issues', 'pulls', 'pr'), ('create', 'close', 'edit', 'merge')),
        ('tea', 'comment'),
    ),
    'GIT-COMMIT-AMEND': (('git', 'commit', '--amend'),),
    'ARCHIVE-IS-NO-STORE': (('git', 'bundle', ('create',)),),
    'GIT-STASH': (('git', 'stash', ('push', 'pop', 'apply', 'drop', 'clear', 'save')),),
    'GIT-RESET': (('git', 'reset'),),
    'GIT-STAGE-EVERYTHING': (
        ('git', 'add', ('-A', '--all', '-u', '--update', '.')),
        ('git', 'commit', ('-a', '-am', '--all')),
    ),
    'COMMIT-HOOKS-RUN': (('git', 'commit', ('--no-verify', '-n')),),
    'ENVIRONMENT-THROUGH-DEP': (('uv', 'sync'),),
    'BOXED-CARGO': (('cargo', ('test', 'build', 'clippy', 'bench', 'run')),),
    'PUSH-FORCE': (('git', 'push', ('--force', '-f', '--force-with-lease')),),
    'PUSH-NO-VERIFY': (('git', 'push', '--no-verify'),),
    'PUSH-REMOTE-DELETE': (
        ('git', 'push', ('--prune', '--mirror', '--delete', '-d')),
        ('git', 'push', 'origin', ('--delete', '-d')),
    ),
    'RAW-PROCESS-KILL': (('taskkill',), ('Stop-Process',), ('kill', '-9')),
    'CI-CRON-NEEDS-CONSENT': ((_PYTHON, '-m', _HPCACCOUNT, refused_verbs()),),
    'BARE-INTERPRETER': (
        ('uv', 'run', ('python', 'python3', '-m')),
        ('uv', 'run', '--no-sync', ('python', 'python3')),
        ('uvx', 'python'),
    ),
}

_TARGET = 'judged on the path it writes or removes, not on the command word'
_HOST = 'judged on the host an ssh/scp/rsync argument names'

#: Rule ID -> why no argv prefix can carry it. Codex runs these shapes unjudged; the gap is declared, not silent.
GAPS: Final[dict[str, str]] = {
    'TREE-HAS-A-LIVE-RUN': 'binds only while a run is live; the process table decides, not a prefix',
    'FAMILY-REPO-IS-CHECKED-OUT': "judged on the clone url against the machine file's [repos]; a prefix reads neither",
    'MACHINE-FILE-IS-RENDERED': 'judged on where a write lands (anywhere on the line); a prefix sees only argv[0]',
    'HOOKS-ARE-WIRED': 'judged on whether the tree the verb runs in has live hook shims; a prefix reads no tree',
    'MAIN-CHECKOUT-STAYS-ON-INTEGRATION': (
        'judged on whether the tree is a main checkout on its integration branch; a prefix reads no tree'
    ),
    'BACKGROUND-SHELL-IS-BOUNDED': 'a property of a background call, which Codex execpolicy does not see',
    'SLEEP-POLL': 'judged on a sleep and a forge read anywhere on one line; a prefix sees only argv[0]',
    'TRACKED-CITES-NO-EPHEMERAL': 'judged on what the journal line cites against the repo; a prefix reads neither',
    'SUBAGENT-NO-PUSH': 'scoped to subagents; Codex execpolicy has no agent scope',
    'MAIN-ONLY-DOOR': 'scoped to subagents; Codex execpolicy has no agent scope',
    'HEAVY-IS-THE-MAIN-SESSIONS': 'scoped to subagents; Codex execpolicy has no agent scope',
    'CONSENT-CODE-FROM-THE-USER': _TARGET,
    'TASK-AUTHORITY-FROM-THE-HARNESS': _TARGET,
    'USER-FROZEN-FILES': _TARGET,
    'REPORTS-LIVE-IN-MEMORY': _TARGET,
    'OUTPUT-HOLDS-NO-CODE': _TARGET,
    'WRITES-STAY-IN-THE-TREE': _TARGET,
    'RECORDS-NEVER-LAND-IN-SCRATCH': _TARGET,
    'LEDGER-WRITES-THROUGH-ITS-DOOR': _TARGET,
    'NO-BACKUP-COPIES': _TARGET,
    'RECURSIVE-DELETE': _TARGET,
    'WORKTREES-STAY-INSIDE': _TARGET,
    'WORKTREE-NAMES-ITS-TASK': 'judged on the name of the directory it makes, not on the command word',
    'SESSION-WORKTREE-CAP': 'binds only past the live session cap or on a tree another live session marked',
    'FORGE-WRITE-VIA-GH-API': 'a write is a method flag anywhere in the argv; reads share every prefix',
    'FORGE-WRITE-VIA-HTTP': 'a write is a method and a forge URL anywhere in the argv',
    'STATUS-VIA-DOORS': 'the forbidden status contexts are an argument value, not a prefix',
    'HPC-THROUGH-THE-DOOR': _HOST,
    'REMOTE-WRITE-THROUGH-A-DOOR': _HOST,
    'PYTHON-STDIN': 'the `-` follows any flags at any interpreter path, and a heredoc is shell syntax, not argv',
}


def _token(token: Token) -> str:
    return json.dumps(list(token)) if isinstance(token, tuple) else json.dumps(token)


def codex_deny_rules() -> str:
    """The Codex execpolicy file: one ``forbidden`` rule per prefix of :data:`FORBIDDEN`, then :data:`GAPS`."""
    rows = rules_by_id(DENY_RULES)
    blocks = [
        '# GENERATED by `python -m dev_lab.dev.autodoors --write` (dev_lab.dev.codexdeny). Do not edit.',
        '# The family deny registry as Codex prefix rules; the doors are family-doors.rules.',
    ]
    for rule_id, prefixes in FORBIDDEN.items():
        rule = rows[rule_id]
        why = f'{rule_id}: {rule.hazard} {details_for(rule_id)}'
        blocks.extend(
            f'prefix_rule(\n    pattern = [{", ".join(_token(token) for token in prefix)}],\n'
            f'    decision = "forbidden",\n    justification = {json.dumps(why)},\n)'
            for prefix in prefixes
        )
    blocks.append('# Not expressible as a prefix, so unjudged under Codex:\n' + '\n'.join(
        f'# {rule_id}: {reason}' for rule_id, reason in GAPS.items()
    ))  # fmt: skip
    return '\n\n'.join(blocks) + '\n'
