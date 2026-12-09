"""THE SESSION THAT OWNS A PROCESS: the agent session pid its environment inherited, whatever its parent chain says.

An agent harness backgrounds a run under a per-call shell that exits by design, so a live session's background run
always has a dead parent: the chain cannot name its owner. Its environment can -- Claude Code sets
:data:`OWNER_VARS` in every shell it starts, and every descendant inherits it. :func:`owner` reads it from another
process (Linux ``/proc/<pid>/environ``; Windows the process's PEB); ``None`` wherever it cannot be read.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Final

__all__ = ['OWNER_VARS', 'environ_of', 'owner']

#: The variables naming the session process that started a tree, nearest harness first.
OWNER_VARS: Final = ('CLAUDE_PID',)
#: A pointer's bytes in a 64-bit process: the only layout the PEB offsets below are read for.
_WORD: Final = 8


def _parse(block: str) -> dict[str, str]:
    """``NAME=value`` entries of a NUL-separated block; Windows' ``=C:=...`` drive entries kept."""
    cuts = ((item, item.find('=', 1)) for item in block.split('\0'))
    return {item[:at]: item[at + 1 :] for item, at in cuts if at > 0}


def _linux(pid: int) -> dict[str, str] | None:
    try:
        return _parse(Path(f'/proc/{pid}/environ').read_bytes().decode('utf-8', 'replace'))
    except OSError:
        return None


def _windows(pid: int) -> dict[str, str] | None:  # pragma: no cover -- Windows only
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    if ctypes.sizeof(ctypes.c_void_p) != _WORD:
        return None
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    ntdll = ctypes.WinDLL('ntdll')
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.ReadProcessMemory.argtypes = (
        wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
    )  # fmt: skip
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = k32.OpenProcess(0x1000 | 0x0010, 0, pid)  # QUERY_LIMITED_INFORMATION | VM_READ
    if not handle:
        return None
    try:
        basic = (ctypes.c_void_p * 6)()  # PROCESS_BASIC_INFORMATION: [1] is the PEB address
        if ntdll.NtQueryInformationProcess(handle, 0, basic, ctypes.sizeof(basic), None) != 0 or not basic[1]:
            return None

        def read(address: int, size: int) -> bytes | None:
            buf = ctypes.create_string_buffer(size)
            got = ctypes.c_size_t()
            ok = k32.ReadProcessMemory(handle, ctypes.c_void_p(address), buf, size, ctypes.byref(got))
            return buf.raw[: got.value] if ok else None

        def pointer(address: int) -> int | None:
            raw = read(address, _WORD)
            return int.from_bytes(raw, 'little') if raw and len(raw) == _WORD else None

        params = pointer(basic[1] + 0x20)  # PEB.ProcessParameters
        env = pointer(params + 0x80) if params else None  # RTL_USER_PROCESS_PARAMETERS.Environment
        size_raw = read(params + 0x3F0, _WORD) if params else None  # .EnvironmentSize (Windows 8+)
        size = int.from_bytes(size_raw, 'little') if size_raw and len(size_raw) == _WORD else 0
        if not env or not 0 < size <= 1 << 20:
            return None
        block = read(env, size)
        return _parse(block.decode('utf-16-le', 'replace')) if block else None
    finally:
        k32.CloseHandle(handle)


def environ_of(pid: int) -> dict[str, str] | None:
    """*pid*'s environment, or ``None`` where this platform or its permissions do not let it be read."""
    if sys.platform.startswith('linux'):
        return _linux(pid)
    if os.name == 'nt':
        try:
            return _windows(pid)
        except OSError, ValueError, AttributeError:
            return None
    return None


def owner(pid: int) -> int | None:
    """The session pid *pid*'s environment names (:data:`OWNER_VARS`); ``None`` when it names none or is unreadable."""
    env = environ_of(pid) or {}
    for name in OWNER_VARS:
        if env.get(name, '').isdigit():
            return int(env[name])
    return None


# ORIGINAL: 2026-12-05, the agent session owning a process, read from its inherited environment
__provenance__ = ('original',)
