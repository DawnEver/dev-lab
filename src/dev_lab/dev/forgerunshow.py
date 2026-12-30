"""WHAT A CLUSTER RUN LEARNED, PUBLISHED ON THE FORGE -- read by ``forge run show <sha>``, never over ssh.

User ruling 2026-10-31: never depend on ssh to learn what a verdict did; the cluster being unreachable from a
workstation is NORMAL. A run's status only says ``running 40/93 done 12/93``; which tests a round failed, timed
out or lost to the OOM killer -- and why -- lived in the round's streams under ``<root>/runs/<sha>/tree/.lab-ci``.

ONE SOURCE, TWO STAGES. Each folded round carries its losses (``rounds[n]['lost']``, written by
:func:`lab_commons.hpc.records.round_losses`): every failed, out-of-memory, timed-out or killed id with its kind,
peak MB, wall seconds and why. While the run is in flight the owner (:mod:`dev_lab.dev.forgerun`) posts those
rounds (:func:`publish_rounds`) to the records home as ONE mutable ledger, :func:`ledger_name`, each time a new
round folds. When the run ends its record (``run-<sha>-<part>-<req>.json.gz``) carries the same rounds plus its
final cells, and the reader takes the record over the ledger. Both names carry the sha, so the records prune keeps
and drops them together.

WHAT DID NOT RUN IS SAID TOO (:func:`not_run`): a test that needs what the part's hosts lack belongs to another part,
which a repository may leave to nobody. Measured 2026-12-26: a need added to seven cases took their tests out of the
count of reds, and no report said that none of them had been judged.

THE READER (:func:`show`) needs a forge credential and nothing else: no ssh, no cluster, no tree.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from lab_commons.hpc.pytest_item import DECIDED, badness
from lab_commons.log import emit

from dev_lab.dev import forgerunpost, forgesupersede, forgewithdraw
from dev_lab.dev.forge import Transport, forge_transport
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgerecords import listing, replace_named
from dev_lab.dev.forgerunstate import Cluster, Run
from dev_lab.dev.forgework import Client

__all__ = [
    'LEDGER',
    'RERUN',
    'failing',
    'ledger',
    'ledger_name',
    'main',
    'not_run',
    'posted_rounds',
    'publish_rounds',
    'rerun_words',
    'show',
    'show_command',
]

#: The ``<req>`` slot of the in-flight ledger's name: a record name, so it is pruned with its sha.
LEDGER: Final = 'rounds'

_NAME: Final = re.compile(r'^run-(?P<sha>[0-9a-f]{40})-(?P<part>[a-z]+)-(?P<req>[^/]+)\.json\.gz$')

#: :func:`badness` of an answer as declared.
_AS_DECLARED: Final = 2

#: A resource skip is an answer as declared for this host, never a failure of the run.
_NOT_FAILING: Final = frozenset({('unavailable', 'resource')})


#: The in-flight progress phrase :func:`rerun_words` writes, as a reader finds it (``forge queue``).
RERUN: Final = re.compile(r'\b\d+ red, \d+ without an answer over \d+ rounds?\b')


def rerun_words(lost: Sequence[Mapping[str, Any]], rounds: int) -> str:
    """``N red, M without an answer over R rounds``, short enough for a status description.

    A red is decided and never run again; what gave no answer (killed for memory, cut at a wall) is.
    """
    red = sum(one['kind'] in DECIDED for one in lost)
    return f'{red} red, {len(lost) - red} without an answer over {rounds} round{"s" * (rounds != 1)}'


def show_command(sha: str) -> str:
    """The whole command that reads what *sha*'s runs published."""
    return f'python -m dev_lab.dev.forge run show {sha}'


def ledger_name(sha: str, part: str) -> str:
    """The one in-flight ledger of *sha*'s *part*: ``run-<sha>-<part>-rounds.json.gz``."""
    return f'run-{sha}-{part}-{LEDGER}.json.gz'


