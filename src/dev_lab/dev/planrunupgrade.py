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

A RELEASE IS NEVER CARRIED TO A HOST WHOSE CONFIG IT REFUSES (user ruling 2026-12-10, the host's own gate is
:mod:`dev_lab.ops.upgradegate`): :func:`config_refused` reads the step's ``config_host`` file (``hosts/<host>.toml``)
from the config source and loads it, by structure, with the GRANTED sha's loader -- that sha's ``src`` archived from
the dev-lab checkout this preflight runs from. A refusal BLOCKS with the key named; a step naming no
``config_host``, a sha this checkout lacks or a loader that does not import here is listed unchecked.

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
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable, Generator, Mapping
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Final, Protocol, cast

from lab_commons.temp import TEMP_PREFIX

import dev_lab
from dev_lab.dev.githooks.fitting import fits
from dev_lab.dev.harness import child_env
from dev_lab.dev.lanepolicy import FAMILY_INTEGRATION
from dev_lab.dev.netverb import run_network_verb
from dev_lab.dev.planremote import Remote
from dev_lab.dev.planrunsteps import Step, last_line
from dev_lab.ops import upgradegate
from dev_lab.ops.configdoor import SourceReader
from dev_lab.ops.upgrade import ACTION, Runner, run_check
from dev_lab.ops.upgraderebuild import bootstrap_door

__all__ = [
    'PROBE',
    'REBUILDS',
    'TipReader',
    'carried',
    'config_refused',
    'declared_subject',
    'doomed',
    'gated',
    'ref_tip',
    'target_here',
]


class Readers(Protocol):
    """What :func:`gated` reads through (:class:`dev_lab.dev.planrunpreflight.Readers` is one)."""

    @property
    def text(self) -> Callable[[str, str, str], str]: ...
    @property
    def config_source(self) -> Callable[[], str]: ...
    @property
    def target(self) -> TargetTree: ...


#: ``sha`` -> that commit's ``src``, staged for the duration of the context.
type TargetTree = Callable[[str], AbstractContextManager[Path]]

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


@contextmanager
def target_here(sha: str) -> Generator[Path]:
    """*sha*'s ``src``, archived from the dev-lab checkout this process imports (its ``src`` parent)."""
    checkout = Path(dev_lab.__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}target-') as scratch:
        yield upgradegate.archived(['git', '-C', str(checkout)], sha, Path(scratch))


def config_refused(
    host: str, sha: str, *, text: Callable[[], str], tree: TargetTree = target_here, probe: Runner = run_check
) -> tuple[str | None, str]:
    """``(blocker, unchecked)`` of carrying *sha* to *host*: its reviewed file (*text*) under *sha*'s loader."""
    if not host:
        return None, f'whether {sha[:12]} loads its config: the step names no config_host (its hosts/<host>.toml)'
    file = f'hosts/{host}.toml'
    try:
        reviewed = text()
        with tree(sha) as src, tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}reviewed-') as scratch:
            path = Path(scratch) / f'{host}.toml'
            path.write_text(reviewed, encoding='utf-8')
            said = upgradegate.target_loads(sys.executable, src, path, probe, structure=True)
    except (OSError, ValueError, subprocess.CalledProcessError) as unread:
        return None, f'whether {sha[:12]} loads {file} (unread here: {unread})'
    if said.refused:
        return (
            f'BLOCKED -- release {sha[:12]} refuses the reviewed {file} ({said.said}): carried there, it would not '
            f'load its own config. Door: fix {file} in the config source first, land it with `config apply`, then '
            'plan the upgrade'
        ), ''
    return None, f'whether {sha[:12]} loads {file} ({said.said})' if said.unchecked else ''


def gated(
    grant: Mapping[str, str],
    step: Step,
    checked: tuple[str, bool, str],
    readers: Readers,
) -> tuple[str, bool, str]:
    """*checked* ``(verdict, blocked, unchecked)``, BLOCKED when an upgrade's sha refuses its host's reviewed file.

    *readers* (:class:`dev_lab.dev.planrunpreflight.Readers`) name the config source, read its file and stage the sha.
    """
    verdict, fault, later = checked
    if grant['action'] != ACTION or fault:
        return checked
    path = f'hosts/{step.config_host}.toml'
    blocker, unchecked = config_refused(
        step.config_host,
        grant['subject'],
        text=lambda: readers.text(readers.config_source(), path, 'main'),
        tree=readers.target,
    )
    if blocker:
        return blocker, True, ''
    return verdict, False, '; '.join(one for one in (later, unchecked) if one)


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
