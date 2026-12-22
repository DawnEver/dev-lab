"""DISK USAGE -- an account's quota read off the cluster's filesystem, and what one path holds.

``mmlsquota`` (GPFS, Ada's home filesystem) reports blocks in KB and files against their quotas; on Ada
the FILE quota is the nearer ceiling (2026-10-13: 26-48% of 2 M files against under 2% of 1000 GB).
``mmlsquota`` lives in ``/usr/lpp/mmfs/bin``, which cron's PATH does not name, so that path is tried too;
where it is absent the Linux ``quota -w`` is the fallback. Unreadable is ``None``, never a zero. Off a
cluster the usage is the disk the checkout sits on. Read by :mod:`dev_lab.dev.retention` and, as the
``files`` supply of a Slurm account, by :mod:`dev_lab.dev.forgeslurm`.

STILL OVER, THE ALARM NAMES THE LIMIT AND THE CONSUMERS (user ruling 2026-10-14). Ada carol sat at its
2,020,000-file hard limit with 43 GB of 1 TB used, and the alarm said only "still near its quota" -- not
which limit, nor that 1.34 M of the files were one experiment directory the forge does not own.
:func:`pressure_text` states bytes and files used/limit, which one binds, and the biggest directories of
the home by FILE COUNT (:func:`consumers`), each one outside the declared account root marked "not forge-owned,
not touched".

THE VOLUME OF THE PATH, NEVER THE DRIVE LETTER (2026-12-07). A Windows profile on an FSLogix disk (a mounted VHD)
sat at 0 GB free while ``C:`` showed 237 GB, so a figure read off the drive letter misled. :func:`volume_text`
measures ``shutil.disk_usage(<the path written>)``, which resolves a mount point or junction, and names the drive
root's own figure too when the two differ. :func:`largest` lists what a directory (the profile) holds by bytes,
read-only: moving a cache off it is the user's step (``[dev] uv_cache``), never a bulk delete from Python.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import sys
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door
from lab_commons.log import emit

__all__ = [
    'HELD_PROBE',
    'LOADED_IMAGES',
    'MAPPED_SUFFIXES',
    'MMLSQUOTA',
    'Usage',
    'consumers',
    'count_files',
    'extended',
    'files_first',
    'held_file',
    'largest',
    'loaded_images',
    'measure',
    'parse_mmlsquota',
    'parse_quota',
    'pressure_text',
    'read_usage',
    'refuses_write',
    'remove_tree',
    'storage_text',
    'volume_text',
    'writable',
]

# the block grace is ``none`` or ``7 days`` -- one word or two -- so it is read up to the bar
_QUOTA_ROW: Final = re.compile(r'^\S+\s+\S+\s+USR\s+(\d+)\s+(\d+)\s+\d+\s+\d+[^|\n]*\|\s*(\d+)\s+(\d+)', re.MULTILINE)
# ``quota -w``: filesystem, KB used (``*`` when over), quota, limit, [grace], files used, quota, limit
_LINUX_ROW: Final = re.compile(r'^\s*/\S+\s+(\d+)\*?\s+(\d+)\s+\d+\s+(?:\S+\s+)??(\d+)\*?\s+(\d+)\s+\d+', re.MULTILINE)
#: Where ``mmlsquota`` is looked for: on PATH, then GPFS's own bin (cron's and a non-interactive shell's PATH lack it).
MMLSQUOTA: Final = ('mmlsquota', '/usr/lpp/mmfs/bin/mmlsquota')


@dataclass(frozen=True)
class Usage:
    """Bytes and files held against their quota; ``files`` is ``None`` where no file quota is read."""

    used: int
    limit: int
    files: int | None
    files_limit: int | None

    def fraction(self, freed: int = 0, freed_files: int = 0) -> float:
        """The nearer of the two ceilings, as a fraction, after *freed* bytes and *freed_files* files."""
        parts = [(self.used - freed) / self.limit] if self.limit else []
        if self.files is not None and self.files_limit:
            parts.append((self.files - freed_files) / self.files_limit)
        return max(parts, default=0.0)

    @property
    def files_left(self) -> float | None:
        """Files the quota still takes, never below 0; ``None`` when no file quota is read."""
        if self.files is None or not self.files_limit:
            return None
        return float(max(0, self.files_limit - self.files))

    def binding(self, freed: int = 0, freed_files: int = 0) -> str:
        """``'files'`` or ``'bytes'``: the ceiling :meth:`fraction` is nearer to."""
        if self.files is None or not self.files_limit:
            return 'bytes'
        files = (self.files - freed_files) / self.files_limit
        return 'files' if files >= ((self.used - freed) / self.limit if self.limit else 0.0) else 'bytes'

    def after(self, freed: int, freed_files: int) -> list[str]:
        """``usage bytes ... -> ...`` and, with a file quota, ``usage files ... -> ...``: now, then once freed."""
        gb, left = 1024**3, self.used - freed
        if self.limit:
            lines = [f'usage bytes {self.used / gb:.1f}/{self.limit / gb:.1f} GB -> {left / gb:.1f} GB']
        else:  # no byte quota was read: used-minus-freed would print a negative, never a reading
            lines = [f'usage bytes unread (no byte quota read); freeing {freed / gb:.1f} GB']
        if self.files is not None and self.files_limit:
            now, rest, cap = self.files, self.files - freed_files, self.files_limit
            lines.append(f'usage files {now}/{cap} ({now / cap:.1%}) -> {rest} ({rest / cap:.1%})')
        return lines

    def text(self) -> str:
        """``bytes <used>/<limit> GB, files <used>/<limit>``; files ``unread`` when no file quota is read."""
        gb = 1024**3
        files = f'{self.files}/{self.files_limit}' if self.files is not None and self.files_limit else 'unread'
        return f'bytes {self.used / gb:.1f}/{self.limit / gb:.1f} GB, files {files}'


def _usage(hit: re.Match[str] | None) -> Usage | None:
    if hit is None:
        return None
    used, limit, files, files_limit = (int(v) for v in hit.groups())
    return Usage(used * 1024, limit * 1024, files, files_limit)


def parse_mmlsquota(text: str) -> Usage | None:
    """The ``USR`` row of ``mmlsquota`` (KB blocks, then files); ``None`` when there is none."""
    return _usage(_QUOTA_ROW.search(text))


def parse_quota(text: str) -> Usage | None:
    """The first filesystem row of Linux ``quota -w`` (KB blocks, then files); ``None`` when there is none."""
    return _usage(_LINUX_ROW.search(text))


def read_usage(home: Path, *, cluster: bool, run: Callable[..., Any] = _door.run) -> Usage | None:
    """The account quota on a cluster (``mmlsquota``, else ``quota -w``; ``None`` unreadable), else *home*'s disk."""
    if not cluster:
        disk = shutil.disk_usage(home)
        return Usage(disk.used, disk.total, None, None)
    readers = [((name,), parse_mmlsquota) for name in MMLSQUOTA] + [(('quota', '-w'), parse_quota)]
    for argv, parse in readers:
        if found := shutil.which(argv[0]) or (Path(argv[0]).is_file() and argv[0]):
            done = run(
                [found, *argv[1:]], capture_output=True, text=True, encoding='utf-8', errors='replace', check=False
            )
            return parse(done.stdout or '')
    return None


