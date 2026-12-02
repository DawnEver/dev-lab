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

THE APPROVAL IS THE USER'S CONSENT CODE, not who typed the file. The agent may draft :data:`FREEZE_FILE`; it takes
effect only beside :data:`RECEIPT_FILE`, a credential the consent issuer (:mod:`dev_lab.ops.consent`) signed for the
action :data:`ACTION` whose subject is ``<repo> <sha256 of freeze.toml>`` (:func:`subject`). Only the user's TOTP code
makes the issuer sign, and every check verifies the signature offline against the declared issuer key
(:func:`dev_lab.ops.consent.client.public_key`), so an agent cannot approve itself. The freeze file freezes itself as
:data:`SELF`: no file can hold its own hash, and the receipt is what pins its bytes. Three layers read this module
(no server-side protection):

1. the agent hooks: the ``codeplace`` Write/Edit hook calls :func:`refuse_write`, and the shell deny row
   :mod:`dev_lab.dev._deny_frozen_row` asks :func:`main` ``--admit`` on a write-verb line -- a frozen file is never
   written by an agent;
2. the pre-commit row ``frozen-files`` (``main commit``) judges the INDEX;
3. the always-on family check :func:`check` judges the same index -- a CI checkout's index IS the pushed commit -- so
   the PR's own test run reds.

The door for a change: ``python -m dev_lab.dev.frozen request`` writes the consent request for the drafted file and
names the grant; ``python -m dev_lab.dev.frozen receipt <credential.json>`` places the signed credential.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from subprocess import CalledProcessError
from typing import TYPE_CHECKING, Any, BinaryIO, Final, cast

from lab_commons.launch import run

from dev_lab.dev import _frozen_rows
from dev_lab.dev._frozen_shell import shell_targets
from dev_lab.dev.family import declared_table

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

__all__ = [
    'ACTION',
    'FREEZE_FILE',
    'HAZARD',
    'RECEIPT_FILE',
    'REMEDY',
    'RULE_ID',
    'SELF',
    'Freeze',
    'check',
    'declared',
    'frozen_paths',
    'index_object',
    'issuer_key',
    'judge',
    'main',
    'parse',
    'pinned_files',
    'receipt_problems',
    'refuse_write',
    'repo_name',
    'shell_targets',
    'subject',
]

