"""THE IR VERSION STAMP: the version a landing DERIVES and writes into its merge commit (user rulings D220, D221).

No branch edits the version. A door that lands on the integration branch builds its merge commit's tree, asks
:func:`stamp` -- the class of the change from the landing BASE (the integration tip it merges onto, never the
branch's merge base) to the merged tree (:func:`dev_lab.dev.irversion.classify`) -- and, when it answers, writes the
stepped version into ``[tool.dev_lab.ir_schema] version_file`` (:func:`stamped_tree`) and the trailer
``IR-Schema-Version: x.y.z (CLASS)`` into the message (:func:`stamped_message`; audit only, nothing reads it). Two
landings racing for the same tip serialize at the non-forced push: the loser refetches and stamps again from the new
tip (:mod:`dev_lab.dev.stampedland`), so the numbers follow landing order.

THE STEP (D221, Cargo's 0.x convention): while the version is below 1.0.0 a breaking (MAJOR-class) change steps
MINOR and any other change steps PATCH; from 1.0.0 on, semver. A MAJOR step -- 0.x to 1.0.0, or N to N+1 -- is NEVER
derived: it is the branch's explicit opt-in, a commit trailer ``IR-Schema-Major: <reason>`` (PROPOSED, D221) on a
commit the landing brings (:func:`declared_major`). From 1.0.0 on, a MAJOR-class change landing WITHOUT it is
refused, :class:`MajorUndeclared` (``IR-SCHEMA-MAJOR-UNDECLARED``, PROPOSED): stepping MINOR would hide a break
from semver's readers, and stepping MAJOR is the opt-in's alone.

THE BACKSTOP: ``integrate promote`` replays the stamp over every first-parent commit it would carry to the trunk
(:func:`replay`); a commit whose version file is not what the stamp derives is ``IR-VERSION-UNSTAMPED``, naming it.
"""

from __future__ import annotations

import shutil
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev._ir_version_file import KEY, parse_version
from dev_lab.dev.harness import child_env
from dev_lab.dev.irversion import Level, at_revision, classify

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Mapping

__all__ = [
    'MAJOR_TRAILER',
    'MAJOR_UNDECLARED',
    'TRAILER',
    'UNSTAMPED',
    'MajorUndeclared',
    'Stamp',
    'declared_major',
    'declares_stamp',
    'next_version',
    'replay',
    'stamp',
    'stamped_message',
    'stamped_tree',
]

#: The audit trailer every stamped merge commit carries (D221).
TRAILER: Final = 'IR-Schema-Version'
#: PROPOSED (D221): the one hand-declared step, a MAJOR opt-in, as a commit trailer naming its reason.
MAJOR_TRAILER: Final = 'IR-Schema-Major'
#: PROPOSED (D221): a MAJOR-class change from 1.0.0 on that declares no :data:`MAJOR_TRAILER`.
MAJOR_UNDECLARED: Final = 'IR-SCHEMA-MAJOR-UNDECLARED'
#: The promote backstop's refusal (D221).
UNSTAMPED: Final = 'IR-VERSION-UNSTAMPED'
_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 120.0
_BLOB_MODE: Final = '100644'


class MajorUndeclared(ValueError):
    """A MAJOR-class change at or above 1.0.0 with no ``IR-Schema-Major`` opt-in: the landing refuses it by name."""


@dataclass(frozen=True)
class Stamp:
    """What a landing writes: the change's *level* (MAJOR on the opt-in), the *version* text and the file's *path*."""

    level: Level
    version: str
    path: str

    @property
    def trailer(self) -> str:
        """``IR-Schema-Version: x.y.z (CLASS)``."""
        return f'{TRAILER}: {self.version} ({self.level.name})'


def declares_stamp(pyproject: str) -> bool:
    """Whether *pyproject*'s text declares an IR ``version_file``: a landing there may have a version to stamp."""
    try:
        table = tomllib.loads(pyproject)
    except tomllib.TOMLDecodeError:
        return False
    return bool(table.get('tool', {}).get('dev_lab', {}).get('ir_schema', {}).get(KEY))


def next_version(version: tuple[int, int, int], level: Level, *, major: bool = False) -> tuple[int, int, int]:
    """*version* stepped for a change of *level*; *major*: the declared opt-in, the next major whatever the class.

    Below 1.0.0 a MAJOR-class change steps MINOR and any other steps PATCH (D221); from 1.0.0, semver. ``NONE``
    with no opt-in keeps *version*.
    """
    first, minor, patch = version
    if major:
        return first + 1, 0, 0
    if level == Level.NONE:
        return version
    if first == 0:
        return (0, minor + 1, 0) if level == Level.MAJOR else (0, minor, patch + 1)
    return {Level.MAJOR: (first + 1, 0, 0), Level.MINOR: (first, minor + 1, 0)}.get(level, (first, minor, patch + 1))


def _text(version: tuple[int, int, int]) -> str:
    return '.'.join(map(str, version))