def measure(path: Path) -> tuple[int, int]:
    """The bytes and files *path* holds, symlinks not followed.

    A directory counts as a file but holds no bytes of its own: its ``st_size`` is 4096 on POSIX and 0 on Windows,
    so counting it would rank two trees differently per platform (a 100-byte venv over a 1000-byte kit on Linux).
    """
    if not path.is_dir() or path.is_symlink():
        return path.lstat().st_size, 1
    size, files = 0, 0
    for here, dirs, names in os.walk(path):
        for name in names:
            try:
                size += (Path(here) / name).lstat().st_size
            except OSError:
                continue
            files += 1
        files += len(dirs)
    return size, files + 1


def _gib(size: int) -> str:
    return f'{size / 2**30:.2f} GiB'


def volume_text(path: Path, *, usage: Callable[[Path], Any] | None = None) -> str:
    """The free space of the volume holding *path* (nearest existing ancestor), and its drive root's when different."""
    measure_ = usage or shutil.disk_usage
    here = next((p for p in (path, *path.parents) if p.exists()), path)
    try:
        disk = measure_(here)
    except OSError as exc:
        return f'the volume holding {path} (free space unmeasured: {exc})'
    said = f'the volume holding {path} has {_gib(disk.free)} free of {_gib(disk.total)}'
    anchor = Path(here.anchor) if here.anchor else None
    if anchor is None or anchor == here:
        return said
    try:
        root = measure_(anchor)
    except OSError:
        return said
    if (root.total, root.free) == (disk.total, disk.free):
        return said
    return f'{said}; {anchor} itself has {_gib(root.free)} free (another volume: a mount point or profile disk)'


def largest(
    root: Path, *, top: int = 15, size: Callable[[Path], tuple[int, int]] | None = None
) -> list[tuple[Path, int]]:
    """The *top* directories directly under *root* by bytes, most first; read-only."""
    weigh = size or measure
    rows = [(p, weigh(p)[0]) for p in sorted(root.iterdir()) if p.is_dir() and not p.is_symlink()]
    return sorted(rows, key=lambda row: -row[1])[:top]


