"""A TICK RENDERS ITS OWN MACHINE FILE AGAIN WHEN THE RUNNING KIT REFUSES IT, and says so aloud when it cannot.

THE KIT MOVES BY ITSELF, ITS MACHINE FILE DID NOT (B177, measured 2026-12-23). Every tick moves the account's kit to
its declared tip, but the machine file is a render only ``deploy-fleet`` made. A landing retired a key of a
``[deploy] repos`` row that the config source had long dropped; the serving accounts took the new kit, still held the
old render, and every tick of every repo refused until someone deployed by hand. Nobody was told for hours.

ONLY A REFUSED FILE IS RENDERED (:func:`readable`), never one whose source merely moved. A tick that reads its file
fetches nothing for it, a config change still arrives through ``deploy-fleet`` (which also rewrites the crontab the
render implies), and a source written for a newer kit never replaces a file the running kit reads.

EVERY FACT IS THE ACCOUNT'S OWN. The machine file's ``[devhost]`` names its host and its config-source clone. The
clone's ``origin``, as the last deploy set it, names the url and the login that reads it, and that login is a NAMED
reader when the reader file holds its line (:data:`~dev_lab.dev.credstore.READER_STORE`). None is parsed from the
family file, which may be what the running kit refuses. The fetch is the deploy's
(:mod:`~dev_lab.dev.hpcaccount.sourcefetch`) and the render is :func:`dev_lab.dev.devhost.render`, which keeps the
tables only this machine holds.

NOTHING IS WRITTEN THAT THE RUNNING KIT WOULD REFUSE: the render is parsed first, so a source still declaring the
refused key leaves the file as it is, with no backup per tick. A file that is replaced is backed up first
(:func:`dev_lab.dev.backedup.replace_backed_up`). A file that is no render (no ``[devhost]`` host and source) is
never rendered, only alarmed.

THE ALARM is the ``fleet`` kind (:mod:`dev_lab.dev.forgealarm`: a tick serving nothing), keyed by the refusal, so
one is delivered once per ``[alerts] repeat`` window and another at once; its line is in the log every tick.
"""

from __future__ import annotations

import socket
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from lab_commons.config import config_path
from lab_commons.log import emit

from dev_lab.dev import devhost
from dev_lab.dev.backedup import backups_dir, replace_backed_up
from dev_lab.dev.credstore import READER_STORE, held_command
from dev_lab.dev.devdeclared import OWN_TABLE, layered
from dev_lab.dev.forgealarm import FLEET, Alarm, sound
from dev_lab.dev.hpcaccount.fleet import ConfigSource, config_source_of
from dev_lab.dev.hpcaccount.grantslice import REDEPLOY_DOOR, read_machine
from dev_lab.dev.hpcaccount.sourcefetch import fetch_steps
from dev_lab.dev.hpcaccount.spec import load, parse
from dev_lab.dev.hpcaccount.steps import Step, Tools
from dev_lab.supervise.alert import Delivery

__all__ = ['readable']


class _NotRendered(Exception):
    """Why the machine file was not rendered again; the file is as it was."""


def _refusal(machine: Path) -> str:
    """Why the running kit refuses the machine file; ``''`` when it reads it."""
    try:
        load(machine)
    except ValueError as refused:  # TOMLDecodeError and Unreadable among them
        return str(refused)
    return ''


def _sound(alarm: Alarm) -> None:
    """:func:`~dev_lab.dev.forgealarm.sound`, also when the refused file is why ``[alerts]`` cannot be read.

    The alarm then waits in the day's digest: no channel is known, and the digest is not spent on none.
    """
    try:
        sound(alarm)
    except (OSError, TypeError, ValueError) as unread:
        emit(f'[tick] the [alerts] channels are unread, the alarm waits in the digest: {unread}', err=True)
        kept = [Delivery('alerts', ok=False, detail=str(unread))]
        sound(alarm, alerts={}, send=lambda _notice: kept)