RULE_ID: Final = 'USER-FROZEN-FILES'
FREEZE_FILE: Final = 'freeze.toml'
RECEIPT_FILE: Final = 'freeze.receipt.json'
ACTION: Final = 'repo.freeze.change'
SELF: Final = 'self'
_TABLE: Final = 'freeze'
_OID: Final = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
HAZARD: Final = 'a file or directory the user finalized is frozen: its content changes only with their consent.'
REMEDY: Final = (
    f'Only the USER approves: edit {FREEZE_FILE} (`[frozen]` `"<path>" = "<object id>"`), run '
    '`{python} -m dev_lab.dev.frozen request`, ask the user for the code, run its grant, then '
    f'`{{python}} -m dev_lab.dev.frozen receipt <credential.json>`; commit {FREEZE_FILE} with {RECEIPT_FILE}.'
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
    return f'{RULE_ID}: {what} -- {HAZARD} {remedy}\ndetails: docs-src/dev/refusals.md#user-frozen-files (dev-lab)'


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
    if bad := sorted(p for p, oid in frozen.items() if p != FREEZE_FILE and not _OID.fullmatch(oid)):
        msg = f'{FREEZE_FILE}: [frozen] {bad} carry no lowercase git object id'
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
        found = object_id(path)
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


def receipt_problems(repo: str, freeze_bytes: bytes, receipt: bytes | None, key: Ed25519PublicKey | None) -> list[str]:
    """Why *receipt* does not approve *freeze_bytes* in *repo*: empty when the issuer signed exactly that."""
    from dev_lab.ops.consent.credential import ConsentRefused, verify  # noqa: PLC0415

    if receipt is None:
        return [f'{RECEIPT_FILE} is missing: no consent approves this {FREEZE_FILE}']
    if key is None:
        return ['no consent issuer key is declared ([consent] public_key), so no receipt can be verified']
    try:
        data: Any = json.loads(receipt.decode('utf-8'))
        # A receipt proves the user's word AT ISSUE: its lifetime bounds the grant, never the commit that carries it.
        issued = data.get('issued') if isinstance(data, dict) else None
        when = float(issued) if isinstance(issued, int | float) and not isinstance(issued, bool) else time.time()
        credential = verify(data, key, now=when)
    except ConsentRefused as exc:
        return [f'{RECEIPT_FILE} does not verify: {exc}']
    except (ValueError, UnicodeError) as exc:
        return [f'{RECEIPT_FILE} is not a credential JSON: {exc}']
    want = subject(repo, freeze_bytes)
    if credential.action != ACTION or credential.subject != want:
        got = f'{credential.action} {credential.subject!r}'
        return [f'{RECEIPT_FILE} approves {got}, not {ACTION} {want!r}: the user approved another {FREEZE_FILE}']
    return []


def _manifest(root: Path) -> dict[str, Any] | None:
    try:
        return tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    except OSError:
        return None
    except ValueError:
        return {}


def declared(root: Path) -> bool:
    """Whether *root*'s ``pyproject.toml`` opts in with ``[tool.dev_lab.freeze]``; a broken manifest opts in."""
    data = _manifest(root)
    return data is not None and (not data or declared_table(data, _TABLE) is not None)


def repo_name(root: Path) -> str:
    """The repo name *root* declares in `[tool.dev_lab.freeze]`: half the consent subject; raises when unnamed."""
    table = declared_table(_manifest(root) or {}, _TABLE) or {}
    repo = table.get('repo')
    if not isinstance(repo, str) or not repo:
        msg = f'[tool.dev_lab.{_TABLE}] must name the repo (`repo = "<name>"`): it is half the consent subject'
        raise ValueError(msg)
    return repo


def _git(root: Path, *args: str) -> bytes:
    done = run(['git', *args], cwd=root, capture_output=True, check=False, timeout=60)
    if done.returncode != 0:
        msg = f'git {" ".join(args)} failed in {root}: {done.stderr.decode("utf-8", "replace").strip()}'
        raise RuntimeError(msg)
    return done.stdout


def index_object(root: Path, path: str) -> tuple[str, str] | None:
    """*path*'s ``(kind, id)`` in *root*'s index: a file's blob, a directory's tree; ``None`` when it holds neither."""
    staged = _git(root, '-c', 'core.quotepath=off', 'ls-files', '-s', '-z', '--', path).decode('utf-8')
    for entry in filter(None, staged.split('\0')):
        meta, name = entry.split('\t', 1)
        if name == path:
            return 'blob', meta.split()[1]
    if not staged:
        return None
    tree = run(['git', 'write-tree', f'--prefix={path}/'], cwd=root, capture_output=True, check=False, timeout=60)
    return ('tree', tree.stdout.decode().strip()) if tree.returncode == 0 else None


def _staged(root: Path, path: str) -> bytes | None:
    return _git(root, 'show', f':{path}') if index_object(root, path) else None


def _staged_freeze(root: Path) -> Freeze | None:
    text = _staged(root, FREEZE_FILE)
    try:
        return parse(text.decode('utf-8')) if text is not None else None
    except ValueError:
        return None


def _rows_parse(root: Path, freeze: Freeze) -> list[str]:
    """Every staged TOML file under a rows-mode path that does not parse: the pre-commit judgment of rows."""
    if not freeze.rows:
        return []
    listed = _git(root, '-c', 'core.quotepath=off', 'ls-files', '-z', '--', *sorted(freeze.rows)).decode('utf-8')
    paths = [p for p in listed.split('\0') if p.endswith('.toml')]
    found = (_frozen_rows.parse_problem(p, _git(root, 'show', f':{p}').decode('utf-8')) for p in paths)
    return [p for p in found if p]


#: git's empty tree: the base of a checkout with no commit.
_EMPTY_TREE: Final = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'


def _base(root: Path) -> str:
    """Where *root*'s change began, the side whose rows are taken as already judged.

    A merge in progress (``MERGE_HEAD``) begins at its INTEGRATION parent -- the parent that is, or is an ancestor
    of, ``origin/<integration>`` -- so rows integration already landed (and judged) pass and only the rows the branch
    itself changes are judged. Otherwise ``merge-base(HEAD, origin/<integration>)``, else ``HEAD``, else the empty
    tree.
    """
    from dev_lab.dev.checkoutfollow import integration  # noqa: PLC0415 -- only a rows judgment pays for it

    try:
        name = integration(root)
    except CalledProcessError:  # no origin declaration to read: the change is judged since HEAD
        name = None
    upstream = f'refs/remotes/origin/{name}' if name is not None else None
    if upstream is not None and (merging := _git_or_none(root, 'rev-parse', '--verify', '-q', 'MERGE_HEAD')):
        for parent in (merging.decode().strip(), 'HEAD'):
            if _git_or_none(root, 'merge-base', '--is-ancestor', parent, upstream) is not None:
                return _git(root, 'rev-parse', parent).decode().strip()
    tries = [['rev-parse', '--verify', '-q', 'HEAD']]
    if upstream is not None:
        tries.insert(0, ['merge-base', 'HEAD', upstream])
    for args in tries:
        if (found := _git_or_none(root, *args)) is not None:
            return found.decode().strip()
    return _EMPTY_TREE


def _branch_log(root: Path, base: str) -> bytes:
    """The messages of the commits this change carries past *base*: both parents' side of a merge in progress."""
    if base == _EMPTY_TREE:
        return b''
    tips = ['HEAD']
    if (merging := _git_or_none(root, 'rev-parse', '--verify', '-q', 'MERGE_HEAD')) is not None:
        tips.append(merging.decode().strip())
    return _git(root, 'log', '--format=%B%x00', *tips, f'^{base}')


def _git_or_none(root: Path, *args: str) -> bytes | None:
    try:
        return _git(root, *args)
    except RuntimeError:
        return None


def _at(root: Path, ref: str, path: str) -> str | None:
    """*path*'s text at *ref* (``''``: the index); ``None`` when absent there."""
    found = _git_or_none(root, 'show', f'{ref}:{path}')
    return None if found is None else found.decode('utf-8')


def _row_problems(root: Path, freeze: Freeze, message: str | None) -> list[str]:
    """The row changes in *root*'s index since :func:`_base` that lack a user ruling.

    *message*: the commit's own message, whose citations (with those of ``base..HEAD``) are judged against the task
    journal; ``None`` (the always-on check, where a host may hold no ledger) requires a citation present only.
    """
    if not freeze.rows:
        return []
    base = _base(root)
    names = _git(root, '-c', 'core.quotepath=off', 'diff', '--cached', '--name-only', '-z', base, '--', *freeze.rows)
    needs = [
        need
        for path in sorted(p for p in names.decode('utf-8').split('\0') if p.endswith('.toml'))
        for need in _frozen_rows.row_changes(path, _at(root, base, path), _at(root, '', path))
    ]
    if not needs:
        return []
    log = _branch_log(root, base)
    cites = _frozen_rows.citations([message or '', *log.decode('utf-8').split('\0')])
    if not cites:
        return needs
    if message is None:
        return []
    from dev_lab.dev import taskledger  # noqa: PLC0415 -- only a citing commit pays for the ledger

    task = taskledger.task_of(root)

    def journal(slug: str) -> str:
        # The ledger checkout may lag its upstream: a ruling landed there counts too (its last-fetched tip).
        local = (taskledger.ledger() / slug / 'JOURNAL.md').read_text(encoding='utf-8')
        upstream = _git_or_none(taskledger.ledger(), 'show', f'@{{u}}:{slug}/JOURNAL.md')
        return local if upstream is None else f'{local}\n{upstream.decode("utf-8")}'

    return _frozen_rows.citation_problems(cites, taskledger.slug_of(task) if task else None, journal)


def _rows_refusal(problems: list[str]) -> str:
    return (
        f'{RULE_ID}: {"; ".join(problems)} -- a RULED row of a rows-mode path changes, and a row is promoted to '
        f'RULED, only under a user ruling (v1-migration D401). Door: {_frozen_rows.DOOR}.\n'
        'details: docs-src/dev/refusals.md#user-frozen-files (dev-lab)'
    )


def _problems(root: Path) -> list[str]:
    """The violations in *root*'s index: what a commit would carry, and what a CI checkout carries."""
    if not declared(root):
        return []
    text = _staged(root, FREEZE_FILE)
    if text is None:
        return [f'[tool.dev_lab.{_TABLE}] is declared but {FREEZE_FILE} is not tracked']
    try:
        repo = repo_name(root)
        freeze = parse(text.decode('utf-8'))
    except ValueError as exc:
        door = f'{_python()} -m dev_lab.dev.dep --bootstrap {root}'
        return [f'{exc} -- {UNREADABLE}, re-bootstrap the venv to the lock`s dev-lab first: {door}']
    receipt = _staged(root, RECEIPT_FILE)
    found = receipt_problems(repo, text, receipt, issuer_key()) + judge(freeze, lambda p: index_object(root, p))
    return found + _rows_parse(root, freeze)


def check(root: Path) -> None:
    """The always-on family check: raise naming every violation in *root*'s index, rows judged since the base."""
    if problems := _problems(root):
        raise AssertionError(_refusal('; '.join(problems)))
    freeze = _staged_freeze(root) if declared(root) else None
    if freeze is not None and (problems := _row_problems(root, freeze, None)):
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
    if row is None or rows[row] == SELF:
        msg = f'{path} is under no [frozen] row of {FREEZE_FILE} in {root}: rows {sorted(rows)}'
        raise ValueError(msg)
    oid = rows[row]
    if _git(root, 'cat-file', '-t', oid).strip() == b'blob':
        return {row: _git(root, 'cat-file', 'blob', oid)}
    listed = _git(root, '-c', 'core.quotepath=off', 'ls-tree', '-r', '-z', oid).decode('utf-8')
    found: dict[str, bytes] = {}
    for entry in filter(None, listed.split('\0')):
        meta, name = entry.split('\t', 1)
        rel = f'{row}/{name}'
        if (rel == path or rel.startswith(f'{path}/')) and meta.split()[1] == 'blob':
            found[rel] = _git(root, 'cat-file', 'blob', meta.split()[2])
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


def _request(root: Path, now: datetime) -> str:
    """Write the consent request approving *root*'s drafted freeze file; the line naming the grant."""
    text = (root / FREEZE_FILE).read_bytes()
    parse(text.decode('utf-8'))  # a malformed draft is refused before the user spends a code
    want = subject(repo_name(root), text)
    where = root / 'output' / 'logs' / now.strftime('%y/%m/%d') / 'consent'
    where.mkdir(parents=True, exist_ok=True)
    request = where / f'freeze-{want.rsplit(" ", 1)[1][:12]}.json'
    request.write_text(json.dumps({'action': ACTION, 'subject': want, 'params': {}}, indent=2) + '\n', encoding='utf-8')
    return (
        f'wrote {request.as_posix()} for {ACTION} {want!r}; ask the user for the cluster code, then run '
        f'`{_python()} -m dev_lab.ops.consent grant {request.as_posix()} --code <the code they gave>` and '
        f'`{_python()} -m dev_lab.dev.frozen receipt <the credential it wrote>`'
    )


def _receipt(root: Path, credential: Path) -> list[str]:
    """Place *credential* as *root*'s receipt once it approves the freeze file as it stands; the problems, else none."""
    data = credential.read_bytes()
    problems = receipt_problems(repo_name(root), (root / FREEZE_FILE).read_bytes(), data, issuer_key())
    if not problems:
        (root / RECEIPT_FILE).write_bytes(data)
    return problems


def main(argv: list[str] | None = None, *, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> int:
    """``commit``: refuse the staged index; ``commit-msg <file>``: judge the rows changed since the base.

    ``request``: write the consent request for the drafted freeze file.

    ``receipt <credential.json>``: place a granted credential as the receipt. ``--admit``: judge a shell hook payload
    on stdin. A refusal exits 1 with its reason on stdout.
    """
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.frozen', description=main.__doc__)
    parser.add_argument('mode', nargs='?', choices=('commit', 'commit-msg', 'request', 'receipt'))
    parser.add_argument('file', nargs='?', type=Path, help='receipt: the credential; commit-msg: the message file')
    parser.add_argument('--admit', action='store_true')
    args = parser.parse_args(argv)
    out = stdout or sys.stdout.buffer
    reason: str | None = None
    if args.admit:
        try:
            payload = json.loads((stdin or sys.stdin.buffer).read().decode('utf-8'))
            reason = _shell_refusal(payload) if isinstance(payload, dict) else None
        except ValueError, OSError, RuntimeError:
            return 0
    elif args.mode == 'commit':
        problems = _problems(Path.cwd())
        reason = _refusal('; '.join(problems)) if problems else None
    elif args.mode == 'request':
        out.write(_request(Path.cwd(), datetime.now(UTC)).encode('utf-8') + b'\n')
    elif args.mode == 'commit-msg' and args.file is not None:
        root = Path.cwd()
        freeze = _staged_freeze(root) if declared(root) else None
        message = args.file.read_text(encoding='utf-8')
        problems = _row_problems(root, freeze, message) if freeze is not None else []
        reason = _rows_refusal(problems) if problems else None
    elif args.mode == 'receipt' and args.file is not None:
        problems = _receipt(Path.cwd(), args.file)
        reason = _refusal('; '.join(problems)) if problems else None
    else:
        parser.error('name a mode: commit, commit-msg <message file>, request, receipt <credential.json>, or --admit')
    if reason is None:
        return 0
    out.write(reason.encode('utf-8') + b'\n')
    out.flush()
    return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