def count_files(path: Path) -> int:
    """How many entries *path* holds, itself included -- names only, nothing ``stat``-ed: the cheap count."""
    if not path.is_dir() or path.is_symlink():
        return 1
    return 1 + sum(len(dirs) + len(names) for _, dirs, names in os.walk(path))


def consumers(
    home: Path, root: Path, *, count: Callable[[Path], int] = count_files, top: int = 8
) -> list[tuple[Path, int, bool]]:
    """The *top* directories of *home* by file count, most first, each with whether the forge owns it.

    The forge owns the declared account *root* (:mod:`lab_commons.hpc.layout`) and nothing else; it is
    counted per child, so ``runs`` and ``envs`` are named apart; any other directory is one entry.
    """
    seen = [(p, False) for p in sorted(home.iterdir()) if p != root and p.is_dir() and not p.is_symlink()]
    seen += [(p, True) for p in sorted(root.iterdir()) if p.is_dir()] if root.is_dir() else []
    counted = [(path, count(path), mine) for path, mine in seen]
    return sorted(counted, key=lambda row: -row[1])[:top]


def storage_text(usage: Usage | None) -> str:
    """What a cluster host card says of its home: used/limit of each, AT THE FILE LIMIT when full; ``unread``."""
    if usage is None:
        return 'unread (no mmlsquota or quota answered): files are not capped by admission'
    full = ' -- AT THE FILE LIMIT: claims nothing' if usage.files_left == 0 else ''
    return f'{usage.text()}{full}'


def pressure_text(usage: Usage | None, freed: tuple[int, int], home: Path | None, root: Path) -> str:
    """The storage alarm's body: what was freed, which limit binds, used/limit of each, *home*'s biggest consumers."""
    head = f'freed {freed[0]} bytes and {freed[1]} files; still over [retention] pressure'
    if usage is None:
        return f'{head}; the quota is unreadable'
    lines = [f'{head} on {usage.binding(*freed)}: {usage.text()}']
    heavy = consumers(home, root) if home is not None else []
    lines += [f'- {path}: {n} files' + ('' if mine else ' (not forge-owned, not touched)') for path, n, mine in heavy]
    return '\n'.join(lines)


def files_first[T](items: Sequence[T], path: Callable[[T], Path]) -> list[T]:
    """*items* grouped by their path's NAME (a run with its tree), the group holding the most files first.

    The sort is stable, so groups that tie keep the order they came in (retention's: oldest first).
    """
    groups: dict[str, list[T]] = {}
    for item in items:
        groups.setdefault(path(item).name, []).append(item)
    held = {name: sum(count_files(path(i)) for i in group if path(i).exists()) for name, group in groups.items()}
    return [item for name in sorted(groups, key=lambda name: -held[name]) for item in groups[name]]


def extended(path: Path) -> str:
    r"""*path* as the OS opens it past MAX_PATH: ``\\?\<absolute>`` on Windows, the plain absolute path elsewhere."""
    full = str(Path(path).absolute())
    if os.name != 'nt' or full.startswith('\\\\'):  # already extended, or a UNC share left as given
        return full
    return f'\\\\?\\{full}'


def remove_tree(path: Path) -> None:
    """Remove the directory *path* whatever it holds: a path past MAX_PATH, a read-only file; absent is done.

    THE ONE REMOVAL PATH (2026-10-21): a producer's tree held a ``.venv`` deeper than 260 characters,
    ``git worktree remove`` failed with ``Filename too long`` and left debris that blocked the next add. Through
    :func:`extended` no host setting (``LongPathsEnabled``, ``core.longpaths``) is needed.
    """
    target = extended(path)
    if os.path.lexists(target):
        shutil.rmtree(target, onexc=writable)


#: What a running process maps on Windows: a held one refuses its deletion -- after rmtree removed what came before it.
MAPPED_SUFFIXES: Final = frozenset({'.exe', '.dll', '.pyd'})


def refuses_write(path: Path) -> bool:
    """Whether the OS refuses to open *path* for writing: Windows' probe for a mapped image; it changes nothing."""
    try:
        os.close(os.open(extended(path), os.O_RDWR | (os.O_BINARY if sys.platform == 'win32' else 0)))
    except PermissionError:
        return True
    except OSError:
        return False
    return False


#: The held-image probe of this OS: Windows refuses to delete a mapped image; POSIX deletes it (the holder keeps the
#: inode), so there is nothing to probe -- ``None``.
HELD_PROBE: Final[Callable[[Path], bool] | None] = refuses_write if os.name == 'nt' else None


