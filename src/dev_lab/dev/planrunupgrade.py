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

THE SUBJECT IS DERIVED ON THE WORKSTATION (2026-12-10: an upgrade step on a host that is not the consent issuer could
never preflight green -- that host admits no login before the code and the issuer reads only its own host). A step
naming its host's ``config_host`` has its subject derived here, as an ``ops.config`` one is
(:func:`declared_subject`): the ``[ops.upgrade]`` source and ref its reviewed ``hosts/<name>.toml`` declares, then
that ref's tip read with ``git ls-remote`` through the network door (:func:`ref_tip`). The host still refuses at run
a sha that is not its live declaration's tip (:func:`dev_lab.ops.upgrade.planned`).
"""

from __future__ import annotations

import re
import shlex
import tomllib
from collections.abc import Callable
from typing import Final, cast

from dev_lab.dev.githooks.fitting import fits
from dev_lab.dev.harness import child_env
from dev_lab.dev.lanepolicy import FAMILY_INTEGRATION
from dev_lab.dev.netverb import run_network_verb
from dev_lab.dev.planremote import Remote
from dev_lab.dev.planrunsteps import Step, last_line
from dev_lab.ops.configdoor import SourceReader
from dev_lab.ops.upgrade import ACTION
from dev_lab.ops.upgraderebuild import bootstrap_door

__all__ = ['PROBE', 'REBUILDS', 'TipReader', 'carried', 'declared_subject', 'doomed', 'ref_tip']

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


#: ``(source url, ref)`` -> the commit *ref* names in *source* now, read here.
type TipReader = Callable[[str, str], str]

_TIP: Final = re.compile(r'^(?P<sha>[0-9a-f]{40})\t(?P<name>\S+)$', re.MULTILINE)


def ref_tip(source: str, ref: str) -> str:
    """The commit *ref* names in *source*: ``git ls-remote`` through the network door, no clone and no prompt.

    Raises:
        ValueError: the source cannot be read or names no such ref (the message names which).

    """
    report = run_network_verb(['git', 'ls-remote', source, ref], env=child_env({'GCM_INTERACTIVE': 'never'}))
    if not report.ok:
        msg = f'{source} cannot be read for {ref}: {report.remedy}'
        raise ValueError(msg)
    names = {found['name']: found['sha'] for found in _TIP.finditer(report.attempts[-1].output)}
    for name in (ref, f'refs/heads/{ref}', f'refs/tags/{ref}'):
        if name in names:
            return names[name]
    msg = f'{source} names no ref {ref} (git ls-remote listed {sorted(names) or "nothing"})'
    raise ValueError(msg)


def declared_subject(path: str, read: SourceReader, source: str, tip: TipReader, ref: str = 'main') -> str:
    """The ``ops.upgrade`` subject of the host whose reviewed file is *path*: its ``[ops.upgrade]`` ref's tip.

    Raises:
        ValueError: the file is not TOML or declares no ``[ops.upgrade] source``, or the tip cannot be read.

    """
    try:
        table = tomllib.loads(read(source, path, ref)).get('ops', {}).get('upgrade')
    except tomllib.TOMLDecodeError as bad:
        msg = f'{path}@{ref} is not TOML: {bad}'
        raise ValueError(msg) from bad
    declared = cast('dict[str, object]', table) if isinstance(table, dict) else {}
    if not declared.get('source'):
        msg = f"{path}@{ref} of {source} declares no [ops.upgrade] source: its subject is the host's to derive"
        raise ValueError(msg)
    return tip(str(declared['source']), str(declared.get('ref', FAMILY_INTEGRATION)))


def carried(action: str, step: Step, granted: str, remote: Remote) -> tuple[str, bool, str]:
    """``(verdict, blocked, unchecked)``: green, unless *action* is an upgrade its host cannot carry out."""
    if action != ACTION:
        return 'green', False, ''
    blocker, unchecked = doomed(step, granted, remote)
    return (blocker, True, '') if blocker else ('green', False, unchecked)
