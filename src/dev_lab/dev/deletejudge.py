"""LOSSLESS-DELETE's one judgment: whether deleting an origin branch at a given sha loses nothing.

Two callers ask it the same question. The door, ``branchprune delete`` (:func:`dev_lab.dev.branchdelete.delete`),
asks before it pushes a delete, of the tip its fresh fetch reads; the pre-push row ``lossless-delete``
(:mod:`dev_lab.dev.pushdelete`) asks of EVERY delete a push carries, of the sha git's own ref line names as the
remote's -- so a delete spelled any way (a ``$refs`` variable, ``xargs``, a script) meets the same judgment, and the
door's own push passes it with no exemption. Split from :mod:`dev_lab.dev.branchdelete` (2026-11-17), whose
docstring states the ruling: a branch goes only when every commit on it is on integration or on another live origin
branch or open PR head, or, by CONTENT, when no file its own commits wrote differs from integration, generated files
aside. A branch deleted in the same push holds nothing (*gone*), and a tag never holds anything (user ruling D22,
2026-11-17: "no tags -- merge or delete, never an archive tag").

A DERIVED branch (decision D23) is lossless whatever it carries: a machine branch whose whole content its producer
regenerates -- ``pr/relock``, the lock a relock rewrites off the integration tip -- is
declared in ``[tool.dev_lab.integrator] derived`` with the producer that regenerates it
(:class:`~dev_lab.dev.lanepolicy.Derived`). Declared, never a branch name in code: an undeclared branch that merely
looks machine-made is judged like any other, and holds nothing for another branch either, since it may go any time.

A USER'S ORDER TO DROP A BRANCH is the one delete this judgment does not decide (2026-11-24: a branch carrying a
private pre-GitHub history -- a second root -- that no merge may publish). ``branchprune discard <branch> --approved
"<the user's words>"`` (:func:`dev_lab.dev.branchdelete.discard`) writes a :func:`grant` for that branch at that sha in
the clone's git dir, pushes, and spends it; the pre-push row passes a lossy delete only when a grant names exactly its
branch and sha (:func:`granted`). A verdict names the roots the branch's own commits carry (:attr:`Verdict.roots`), so
a refusal of a second root can name that door.

A RE-LANDED BRANCH IS LANDED (user ruling D217, 2026-12-13: a branch superseded by a landed re-land is pruned
WITHOUT the user's words). Two facts make it so, each named in the prune record. Every commit on it that a holder
lacks has a patch-id equivalent already there (:func:`patch_landed`, ``git cherry``; merges excluded) -- the record
says :data:`EVERY_PATCH` -- or a MERGED PR's body carries ``Supersedes: <branch>``, judged by the sweep and
the landing cleanup (:mod:`dev_lab.dev._branch_supersede`) and passed at pre-push by a :func:`grant`; the record
says ``superseded by #N``. Anything else still needs the user's words: MERGE-OR-DELETE is not widened.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from dev_lab.dev._famfiles_registry import GENERATED
from dev_lab.dev.checkout import git_out
from dev_lab.dev.lanepolicy import Policy

__all__ = [
    'DISCARDED',
    'EVERY_PATCH',
    'LOSSY',
    'ORIGIN',
    'PROTECTED',
    'Verdict',
    'ancestry',
    'discarded',
    'grant',
    'granted',
    'judge',
    'landed',
    'landed_by',
    'patch_landed',
    'unlanded',
    'would_discard',
]

#: Where the fetched origin branches live.
ORIGIN: Final = 'refs/remotes/origin/'
#: Its refusals, each said once, here.
LOSSY: Final = '{branch}: refused -- {count} commit(s) exist on it alone ({commits}), with unlanded content in: {files}'
PROTECTED: Final = '{branch}: refused -- it is {why}, never deleted'
DISCARDED: Final = (
    '{branch}: refused -- {holder} holds its commits only as ancestors: merge {merge} kept none of its content in: '
    '{files} (each a blob the integration line never held; a stale snapshot it superseded does not count). Door: '
    'merge those files into the integration branch, or the user approves the discard (branchset --discard)'
)
_UNFETCHED: Final = '{branch}: refused -- {sha} is not a commit this clone holds, so what it carries is unknown'
_FIRST: Final = 5
#: The container of a branch whose every own patch a holder already carries (D217); ``{holder}`` names it.
EVERY_PATCH: Final = 'every patch already on the trunk ({holder})'


def landed_by(root: Path, sha: str, holders: Sequence[str], files: Sequence[str], integration: str) -> str:
    """Why *sha* is landed though no holder is its ancestor; ``''``: it is not.

    By content when its own commits left no file *files* names unlanded, else when every patch is on a holder
    (:func:`patch_landed`).
    """
    return patch_landed(root, sha, holders) if files else f'{integration} (by content: no content it lacks)'


def patch_landed(root: Path, sha: str, holders: Sequence[str]) -> str:
    """The first of *holders* whose patches cover *sha*'s own, as :data:`EVERY_PATCH`; ``''`` when none does.

    A holder (an origin branch name) covers *sha* when it carries a patch-id equivalent of EVERY non-merge commit
    *sha* has that it lacks (``git cherry`` shows only ``-``); never when *sha* has no such commit (nothing to be
    equivalent: never vacuously landed). Fails closed: git failing answers ``''``.
    """
    for holder in holders:
        marks = git_out(root, 'log', '--no-merges', '--cherry-mark', '--right-only', '--format=%m',
                        f'{ORIGIN}{holder}...{sha}')  # fmt: skip
        if marks is not None and (seen := set(marks.split())) and seen == {'='}:
            return EVERY_PATCH.format(holder=holder)
    return ''


@dataclass(frozen=True)
class Verdict:
    """What LOSSLESS-DELETE judged of one branch: its tip, the container holding it, or why it is kept."""

    branch: str
    sha: str = ''
    container: str = ''
    lost: tuple[str, ...] = ()
    refused: str = ''
    roots: tuple[str, ...] = ()
    superseded: int = 0


def judge(
    root: Path, policy: Policy, branch: str, sha: str, *, open_heads: dict[str, int], gone: Collection[str] = ()
) -> Verdict:
    """Whether deleting origin's *branch* at *sha* loses nothing; read from the fetched remote-tracking refs.

    Lossless when *policy* declares *branch* derived; else when every commit on it is on integration, or on another
    live origin branch or open PR head -- never one of the branches *gone* with it, nor a derived one -- else, by
    content, when its own commits wrote a file (:func:`wrote_nothing`) and none differs from integration
    (:func:`unlanded`). FAILS CLOSED: a *sha* this clone does not hold is refused, never judged empty.
    """
    if why := _protected(policy, branch, open_heads):
        return Verdict(branch, refused=PROTECTED.format(branch=branch, why=why))
    producers = {row.branch: row.producer for row in policy.derived}
    if branch in producers:
        return Verdict(branch, sha, container=f'its producer {producers[branch]} (derived: regenerated, never lost)')
    if not sha or git_out(root, 'cat-file', '-e', f'{sha}^{{commit}}') is None:
        why = _UNFETCHED.format(branch=branch, sha=sha[:12]) if sha else f'{branch}: not on origin (gone already)'
        return Verdict(branch, sha, refused=why)
    listed = (git_out(root, 'for-each-ref', '--format=%(refname)', ORIGIN) or '').split()
    skipped = {branch, 'HEAD', *gone, *producers}
    others = [name for name in (ref.removeprefix(ORIGIN) for ref in listed) if name not in skipped]
    others.sort(key=lambda name: (name != policy.integration, name not in open_heads, name))
    if held := _held(root, branch, sha, others, open_heads):
        return held
    lost = (git_out(root, 'rev-list', sha, '--not', *(f'{ORIGIN}{name}' for name in others)) or '').split()
    nothing = bool(lost) and wrote_nothing(root, sha, others)
    files = unlanded(root, sha, others, policy.integration, exempt=GENERATED) if lost else ()
    holders = [name for name in (policy.integration, policy.trunk) if name not in skipped]
    patches = patch_landed(root, sha, holders) if files and not nothing else ''
    if (not files and not nothing) or patches:
        by_content = f'{policy.integration} (by content: no content {policy.integration} lacks)'
        held = by_content if lost else 'the union of the other origin branches'
        return Verdict(branch, sha, container=patches or held)
    shown = ', '.join(one[:12] for one in lost[:_FIRST]) + (' ...' if len(lost) > _FIRST else '')
    lossy = LOSSY.format(branch=branch, count=len(lost), commits=shown, files=', '.join(files))
    refused = NOTHING_LANDED.format(branch=branch) if nothing else lossy
    others_refs = (f'{ORIGIN}{name}' for name in others)
    roots = (git_out(root, 'rev-list', '--max-parents=0', sha, '--not', *others_refs) or '').split()
    return Verdict(branch, sha, lost=tuple(lost), refused=refused, roots=tuple(roots))


def _held(root: Path, branch: str, sha: str, others: Sequence[str], open_heads: dict[str, int]) -> Verdict | None:
    """The first of *others* holding *sha* as an ancestor: its container, or a refusal when only a discard holds it."""
    for name in others:
        if git_out(root, 'merge-base', '--is-ancestor', sha, f'{ORIGIN}{name}') is None:
            continue
        if dropped := discarded(root, sha, f'{ORIGIN}{name}'):
            merge, files = dropped
            lost = tuple((git_out(root, 'rev-list', sha, f'^{merge}^1') or '').split())
            refused = DISCARDED.format(branch=branch, holder=name, merge=merge[:12], files=', '.join(files))
            return Verdict(branch, sha, lost=lost, refused=refused)
        label = f'open PR #{open_heads[name]} ({name})' if name in open_heads else name
        return Verdict(branch, sha, container=label)
    return None


def would_discard(root: Path, sha: str, integration: str) -> str:
    """What dropping the branch at *sha* discards, as one line the user approves or not: its commits and files.

    Its commits are those *integration* lacks -- or, when only a content-neutral merge made them ancestors
    (:func:`discarded`), those that merge brought in -- and its files the ones whose content *integration* lacks.
    """
    holder = f'{ORIGIN}{integration}'
    ancestor = git_out(root, 'merge-base', '--is-ancestor', sha, holder) is not None
    dropped = discarded(root, sha, holder) if ancestor else None
    if dropped is not None:
        merge, files = dropped
        commits = (git_out(root, 'rev-list', '--no-merges', sha, f'^{merge}^1') or '').split()
    else:
        commits = (git_out(root, 'rev-list', '--no-merges', sha, '--not', holder) or '').split()
        files = unlanded(root, sha, [integration], integration, exempt=frozenset()) if commits else ()
    shown = ', '.join(one[:12] for one in commits[:_FIRST]) + (' ...' if len(commits) > _FIRST else '')
    return f'{len(commits)} commit(s) ({shown or "none"}) with content in: {", ".join(files) or "none"}'


def landed(
    root: Path, sha: str, holders: Sequence[str], *, ancestors: Mapping[str, frozenset[str]] | None = None
) -> bool:
    """*sha* is an ancestor of one of *holders*, and the merge bringing it there kept its content (:func:`discarded`).

    The landed predicate every survey, policy and queue reads: ancestry alone reads an ``-s ours`` discard as landed.
    *ancestors* (:func:`ancestry`) answers the ancestry of many shas without a git process each.
    """

    def under(holder: str) -> bool:
        if ancestors is not None and holder in ancestors:
            return sha in ancestors[holder]
        return git_out(root, 'merge-base', '--is-ancestor', sha, holder) is not None

    return any(under(holder) and discarded(root, sha, holder) is None for holder in holders)


def ancestry(root: Path, holders: Sequence[str], refs: str) -> dict[str, frozenset[str]]:
    """``{holder: the tips under *refs* it contains}`` -- ONE ``for-each-ref --merged`` per holder, not one per ref.

    A holder git cannot answer for is left out, so :func:`landed` asks it per sha.
    """
    found: dict[str, frozenset[str]] = {}
    for holder in holders:
        listed = git_out(root, 'for-each-ref', f'--merged={holder}', '--format=%(objectname)', refs)
        if listed is not None:
            found[holder] = frozenset(listed.split())
    return found


def discarded(root: Path, sha: str, holder: str) -> tuple[str, tuple[str, ...]] | None:
    """The merge that brought *sha* into *holder* and the files of *sha*'s branch it threw away; ``None`` when none.

    ANCESTRY IS NOT LANDING (dev-lab #611). A content-neutral merge -- ``git merge -s ours``, or a resolution that took
    the base side of every file -- makes the branch's commits ancestors of *holder* while none of their content
    arrives, so ``merge-base --is-ancestor`` reads the work as landed. The LANDING MERGE is the oldest commit on
    *holder*'s first-parent chain that reaches *sha*; when *sha* is itself on that chain it landed directly. A file
    the branch changed since its merge base with the landing merge's first parent was DISCARDED when the merge kept
    the first parent's entry and that entry is not the branch's -- unless the branch's entry is a historical version on
    the first parent's line (:func:`_superseded`). A false "discarded" is safe; a false "landed" loses
    work. Fails closed: git failing to answer names every file the branch wrote.
    """
    chain = (git_out(root, 'rev-list', '--first-parent', '--ancestry-path', f'{sha}..{holder}') or '').split()
    if not chain:
        return None
    merge = chain[-1]
    first = git_out(root, 'rev-parse', '--verify', '--quiet', f'{merge}^1')
    if first is None or git_out(root, 'merge-base', '--is-ancestor', sha, first.strip()) is not None:
        return None  # sha is on holder's own first-parent chain: it landed directly
    base = (git_out(root, 'merge-base', first.strip(), sha) or '').strip()
    written = git_out(root, 'diff', '-z', '--name-only', '--no-renames', base, sha) if base else None
    if written is None:
        return merge, ("(git could not list the branch's files)",)
    paths = sorted(set(written.split('\0')) - {''})
    if not paths:
        return None
    trees = [_entries(root, rev, paths) for rev in (merge, f'{merge}^1', sha)]
    if any(tree is None for tree in trees):
        return merge, tuple(paths)
    kept, before, branch = (tree or {} for tree in trees)
    dropped = [path for path in paths if kept.get(path) == before.get(path) != branch.get(path)]
    files = tuple(sorted(set(dropped) - _superseded(root, first.strip(), dropped, branch)))
    return (merge, files) if files else None


#: How many paths one git call is handed: Windows' command line takes 32767 characters.
_PATHS_A_CALL: Final = 100


def _superseded(root: Path, line: str, paths: Sequence[str], branch: Mapping[str, str]) -> frozenset[str]:
    """The *paths* whose *branch* entry is a historical version on *line*: SUPERSEDED, NOT LOST.

    A lane carrying an old integration-side snapshot (its blob was once written on *line*, which later moved on)
    loses nothing when the landing merge keeps *line*'s newer entry; ``-m`` counts a blob a merge resolution wrote.
    A deleted path, or a blob that never appeared on *line*, is not superseded; git failing to answer supersedes
    nothing (fails closed).
    """
    wanted = {path: entry.split()[1] for path, entry in branch.items() if path in paths}
    if not wanted:
        return frozenset()
    names, said = sorted(wanted), list[str]()
    for at in range(0, len(names), _PATHS_A_CALL):
        some = names[at : at + _PATHS_A_CALL]
        raw = git_out(root, 'log', '-m', '--raw', '--no-abbrev', '--no-renames', '--format=', line, '--', *some)
        if raw is None:
            return frozenset()
        said += raw.splitlines()
    seen: set[tuple[str, str]] = set()
    for record in said:
        if not record.startswith(':') or '	' not in record:
            continue
        meta, path = record.split('	', 1)
        seen.add((path, meta.split()[3]))
    return frozenset(path for path, blob in wanted.items() if (path, blob) in seen)


def _grant_path(root: Path, branch: str) -> Path:
    common = (git_out(root, 'rev-parse', '--path-format=absolute', '--git-common-dir') or '').strip()
    return Path(common) / 'dev_lab' / 'discard' / f'{urllib.parse.quote(branch, safe="")}.grant'


@contextmanager
def grant(root: Path, branch: str, sha: str) -> Iterator[None]:
    """While open, the pre-push row passes the delete of *branch* at *sha* (:func:`granted`); spent on exit."""
    path = _grant_path(root, branch)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(sha, encoding='utf-8')
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def granted(root: Path, branch: str, sha: str) -> bool:
    """An open :func:`grant` names exactly *branch* at *sha*."""
    path = _grant_path(root, branch)
    return bool(sha) and path.is_file() and path.read_text(encoding='utf-8').strip() == sha


def _protected(policy: Policy, branch: str, open_heads: dict[str, int]) -> str:
    """What makes *branch* never deleted -- the integration branch, the trunk, an open PR head -- else ``''``."""
    if branch in {policy.integration, policy.trunk}:
        return 'the integration branch or the trunk'
    return f'the head of open PR #{open_heads[branch]}' if branch in open_heads else ''


#: Why a branch whose own commits wrote no path is never landed BY CONTENT: "no file differs" is vacuous for it.
NOTHING_LANDED: Final = '{branch}: kept -- its commits wrote nothing yet (a claim-only head); it is not landed'


def wrote_nothing(root: Path, sha: str, others: Sequence[str]) -> bool:
    """*sha*'s own commits (those *others* lack) wrote no path: a claim-only or net-empty head; FAILS CLOSED (False).

    The one guard every BY-CONTENT landed judge reads first: a branch that wrote nothing has landed nothing, so
    :func:`unlanded` coming back empty for it is vacuous, not a landing (claim-only PRs swept 2026-12-04).
    """
    tip_only = [sha, '--not', *(f'{ORIGIN}{name}' for name in others)]
    written = git_out(root, 'log', '-z', '--format=', '--name-only', '--cc', *tip_only)
    return written is not None and not {path.strip('\n') for path in written.split('\0')} - {''}


def unlanded(
    root: Path, sha: str, others: Sequence[str], integration: str, *, exempt: frozenset[str]
) -> tuple[str, ...]:
    """The files its own commits wrote whose tree entry at *sha* is not *integration*'s; FAILS CLOSED.

    The commits on *sha* alone name the files they wrote: a plain commit every file it changes, a merge only the
    files it resolved (``--cc``: differing from every parent), so a sync merge of integration names none. Of those,
    the *exempt* ones are set aside: LOSSLESS-DELETE passes the family's generated files
    (:data:`~dev_lab.dev._famfiles_registry.GENERATED`), regenerated rather than lost; the landed sweep passes
    none. Any other
    whose ``(mode, blob)`` at the tip differs from integration's -- added (even empty), changed, re-moded or deleted
    -- is unlanded. A file integration changed after the branch landed it is refused too: a branch-side edit and
    integration moving ahead are not told apart, because a false refusal is safe and a false delete is not. Paths
    travel NUL-separated (``-z``), never quoted, and git failing to answer refuses every candidate.
    """
    tip_only = [sha, '--not', *(f'{ORIGIN}{name}' for name in others)]
    written = git_out(root, 'log', '-z', '--format=', '--name-only', '--cc', *tip_only)
    if written is None:
        return ("(git could not list the branch's files)",)
    candidates = sorted({path.strip('\n') for path in written.split('\0')} - {''} - exempt)
    if not candidates:
        return ()
    entries = [_entries(root, rev, candidates) for rev in (f'{ORIGIN}{integration}', sha)]
    if entries[0] is None or entries[1] is None:
        return tuple(candidates)
    return tuple(path for path in candidates if entries[0].get(path) != entries[1].get(path))


def _entries(root: Path, rev: str, paths: Sequence[str]) -> dict[str, str] | None:
    """``{path: 'mode blob'}`` for *paths* in *rev*'s tree (absent ones omitted); ``None`` when git could not answer.

    The whole tree is listed and *paths* picked from it: handed to git by name, the 1539 files of one milestone passed
    the command line Windows takes, no tree was read, and a landed branch was refused as discarded (2026-12-31).
    """
    listed = git_out(root, 'ls-tree', '-r', '-z', '--full-tree', rev)
    if listed is None:
        return None
    wanted, found = set(paths), dict[str, str]()
    for record in filter(None, listed.split('\0')):
        meta, path = record.split('\t', 1)
        mode, _, blob = meta.split()
        if path in wanted:
            found[path] = f'{mode} {blob}'
    return found
