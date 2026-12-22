"""THE TRUNK FALLING BEHIND INTEGRATION IS AN ALARM (user ruling D130): a promotion nobody makes reaches a human.

The trunk moves ONLY by fast-forward through ``integrate promote`` (TRUNK-MOVES-BY-FAST-FORWARD), so when no
integration commit stands full PASS the trunk silently stays behind while integration keeps moving. Each poller
tick (:func:`dev_lab.dev.forgeservesteps.repo_wide`) reads ``origin/<trunk>..origin/<integration>``: more than the
repo's ``[tool.dev_lab.integrator] trunk_behind_max`` commits (default 50), or an oldest unpromoted commit older
than ``trunk_behind_age`` (default ``48 h``), raises an ``integration`` alarm keyed ``trunk behind``. Its body is
what :func:`dev_lab.dev.integrate.decide` says of integration's tip, that one commit alone (deciding every commit
above the trunk held a verification account's tick for its whole sweep, 2026-12-22) -- the parts that do not stand
PASS and the emergency door -- so the alarm names what is missing, never a second judgment. It refuses nothing: a
lane opens and merges as before (a user ruling forbids limits on opening work).
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev.forgealarm import INTEGRATION, Alarm
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgenotice import duration
from dev_lab.dev.forgework import Client
from dev_lab.dev.integrate import IntegrateRefused, Promotion, decide
from dev_lab.dev.lanepolicy import Policy, load_policy

GIT: Final = shutil.which('git') or 'git'

__all__ = ['ABOUT', 'alarm_of', 'behind', 'step']

#: What the alarm is keyed by, so it repeats on its own beside the integration rows.
ABOUT = 'trunk behind'

type Decide = Callable[[Path, Client, Policy, str], Promotion]


def _git(root: Path, *args: str) -> str:
    done = _door.run(
        [GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', check=False, timeout=300
    )
    return done.stdout.strip() if done.returncode == 0 else ''


def behind(root: Path, policy: Policy, now: datetime) -> tuple[int, float]:
    """``(commits, seconds)``: how far ``origin/<integration>`` is ahead of ``origin/<trunk>`` in *root*.

    *seconds* is the age of its oldest unpromoted commit.
    """
    span = f'origin/{policy.trunk}..origin/{policy.integration}'
    stamps = [int(s) for s in _git(root, 'log', '--format=%ct', span).split() if s.isdigit()]
    if not stamps:
        return 0, 0.0
    return len(stamps), max(0.0, now.timestamp() - min(stamps))


def alarm_of(
    root: Path, client: Client, policy: Policy, repo: str, *, now: datetime, judge: Decide = decide
) -> Alarm | None:
    """The alarm when the trunk is past either bound of *policy*, naming what the promotion still lacks; else None."""
    commits, seconds = behind(root, policy, now)
    age = duration('trunk_behind_age', policy.trunk_behind_age)
    why = [f'{commits} commits (bound {policy.trunk_behind_max})'] if commits > policy.trunk_behind_max else []
    old = commits > 0 and seconds > age.total_seconds()
    why += [f'oldest unpromoted {seconds / 3600:.0f} h old (bound {policy.trunk_behind_age})'] if old else []
    if not why:
        return None
    try:
        found = judge(root, client, policy, f'origin/{policy.integration}')
        reasons = [f'{found.action} {found.sha[:12]}', *found.reasons]
    except (IntegrateRefused, ForgeCallFailed, subprocess.SubprocessError, OSError, LookupError) as failed:
        reasons = [f'integrate promote could not decide: {failed}']
    subject = f'{policy.trunk} is behind {policy.integration}: {"; ".join(why)}'
    body = '\n'.join([*reasons, 'python -m dev_lab.dev.integrate promote --newest origin/' + policy.integration])
    return Alarm(INTEGRATION, repo, subject, body, about=ABOUT)


def step(
    root: Path, repo: str, client: Client, *, say: Callable[[str], None], alarm: Callable[[Alarm], object],
    now: datetime,
) -> None:  # fmt: skip
    """The serve step: :func:`alarm_of` on *root*'s declared policy; a failure to read is said, never raised."""
    try:
        policy = load_policy(root)
        found = alarm_of(root, client, policy, repo, now=now)
    except (OSError, ValueError) as failed:
        say(f'[serve] the trunk-behind check did not run: {failed}')
        return
    if found is not None:
        alarm(found)


__provenance__ = ('original',)
