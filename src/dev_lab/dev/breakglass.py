"""The one emergency bypass of ``INTEGRATION-TAKES-ONLY-FORGE-MERGES``, kept in the history it bypassed.

User ruling 2026-10-19: with ``[tool.dev_lab.integrator] pr_merges_since`` declared, the integration
branch moves only by the forge merging a pull request -- so a broken forge could never be fixed. A direct
push is admitted (:mod:`dev_lab.dev.sessionbranch`) only when EVERY new first-parent commit carries a
``Break-Glass: <reason>`` trailer with a non-empty reason. Nothing else opens it -- no env var, no config
flag -- so every use is in the history it bypassed:

* the commit-msg hook (:mod:`dev_lab.dev.mergeaudit`) refuses the trailer with an empty reason;
* every ``forge serve`` tick raises one ``integration`` ALARM while break-glass commits stand past the declared start
  (:func:`notices`), naming the newest, its reason and how many came before, on the host card ``forge queue`` prints
  -- never an issue
  (user rulings 2026-11-14 and 2026-11-19). It leaves when ``pr_merges_since`` is moved past it -- by a pull
  request, which is the follow-up the use owes. The audit of a wave is the wave ledger's
  (``forge breakglass status`` / ``ack``), once per wave.

THE REVIEW IS ADVISORY (user rulings 2026-11-11/12, both forges), so a Break-Glass push is never held on it: the
review of a head it lands runs and posts as for any PR, and is reported, never asked here.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

from dev_lab.dev.forgealarm import INTEGRATION, Alarm

if TYPE_CHECKING:
    from dev_lab.dev.lanepolicy import Policy

__all__ = ['BREAK_GLASS', 'empty_reason', 'notices', 'reason']

#: The trailer that admits a direct push to the integration branch, with its reason as the value.
BREAK_GLASS: Final = 'Break-Glass'

_TRAILER: Final = re.compile(rf'^{BREAK_GLASS}:(.*)$', re.MULTILINE)
_GIT: Final = shutil.which('git') or 'git'
_RECORD: Final = '\x1e'


def _value(message: str) -> str | None:
    found = _TRAILER.findall(message)
    return found[-1].strip() if found else None


def reason(message: str) -> str:
    """The non-empty ``Break-Glass:`` reason *message* carries (its last such trailer); ``''`` when none."""
    return _value(message) or ''


def empty_reason(message: str) -> bool:
    """Whether *message* carries a ``Break-Glass:`` trailer with no reason -- refused at commit-msg."""
    return _value(message) == ''


def notices(root: Path, policy: Policy, repo: str) -> list[Alarm]:
    """One ``integration`` alarm for the break-glass commits of ``origin/<integration>`` past ``pr_merges_since``.

    It names the newest and counts the rest, so a new one is news. One alarm per commit sounded 1095 of them on every
    tick of a repository (2026-12-31), beside which a cluster account claimed nothing.
    """
    if not policy.pr_merges_since:
        return []
    done = _door.run(
        [_GIT, '-C', str(root), 'log', '--first-parent', f'--format=%H%n%an%n%B{_RECORD}',
         f'refs/remotes/origin/{policy.integration}', f'^{policy.pr_merges_since}'],
        capture_output=True, text=True, encoding='utf-8', check=False, timeout=120,
    )  # fmt: skip
    if done.returncode != 0:
        msg = f'cannot read the history of origin/{policy.integration}: {done.stderr.strip()}'
        raise OSError(msg)
    found: list[tuple[str, str, str]] = []
    for entry in filter(str.strip, done.stdout.split(_RECORD)):
        sha, _, rest = entry.strip().partition('\n')
        author, _, message = rest.partition('\n')
        if why := reason(message):
            found.append((sha, author, why))
    if not found:
        return []
    sha, author, why = found[0]  # git log is newest first
    more = f' ({len(found) - 1} earlier)' if len(found) > 1 else ''
    body = (
        f'{sha} was pushed directly to {policy.integration} by {author}, past the forge merge flow: {why}. '
        f'Follow up with a pull request for anything beyond the emergency fix, then move '
        f'[tool.dev_lab.integrator] pr_merges_since past it to close this notice.'
    )
    subject = f'{policy.integration} took break-glass commit {sha[:12]}{more}'
    return [Alarm(INTEGRATION, repo, subject, body, about=f'break-glass {sha[:12]}')]
