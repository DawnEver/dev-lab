"""PER-ROW RECEIPTS (PROPOSED, a consumer board ask, #705 c163955): the user's consent covers named frozen ROWS.

A receipt once pinned the whole bytes of :data:`dev_lab.dev.frozen.FREEZE_FILE`, so unrelated rows of one file rode
together and any change to the file voided it. Now a frozen ROW is the unit of consent (:class:`Row`):

- an entry of ``[frozen]`` -- ``path`` its key, ``value`` its object id or ``"rows"`` (``{ mode = "rows" }``),
  ``None`` once deleted; the freeze file's own ``"self"`` entry is no fact the user consents to;
- a RULED row of a rows-mode TOML file (:mod:`dev_lab.dev._frozen_rows`) -- ``path`` the file, ``row`` its key
  (:func:`dev_lab.dev._frozen_rows.changes`), ``value`` the sha256 of its lines, ``None`` once deleted.

:data:`dev_lab.dev.frozen.RECEIPT_FILE` holds ``{"receipts": [<entry>, ...]}``, one entry per granted credential:

- ``{"rows": [<row>, ...], "credential": {...}}`` -- the subject is ``<repo> <sha256 of the canonical row set>``
  (:func:`subject`); it covers exactly its rows;
- ``{"freeze": "<freeze.toml text>", "credential": {...}}`` -- the whole-file approval: the subject is
  ``<repo> <sha256 of that text>``; it covers every ``[frozen]`` entry the text holds, by value, so a later change
  of another row never voids it.

A row is covered when some entry that verifies holds it with the same value. A commit (pre-commit, the always-on
check) needs EVERY ``[frozen]`` entry it holds covered -- a receipt stays in the list while its rows stand; a
promotion, a break-glass merge and an ``apply`` need every row they change covered, so several small receipts settle
one promotion and unrelated rows never block each other. Both kinds name the one consent action
:data:`dev_lab.dev.frozen.ACTION`.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, cast

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    from dev_lab.dev.frozen import Freeze

__all__ = [
    'Row',
    'add',
    'canonical',
    'covered',
    'covered_by',
    'entries_of',
    'freeze_changes',
    'is_retired_format',
    'parse_rows',
    'retired_format_refusal',
    'subject',
    'uncovered',
]

#: The value of a ``{ mode = "rows" }`` entry.
ROWS_VALUE: Final = 'rows'


@dataclass(frozen=True, slots=True)
class Row:
    """One frozen fact as it stands after a change: its path, rows-mode row key (``None``: a [frozen] entry), value.

    Ordered totally by (path, row, value), ``None`` first: one request may hold a whole-file row beside a
    row-frozen one.
    """

    path: str
    row: str | None
    value: str | None

    def _key(self) -> tuple[str, bool, str, bool, str]:
        return (self.path, self.row is not None, self.row or '', self.value is not None, self.value or '')

    def __lt__(self, other: Row) -> bool:
        return self._key() < other._key()

    def as_json(self) -> dict[str, str | None]:
        return {'path': self.path, 'value': self.value} | ({'row': self.row} if self.row is not None else {})

    def __str__(self) -> str:
        where = self.path if self.row is None else f'{self.path} {self.row}'
        return f'{where} = {self.value[:12] if self.value else "(deleted)"}'


def _entries(freeze: Freeze | None) -> dict[str, str]:
    from dev_lab.dev.frozen import SELF  # noqa: PLC0415 -- the freeze module imports this one

    if freeze is None:
        return {}
    found = {path: oid for path, oid in freeze.frozen.items() if oid != SELF}
    return found | dict.fromkeys(freeze.rows, ROWS_VALUE)


def freeze_changes(old: Freeze | None, new: Freeze) -> set[Row]:
    """The ``[frozen]`` entries *new* changes against *old* (``None``: none), each with its new value."""
    before, after = _entries(old), _entries(new)
    return {Row(p, None, after.get(p)) for p in before.keys() | after.keys() if before.get(p) != after.get(p)}


def canonical(rows: Iterable[Row]) -> str:
    """The one text a row set hashes to: its rows sorted, compact JSON."""
    return json.dumps([r.as_json() for r in sorted(set(rows))], sort_keys=True, separators=(',', ':'))


def subject(repo: str, rows: Iterable[Row]) -> str:
    """The consent subject approving *rows* in *repo*: ``<repo> <sha256 of the canonical row set>``."""
    return f'{repo} {hashlib.sha256(canonical(rows).encode("utf-8")).hexdigest()}'


def parse_rows(data: object) -> set[Row]:
    """*data* (a JSON list of rows) as rows; ValueError names the fault."""
    if not isinstance(data, list):
        msg = 'its "rows" is not a list'
        raise ValueError(msg)  # noqa: TRY004 -- every malformed receipt is one ValueError for its reader
    found: set[Row] = set()
    for raw in cast('list[object]', data):
        item = cast('dict[str, object]', raw) if isinstance(raw, dict) else {}
        path, row, value = item.get('path'), item.get('row'), item.get('value')
        shaped = set(item) - {'row'} == {'path', 'value'} and isinstance(path, str)
        if not (shaped and isinstance(row, str | None) and isinstance(value, str | None)):
            msg = f'{raw!r} is not a row {{"path", "value"[, "row"]}}'
            raise ValueError(msg)
        found.add(Row(cast('str', path), row, value))
    return found


def is_retired_format(receipt: bytes | None) -> bool:
    """Whether *receipt* is the retired format: one bare whole-file credential, no ``{"receipts": [...]}``."""
    try:
        data = json.loads(receipt.decode('utf-8')) if receipt is not None else None
    except ValueError, UnicodeError:
        return False
    return isinstance(data, dict) and 'receipts' not in data and 'subject' in data


def retired_format_refusal() -> str:
    """The one line naming the retired receipt format and its one-time conversion door (FORMATS-MIGRATE-ONCE)."""
    from dev_lab.dev.frozen import RECEIPT_FILE, python_of  # noqa: PLC0415

    return (
        f'FORMATS-MIGRATE-ONCE: {RECEIPT_FILE} is the retired whole-file credential, not {{"receipts": [...]}} -- '
        f'convert it once, in the commit that bumps dev-lab: `{python_of()} -m dev_lab.dev.frozen receipt '
        f'{RECEIPT_FILE}` (it becomes a whole-file approval of the freeze file it signed; a relock does it itself)'
    )


def entries_of(receipt: bytes | None) -> list[dict[str, Any]]:
    """The entries of a receipt file; ValueError names why it is no ``{"receipts": [...]}``."""
    from dev_lab.dev.frozen import RECEIPT_FILE  # noqa: PLC0415

    if receipt is None:
        return []
    try:
        data = json.loads(receipt.decode('utf-8'))
    except (ValueError, UnicodeError) as exc:
        msg = f'{RECEIPT_FILE} is not JSON: {exc}'
        raise ValueError(msg) from exc
    if is_retired_format(receipt):
        raise ValueError(retired_format_refusal())
    listed = cast('dict[str, object]', data).get('receipts') if isinstance(data, dict) else None
    if not isinstance(listed, list) or not all(isinstance(e, dict) for e in cast('list[object]', listed)):
        msg = f'{RECEIPT_FILE} is not a receipt list `{{"receipts": [...]}}`'
        raise ValueError(msg)
    return cast('list[dict[str, Any]]', listed)


def covered_by(repo: str, entry: Mapping[str, Any], key: Ed25519PublicKey | None) -> set[Row]:
    """The rows one verified *entry* covers; ValueError names why it covers none."""
    from dev_lab.dev import frozen  # noqa: PLC0415

    if key is None:
        msg = 'no consent issuer key is declared ([consent] public_key), so no receipt can be verified'
        raise ValueError(msg)
    credential = entry.get('credential')
    if 'freeze' in entry:
        text = entry['freeze']
        if not isinstance(text, str):
            msg = 'its "freeze" is not text'
            raise ValueError(msg)
        rows = {Row(p, None, v) for p, v in _entries(frozen.parse(text)).items()}
        want = frozen.subject(repo, text.encode('utf-8'))
    else:
        rows = parse_rows(entry.get('rows'))
        want = subject(repo, rows)
    if problems := frozen.credential_problems(credential, key, want):
        raise ValueError('; '.join(problems))
    return rows


def covered(repo: str, receipt: bytes | None, key: Ed25519PublicKey | None) -> tuple[set[Row], list[str]]:
    """``(the rows the receipt file covers, why an entry covers nothing)``."""
    from dev_lab.dev.frozen import RECEIPT_FILE  # noqa: PLC0415

    if key is None:
        return set(), ['no consent issuer key is declared ([consent] public_key), so no receipt can be verified']
    try:
        listed = entries_of(receipt)
    except ValueError as exc:
        return set(), [str(exc)]
    rows: set[Row] = set()
    problems: list[str] = []
    for n, entry in enumerate(listed):
        try:
            rows |= covered_by(repo, entry, key)
        except (ValueError, TypeError) as exc:
            problems.append(f'{RECEIPT_FILE} receipt #{n + 1} covers nothing: {exc}')
    return rows, problems


def uncovered(repo: str, receipt: bytes | None, needs: Iterable[Row], key: Ed25519PublicKey | None) -> list[str]:
    """Every changed row of *needs* no verified receipt covers, each named; empty when all are covered."""
    from dev_lab.dev.frozen import RECEIPT_FILE  # noqa: PLC0415

    wanted = set(needs)
    if not wanted:
        return []
    if is_retired_format(receipt):  # one named wall, never a "no receipt covers" line per row
        return [retired_format_refusal()]
    rows, problems = covered(repo, receipt, key)
    missing = sorted(wanted - rows)
    if not missing:
        return []
    if receipt is None:
        problems = [f'{RECEIPT_FILE} is missing', *problems]
    return [f'no receipt covers the changed frozen row {row}' for row in missing] + problems


def add(receipt: bytes | None, entry: Mapping[str, Any]) -> bytes:
    """*receipt* with *entry* added (a legacy or unreadable file starts afresh): one entry per line, sorted."""
    try:
        listed = entries_of(receipt)
    except ValueError:
        listed = []
    lines = sorted({json.dumps(e, sort_keys=True) for e in [*listed, dict(entry)]})
    return ('{"receipts": [\n' + ',\n'.join(lines) + '\n]}\n').encode('utf-8')
