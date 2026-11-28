"""WHOSE A PROCESS IS, READ FROM ITS OWN ENVIRONMENT: the session identity it inherited when it was created.

A process carries the environment its creator handed it, so a child of an agent session's shell carries that
session's ids for its whole life, whatever its parent's fate. MEASURED 2026-11-28 (dev-lab #1128 review) on a
workstation: a ``sh`` started from a Claude session's Bash tool carried the caller's ``LAB_SESSION`` and
``CLAUDE_CODE_SESSION_ID`` exactly; over ~130 agent processes the pair named nine distinct sessions, and one
``LAB_SESSION`` (the launcher's, :mod:`dev_lab.dev.labsession`) stood under three different native session ids -- so
the NATIVE harness key (:func:`dev_lab.dev.native_session.harness_keys`) is what names ONE session, and
``LAB_SESSION`` only narrows it. A forge-made process carries neither (:func:`dev_lab.dev.labsession.machine_env`).

THE READER. Windows: the environment block of the process's own PEB (``RTL_USER_PROCESS_PARAMETERS.Environment``
and its size; 64-bit layout, the census reads the cwd from the same structure); Linux: ``/proc/<pid>/environ``;
anywhere else, or when the block cannot be read, ``None`` -- an unreadable identity is never a match. Only the
identity keys leave the reader: an environment holds tokens, and nothing else of it is returned or printed.
"""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from dev_lab.dev.labsession import ENV as LAB_SESSION
from dev_lab.dev.native_session import harness_keys

__all__ = [
    'IDENTITY_KEYS',
    'another_session',
    'names_a_session',
    'process_identity',
    'same_session',
    'session_identity',
]

#: The keys that name a session: the launcher's, then every native harness key (the one that names ONE session).
IDENTITY_KEYS: Final = (LAB_SESSION, *sorted(harness_keys()))
_NATIVE: Final = frozenset(harness_keys())
_QUERY_AND_READ: Final = 0x0400 | 0x0010  # PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
_PEB_PARAMETERS: Final = 0x20  # PEB.ProcessParameters, 64-bit
_PARAMETERS_ENVIRONMENT: Final = 0x80  # RTL_USER_PROCESS_PARAMETERS.Environment, 64-bit
_PARAMETERS_ENVIRONMENT_SIZE: Final = 0x3F0  # RTL_USER_PROCESS_PARAMETERS.EnvironmentSize, 64-bit
_ENVIRONMENT_CAP: Final = 1 << 20  # a block larger than 1 MiB is no environment this reader trusts


def session_identity(env: Mapping[str, str]) -> dict[str, str]:
    """The identity keys *env* -- another process's environment block -- sets, non-empty.

    This process's own ids are read at the ENV-IS-READ-ONCE entry, :func:`dev_lab.dev.harness.session`.
    """
    return {key: env[key] for key in IDENTITY_KEYS if env.get(key)}


def names_a_session(identity: Mapping[str, str]) -> bool:
    """Whether *identity* names ONE session: a native harness id, not only the launcher's ``LAB_SESSION``."""
    return bool(_NATIVE & identity.keys())


def same_session(theirs: Mapping[str, str] | None, mine: Mapping[str, str]) -> bool:
    """Whether *theirs* is provably *mine*: *mine* names a native session and every key of it is equal in *theirs*."""
    if theirs is None or not names_a_session(mine):
        return False
    return all(theirs.get(key) == value for key, value in mine.items())


def another_session(theirs: Mapping[str, str] | None, mine: Mapping[str, str]) -> bool:
    """Whether *theirs* is provably NOT *mine*: a key both name holds a different value. Unreadable proves nothing."""
    return theirs is not None and any(theirs.get(key) and theirs[key] != value for key, value in mine.items())


def process_identity(pid: int) -> dict[str, str] | None:
    """*pid*'s identity keys from its own environment block; ``None`` when this box cannot read it."""
    try:
        env = _windows(pid) if sys.platform == 'win32' else _linux(pid) if sys.platform == 'linux' else None
    except OSError, ValueError:
        return None
    return None if env is None else session_identity(env)


def _linux(pid: int) -> dict[str, str] | None:
    raw = Path(f'/proc/{pid}/environ').read_bytes()
    return _pairs(raw.decode('utf-8', 'replace').split('\0'))


def _pairs(entries: list[str]) -> dict[str, str]:
    """``KEY=value`` entries as a mapping (a Windows per-drive cwd entry starts with ``=`` and is skipped)."""
    return dict(entry.split('=', 1) for entry in entries if '=' in entry[1:])


def _windows(pid: int) -> dict[str, str] | None:
    if ctypes.sizeof(ctypes.c_void_p) != 8:  # noqa: PLR2004 -- the offsets are the 64-bit layout
        return None
    kernel32, ntdll = ctypes.WinDLL('kernel32'), ctypes.WinDLL('ntdll')
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.OpenProcess(_QUERY_AND_READ, False, pid)  # noqa: FBT003 -- Win32 positional
    if not handle:
        return None
    try:
        basic = (ctypes.c_void_p * 6)()
        ntdll.NtQueryInformationProcess.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
        ]  # fmt: skip
        if ntdll.NtQueryInformationProcess(handle, 0, basic, ctypes.sizeof(basic), None) != 0 or not basic[1]:
            return None
        params = _word(kernel32, handle, basic[1] + _PEB_PARAMETERS)
        block = _word(kernel32, handle, params + _PARAMETERS_ENVIRONMENT) if params else None
        size = _word(kernel32, handle, params + _PARAMETERS_ENVIRONMENT_SIZE) if params else None
        if not block or not size or size > _ENVIRONMENT_CAP:
            return None
        raw = _read(kernel32, handle, block, size)
        return None if raw is None else _pairs(raw.decode('utf-16-le', 'replace').split('\0'))
    finally:
        kernel32.CloseHandle(handle)


def _word(kernel32: ctypes.WinDLL, handle: int, address: int) -> int | None:
    raw = _read(kernel32, handle, address, 8)
    return None if raw is None else int.from_bytes(raw, 'little')


def _read(kernel32: ctypes.WinDLL, handle: int, address: int, size: int) -> bytes | None:
    buffer = ctypes.create_string_buffer(size)
    done = ctypes.c_size_t()
    kernel32.ReadProcessMemory.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
    ]  # fmt: skip
    ok = kernel32.ReadProcessMemory(handle, ctypes.c_void_p(address), buffer, size, ctypes.byref(done))
    return buffer.raw if ok and done.value == size else None
