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

THE CATCH-UP (PROPOSED): a landing that reached the branch unstamped is settled, never rewritten, by a later commit
changing no schema that writes exactly the version the unstamped one was due and declares it with the trailer
``IR-Schema-Settles: <sha>`` (:data:`SETTLES_TRAILER`) beside its stamp trailer; ``python -m dev_lab.dev.irschema
settle <sha>`` writes both (:func:`catch_up`). The replay then judges neither; a catch-up with the wrong version, or
naming a commit that was not unstamped, is ``IR-VERSION-SETTLE-REFUSED`` (:data:`SETTLE_REFUSED`, PROPOSED).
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
    'SETTLES_TRAILER',
    'SETTLE_REFUSED',
    'TRAILER',
    'UNSTAMPED',
    'MajorUndeclared',
    'Stamp',
    'catch_up',
    'declared_major',
    'declared_settles',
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
#: PROPOSED: the catch-up's trailer, naming the unstamped landing it settles.
SETTLES_TRAILER: Final = 'IR-Schema-Settles'
#: PROPOSED: a declared catch-up the replay cannot accept (wrong version, or nothing unstamped to settle).
SETTLE_REFUSED: Final = 'IR-VERSION-SETTLE-REFUSED'
_SETTLE: Final = 'python -m dev_lab.dev.irschema settle'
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


def _trailers(root: Path, key: str, base: str, head: str, env: Mapping[str, str] | None = None) -> list[str]:
    done = _git(root, 'log', f'--format=%(trailers:key={key},valueonly,separator=%x1f)', f'{base}..{head}', env=env)
    found = [value.strip() for value in done.stdout.replace('\x1f', '\n').splitlines() if value.strip()]
    return found if done.returncode == 0 else []


def declared_major(root: Path, base: str, head: str, env: Mapping[str, str] | None = None) -> str:
    """The reason of the first ``IR-Schema-Major:`` trailer on a commit of *base*..*head*; ``''`` when none."""
    return next(iter(_trailers(root, MAJOR_TRAILER, base, head, env)), '')


def declared_settles(root: Path, base: str, head: str, env: Mapping[str, str] | None = None) -> list[str]:
    """The commits the ``IR-Schema-Settles:`` trailers of *base*..*head* name (as written)."""
    return _trailers(root, SETTLES_TRAILER, base, head, env)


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


@dataclass(frozen=True)
class _Judged:
    """A first-parent *commit* the stamp disowns: *want* its due version (``None``: a MAJOR refusal in *why*)."""

    commit: str
    parent: str
    path: str
    have: tuple[int, int, int] | None
    want: tuple[int, int, int] | None
    due: Stamp | None
    why: str


def _judge(root: Path, commit: str, parent: str) -> _Judged | None:
    """*commit* judged against *parent* as its landing door stamped it; ``None`` when it holds its due version."""
    old = at_revision(root, parent) if parent else None
    if old is None:
        return None
    try:
        due = stamp(root, parent, commit, major=declared_major(root, parent, commit))
    except MajorUndeclared as undeclared:
        return _Judged(commit, parent, old.declaration.version_file, None, None, None, str(undeclared))
    want = old.declaration.version if due is None else parse_version(due.version)
    path = old.declaration.version_file if due is None else due.path
    have = _version_at(root, commit, path)
    return None if have == want else _Judged(commit, parent, path, have, want, due, '')


def _unstamped(root: Path, judged: _Judged) -> str:
    if judged.want is None:
        return f'{UNSTAMPED}: {judged.commit[:12]} landed unstamped: {judged.why}'
    subject = _git(root, 'log', '-1', '--format=%s', judged.commit).stdout.strip()
    have, want = _text(judged.have) if judged.have else '(none)', _text(judged.want)
    settle = '' if judged.due is None else f'{_SETTLE} {judged.commit[:12]} (a catch-up commit settling it), '
    return (
        f'{UNSTAMPED}: {judged.commit[:12]} ({subject}) holds {judged.path} = {have}, the stamp from '
        f'{judged.parent[:12]} is {want}: it reached the integration branch through no stamping door (forge merge '
        f'ready, pr breakglass) or its head edited {judged.path}. Door: {settle}promote below it (integrate promote '
        f'--newest passes over it), or the user\'s emergency door integrate promote <sha> --breakglass --reason "..."'
    )


