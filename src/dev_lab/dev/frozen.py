"""USER-FROZEN-FILES: a file or directory the user finalized keeps its content.

User rulings 2026-11-24: once the user finalizes a file it is FROZEN -- no modification. Freeze judges frozen CONTENT
only: which paths may exist at all is the layout allowlist's (``[layout]`` of ``layout.toml``), and memory's
append-only rule is :mod:`dev_lab.dev.memoryadds`'s -- neither is restated here. A repo opts in with
``[tool.dev_lab.freeze] repo = "<name>"`` in its ``pyproject.toml``; the facts are DATA in ONE file the table makes
mandatory, :data:`FREEZE_FILE` at the root, mapping a file to its git BLOB id and a directory to its git TREE id::

    [frozen]
    ".vscode/settings.json" = "<blob id>"
    "docs-src/guide" = "<tree id>"
    "freeze.toml" = "self"
    "src/pkg/schema" = { mode = "rows" }

A ``{ mode = "rows" }`` directory freezes no tree: each TOML row under it is frozen by its own ruling status (user
ruling v1-migration D401, :mod:`dev_lab.dev._frozen_rows`). A RULED row changes, and a row is promoted to RULED, only
under a ``User-Ruling: D<n>`` commit trailer citing the user's journaled words -- that ruling is the consent, no
receipt; a PROPOSED row is judged by its parse only. The ``commit-msg`` row ``frozen-rows`` judges the citations
against the task journal; the always-on check requires them present (a CI host may hold no ledger). Switching a path
to rows mode is itself a change of :data:`FREEZE_FILE`, approved by its receipt like any other.

THE APPROVAL IS THE USER'S CONSENT CODE, not who typed the file. The agent may draft :data:`FREEZE_FILE`; a changed
ROW of it (an entry's new object id, an added or deleted entry) takes effect only once :data:`RECEIPT_FILE` holds a
credential the consent issuer (:mod:`dev_lab.ops.consent`) signed for the action :data:`ACTION` covering that row
(PROPOSED per-row receipts, :mod:`dev_lab.dev._frozen_receipts`): a receipt names its rows and its subject is
``<repo> <sha256 of the canonical row set>``, or it approves a whole freeze file (``<repo> <sha256 of freeze.toml>``,
:func:`subject`) and covers every entry it holds. Every row is covered on its own, so unrelated rows never ride
together and a change of one row voids no other row's receipt. Only the user's TOTP code makes the issuer sign,
and every check verifies the signature offline against the declared issuer key
(:func:`dev_lab.ops.consent.client.public_key`), so an agent cannot approve itself. The freeze file freezes itself
as :data:`SELF`: its rows carry the facts, so a change of its comments alone needs no consent. Three layers
read this module (no server-side protection):

1. the agent hooks: the ``codeplace`` Write/Edit hook calls :func:`refuse_write`, and the shell deny row
   :mod:`dev_lab.dev._deny_frozen_row` asks :func:`main` ``--admit`` on a write-verb line -- a frozen file is never
   written by an agent;
2. the pre-commit row ``frozen-files`` (``main commit``) and the ``commit-msg`` row judge the INDEX, REFUSING only
   a commit on the registered trunk: on any other branch (each lands into integration) they SAY what they found and
   exit 0, since frozen receipts act at promotion, never at landing (user ruling D82, :data:`PROMOTION_NOTICE`;
   ``integrate promote`` refuses through :func:`dev_lab.dev._frozen_forum.unreceipted`);
3. the always-on family check :func:`check` judges the same index -- a CI checkout's index IS the pushed commit --
   and, like the hooks, reds only on the registered trunk; off it the finding is said and passes (D82).

The door for a change (user ruling 2026-12-03: draft first, wait for the receipt, then write) is three steps of this
module, so an agent never writes a frozen file by hand:

1. ``python -m dev_lab.dev.frozen draft <file> --from <path>`` stores the proposed bytes in the draft record
   (:data:`DRAFT_NAME`, a dated consent record) and drafts the matching :data:`FREEZE_FILE` row there (a file row
   takes the new blob id, a directory row its new tree id); repeat per file. A repo holding no :data:`FREEZE_FILE`
   yet drafts its FIRST freeze the same way: the draft starts from :data:`FIRST_FREEZE` (the file freezing only
   itself), and ``draft <file> --from <file>`` pins *file* as it stands.
2. ``python -m dev_lab.dev.frozen request [--row <path> ...] [--whole-file]`` writes the consent request for the
   changed rows no receipt covers yet (since the trunk; ``--row`` picks some, ``--whole-file`` approves the drafted
   freeze file whole) and names the grant; ``python -m dev_lab.dev.frozen receipt <credential.json>`` adds the signed
   credential to :data:`RECEIPT_FILE` with the rows it covers.
3. ``python -m dev_lab.dev.frozen apply`` writes the drafted files and freeze file once receipts cover every row the
   draft changes -- each row pins a drafted file's object id, so the receipts approve exactly those bytes.

PROVISIONAL GRANTS (user ruling v1-migration D656, :mod:`dev_lab.dev._frozen_forum`): on ``pr/<task>/integration``
a forum pass journaled in the task ledger stands in for the receipt -- ``apply --forum-pass <task>/D<n>`` writes the
draft, the commit carries ``Forum-Pass: <task>/D<n>`` -- and the user's receipt, collected afterwards in one batch,
gates only ``integrate promote``. Every layer still requires the freeze file to pin the changed bytes.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
import tempfile
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Final, cast

import lab_commons.launch as _launch
from lab_commons.log import emit

from dev_lab.dev import _frozen_forum, _frozen_receipts, _frozen_rows
from dev_lab.dev._frozen_index import InspectionFailed, index_object
from dev_lab.dev._frozen_manifest import RULE_ID, TABLE, UnnamedRepoError, declared, repo_name
from dev_lab.dev._frozen_shell import shell_targets
from dev_lab.dev._frozen_since import (
    GIT_TIMEOUT_S,
    GitTimedOut,
    branch_log,
    change_base,
    git,
    row_problems,
    rows_parse,
)
from dev_lab.dev.datedlog import CONSENT_BASE, CONSENT_KIND, dated_found, dated_log

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

__all__ = [
    'ACTION',
    'DRAFT_NAME',
    'FREEZE_FILE',
    'HAZARD',
    'LIVE_DOORS',
    'RECEIPT_FILE',
    'REMEDY',
    'RULE_ID',
    'SELF',
    'Freeze',
    'InspectionFailed',
    'check',
    'consent_problems',
    'credential_problems',
    'declared',
    'drafted',
    'frozen_paths',
    'index_object',
    'issuer_key',
    'judge',
    'main',
    'parse',
    'pinned_files',
    'refuse_write',
    'repo_name',
    'shell_targets',
    'subject',
]

FREEZE_FILE: Final = 'freeze.toml'
RECEIPT_FILE: Final = 'freeze.receipt.json'
ACTION: Final = 'repo.freeze.change'
SELF: Final = 'self'
_OID: Final = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
HAZARD: Final = 'a file or directory the user finalized is frozen: its content changes only with their consent.'
#: The dated records ``draft``, ``request`` and ``receipt`` keep their state in: the family's consent kind
#: (``output/logs/<yy>/<mm>/<dd>/consent/``, :data:`dev_lab.dev.datedlog.FAMILY_KINDS`), untracked output.
_BASE: Final = CONSENT_BASE
#: The draft record: ``{"freeze": <drafted freeze file>, "files": {<path>: <base64 bytes>}}`` until ``apply``; the
#: newest of any day is the draft, so a draft made today is applied tomorrow.
DRAFT_NAME: Final = 'frozen-draft.json'
#: What one request approves, by its subject digest, until ``receipt`` places it: ``frozen-approves-<digest>.json``.
_APPROVES: Final = 'frozen-approves-{digest}.json'
REMEDY: Final = (
    'Only the USER approves: `frozen draft <file> --from <path>`, `{python} -m dev_lab.dev.frozen request`, '
    '`{python} -m dev_lab.ops.consent grant <request.json>` (it says READY: only then ask for the code), '
    '`frozen receipt <credential.json>`, `frozen apply`; or a forum pass (D656).'
)
#: The live wall's second door line: the deny row's :data:`REMEDY` fits its one-line budget, and a refusal met at
#: write or commit time also names how the question reaches the user and the provisional pass's exact spelling.
LIVE_DOORS: Final = (
    'No receipt yet: `{python} -m dev_lab.dev.task ask "<question>" --frozen <path> --blocks <pr>`; on '
    'pr/<task>/integration, `frozen apply --forum-pass <task>/D<n>` and the trailer `Forum-Pass: <task>/D<n>` '
    f'(D656); a receipt commits as {RECEIPT_FILE}.'
)

#: Said when this kit cannot read the staged freeze file: a format newer than the venv's dev-lab (v1 D401) is the
#: measured cause, so the door is the venv following the lock.
UNREADABLE: Final = 'this environment cannot read it; if the file uses a newer format than its dev-lab knows'


@dataclass(frozen=True, slots=True)
class Freeze:
    """The declaration: frozen path -> git object id (file: blob, directory: tree, itself: :data:`SELF`).

    *rows*: the directories frozen per row (``{ mode = "rows" }``), judged by :mod:`dev_lab.dev._frozen_rows`.
    """

    frozen: Mapping[str, str]
    rows: frozenset[str] = frozenset()


def _python() -> str:
    from dev_lab.dev.venvpath import running_interpreter  # noqa: PLC0415 -- the remedy's interpreter, at refusal time

    return running_interpreter()


def _refusal(what: str) -> str:
    remedy = REMEDY.replace('{python}', _python())
    more = LIVE_DOORS.replace('{python}', _python())
    cause = f'{RULE_ID}: {what} -- {HAZARD}'
    return f'{cause}\nDoor: {remedy}\n{more}\ndetails: docs-src/dev/refusals.md#user-frozen-files (dev-lab)'


def parse(text: str) -> Freeze:
    """*text* of :data:`FREEZE_FILE` as a :class:`Freeze`; a malformed one raises ValueError naming the fault."""
    data = tomllib.loads(text)
    if unknown := sorted(set(data) - {'frozen'}):
        msg = f'{FREEZE_FILE} holds only [frozen], not {unknown}'
        raise ValueError(msg)
    raw = data.get('frozen')
    table: dict[str, object] = (
        {str(k): v for k, v in cast('dict[object, object]', raw).items()} if isinstance(raw, dict) else {}
    )
    rows = frozenset(p for p, v in table.items() if v == {'mode': _frozen_rows.MODE})
    frozen = {p: v for p, v in table.items() if isinstance(v, str)}
    if bad := sorted(set(table) - rows - set(frozen)):
        msg = f'{FREEZE_FILE}: [frozen] {bad} map to neither a git object id nor {{ mode = "{_frozen_rows.MODE}" }}'
        raise ValueError(msg)
    if bad := sorted(p for p, oid in frozen.items() if oid != SELF and not _OID.fullmatch(oid)):
        rows_said = ', '.join(f'"{p}" = "{frozen[p]}"' for p in bad)
        msg = (
            f'{FREEZE_FILE}: [frozen] row(s) {rows_said} carry neither a lowercase git object id (40 or 64 hex) nor '
            f'"{SELF}" (the freeze file itself) -- door: set each to `git rev-parse :<path>` and re-request consent'
        )
        raise ValueError(msg)
    if misplaced := sorted(p for p, oid in frozen.items() if oid == SELF and p != FREEZE_FILE):
        msg = (
            f'{FREEZE_FILE}: [frozen] {misplaced} = "{SELF}": only "{FREEZE_FILE}" may freeze itself -- '
            'door: pin each by its git object id'
        )
        raise ValueError(msg)
    if frozen.get(FREEZE_FILE) != SELF:
        msg = f'{FREEZE_FILE} must freeze itself: `"{FREEZE_FILE}" = "{SELF}"` under [frozen]'
        raise ValueError(msg)
    return Freeze(frozen, rows)


def judge(freeze: Freeze, object_id: Callable[[str], tuple[str, str] | None]) -> list[str]:
    """Every frozen path whose ``(kind, id)`` (*object_id*; ``None``: absent) moved."""
    problems: list[str] = []
    for path, oid in sorted(freeze.frozen.items()):
        if oid == SELF:
            continue
        try:
            found = object_id(path)
        except InspectionFailed as failed:
            problems.append(f'{path} is frozen and could not be inspected ({failed}); retry with the guard on')
            continue
        if found is None:
            problems.append(f'{path} is frozen and was deleted')
        elif found[1] != oid:
            problems.append(f'{path} is frozen and its {found[0]} changed ({oid[:12]} -> {found[1][:12]})')
    return problems


def subject(repo: str, freeze_bytes: bytes) -> str:
    """The consent subject approving *freeze_bytes* in *repo*: ``<repo> <sha256>``.

    The digest is over LF line ends: a checkout's line-end conversion (``core.autocrlf``, ``.gitattributes``) changes
    the working bytes, never what the user approved, so the draft, the index and a CI checkout name one subject.
    """
    return f'{repo} {hashlib.sha256(freeze_bytes.replace(b"\r\n", b"\n")).hexdigest()}'


def issuer_key() -> Ed25519PublicKey | None:
    """The declared issuer key (:func:`dev_lab.ops.consent.client.public_key`); ``None`` when none is declared."""
    from dev_lab.ops.consent.client import public_key  # noqa: PLC0415 -- only a judged repo pays for the client

    try:
        return public_key()
    except ValueError:
        return None


def credential_problems(data: object, key: Ed25519PublicKey, want: str) -> list[str]:
    """Why the credential *data* is not the issuer's signature on :data:`ACTION` for *want*; empty when it is."""
    from dev_lab.ops.consent.credential import ConsentRefused, verify  # noqa: PLC0415

    try:
        issued = data.get('issued') if isinstance(data, dict) else None
        when = float(issued) if isinstance(issued, int | float) and not isinstance(issued, bool) else time.time()
        credential = verify(cast('Any', data), key, now=when)
    except ConsentRefused as exc:
        return [f'it does not verify: {exc}']
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        return [f'it is not a credential: {exc}']
    if credential.action != ACTION or credential.subject != want:
        got = f'{credential.action} {credential.subject!r}'
        return [f'it approves {got}, not {ACTION} {want!r}: the user approved other frozen rows']
    return []


