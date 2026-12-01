"""Validated native harness identity, independent of worktree provenance and authorization.

ONE definition (user design 2026-11-29): ``native_session.json`` declares, per agent, the environment keys and hook
payload fields holding its native session id, the identity form ``<agent>:<native id>`` and the display rule
``<machine> · <agent> · <suffix>`` (suffix = the first ``suffix_hex`` hex of the native id's hash, extended only on a
collision). The display name is DERIVED, never stored. ``python -m dev_lab.dev.native_session whoami`` prints it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from lab_commons import config as machineconfig
from lab_commons.log import emit

from dev_lab.dev import harness

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

__all__ = [
    'current',
    'display_name',
    'harness_keys',
    'identity_of',
    'machine_name',
    'main',
    'primary_of',
    'session_of',
    'split',
    'valid',
]

#: The machine file table recording the host this machine's render was made for (``devdeclared.OWN_TABLE``).
_HOST_TABLE = 'devhost'


def _catalog() -> dict[str, Any]:
    try:
        catalog: dict[str, Any] = json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8'))
        readable = type(catalog['max_length']) is int and catalog['max_length'] > 0
        readable = readable and isinstance(catalog['punctuation'], str)
        readable = (
            readable
            and isinstance(catalog['harnesses'], list)
            and bool(catalog['harnesses'])
            and all(
                isinstance(row['agent'], str)
                and isinstance(row['primary'], str)
                and isinstance(row['auxiliary'], list)
                and all(isinstance(field, str) for field in [*row['auxiliary'], *row['payload']])
                for row in catalog['harnesses']
            )
            and isinstance(catalog['identity']['separator'], str)
            and catalog['display']['hash'] in hashlib.algorithms_guaranteed
            and type(catalog['display']['suffix_hex']) is int
            and catalog['display']['suffix_hex'] > 0
            and isinstance(catalog['display']['separator'], str)
        )
    except (OSError, ValueError, KeyError, TypeError) as failed:
        msg = 'native session catalog is missing or invalid.\nDoor: restore the declared dev-lab installation.'
        raise ValueError(msg) from failed
    if not readable:
        msg = 'native session catalog is invalid.\nDoor: restore the declared dev-lab installation.'
        raise ValueError(msg)
    return catalog


#: The directory, under the machine home, holding each session's records (PRs, inbox, feed, cursors).
SESSIONS: Final = 'sessions'


def valid(session: object) -> bool:
    """Whether a raw identity is safe and valid, without normalizing its signed subject."""
    catalog = _catalog()
    return (
        isinstance(session, str)
        and 0 < len(session) <= catalog['max_length']
        and all(char.isalnum() or char in catalog['punctuation'] for char in session)
    )


def harness_keys() -> frozenset[str]:
    """Every environment key a native harness names its session in -- what a machine's own commit must not carry."""
    return frozenset(key for row in _catalog()['harnesses'] for key in (row['primary'], *row['auxiliary']))


def primary_of(env: Mapping[str, object] | None = None) -> str:
    """The primary key of the ONE native harness *env* declares (``''`` for none) -- which harness this session runs.

    Raises:
        ValueError: *env* declares more than one harness.

    """
    env = os.environ if env is None else env
    declared = [
        row for row in _catalog()['harnesses'] if any(field in env for field in [row['primary'], *row['auxiliary']])
    ]
    if len(declared) > 1:
        msg = 'ambiguous native session harnesses.\nDoor: run from exactly one native agent harness.'
        raise ValueError(msg)
    return declared[0]['primary'] if declared else ''


def _row(env: Mapping[str, object]) -> dict[str, Any] | None:
    primary = primary_of(env)
    return next((row for row in _catalog()['harnesses'] if row['primary'] == primary), None) if primary else None