def _settle(root: Path, judged: _Judged | None, named: str, earlier: dict[str, _Judged | None]) -> str | _Judged:
    """The unstamped landing *named* that *judged*'s catch-up settles, or why the catch-up is refused."""
    resolved = _git(root, 'rev-parse', '--verify', '--quiet', f'{named}^{{commit}}').stdout.strip()
    target = earlier.get(resolved)
    if resolved not in earlier:
        return f'it names {named}, which is no earlier first-parent commit of the range'
    if target is None or target.due is None:
        return f'it names {named}, which holds the version its landing derived: there is nothing to settle'
    if judged is not None and judged.due is not None:
        return 'it changes the schema itself: a catch-up changes nothing but the version file'
    have = _version_at(root, judged.commit, target.path) if judged else None
    if judged is None or have != target.want:
        held = _text(have) if have else '(unchanged)'
        return f'it writes {target.path} = {held}, and {named} was due exactly {_text(target.want or (0, 0, 0))}'
    return target


def replay(root: Path, trunk: str, found: str) -> list[str]:
    """``IR-VERSION-UNSTAMPED`` per first-parent commit of *trunk*..*found* whose version file the stamp disowns.

    Each commit is judged against its first parent, as the door that landed it stamped: the version file must hold
    the parent's version stepped by the class (:func:`stamp`, with the opt-in its commits declare) -- unchanged when
    nothing is due. A parent with no stamp base (before D220) is not judged. A commit declaring
    ``IR-Schema-Settles: <sha>`` is a catch-up: when valid it and the landing it names are both accepted, else it is
    ``IR-VERSION-SETTLE-REFUSED`` naming why.
    """
    listed = _git(root, 'rev-list', '--first-parent', '--reverse', '--parents', f'{trunk}..{found}')
    earlier: dict[str, _Judged | None] = {}
    refused: dict[str, str] = {}
    for line in listed.stdout.splitlines() if listed.returncode == 0 else ():
        commit, parent, *_ = (*line.split(), '')
        judged = _judge(root, commit, parent)
        for named in declared_settles(root, parent, commit) if parent else ():
            settled = _settle(root, judged, named, earlier)
            if isinstance(settled, str):
                refused[commit] = (f'{SETTLE_REFUSED}: {commit[:12]} declares {SETTLES_TRAILER}: {named}, but '
                                   f'{settled}. Door: revert it, then {_SETTLE} <the unstamped sha> writes the due '
                                   f'version and its trailers')  # fmt: skip
            else:
                refused.pop(settled.commit, None)
                judged = None
        if judged is not None:
            refused.setdefault(commit, _unstamped(root, judged))
        earlier[commit] = judged
    return list(refused.values())


def catch_up(root: Path, unstamped: str) -> tuple[Stamp, str]:
    """The stamp *unstamped* (a first-parent landing that skipped its stamp) was due and the catch-up's trailers.

    Refuses by :data:`SETTLE_REFUSED` (``ValueError``) a commit that holds its due version or whose due is a MAJOR
    refusal. The caller writes the stamp's version into its version file and commits with the trailers.
    """
    commit = _git(root, 'rev-parse', '--verify', '--quiet', f'{unstamped}^{{commit}}').stdout.strip()
    parent = _git(root, 'rev-parse', '--verify', '--quiet', f'{commit}^1').stdout.strip() if commit else ''
    judged = _judge(root, commit, parent) if parent else None
    if judged is None or judged.due is None:
        why = judged.why if judged is not None and judged.why else 'it holds the version its landing derived'
        msg = f'{SETTLE_REFUSED}: {unstamped} has nothing to settle: {why}'
        raise ValueError(msg)
    return judged.due, f'{judged.due.trailer}\n{SETTLES_TRAILER}: {commit}'


# ORIGINAL: 2026-12-13, D220/D221: the IR version derived at landing, stamped into the merge commit
__provenance__ = ('original',)