def consent_problems(repo: str, old: Freeze | None, new: Freeze, receipt: bytes | None) -> list[str]:
    """Every ``[frozen]`` row *new* changes against *old* that no receipt in *receipt* covers; empty when all are."""
    return _frozen_receipts.uncovered(repo, receipt, _frozen_receipts.freeze_changes(old, new), issuer_key())


def _staged(root: Path, path: str) -> bytes | None:
    return git(root, 'show', f':{path}') if index_object(root, path) else None


def _staged_freeze(root: Path) -> Freeze | None:
    text = _staged(root, FREEZE_FILE)
    try:
        return parse(text.decode('utf-8')) if text is not None else None
    except ValueError:
        return None


def _rows_refusal(problems: list[str]) -> str:
    return (
        f'{RULE_ID}: {"; ".join(problems)} -- a RULED row of a rows-mode path changes, and a row is promoted to '
        f'RULED, only under a user ruling (v1-migration D401).\nDoor: {_frozen_rows.DOOR}; or provisionally '
        f'(D656): {_frozen_forum.DOOR}.\n'
        'details: docs-src/dev/refusals.md#user-frozen-files (dev-lab)'
    )


def _problems(root: Path, *, granted: Callable[[], bool] | None = None) -> list[str]:
    """The violations in *root*'s index: what a commit would carry, and what a CI checkout carries.

    Every ``[frozen]`` row of the staged freeze file must be covered by a receipt it holds -- a row's receipt stays
    in the list for as long as the row stands, so a commit never depends on where its branch began.
    *granted*: whether a provisional grant (:mod:`dev_lab.dev._frozen_forum`) stands in for the receipt, asked only
    when some row is uncovered.
    """
    if not declared(root):
        return []
    text = _staged(root, FREEZE_FILE)
    if text is None:
        return [f'[tool.dev_lab.{TABLE}] is declared but {FREEZE_FILE} is not tracked']
    try:
        repo = repo_name(root)
        freeze = parse(text.decode('utf-8'))
    except ValueError as exc:
        door = f'{_python()} -m dev_lab.dev.dep --bootstrap {root}'
        return [f'{exc} -- {UNREADABLE}, re-bootstrap the venv to the lock`s dev-lab first: {door}']
    found = consent_problems(repo, None, freeze, _staged(root, RECEIPT_FILE))  # every row, whatever its base
    if found and granted is not None and granted():
        found = []
    return found + judge(freeze, lambda p: index_object(root, p)) + rows_parse(root, freeze)


