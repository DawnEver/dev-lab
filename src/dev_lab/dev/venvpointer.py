"""WHICH ENVIRONMENT A NEW LAUNCH TAKES: the one reader of ``ROOT/.venv`` (dev-lab #632; user ruling 2026-11-20).

``.venv`` IS THE POINTER -- the name every tool (uv, VS Code, IDEs, docs) already expects. It is a link (a Windows
junction, a POSIX symlink) to the published environment ``ROOT/.venvs/<name>``, swapped by
:func:`dev_lab.dev.venvcurrent.publish`; a plain ``.venv`` directory (a checkout never published) is its own
environment. The retired pointer file ``.venv-current`` (:data:`RETIRED_POINTER`) is removed once by the migration.

THE RULE is authored once, in the shipped ``venv_resolver.cjs`` (dev-lab #641): every JS door requires it, its
``--shell`` rendering is the block ``githooks/with-venv.sh`` carries (:func:`shell_function` reads it there for the
git hook shims and the remote deploy lines), and this module is its Python twin -- tests hold all three to one answer.
Each answers the RESOLVED environment, so a launch holds the published directory, never the link, and a later swap
leaves it running where it started. Dependency-free so :mod:`dev_lab.dev.venvpath` can resolve through it.
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
from pathlib import Path
from typing import Final

if sys.platform == 'win32':
    import _winapi

__all__ = [
    'CHECKOUT_MARK',
    'HOME',
    'POINTER',
    'RETIRED_POINTER',
    'current',
    'current_interpreter',
    'env_checkout',
    'home',
    'is_link',
    'lock_digest',
    'named',
    'pin_started_env',
    'shell_function',
    'shell_interpreter',
    'superseded',
    'swap',
]

#: THE POINTER: a link to the current environment, or (never published) the environment itself.
POINTER: Final = '.venv'
#: Where every published environment lives, side by side.
HOME: Final = '.venvs'
#: The file a BOUND home carries naming its checkout, so a bound environment still traces back to it.
CHECKOUT_MARK: Final = '.checkout'
#: The retired pointer file (2026-11-16 .. 2026-11-20): the migration removes it once, the guard refuses its spelling.
RETIRED_POINTER: Final = '.venv-current'


def home(root: Path) -> Path:
    """Where *root*'s published environments live: ``ROOT/.venvs``, or the machine's bound ``venvs`` root.

    A host whose checkout volume is small (a 63 GB FSLogix profile at ``C:/Users/<user>``, full, beside
    a ``C:`` with 255 GB free) declares ``[storage.roots] venvs = "<abs>/{repo}"`` in its machine file; each checkout
    then publishes into ``<bound>/<checkout name>/.venvs``, marked with :data:`CHECKOUT_MARK`. The JS and POSIX twins
    resolve the ``.venv`` link wherever it points, so only the Python writers read this.
    """
    from dev_lab.dev.storage import bound_root  # noqa: PLC0415 -- lazy: venvpath resolves through this module

    root = Path(root)
    bound = bound_root('venvs', root)
    return root / HOME if bound is None else bound / root.name / HOME


def is_link(path: Path) -> bool:
    """Whether *path* is a symlink or a Windows junction (not a plain directory)."""
    return path.is_symlink() or os.path.isjunction(path)


#: How often a reader re-reads a MISSING pointer before believing it, and how long it waits between reads. A rename
#: over a link is atomic to the link's state, not to every concurrent lookup: macOS (APFS) was measured
#: (dev-lab CI run 44895307619) letting a reader find no ``.venv`` mid ``os.replace`` (the Windows junction is
#: retargeted in place: no gap). A miss that outlives the rereads is real.
REREADS: Final = 10
REREAD_WAIT_S: Final = 0.002


def named(root: Path) -> Path | None:
    """The published environment :data:`POINTER` links to: a directory under :data:`HOME`; else ``None``.

    A miss is re-read up to :data:`REREADS` times, so a swap in flight reads as the old env or the new one.
    """
    for attempt in range(REREADS + 1):
        if (env := _named_once(Path(root) / POINTER)) is not None or attempt == REREADS:
            return env
        time.sleep(REREAD_WAIT_S)
    return None


def _named_once(link: Path) -> Path | None:
    if not is_link(link):
        return None
    try:
        env = link.resolve(strict=True)
    except OSError:
        return None
    return env if env.parent.name == HOME and env.is_dir() else None


def current(root: Path) -> Path:
    """The environment a NEW launch in checkout *root* runs from: :data:`POINTER` resolved.

    A missing or dangling ``.venv`` (re-read like :func:`named`) answers ``ROOT/.venv`` itself, so every miss names
    it (the door: ``dev_lab.dev.dep --bootstrap``).
    """
    link = Path(root) / POINTER
    for attempt in range(REREADS + 1):
        try:
            return link.resolve(strict=True)
        except OSError:
            if attempt == REREADS:
                return link
            time.sleep(REREAD_WAIT_S)
    return link


def env_checkout(prefix: str | Path) -> Path | None:
    """The checkout whose environment *prefix* is (a ``ROOT/.venvs/<name>`` or a ``ROOT/.venv``), else ``None``."""
    prefix = Path(prefix)
    if prefix.parent.name == HOME:
        mark = prefix.parent / CHECKOUT_MARK
        return Path(mark.read_text(encoding='utf-8').strip()) if mark.is_file() else prefix.parent.parent
    return prefix.parent if prefix.name == POINTER else None


def superseded(prefix: str | Path) -> bool:
    """Whether another environment than *prefix* (a checkout's ``.venvs/<name>`` or ``.venv``) is now current.

    A plain ``.venv`` directory is superseded once ``.venv`` links to a published environment, so what runs from it
    yields and the directory drains; the environment ``.venv`` links to is not.
    """
    root = env_checkout(prefix)
    return root is not None and current(root).resolve() != Path(prefix).resolve()


def current_interpreter(executable: str | Path | None = None) -> str:
    """*executable* (default: this process's) re-resolved to its checkout's CURRENT environment.

    The door every child launch takes: a process started from a legacy ``.venv`` or an older ``.venvs/<name>``
    starts its children from the published one, so nothing new holds the environment it ran from. An interpreter
    of no checkout, or a current environment without the same interpreter, is returned unchanged.
    """
    python = Path(sys.executable if executable is None else executable).absolute()
    prefix = python.parent.parent
    root = env_checkout(prefix)
    if root is None or current(root).resolve() == prefix.resolve():
        return str(python)
    candidate = current(root) / python.parent.name / python.name
    return str(candidate) if candidate.is_file() else str(python)


def pin_started_env() -> None:
    """Hold THIS process in the environment it started in: resolve a linked ``sys.prefix`` once, at start.

    A process launched through ``ROOT/.venv/Scripts/python.exe`` has its prefix, executable and site directories
    spelled through the link; a later :func:`swap` would serve its lazy imports from the NEW environment (mixed
    versions). Rewriting every such path to the published ``.venvs/<name>`` the link names now pins it; children
    still start from the current environment (:func:`current_interpreter`). A prefix that is no link is left alone.
    """
    link = Path(sys.prefix)
    if not is_link(link):
        return
    try:
        target = link.resolve(strict=True)
    except OSError:
        return
    spelled = os.path.normcase(str(link))

    def pinned(path: str) -> str:
        folded = os.path.normcase(path)
        if folded == spelled or folded.startswith((spelled + os.sep, spelled + '/')):
            return str(target) + path[len(spelled) :]
        return path

    sys.prefix, sys.exec_prefix, sys.executable = pinned(sys.prefix), pinned(sys.exec_prefix), pinned(sys.executable)
    sys.path[:] = [pinned(entry) for entry in sys.path]


#: The rendered POSIX twin's home and markers (``node venv_resolver.cjs --shell``).
_SHELL_HOME: Final = Path(__file__).with_name('githooks') / 'with-venv.sh'
_BEGIN: Final = '# BEGIN venv_resolver.cjs --shell\n'
_END: Final = '\n# END venv_resolver.cjs --shell'


def shell_function() -> str:
    """The one-line POSIX definition of ``_current_env ROOT``, as ``venv_resolver.cjs --shell`` renders it."""
    text = _SHELL_HOME.read_text(encoding='utf-8')
    return text[text.index(_BEGIN) + len(_BEGIN) : text.index(_END)]


def shell_interpreter(root: str) -> str:
    """One POSIX shell word: *root*'s current environment's interpreter, resolved by the one rule.

    The resolver is defined inside the word's own command substitution, so the word stands anywhere in a line: a
    cron entry, an ``&&`` chain, ``flock``'s argv.
    """
    return f'"$({shell_function()}; _current_env {root})/bin/python"'


def lock_digest(root: Path) -> str:
    """The digest a build of *root* is named by: which resolution ``uv.lock`` and ``pyproject.toml`` hold now."""
    digest = hashlib.sha256()
    for name in ('uv.lock', 'pyproject.toml'):
        path = Path(root) / name
        digest.update(path.read_bytes() if path.is_file() else b'')
    return digest.hexdigest()[:12]


def _link(link: Path, env: Path) -> None:
    if sys.platform == 'win32':
        _winapi.CreateJunction(str(env), str(link))
    else:
        link.symlink_to(env, target_is_directory=True)


#: ``FSCTL_SET_REPARSE_POINT`` and the mount-point (junction) reparse tag (winioctl.h, winnt.h).
_SET_REPARSE_POINT: Final = 0x000900A4
_MOUNT_POINT_TAG: Final = 0xA0000003


def _retarget_junction(link: Path, env: Path) -> None:
    """Rewrite junction *link*'s target to *env* IN PLACE: one reparse-point write, so no lookup ever misses it.

    Measured 2026-12-09: the removal-and-rename swap left a gap in which a process running through ``.venv`` lazily
    imported ``dev_lab/ops/forgerunner.py`` and got ``FileNotFoundError`` mid ``dep --sync``. A handle already open
    keeps the old target; every later lookup resolves the new one.
    """
    import ctypes  # noqa: PLC0415 -- Windows only
    import struct  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    substitute, printed = f'\\??\\{env}'.encode('utf-16-le'), str(env).encode('utf-16-le')
    names = substitute + b'\0\0' + printed + b'\0\0'
    data = struct.pack('<HHHH', 0, len(substitute), len(substitute) + 2, len(printed)) + names
    buffer = struct.pack('<IHH', _MOUNT_POINT_TAG, len(data), 0) + data
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
        wintypes.HANDLE,
    ]  # fmt: skip
    kernel32.DeviceIoControl.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
    ]  # fmt: skip
    generic_write, share_all, open_existing = 0x40000000, 0x7, 3
    backup_semantics, open_reparse_point = 0x02000000, 0x00200000
    handle = kernel32.CreateFileW(
        str(link), generic_write, share_all, None, open_existing, backup_semantics | open_reparse_point, None
    )
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        returned = wintypes.DWORD()
        if not kernel32.DeviceIoControl(
            handle, _SET_REPARSE_POINT, buffer, len(buffer), None, 0, ctypes.byref(returned), None
        ):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(handle)


def swap(link: Path, env: Path, *, tries: int = 200) -> None:
    """Point *link* at *env* with no moment where *link* is missing (module docstring).

    A Windows junction is retargeted in place (:func:`_retarget_junction`); otherwise a temp link is made first and
    renamed over *link* -- atomic for a POSIX symlink, and on Windows only ever onto a free name.
    """
    if sys.platform == 'win32' and os.path.isjunction(link):
        _retarget_junction(link, Path(env).absolute())
        return
    temporary = link.with_name(f'{link.name}.{os.getpid()}.tmp')
    if is_link(temporary):
        _unlink(temporary)
    _link(temporary, env)
    for attempt in range(tries):
        try:
            if sys.platform == 'win32' and is_link(link):
                _unlink(link)  # a Windows symlink (never made here) is not retargetable in place: remove, rename
            temporary.replace(link)
        except PermissionError:
            if attempt == tries - 1:
                _unlink(temporary)
                raise
            time.sleep(0.01)
        else:
            return


def _unlink(link: Path) -> None:
    link.unlink() if link.is_symlink() else link.rmdir()