def posted_rounds(rounds: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The FOLDED rounds of a run state (those carrying ``lost``), as the ledger publishes them."""
    return [
        {'round': n, 'job_ids': list(r.get('job_ids', ())), 'lost': list(r['lost'])}
        for n, r in enumerate(rounds)
        if 'lost' in r
    ]


def not_run(handed: Mapping[str, str]) -> list[str]:
    """``not run here, needs learn: 7`` per part the tests of *handed* belong to, the most first."""
    return [
        f'  not run here, needs {part}: {count}'
        for part, count in sorted(Counter(handed.values()).items(), key=lambda row: (-row[1], row[0]))
    ]


def ledger(client: Client, sha: str, part: str, rounds: Sequence[Mapping[str, Any]], handed: Mapping[str, str]) -> None:
    """Replace *sha*'s *part* ledger on the records home with its folded *rounds* and what it left to other parts."""
    body = {'sha': sha, 'part': part, 'rounds': posted_rounds(rounds), 'handed': dict(handed)}
    data = gzip.compress(json.dumps(body, sort_keys=True).encode('utf-8'), mtime=0)
    replace_named(client, ledger_name(sha, part), data)


def publish_rounds(
    client: Client, run: Run, cluster: Cluster, say: Callable[[str], None], tag: str
) -> tuple[Run, list[Mapping[str, Any]], int]:
    """Post the run's folded rounds as its ledger once a new one folds (user ruling 2026-10-31: readable without ssh).

    Returns the run, what its rounds lost so far and over how many folded rounds. A failed post is retried
    next tick, never fatal.
    """
    rounds = cluster.rounds(run)
    folded = posted_rounds(rounds)
    lost = [loss for one in folded for loss in one['lost']]
    if len(folded) <= run.rounds_posted:
        return run, lost, len(folded)
    try:
        ledger(client, run.sha, run.platform, rounds, cluster.handed(run))
    except ForgeCallFailed as failed:
        say(f'{tag}: could not publish round {len(folded) - 1}: {failed}')
        return run, lost, len(folded)
    say(f'{tag}: published round {len(folded) - 1} ({len(lost)} id(s) lost so far)')
    return forgerunpost.step(run, rounds_posted=len(folded)), lost, len(folded)


def failing(cells: Mapping[str, Mapping[str, Any]]) -> list[tuple[str, str, str]]:
    """``(id, status, why)`` of every cell that is not an answer as declared, ids sorted."""
    found = []
    for node, plain in sorted(cells.items()):
        reason = plain.get('reason') or {}
        if badness(plain) == _AS_DECLARED or (plain['status'], reason.get('kind')) in _NOT_FAILING:
            continue
        found.append((node, str(plain['status']), str(reason.get('text', ''))))
    return found


def _loss_line(one: Mapping[str, Any]) -> str:
    peak = 'peak ?' if one.get('peak_mb') is None else f'peak {one["peak_mb"]:.0f} MB'
    wall = 'wall ?' if one.get('wall_s') is None else f'wall {one["wall_s"]:.0f} s'
    return f'    {one["kind"]:<13} {one["id"]}  ({peak}, {wall}) {one.get("why", "")}'.rstrip()


def _part_lines(part: str, body: Mapping[str, Any], *, final: bool) -> list[str]:
    lines = [f'{part}: {"finished" if final else "in flight"}', *not_run(body.get('handed', {}))]
    for one in posted_rounds(body.get('rounds', ())) if final else body.get('rounds', ()):
        lost = one['lost']
        lines.append(f'  round {one["round"]}: {len(lost)} lost' if lost else f'  round {one["round"]}: clean')
        lines += [_loss_line(loss) for loss in lost]
    if final:
        bad = failing(body.get('cells', {}))
        lines.append(f'  final: {len(bad)} failing' if bad else '  final: no failing id')
        lines += [f'    {status:<13} {node}  {why}'.rstrip() for node, status, why in bad]
    return lines


def show(client: Client, sha: str) -> list[str]:
    """What *sha*'s cluster runs published, per part: each round's losses, and once finished the failing ids.

    *sha* may be short: it is resolved against the records this client's home holds, and an ambiguous one is
    refused naming each match. A part's newest record is final and wins over its ledger; a part with only a
    ledger is in flight. Finding nothing names the records home read and how to read another repository's.

    Raises:
        ValueError: *sha* is a prefix of more than one published sha.

    """
    named = [(found, item.url) for item in listing(client) if (found := _NAME.match(item.name))]
    shas = sorted({found['sha'] for found, _ in named if found['sha'].startswith(sha)})
    if len(shas) > 1:
        msg = (
            f'{sha} is ambiguous on the records home: it starts {", ".join(one[:12] for one in shas)}; give more of it'
        )
        raise ValueError(msg)
    if not shas:
        said = (
            f'{sha[:12]}: nothing published on the records home of {client.forge.identity}; a run of another '
            'repository is read with --repo <its checkout>, or from that checkout'
        )
        return [said]
    sha = shas[0]
    newest: dict[str, tuple[bool, str]] = {}
    for found, url in named:  # oldest first, so the last of a kind is the newest
        if found['sha'] != sha:
            continue
        final = found['req'] != LEDGER
        if final or not newest.get(found['part'], (False, ''))[0]:
            newest[found['part']] = (final, url)
    lines = [f'{sha[:12]}:']
    for part, (final, url) in sorted(newest.items()):
        body = json.loads(gzip.decompress(client.download(url)).decode('utf-8'))
        lines += _part_lines(part, body, final=final)
    return lines


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
) -> int:
    """``run show <sha>`` / ``run supersede|withdraw --ref <ref>``; exit 1 when the forge cannot be read or written.

    ``supersede`` settles every claim on *ref*'s earlier heads ``superseded by <tip>``
    (:func:`dev_lab.dev.forgesupersede.settle_superseded`) and names each one it settled. ``withdraw`` releases
    the claims on *ref*'s own tip retryable and asks the serving seat to cancel its unstarted tasks
    (:func:`dev_lab.dev.forgewithdraw.withdraw_tip`).
    """
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge run', description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest='verb', required=True)
    shown = verbs.add_parser('show', help="each round's lost ids and the final failing ids, from the forge only")
    shown.add_argument('sha', type=str.lower, help='the commit, full or an unambiguous prefix')
    shown.add_argument('--repo', type=Path, help="the checkout whose forge's records home is read (default: here)")
    gone = verbs.add_parser('supersede', help="settle every claim on a ref's earlier heads superseded by its tip")
    gone.add_argument('--ref', required=True, help='the branch whose earlier heads are superseded (origin, as fetched)')
    pulled = verbs.add_parser(
        'withdraw', help="release a ref's tip claims retryable and cancel its unstarted cluster tasks"
    )
    pulled.add_argument('--ref', required=True, help='the pull-request head whose tip run is withdrawn (origin)')
    pulled.add_argument('--reason', default='', help='why, recorded in the release')
    parser.set_defaults(repo=None)  # a verb without --repo reads here
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    root = args.repo or (Path.cwd() if cwd is None else cwd)
    try:
        client = client_for(root, env=env, transport=transport)
        if args.verb == 'supersede':
            for sha, context, by in forgesupersede.settle_superseded(root, client, args.ref):
                emit(f'{sha[:12]} {context}: superseded by {by[:12]}')
            return 0
        if args.verb == 'withdraw':
            for line in _withdraw_lines(root, client, args.ref, args.reason):
                emit(line)
            return 0
        for line in show(client, args.sha):
            emit(line)
    except ForgeCallFailed as failed:
        emit(f'[forge] {failed}', err=True)
        return 1
    except (OSError, ValueError) as failed:
        emit(f'[run] {failed}', err=True)
        return 1
    return 0


def _withdraw_lines(root: Path, client: Client, ref: str, reason: str) -> list[str]:
    """What ``run withdraw`` did: each released claim and the cancel request, or the no-op."""
    tip, released = forgewithdraw.withdraw_tip(root, client, ref, reason)
    if not released:
        return [f'{ref} at {tip[:12]}: no live claim -- nothing withdrawn']
    lines = [f'{tip[:12]} {context}: claim released retryable' for context in released]
    return [
        *lines,
        (
            f"{tip[:12]}: the serving seat cancels its run's unstarted cluster tasks on its next tick (started ones "
            'drain); this forge write is the request'
        ),
        f'{ref} is offered again on a later tick',
    ]


# a cluster run's findings published on the forge, new here
__provenance__ = ('original',)