def _provisional_problems(root: Path, message: str) -> list[str]:
    """The commit-msg judgment of a receipt the staged freeze file lacks: admitted only by a valid forum pass."""
    if not declared(root) or (text := _staged(root, FREEZE_FILE)) is None:
        return []
    try:
        freeze = parse(text.decode('utf-8'))
        missing = consent_problems(repo_name(root), None, freeze, _staged(root, RECEIPT_FILE))
    except ValueError:
        return []  # unreadable: the pre-commit row names it with its door
    if not missing:
        return []
    cites = _frozen_forum.grants([message, *branch_log(root, change_base(root)).decode('utf-8').split('\0')])
    if not cites:
        return missing
    if _frozen_forum.integration_task(root) is None:
        return [*missing, 'a Forum-Pass grants provisionally only on a pr/<task>/integration branch, not this one']
    return _frozen_forum.grant_problems(cites)


def _forum_granted(root: Path, message: str) -> bool:
    """Whether this commit on ``pr/<task>/integration`` carries forum passes, every one valid."""
    if _frozen_forum.integration_task(root) is None:
        return False
    cites = _frozen_forum.grants([message, *branch_log(root, change_base(root)).decode('utf-8').split('\0')])
    return bool(cites) and not _frozen_forum.grant_problems(cites)


