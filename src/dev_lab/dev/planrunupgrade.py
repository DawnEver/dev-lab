"""PREFLIGHT REFUSES A DOOMED UPGRADE: an ``ops.upgrade`` step its host's INSTALLED upgrade cannot carry out.

MEASURED 2026-11-29: a consented ``ops.upgrade`` step failed at uv resolution -- the host's ``[ops] python`` was
Python 3.12, the target required the family Python 3.14 -- and its code was spent. An upgrade that REBUILDS its venv
on the target's Python (:mod:`dev_lab.ops.upgraderebuild`, flagged by :data:`dev_lab.ops.upgrade.REBUILDS`) carries
that mismatch; one that predates it cannot. So the question is "will THIS host's installed upgrade succeed", asked of
the host with no code: :data:`PROBE` runs on its ``[ops] python`` (no sudo, read-only) and answers the interpreter's
release and either ``rebuilds`` or the ``requires-python`` the granted commit's lock records (read with the host's
own installed ``fetch_lock``) and the source its dev-lab came from.

A mismatch on a host that cannot rebuild BLOCKS, naming the one-time bootstrap
(:func:`dev_lab.ops.upgraderebuild.bootstrap_door`). A probe that cannot answer is listed unchecked, never guessed.
"""

from __future__ import annotations

import shlex
from typing import Final

from dev_lab.dev.githooks.fitting import fits
from dev_lab.dev.planremote import Remote
from dev_lab.dev.planrunsteps import Step, last_line
from dev_lab.ops.upgraderebuild import bootstrap_door

__all__ = ['PROBE', 'REBUILDS', 'doomed']

#: What :data:`PROBE` prints on its second line when the installed upgrade rebuilds by itself.
REBUILDS: Final = 'rebuilds'

#: Runs on the host's ``[ops] python`` with the granted sha as its argument; stdlib and the INSTALLED dev-lab only.
PROBE: Final = (
    'import importlib.metadata as m, json, sys, tomllib\n'
    'from dev_lab.ops import upgrade as u\n'
    "print(*sys.version_info[:3], sep='.')\n"
    "if getattr(u, 'REBUILDS', False):\n"
    f'    print({REBUILDS!r})\n'
    'else:\n'
    "    url = json.loads(m.distribution('dev-lab').read_text('direct_url.json') or '{}').get('url', '')\n"
    "    print('requires-python:', tomllib.loads(u.fetch_lock(url, sys.argv[1])[1]).get('requires-python', ''))\n"
    '    print(url)'
)
_SPEC: Final = 'requires-python:'


def doomed(step: Step, sha: str, remote: Remote) -> tuple[str | None, str]:
    """``(blocker, unchecked)`` of an ``ops.upgrade`` step to *sha*: a blocker when the host cannot carry it out.

    *unchecked* names what the probe could not answer (the run meets it); both empty when the upgrade will run.
    """
    said, status = remote.run(shlex.join([step.python, '-c', PROBE, sha]))
    version, answer, source, *_ = [*(line.strip() for line in said.strip().splitlines()), '', '', '']
    if status or not (answer == REBUILDS or (answer.startswith(_SPEC) and source)):
        return None, f'whether its installed upgrade can reach {sha[:12]} (the probe said: {last_line(said)})'
    if answer == REBUILDS:
        return None, ''
    spec = answer.removeprefix(_SPEC).strip()
    if fits(version, spec):
        return None, ''
    door = bootstrap_door(source, sha, step.config, spec)
    return (
        f"BLOCKED -- the host's [ops] python is Python {version}, which {sha[:12]} refuses (requires-python {spec}), "
        f'and its installed dev-lab predates the upgrade that rebuilds the venv on the target Python: the code '
        f'would be spent on a failed install. Bootstrap the host once -- {door} -- then every upgrade rebuilds itself'
    ), ''