def stamp(
    root: Path, base: str, merged_tree: str, *, major: str = '', env: Mapping[str, str] | None = None
) -> Stamp | None:
    """The version landing *merged_tree* onto *base* writes; ``None`` when nothing is to be written.

    ``None``: *base* holds no stamp base (no IR, or a declaration from before D220), the merged tree declares no IR,
    or the change is ``NONE`` with no *major* opt-in (its reason). *root* is any git directory holding both.
    """
    old = at_revision(root, base, env)
    new = at_revision(root, merged_tree, env)
    if old is None or new is None:
        return None
    change = classify(old, new)
    level = change.level
    if level == Level.MAJOR and not major and old.declaration.version[0] >= 1:
        msg = (f'{MAJOR_UNDECLARED}: the change is MAJOR ({"; ".join(change.why)}) on {old.declaration.version_text}, '
               f'and a MAJOR step is never derived (D221) -- declare it on a commit of the branch with the trailer '
               f'`{MAJOR_TRAILER}: <reason>`, or make the change additive')  # fmt: skip
        raise MajorUndeclared(msg)
    stepped = next_version(old.declaration.version, level, major=bool(major))
    if stepped == old.declaration.version:
        return None
    return Stamp(Level.MAJOR if major else level, _text(stepped), new.declaration.version_file)


def _git(
    root: Path, *args: str, env: Mapping[str, str] | None = None, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    return _door.run([_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8',
                     errors='replace', check=False, timeout=_GIT_TIMEOUT_S, input=stdin,
                     env=None if env is None else dict(env))  # fmt: skip


def declared_major(root: Path, base: str, head: str, env: Mapping[str, str] | None = None) -> str:
    """The reason of the first ``IR-Schema-Major:`` trailer on a commit of *base*..*head*; ``''`` when none."""
    fmt = f'--format=%(trailers:key={MAJOR_TRAILER},valueonly,separator=%x1f)'
    done = _git(root, 'log', fmt, f'{base}..{head}', env=env)
    found = [value.strip() for value in done.stdout.replace('\x1f', '\n').splitlines() if value.strip()]
    return found[0] if done.returncode == 0 and found else ''


def stamped_tree(root: Path, tree: str, found: Stamp, env: Mapping[str, str] | None = None) -> str:
    """*tree* with *found*'s version file holding its version: a scratch index, nothing checked out."""
    base_env = child_env(env or {})
    blob = _git(root, 'hash-object', '-w', '--stdin', env=base_env, stdin=f'{found.version}\n')
    if blob.returncode != 0:
        msg = f'the version blob could not be written: {blob.stderr.strip()[-300:]}'
        raise OSError(msg)
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}irstamp-') as held:
        index = child_env(base_env, {'GIT_INDEX_FILE': str(Path(held) / 'index')})
        steps = (
            ('read-tree', tree),
            ('update-index', '--add', '--cacheinfo', f'{_BLOB_MODE},{blob.stdout.strip()},{found.path}'),
            ('write-tree',),
        )
        written = ''
        for step in steps:
            done = _git(root, *step, env=index)
            if done.returncode != 0:
                msg = f'git {step[0]} failed stamping {found.path}: {done.stderr.strip()[-300:]}'
                raise OSError(msg)
            written = done.stdout.strip()
        return written


def stamped_message(message: str, found: Stamp | None) -> str:
    """*message* with *found*'s trailer appended (a trailer block of its own when the message has none)."""
    if found is None:
        return message
    body = message.rstrip('\n')
    last = body.rsplit('\n\n', 1)[-1]
    trailers = '\n\n' not in body or not all(': ' in line for line in last.splitlines() if line)
    return f'{body}\n\n{found.trailer}\n' if trailers else f'{body}\n{found.trailer}\n'


def _version_at(root: Path, commit: str, path: str) -> tuple[int, int, int] | None:
    done = _git(root, 'show', f'{commit}:{path}')
    return parse_version(done.stdout) if done.returncode == 0 else None


def replay(root: Path, trunk: str, found: str) -> list[str]:
    """``IR-VERSION-UNSTAMPED`` per first-parent commit of *trunk*..*found* whose version file the stamp disowns.

    Each commit is judged against its first parent, as the door that landed it stamped: the version file must hold
    the parent's version stepped by the class (:func:`stamp`, with the opt-in its commits declare) -- unchanged when
    nothing is due. A parent with no stamp base (before D220) is not judged.
    """
    listed = _git(root, 'rev-list', '--first-parent', '--reverse', '--parents', f'{trunk}..{found}')
    out: list[str] = []
    for line in listed.stdout.splitlines() if listed.returncode == 0 else ():
        commit, parent, *_ = (*line.split(), '')
        old = at_revision(root, parent) if parent else None
        if old is None:
            continue
        try:
            due = stamp(root, parent, commit, major=declared_major(root, parent, commit))
        except MajorUndeclared as undeclared:
            out.append(f'{UNSTAMPED}: {commit[:12]} landed unstamped: {undeclared}')
            continue
        want = old.declaration.version if due is None else parse_version(due.version)
        path = old.declaration.version_file if due is None else due.path
        have = _version_at(root, commit, path)
        if have != want:
            subject = _git(root, 'log', '-1', '--format=%s', commit).stdout.strip()
            out.append(
                f'{UNSTAMPED}: {commit[:12]} ({subject}) holds {path} = {_text(have) if have else "(none)"}, the '
                f'stamp from {parent[:12]} is {_text(want) if want else "(none)"}: it reached the integration branch '
                f'through no stamping door (forge merge ready, pr breakglass) or its head edited {path}. Door: '
                f"promote below it (integrate promote --newest passes over it), or the user's emergency door "
                f'integrate promote <sha> --breakglass --reason "..."'
            )
    return out


# ORIGINAL: 2026-12-13, D220/D221: the IR version derived at landing, stamped into the merge commit
__provenance__ = ('original',)