def _timed_out(exc: GitTimedOut) -> str:
    """The refusal when a git read of the judgment overran its budget: named, with its door, never a traceback."""
    return (
        f'{RULE_ID}: could not judge the frozen paths -- {exc} (budget GIT_TIMEOUT_S = {GIT_TIMEOUT_S} s, '
        'dev_lab.dev._frozen_since); nothing was judged, so nothing passes.\nDoor: retry the commit (a cold git '
        'cache or a busy box, v1 #3027); if it repeats, time `git log` in this checkout and raise the budget.'
    )


def check(root: Path) -> None:
    """The always-on family check: raise naming every violation in *root*'s index, rows judged since the base.

    Off the registered trunk it SAYS what it found and passes (user ruling D82): a red here would red every PR's
    test parts, and ``integrate promote`` would refuse on red parts before it ever reached the receipt door that
    judges the span (:func:`dev_lab.dev._frozen_forum.unreceipted`). On the trunk -- checked out, or a detached
    HEAD ``origin/<trunk>`` holds -- it still raises.
    """
    try:
        _check(root)
    except GitTimedOut as exc:
        raise AssertionError(_timed_out(exc)) from None
    except AssertionError as found:
        if (trunk := _check_deferred_to(root)) is None:
            raise
        emit(PROMOTION_NOTICE.format(trunk=trunk) + str(found), err=True)


def _check_deferred_to(root: Path) -> str | None:
    """:func:`_deferred_to` for a checkout's HEAD: a detached HEAD already on ``origin/<trunk>`` is the trunk."""
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415

    if (trunk := _deferred_to(root)) is None:
        return None
    on_trunk = git_or_none(root, 'merge-base', '--is-ancestor', 'HEAD', f'refs/remotes/origin/{trunk}') is not None
    detached = git_or_none(root, 'symbolic-ref', '--quiet', 'HEAD') is None
    return None if detached and on_trunk else trunk


def _check(root: Path) -> None:
    def off_trunk() -> bool:  # a grant still off the trunk awaits its batch receipt (D656); on the trunk none passes
        return bool(_frozen_forum.window_grants(root))

    if problems := _problems(root, granted=off_trunk):
        raise AssertionError(_refusal('; '.join(problems)))
    freeze = _staged_freeze(root) if declared(root) else None
    if freeze is not None and (problems := row_problems(root, freeze, None)) and not off_trunk():
        raise AssertionError(_rows_refusal(problems))


def _frozen_of(path: Path) -> tuple[Path, Freeze] | None:
    from dev_lab.dev.gitdirs import checkout_of  # noqa: PLC0415 -- only a hook pays for it

    root = checkout_of(path.parent)
    if root is None or not declared(root):
        return None
    try:
        return root, parse((root / FREEZE_FILE).read_text(encoding='utf-8'))
    except OSError, ValueError:
        return None


def frozen_paths(root: Path) -> frozenset[str]:
    """The paths *root* freezes (files and directories, repo-relative); none undeclared.

    FAIL CLOSED: a declared freeze whose file cannot be read still freezes :data:`FREEZE_FILE` itself.
    """
    if not declared(root):
        return frozenset()
    try:
        return frozenset(parse((root / FREEZE_FILE).read_text(encoding='utf-8')).frozen)
    except OSError, ValueError:
        return frozenset({FREEZE_FILE})


def pinned_files(root: Path, path: str) -> dict[str, bytes]:
    """The files (repo-relative path -> bytes) the ``[frozen]`` row holding *path* pins at or under *path*.

    Read from the PINNED object id in *root*'s :data:`FREEZE_FILE`, never the working copy or the index, so a
    consumer gate compares its tree against what the user finalized. RAISES :class:`ValueError` naming *path* when
    no row covers it (or the freeze is malformed), and :class:`RuntimeError` when git lacks the pinned object.
    """
    path = path.strip('/')
    rows = parse((root / FREEZE_FILE).read_text(encoding='utf-8')).frozen
    row = next((r for r in sorted(rows, key=len, reverse=True) if path == r or path.startswith(f'{r}/')), None)
    if row is not None and rows[row] == SELF:
        msg = f'{path} is {FREEZE_FILE} itself (`= "{SELF}"`), pinned by its receipt, not by an object id'
        raise ValueError(msg)
    if row is None:
        msg = f'{path} is under no [frozen] object-id row of {FREEZE_FILE} in {root}: rows {sorted(rows)}'
        raise ValueError(msg)
    oid = rows[row]
    if git(root, 'cat-file', '-t', oid).strip() == b'blob':
        return {row: git(root, 'cat-file', 'blob', oid)}
    listed = git(root, '-c', 'core.quotepath=off', 'ls-tree', '-r', '-z', oid).decode('utf-8')
    found: dict[str, bytes] = {}
    for entry in filter(None, listed.split('\0')):
        meta, name = entry.split('\t', 1)
        rel = f'{row}/{name}'
        if (rel == path or rel.startswith(f'{path}/')) and meta.split()[1] == 'blob':
            found[rel] = git(root, 'cat-file', 'blob', meta.split()[2])
    return found