def loaded_images() -> frozenset[str]:
    """Every image path (``os.path.normcase``) a process on this Windows box maps: each one's loaded modules.

    A process this user cannot open (another user's, an elevated one) is not seen.
    """
    import ctypes  # noqa: PLC0415 -- Windows only
    from ctypes import wintypes  # noqa: PLC0415

    psapi = ctypes.WinDLL('psapi')
    kernel32 = ctypes.WinDLL('kernel32')
    kernel32.OpenProcess.restype = wintypes.HANDLE
    pids = (wintypes.DWORD * 8192)()
    got = wintypes.DWORD()
    psapi.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(got))
    images: set[str] = set()
    name = ctypes.create_unicode_buffer(32768)
    for pid in pids[: got.value // ctypes.sizeof(wintypes.DWORD)]:
        handle = kernel32.OpenProcess(0x1000 | 0x0010, 0, pid)  # QUERY_LIMITED_INFORMATION | VM_READ
        if not handle:
            continue
        try:
            modules = (wintypes.HMODULE * 4096)()
            need = wintypes.DWORD()
            if not psapi.EnumProcessModulesEx(handle, modules, ctypes.sizeof(modules), ctypes.byref(need), 0x03):
                continue
            for module in modules[: min(need.value, ctypes.sizeof(modules)) // ctypes.sizeof(wintypes.HMODULE)]:
                if psapi.GetModuleFileNameExW(handle, wintypes.HMODULE(module), name, len(name)):
                    images.add(os.path.normcase(name.value.removeprefix('\\\\?\\')))
        finally:
            kernel32.CloseHandle(handle)
    return frozenset(images)


#: The image census of this OS: Windows' loaded modules; POSIX has no held-image probe to correct -- ``None``.
LOADED_IMAGES: Final[Callable[[], Collection[str]] | None] = loaded_images if os.name == 'nt' else None


def held_file(
    tree: Path,
    probe: Callable[[Path], bool] | None = HELD_PROBE,
    loaded: Callable[[], Collection[str]] | None = LOADED_IMAGES,
) -> Path | None:
    """The first executable image under *tree* a process holds THROUGH *tree*, else ``None``: removal would stop midway.

    Windows refuses to delete -- and to open for writing -- an image a process maps (a running ``python.exe``, a
    loaded ``.dll`` or ``.pyd``), yet lets its directory be renamed and every other file be deleted, so a removal
    that meets one has already gutted the tree (measured 2026-12-04: a venv left with only its running interpreter).
    *probe* says whether one file refuses (:data:`HELD_PROBE`, this OS's; ``None`` probes nothing). A read-only file
    is not probed (:func:`writable` makes it writable for the removal).

    A HARDLINKED file (uv links site-packages from its cache) refuses the write-open through EVERY link while any
    process maps any one of them, yet Windows deletes a link nothing maps through (measured 2026-12-06): for it the
    refusal is not evidence, and the file is held only when *loaded* (:data:`LOADED_IMAGES`, the image census)
    names its path inside *tree*.
    """
    if probe is None or not Path(tree).is_dir():
        return None
    images: set[str] | None = None
    for path in Path(tree).rglob('*'):
        if path.suffix.lower() not in MAPPED_SUFFIXES or not os.access(path, os.W_OK) or not path.is_file():
            continue
        if not probe(path):
            continue
        if loaded is None or path.stat().st_nlink < 2:  # noqa: PLR2004 -- one link: the refusal is this tree's
            return path
        if images is None:  # a junction (``.venv``) leads to the same file: compare the resolved paths
            images = {_resolved(Path(image)) for image in loaded()}
        if _resolved(path) in images:
            return path
    return None


def _resolved(path: Path) -> str:
    """*path* with every link resolved, case-folded as this OS compares paths."""
    return os.path.normcase(path.resolve())


#: The removals ``onexc`` may retry with *path* alone; any other failing call (``os.open`` of a directory under
#: Python 3.14's fd walk, ``os.scandir``, ``os.lstat``) takes more than a path and is never called back.
_RETRIED: Final = frozenset({os.unlink, os.remove, os.rmdir})


def writable(func: Callable[..., Any], path: str, exc: BaseException) -> None:
    """``rmtree``'s ``onexc``: make *path* writable and retry its removal -- a read-only git object on Windows.

    A directory the walk could not open or list (an owner-read-only one on a cluster home) is made owner-rwx and
    removed again whole; any other failure is re-raised as it came, never retried with the wrong arguments.
    """
    if func in _RETRIED:
        Path(path).chmod(stat.S_IWRITE)  # a read-only git object on Windows
        func(path)
        return
    if isinstance(exc, PermissionError) and Path(path).is_dir() and not Path(path).is_symlink():
        Path(path).chmod(stat.S_IRWXU)
        shutil.rmtree(path, onexc=writable)
        return
    raise exc


if __name__ == '__main__':
    _home = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home()
    for _line in (volume_text(_home), *(f'{_gib(size):>12}  {path}' for path, size in largest(_home))):
        emit(_line)