def _source(live: Mapping[str, Any]) -> tuple[ConfigSource, str]:
    """The config source *live* was rendered from, its url naming no login, and the login its origin names."""
    if not live.get(OWN_TABLE, {}).get('host'):
        msg = f'it is not a render (no [{OWN_TABLE}] host), so it is never rewritten: correct it by hand'
        raise _NotRendered(msg)
    try:
        source = config_source_of(live)
    except ValueError as unknown:
        msg = f'{unknown} -- from the workstation: {REDEPLOY_DOOR}'
        raise _NotRendered(msg) from None
    split = urlsplit(source.url)
    bare = split._replace(netloc=split.netloc.rpartition('@')[2]).geturl()
    return ConfigSource(source.clone, bare), split.username or ''


def _fetch(step: Step, source: ConfigSource, reader: str, who: str) -> None:
    """Bring the clone to its tip as the deploy does; a clone that does not follow main is refused."""
    if why := devhost.source_refusal(source.clone):
        raise _NotRendered(why)
    shell = [step.tools.sh[0], '-c']  # no login shell: the tick already runs in its grant's setup
    forge = urlsplit(source.url).hostname or ''
    named = bool(reader) and bool(step.read([*shell, held_command(forge, reader, READER_STORE)]).stdout.strip())
    account = f'{who}@{socket.gethostname().split(".", 1)[0]}'
    steps = fetch_steps(source.url, source.clone.as_posix(), account=account, reader=reader, named=named)
    if rc := step.change('fetch the config source this machine file is a render of', [*shell, ' && '.join(steps)]):
        said = step.output.strip().splitlines()
        why = said[-1] if said else 'no output'
        msg = (
            f'fetching {source.url} into {source.clone.as_posix()} exited {rc}: {why} -- the next tick tries again; '
            f'from the workstation: {REDEPLOY_DOOR}'
        )
        raise _NotRendered(msg)


def _render(machine: Path, live: Mapping[str, Any], clone: Path, home: Path) -> Path:
    """Replace *machine* with its render from *clone* once the running kit reads that render; the backup's path."""
    host = live[OWN_TABLE]['host']
    declared = f'{devhost.host_file(host)} of {clone.as_posix()}'
    try:
        text = devhost.render(clone, host, live)
        spec = parse(layered(tomllib.loads(text)), machine)
    except (LookupError, OSError, TypeError, ValueError) as refused:
        msg = f'the render of {declared} is refused too: {refused} -- correct it there through its pull request'
        raise _NotRendered(msg) from None
    if spec is None:
        msg = f'{declared} declares no [deploy]: declare the account there through its pull request'
        raise _NotRendered(msg)
    try:
        return replace_backed_up(machine, text, backups_dir(home))
    except OSError as failed:
        msg = f'{machine} could not be replaced: {failed} -- free space or repair the path; the next tick tries again'
        raise _NotRendered(msg) from None


def readable(
    *,
    home: Path,
    who: str,
    config: Path | None = None,
    tools: Tools | None = None,
    alarm: Callable[[Alarm], object] = _sound,
) -> bool:
    """Whether the running kit reads this account's machine file, rendered again first when it refused it.

    ``False`` after the alarm: *who* (the account) can serve nothing, and the alarm names the refused key, why the
    render did not cure it, and the door.
    """
    machine = config or config_path()
    if not (refused := _refusal(machine)):
        return True
    url = ''
    try:
        live = read_machine(machine, repair=True)
        source, reader = _source(live)
        url = source.url
        _fetch(Step(tools or Tools(), dry=False), source, reader, who)
        backup = _render(machine, live, source.clone, home)
    except (_NotRendered, ValueError) as failed:  # ValueError: the file is not TOML, so it names no source
        emit(f'[tick] refused: {refused}', err=True)
        subject = f'{who} serves nothing: the running kit refuses its machine file: {refused}'
        alarm(Alarm(FLEET, url, subject, f'{machine} was not rendered again: {failed}', about=refused))
        return False
    emit(f'[tick] the kit refused {machine} ({refused}); rendered it again from {url}, the previous file is {backup}')
    return True


__provenance__ = ('original',)