def refuse_write(path: Path) -> str | None:
    """The refusal for an agent writing *path* when its checkout freezes it; ``None`` otherwise.

    The freeze file itself is the agent's to DRAFT (user ruling 2026-11-24): its receipt, not its author, approves it.
    """
    target = Path(path).resolve()
    found = _frozen_of(target)
    if found is None:
        return None
    root, freeze = found
    rel = target.relative_to(root.resolve()).as_posix()
    for frozen_path, oid in freeze.frozen.items():
        if oid != SELF and (rel == frozen_path or rel.startswith(frozen_path.rstrip('/') + '/')):
            return _refusal(f'{rel} is frozen' if rel == frozen_path else f'{rel} is inside frozen {frozen_path}')
    return None


def _shell_refusal(payload: Mapping[str, object]) -> str | None:
    tool_input = payload.get('tool_input')
    if not isinstance(tool_input, dict):
        return None
    cwd = Path(str(payload.get('cwd') or Path.cwd()))
    return next(filter(None, map(refuse_write, shell_targets(str(tool_input.get('command', '')), cwd))), None)


def _records(root: Path, name: str) -> list[Path]:
    """Every consent record *name* of *root*, on any day, oldest first."""
    return dated_found(root, name, base=_BASE, kind=CONSENT_KIND)


def drafted(root: Path) -> dict[str, Any] | None:
    """*root*'s draft record (the newest :data:`DRAFT_NAME` of any day), else ``None``."""
    found = _records(root, DRAFT_NAME)
    return json.loads(found[-1].read_text(encoding='utf-8')) if found else None


#: The freeze file a repo holding none starts its first draft from: it freezes only itself.
FIRST_FREEZE: Final = f'[frozen]\n"{FREEZE_FILE}" = "{SELF}"\n'


def _root_freeze(root: Path) -> str | None:
    """*root*'s own :data:`FREEZE_FILE` text, else ``None`` (no freeze yet)."""
    path = root / FREEZE_FILE
    return path.read_text(encoding='utf-8') if path.is_file() else None


def _no_freeze_refusal(root: Path) -> str:
    return (
        f'{RULE_ID}: {root.as_posix()} holds no {FREEZE_FILE} and no draft, so nothing awaits consent -- {HAZARD}\n'
        f'Door: draft the first freeze -- `{_python()} -m dev_lab.dev.frozen draft <file> --from <file>` per file to '
        f'freeze as it stands (the draft starts from {FREEZE_FILE} freezing only itself), then '
        f'`{_python()} -m dev_lab.dev.frozen request`, the grant, `receipt` and `apply` as for any frozen change.\n'
        'details: docs-src/dev/refusals.md#user-frozen-files (dev-lab)'
    )


def _draft_freeze(root: Path) -> str:
    """The freeze file awaiting consent: the drafted one, else the root's own, else :data:`FIRST_FREEZE`."""
    draft = drafted(root)
    return draft['freeze'] if draft else (_root_freeze(root) or FIRST_FREEZE)


def _drop(root: Path, name: str) -> None:
    """Remove the consent record *name* on every day."""
    for found in _records(root, name):
        found.unlink(missing_ok=True)


def _git_with(root: Path, data: bytes, *args: str, index: Path | None = None) -> str:
    """Git *args* in *root* fed *data* on stdin (against the scratch *index* when given); its stripped stdout."""
    from dev_lab.dev.harness import child_env  # noqa: PLC0415 -- only a draft pays for it

    env = child_env({'GIT_INDEX_FILE': str(index)}) if index else None
    command = ['git', *args]
    done = _launch.run(command, cwd=root, input=data, capture_output=True, check=False, timeout=60, env=env)
    if done.returncode != 0:
        msg = f'git {" ".join(args)} failed in {root}: {done.stderr.decode("utf-8", "replace").strip()}'
        raise RuntimeError(msg)
    return done.stdout.decode('utf-8').strip()


def _draft(root: Path, path: str, source: Path) -> str:
    """Store *source*'s bytes as the draft of frozen *path* and re-pin its row in the drafted freeze file."""
    path = path.replace('\\', '/').strip('/')
    data = source.read_bytes()
    record = drafted(root) or {'files': {}}
    text = _draft_freeze(root)
    declared = parse(text)
    if path not in declared.frozen and any(path == r or path.startswith(f'{r}/') for r in declared.rows):
        msg = (
            f'{path} is frozen per row ({{ mode = "rows" }}), not drafted whole: edit it in place, then '
            f'`{_python()} -m dev_lab.dev.frozen request --row {path}` asks for its changed rows'
        )
        raise ValueError(msg)
    rows = declared.frozen
    row = next((r for r in sorted(rows, key=len, reverse=True) if path == r or path.startswith(f'{r}/')), path)
    if rows.get(row) == SELF:
        msg = f'{FREEZE_FILE} is drafted by editing it, not through `draft`'
        raise ValueError(msg)
    blob = _git_with(root, data, 'hash-object', '-w', '--stdin', '--path', path)
    if row == path:
        oid = blob
    else:  # a file inside a frozen directory: the directory's new tree id, built in a scratch index under .git
        index = Path(_git_with(root, b'', 'rev-parse', '--absolute-git-dir')) / 'frozen-draft.index'
        index.unlink(missing_ok=True)
        _git_with(root, b'', 'read-tree', rows[row], index=index)
        entry = f'100644,{blob},{path[len(row) + 1 :]}'
        _git_with(root, b'', 'update-index', '--add', '--cacheinfo', entry, index=index)
        oid = _git_with(root, b'', 'write-tree', index=index)
        index.unlink()
    line = f'"{row}" = "{oid}"'
    pattern = re.compile(rf'^"{re.escape(row)}"\s*=\s*"[0-9a-f]+"[^\n]*$', re.MULTILINE)
    text = pattern.sub(line, text) if pattern.search(text) else f'{text.rstrip()}\n{line}\n'
    parse(text)
    record['files'][path] = base64.b64encode(data).decode('ascii')
    record['freeze'] = text
    _drop(root, DRAFT_NAME)
    where = dated_log(root, DRAFT_NAME, base=_BASE, kind=CONSENT_KIND)
    where.write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8')
    return (
        f'drafted {path} ({row} -> {oid[:12]}) in {where.as_posix()}; draft any other file, then run '
        f'`{_python()} -m dev_lab.dev.frozen request`'
    )