def session_of(env: Mapping[str, object] | None = None) -> str:
    """Read one canonical native identity; configured invalid/ambiguous harnesses refuse, never bypass."""
    env = os.environ if env is None else env
    primary = primary_of(env)
    if not primary:
        return ''
    session = env.get(primary)
    if not valid(session):
        msg = f'native session {primary} is not a session id or is missing.\nDoor: restore the native harness identity.'
        raise ValueError(msg)
    return session


def identity_of(env: Mapping[str, object] | None = None) -> str:
    """``<agent>:<native id>`` of the one harness *env* declares, ``''`` outside any (a human shell).

    Raises:
        ValueError: *env* declares an ambiguous or invalid native identity (:func:`session_of`).

    """
    env = os.environ if env is None else env
    session = session_of(env)
    row = _row(env)
    return f'{row["agent"]}{_catalog()["identity"]["separator"]}{session}' if session and row else ''


def current(env: Mapping[str, str] | None = None) -> str:
    """The running session's identity as its commits' ``Lab-Session`` names it; ``''`` outside a harness.

    A reader that compares the running session with trailers (notices, review, prune) gets ``''`` for an ambiguous
    or invalid native identity -- the commit-msg hook is where that refusal is said, so no reader repeats it.
    """
    try:
        return identity_of(env)
    except ValueError:
        return ''


def split(identity: str) -> tuple[str, str]:
    """``(agent, native id)`` of an identity :func:`identity_of` made; refused when it is not one."""
    agent, sep, native = identity.partition(_catalog()['identity']['separator'])
    if not sep or agent not in {row['agent'] for row in _catalog()['harnesses']} or not valid(native):
        msg = f'{identity!r} is not a session identity <agent>:<native id>.\nDoor: read it from identity_of.'
        raise ValueError(msg)
    return agent, native


def _digest(native: str) -> str:
    return hashlib.new(_catalog()['display']['hash'], native.encode('utf-8')).hexdigest()


def display_name(identity: str, machine: str, among: Iterable[str] = ()) -> str:
    """``<machine> · <agent> · <suffix>``: the suffix is extended only while another of *among* shares it."""
    display = _catalog()['display']
    agent, native = split(identity)
    digest = _digest(native)
    others = {_digest(split(other)[1]) for other in among if other != identity} - {digest}
    width = display['suffix_hex']
    while width < len(digest) and any(other[:width] == digest[:width] for other in others):
        width += 1
    return display['separator'].join((machine, agent, digest[:width]))


def machine_name(env: Mapping[str, str] | None = None, live: Mapping[str, object] | None = None) -> str:
    """The machine the machine file's render declares (hosts-config), else ``$HARNESS_MACHINE``, else the hostname."""
    tables = cast('Mapping[str, object]', machineconfig.machine() if live is None else live)
    table = tables.get(_HOST_TABLE)
    declared = str(cast('Mapping[str, object]', table).get('host', '')).strip() if isinstance(table, dict) else ''
    return declared or harness.context(env).machine or socket.gethostname().split('.')[0]


def main(argv: Sequence[str] | None = None, *, env: Mapping[str, str] | None = None) -> int:
    """``whoami``: this session's identity and display name as one JSON line; a human shell has none."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.native_session')
    verb = parser.add_subparsers(dest='verb', required=True).add_parser('whoami', help='print the session identity')
    verb.add_argument('--among', nargs='*', default=[], help='live identities a display suffix must differ from')
    args = parser.parse_args(argv)
    try:
        identity = identity_of(env)
    except ValueError as refused:
        emit(f'[whoami] REFUSED -- {refused}', err=True)
        return 1
    if not identity:
        emit('[whoami] no native harness session in this environment (a human shell).\n'
             'Door: run it from a claude, codex or agy session.', err=True)  # fmt: skip
        return 1
    machine = machine_name(env)
    agent, native = split(identity)
    record = {'identity': identity, 'agent': agent, 'native': native, 'machine': machine,
              'display': display_name(identity, machine, args.among)}  # fmt: skip
    emit(json.dumps(record, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