def _apply(root: Path, forum_pass: str | None = None) -> list[str]:
    """Write the drafted files and freeze file once placed receipts cover every row the draft changes.

    *forum_pass* (``<task>/D<n>``): on that task's ``pr/<task>/integration`` branch a valid forum pass stands in for
    the receipt (user ruling D656); the commit then carries ``Forum-Pass: <task>/D<n>``.
    """
    draft = drafted(root)
    if draft is None:
        where = f'{_BASE}/<yy>/<mm>/<dd>/{CONSENT_KIND}/{DRAFT_NAME}'
        return [f'no draft ({where}): run `{_python()} -m dev_lab.dev.frozen draft <file> --from <path>` first']
    text = draft['freeze'].encode('utf-8')
    receipt = root / RECEIPT_FILE
    placed = receipt.read_bytes() if receipt.is_file() else None
    held = _root_freeze(root)
    current = parse(held) if held is not None else None
    problems = consent_problems(repo_name(root), current, parse(text.decode('utf-8')), placed)
    if problems and forum_pass is not None:
        problems = _forum_pass_problems(root, forum_pass)
    if problems:
        names = ', '.join(sorted(draft['files']))
        door = f'`{_python()} -m dev_lab.dev.frozen withdraw <file>`'
        return [*problems, f'drafted: {names} -- withdraw one with {door} if it is not part of this receipt']
    for path, data in sorted(draft['files'].items()):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(data))
    (root / FREEZE_FILE).write_bytes(text)
    _drop(root, DRAFT_NAME)
    return []


def _withdraw(root: Path, path: str) -> str:
    """Remove *path*'s entry from the draft record and re-pin the drafted freeze file without it; what it removed.

    The remaining drafts are re-drafted onto the root's freeze file, so the draft changes only their rows; the tracked
    file and every receipt stay untouched. Raises ValueError naming the drafted files when *path* has none.
    """
    path = path.replace('\\', '/').strip('/')
    draft = drafted(root)
    files: dict[str, str] = draft['files'] if draft else {}
    if path not in files:
        msg = f'{path} has no draft entry; drafted: {", ".join(sorted(files)) or "nothing"}'
        raise ValueError(msg)
    kept = {p: base64.b64decode(d) for p, d in files.items() if p != path}
    _drop(root, DRAFT_NAME)
    with tempfile.TemporaryDirectory() as scratch:
        source = Path(scratch) / 'proposed'
        for name, data in sorted(kept.items()):
            source.write_bytes(data)
            _draft(root, name, source)
    left = ', '.join(sorted(kept)) or 'nothing (the draft record is removed)'
    return f'withdrew the draft of {path}; still drafted: {left}'


def _forum_pass_problems(root: Path, forum_pass: str) -> list[str]:
    """Why *forum_pass* does not grant a provisional apply in *root*; empty when it does."""
    cites = _frozen_forum.grants([f'Forum-Pass: {forum_pass}'])
    if not cites:
        return [f'--forum-pass {forum_pass!r} is not `<task>/D<n>`']
    task = _frozen_forum.integration_task(root)
    if task is None or task != cites[0].task:
        return [f'--forum-pass {forum_pass} grants only on pr/{cites[0].task}/integration, not this branch']
    return _frozen_forum.grant_problems(cites)


def _worktree_object(root: Path, path: str) -> tuple[str, str] | None:
    """*path*'s ``(kind, id)`` as it would be committed: a file's working-tree blob, else its index object."""
    if (root / path).is_file():
        return 'blob', git(root, 'hash-object', '--', path).decode().strip()
    return index_object(root, path)


def _stale_draft(root: Path, draft: Freeze) -> str | None:
    """The refusal when *draft*'s rows do not pin the frozen paths as they stand; else ``None``."""
    moved = [problem.split(' is frozen', 1)[0] for problem in judge(draft, lambda p: _worktree_object(root, p))]
    if not moved:
        return None
    doors = '; '.join(
        f'set "{path}" to `git hash-object {path}` (a directory: `git write-tree --prefix={path}/` once staged)'
        for path in moved
    )
    return (
        f'{RULE_ID}: {FREEZE_FILE} does not pin {", ".join(moved)} as it stands in the working tree, so a receipt '
        f"would approve the UNCHANGED file and spend the user's code.\nDoor: update {FREEZE_FILE}'s row first -- "
        f'{doors} -- then run `{_python()} -m dev_lab.dev.frozen request` again.\n'
        'details: docs-src/dev/refusals.md#user-frozen-files (dev-lab)'
    )


def _consent_base(root: Path) -> str | None:
    """Where the rows awaiting consent began: the fork from ``origin/<trunk>``, else :func:`change_base`.

    From the trunk, so one batch collects every grant past it (D656).
    """
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415

    trunk = _frozen_forum.trunk_of(root)
    found = git_or_none(root, 'merge-base', 'HEAD', f'refs/remotes/origin/{trunk}') if trunk else None
    return found.decode().strip() if found else change_base(root)


def consent_rows(root: Path, base: str | None, freeze: Freeze) -> set[_frozen_receipts.Row]:
    """Every row a receipt may cover in *root*.

    *freeze*'s ``[frozen]`` entries, and the RULED rows of its rows-mode files the working tree changes since *base*.
    """
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415

    found = _frozen_receipts.freeze_changes(None, freeze)
    if not freeze.rows or not base:
        return found
    listed = git_or_none(root, '-c', 'core.quotepath=off', 'diff', '--name-only', '-z', base, '--', *freeze.rows)
    for path in sorted(p for p in (listed or b'').decode('utf-8').split('\0') if p.endswith('.toml')):
        old = git_or_none(root, 'show', f'{base}:{path}')
        new = (root / path).read_text(encoding='utf-8') if (root / path).is_file() else None
        for _, key, digest in _frozen_rows.changes(path, old.decode('utf-8') if old is not None else None, new):
            found.add(_frozen_receipts.Row(path, key, digest))
    return found


def _request(root: Path, picked: list[str] | None = None, *, whole_file: bool = False) -> str:
    """Write the consent request for the rows awaiting consent; the line naming the grant.

    *picked*: only the rows of those paths (or ``<path> <row>`` keys); *whole_file*: the drafted freeze file whole.
    Raises ValueError when no row awaits consent.
    """
    text = _draft_freeze(root).encode('utf-8')
    freeze = parse(text.decode('utf-8'))  # a malformed draft is refused before the user spends a code
    repo = repo_name(root)
    if whole_file:
        what = 'the whole freeze file'
        want, approves = subject(repo, text), {'freeze': text.decode('utf-8').replace('\r\n', '\n')}
    else:
        placed = root / RECEIPT_FILE
        held, _ = _frozen_receipts.covered(repo, placed.read_bytes() if placed.is_file() else None, issuer_key())
        rows = consent_rows(root, _consent_base(root), freeze) - held
        if picked:
            rows = {r for r in rows if r.path in picked or f'{r.path} {r.row}' in picked}
        if not rows:
            msg = f'no changed frozen row awaits consent{f" among {picked}" if picked else ""}'
            raise ValueError(msg)
        want, approves = _frozen_receipts.subject(repo, rows), {'rows': [r.as_json() for r in sorted(rows)]}
        what = '; '.join(map(str, sorted(rows)))
    digest = want.rsplit(' ', 1)[1]
    approves_name = _APPROVES.format(digest=digest)
    _drop(root, approves_name)
    sidecar = dated_log(root, approves_name, base=_BASE, kind=CONSENT_KIND)
    sidecar.write_text(json.dumps(approves, indent=2) + '\n', encoding='utf-8')
    request = dated_log(root, f'freeze-{digest[:12]}.json', base=_BASE, kind=CONSENT_KIND)
    request.write_text(json.dumps({'action': ACTION, 'subject': want, 'params': {}}, indent=2) + '\n', encoding='utf-8')
    return (
        f'wrote {request.as_posix()} for {ACTION} {want!r}, approving {what}; run '
        f'`{_python()} -m dev_lab.ops.consent grant {request.as_posix()}` (it says READY: only then ask the user for '
        'the cluster code) and '
        f'`{_python()} -m dev_lab.dev.frozen receipt <the credential it wrote>`'
    )


def _receipt(root: Path, credential: Path) -> list[str]:
    """Add *credential* to *root*'s receipts with the rows its request approves; the problems, else none.

    A credential for no request of this checkout is taken as a whole-file approval of the freeze file as it stands
    (drafted, else the root's) -- the old receipt format converts so while the file it approves stands.
    """
    try:
        data = json.loads(credential.read_bytes().decode('utf-8'))
    except (ValueError, UnicodeError) as exc:
        return [f'{credential} is not a credential JSON: {exc}']
    said = cast('dict[str, object]', data).get('subject') if isinstance(data, dict) else None
    digest = said.rsplit(' ', 1)[-1] if isinstance(said, str) else ''
    approves_name = _APPROVES.format(digest=digest)
    asked = _records(root, approves_name) if digest else []
    if asked:
        entry: dict[str, object] = json.loads(asked[-1].read_text(encoding='utf-8'))
    else:
        text = _draft_freeze(root).replace('\r\n', '\n')
        if subject(repo_name(root), text.encode('utf-8')) != said:
            why = (
                f'{credential} answers no request of this checkout (no {_BASE}/<yy>/<mm>/<dd>/{CONSENT_KIND}/'
                f'{approves_name}) and approves no '
                f'{FREEZE_FILE} as it stands: run `{_python()} -m dev_lab.dev.frozen request` first'
            )
            return [why]
        entry = {'freeze': text}
    entry['credential'] = data
    placed = root / RECEIPT_FILE
    try:
        _frozen_receipts.covered_by(repo_name(root), entry, issuer_key())
    except ValueError as exc:
        return [f'{credential} covers nothing: {exc}']
    placed.write_bytes(_frozen_receipts.add(placed.read_bytes() if placed.is_file() else None, entry))
    if digest:
        _drop(root, approves_name)
    return []


def _door(file: Path | None, source: Path | None, out: BinaryIO, forum_pass: str | None = None) -> str | None:
    """``draft`` *file* from *source* (both given), else ``apply``, in the working directory; the refusal, else none."""
    root = Path.cwd()
    if file is None or source is None:
        problems = _apply(root, forum_pass)
        return _refusal('; '.join(problems)) if problems else None
    try:
        out.write(_draft(root, file.as_posix(), source).encode('utf-8') + b'\n')
    except (ValueError, RuntimeError, OSError) as exc:
        return _refusal(f'cannot draft {file.as_posix()}: {exc}')
    return None


def main(argv: list[str] | None = None, *, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> int:
    """``commit``: refuse the staged index; ``commit-msg <file>``: judge the rows changed since the base.

    ``request [--row <path>] [--whole-file]``: write the consent request for the changed rows awaiting consent.

    ``draft <file> --from <path>``: draft *path*'s bytes as frozen *file*. ``receipt <credential.json>``: place a
    granted credential as the receipt. ``withdraw <file>``: drop *file*'s entry from the draft record.
    ``apply``: write the draft the receipt approves. ``--admit``: judge a shell
    hook payload on stdin. A refusal exits 1 with its reason on stdout.
    """
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.frozen', description=main.__doc__)
    parser.add_argument(
        'mode', nargs='?', choices=('commit', 'commit-msg', 'draft', 'withdraw', 'request', 'receipt', 'apply')
    )
    parser.add_argument('file', nargs='?', type=Path, help='the credential, message file or drafted file')
    parser.add_argument('--from', dest='source', type=Path, help='draft: the file holding the proposed bytes')
    parser.add_argument('--forum-pass', help='apply: the forum pass <task>/D<n> granting provisionally (D656)')
    parser.add_argument('--row', action='append', help='request: only the changed rows of this path (repeatable)')
    parser.add_argument('--whole-file', action='store_true', help='request: approve the drafted freeze file whole')
    parser.add_argument('--admit', action='store_true')
    args = parser.parse_args(argv)
    out = stdout or sys.stdout.buffer
    try:
        reason = _judged(parser, args, stdin, out)
    except GitTimedOut as exc:
        reason = _timed_out(exc)
    except UnnamedRepoError as exc:
        reason = str(exc)
    if reason is None:
        return 0
    code = 1
    if args.mode in {'commit', 'commit-msg'} and (trunk := _deferred_to(Path.cwd())) is not None:
        reason, code = PROMOTION_NOTICE.format(trunk=trunk) + reason, 0
    out.write(reason.encode('utf-8') + b'\n')
    out.flush()
    return code


#: Said, never refused, on a commit landing toward the integration branch (user ruling D82): the receipt gates only
#: ``integrate promote``, the fast-forward of the trunk.
PROMOTION_NOTICE: Final = (
    'warning (USER-FROZEN-FILES, user ruling D82): committed -- a frozen change is judged at promotion to {trunk}, '
    'never at landing on integration; `python -m dev_lab.dev.integrate promote` refuses it until its receipt lands:\n'
)


def _deferred_to(root: Path) -> str | None:
    """The registered trunk when a commit here only lands toward integration (D82), else ``None`` (refuse now).

    Every branch but the trunk lands into the registered integration branch, whose promotion judges the receipts;
    a repo registering no integration branch has no promotion to defer to, so its commits are judged here.
    """
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415

    trunk = _frozen_forum.trunk_of(root)
    head = git_or_none(root, 'symbolic-ref', '--quiet', '--short', 'HEAD') if trunk else None
    return None if trunk is None or (head is not None and head.decode().strip() == trunk) else trunk


def _commit_msg(root: Path, message: str) -> str | None:
    """The commit-msg refusal: rows since the base, then a missing receipt, each admitted by a forum pass (D656)."""
    freeze = _staged_freeze(root) if declared(root) else None
    problems = row_problems(root, freeze, message) if freeze is not None else []
    if problems and _forum_granted(root, message):
        problems = []
    if problems:
        return _rows_refusal(problems)
    problems = _provisional_problems(root, message)
    return _refusal('; '.join(problems)) if problems else None


def _requested(root: Path, args: argparse.Namespace, out: BinaryIO) -> str | None:
    """``request`` in *root*: the refusal, else ``None`` once the request is written."""
    if drafted(root) is None:  # a door draft pins its own bytes; the root's freeze must pin the tree's
        held = _root_freeze(root)
        if (reason := _no_freeze_refusal(root) if held is None else _stale_draft(root, parse(held))) is not None:
            return reason
    try:
        out.write(_request(root, args.row, whole_file=args.whole_file).encode() + b'\n')
    except UnnamedRepoError as exc:
        return str(exc)
    except ValueError as exc:
        return _refusal(str(exc))
    return None


def _judged(
    parser: argparse.ArgumentParser, args: argparse.Namespace, stdin: BinaryIO | None, out: BinaryIO
) -> str | None:
    """The refusal *args*' mode yields, else ``None``."""
    reason: str | None = None
    if args.admit:
        try:
            payload = json.loads((stdin or sys.stdin.buffer).read().decode('utf-8'))
            reason = _shell_refusal(payload) if isinstance(payload, dict) else None
        except ValueError, OSError, RuntimeError:
            return None
    elif args.mode == 'commit':
        root = Path.cwd()  # on pr/<task>/integration the receipt is judged at commit-msg, where a Forum-Pass is seen
        problems = _problems(root, granted=lambda: _frozen_forum.integration_task(root) is not None)
        reason = _refusal('; '.join(problems)) if problems else None
    elif args.mode == 'request':
        reason = _requested(Path.cwd(), args, out)
    elif args.mode == 'commit-msg' and args.file is not None:
        reason = _commit_msg(Path.cwd(), args.file.read_text(encoding='utf-8'))
    elif args.mode == 'apply' or (args.mode == 'draft' and args.file is not None and args.source is not None):
        reason = _door(args.file if args.mode == 'draft' else None, args.source, out, args.forum_pass)
    elif args.mode == 'withdraw' and args.file is not None:
        try:
            out.write(_withdraw(Path.cwd(), args.file.as_posix()).encode('utf-8') + b'\n')
        except (ValueError, RuntimeError, OSError) as exc:
            reason = _refusal(f'cannot withdraw {args.file.as_posix()}: {exc}')
    elif args.mode == 'receipt' and args.file is not None:
        problems = _receipt(Path.cwd(), args.file)
        reason = _refusal('; '.join(problems)) if problems else None
    else:
        parser.error(
            'name a mode: commit, commit-msg <message file>, draft <file> --from <path>, request, '
            'receipt <credential.json>, apply, or --admit'
        )
    return reason


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
