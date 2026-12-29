"""THE OUTBOX -- every outward forge write is journaled before it is attempted and replayed until acknowledged.

TWO HALVES, ONE DIRECTORY. The WRITE JOURNAL (:mod:`dev_lab.dev._forge_journal`, ``writes/``) holds every
write the forge door attempted and the forge has not acknowledged -- a status, a comment, an attachment, a
label, an issue -- fsynced before the attempt; :func:`replay` sends each again (after its probe found it not
landed) until the forge answers, so a crash or a forge outage loses nothing and never double-posts. The HELD
STATUSES (below) are the posts whose commit the forge does not hold yet: they wait here, then go through the
same door, and so through the same journal.

THE DEFECT IT FIXES. A run finishes on a commit that is usually not pushed yet -- a lane verifies
before it pushes, an integration tree is judged before the integration push -- and the forge refuses
a status on a commit it does not hold. Posting at the end of the run therefore FAILED EVERY TIME,
and raising (post-failed-and-continue is retired) lost nothing but also published nothing.

THE RULE. A finished run :func:`enqueue`s its post: commit, context, state, description, and the run
record to attach. :func:`flush` posts every queued entry whose commit is reachable from an ``origin``
remote-tracking ref -- the local, offline reading of "the forge holds it", which a push updates the
moment it lands -- and deletes the entry only once the post landed. An entry whose commit is not on
``origin`` yet is HELD, never dropped. Who flushes: the run itself right after queuing (a commit
already pushed posts at once), ``python -m dev_lab.dev.forge publish`` after a push, and every
``forge tick`` (:mod:`dev_lab.dev.forgetick`).

A POST THAT WAS ATTEMPTED AND FAILED RAISES (:class:`PostFailed`, naming its remedy) after every other
entry was tried; the failed entry stays queued -- unless the forge refused it FINALLY
(:attr:`~dev_lab.dev.forgefailure.ForgeCallFailed.final`, the one rule for every outbox path): that entry is
dropped and named once, since a definitive 4xx replayed every tick never lands. A 404 for a commit ``origin`` holds is
no definitive one: it is asked again within netverb's bound first (:func:`_landed`).
A post that could not be attempted -- no credential
or no ``origin`` on this box -- is reported and kept, never raised: the box simply does not publish.

WHERE IT LIVES. ``forge/outbox/`` in the MAIN checkout's output kind (storage.md) (resolved through git's common
directory, as the verdict ledger is), so every lane of one repository shares one queue. One JSON file
per entry, so two runs never race on one document.

A RESULT IS CONTENT-ADDRESSED HERE BEFORE IT IS UPLOADED (design D19). :func:`enqueue` writes the record
beside its entry under :func:`content_name` -- its name with the sha-256 of its bytes -- through a durable
write (temp, fsync, rename), so a crash leaves the whole record or none; the upload then names it by that
hash and :func:`~dev_lab.dev.forgerecords.attach` sends nothing the forge already holds under it. The same
bytes are one asset however often they are queued; different bytes are a different asset, never a rewrite.
A record leaves the outbox once no queued entry still names it.
"""

from __future__ import annotations

import argparse
import dataclasses
import functools
import hashlib
import json
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

from lab_commons.compute.durable import durable_write
from lab_commons.log import emit

from dev_lab.dev._forge_journal import OUTBOX_IN_OUTPUT, Journal, journal_for, outbox_dir
from dev_lab.dev.forge import (
    NoCredential,
    Transport,
    UnreadableRemote,
    forge_transport,
    on_origin,
)
from dev_lab.dev.forgealarm import NONDETERMINISM, Alarm, sound
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgerecords import attach
from dev_lab.dev.forgestatus import STATES, CommitStatus, status_history, status_post
from dev_lab.dev.forgework import Client
from dev_lab.dev.netverb import DEFAULT_ATTEMPTS, DEFAULT_BACKOFF_S
from dev_lab.dev.producer import delivered
from dev_lab.dev.venvpath import running_interpreter
from dev_lab.supervise.notice import Context

__all__ = [
    'OUTBOX_IN_OUTPUT',
    'RESULTS',
    'Post',
    'PostFailed',
    'content_name',
    'deliver_unit',
    'enqueue',
    'flush',
    'main',
    'outbox_dir',
    'queued',
    'replay',
    'run_attempt',
    'unprompted_client',
]

#: The states that are a RESULT -- a verdict; ``error`` releases a claim and ``pending`` is one.
RESULTS: Final = frozenset({'success', 'failure'})

#: The environment variable an Actions job carries its run ATTEMPT in: 1 for the first run, N for the N-th re-run.
RUN_ATTEMPT_VAR: Final = 'GITHUB_RUN_ATTEMPT'


def run_attempt(env: Mapping[str, str] | None = None) -> int:
    """The run attempt *env* (default: this process's) declares (:data:`RUN_ATTEMPT_VAR`); 1 for none or junk."""
    raw = (os.environ if env is None else env).get(RUN_ATTEMPT_VAR, '')
    return int(raw) if raw.isdigit() and int(raw) > 0 else 1


#: The length of a full sha-1 commit id, the only commit name the forge's status endpoint takes.
SHA_LENGTH: Final = 40

#: What a forge answers for a commit it does not find.
_NOT_FOUND: Final = 404
_REMEDY: Final = (
    f'it stays queued; re-run `{running_interpreter()} -m dev_lab.dev.forge publish` once the forge answers '
    f'(`{running_interpreter()} -m dev_lab.dev.forge status list <sha>` shows what it holds)'
)


class PostFailed(RuntimeError):
    """A status post was attempted and did not land; the message names the cause and the remedy."""


@dataclass(frozen=True)
class Post:
    """One queued status: what to post on which commit, and the record (a file name in the outbox) to attach."""

    sha: str
    context: str
    state: str
    description: str
    record: str = ''
    #: The repository the status lands on when it is not this checkout's ``origin`` -- a data PR's consumer run
    #: (:mod:`dev_lab.dev.forgedataruns`) posts on the DATA repo; empty is ``origin``.
    repo: str = ''
    #: The producing run's attempt (:func:`run_attempt`): above 1 the result is a person's deliberate RE-RUN, which
    #: supersedes an earlier result for the same commit and context instead of alarming as a duplicate.
    attempt: int = 1

    def __post_init__(self) -> None:
        """A state the forge does not take, or a sha that is not a full commit id, is refused at queuing."""
        if self.state not in STATES:
            msg = f'a status state is one of {STATES}, not {self.state!r}'
            raise ValueError(msg)
        if len(self.sha) != SHA_LENGTH:
            msg = f'a status names a full 40-hex commit id, not {self.sha!r}'
            raise ValueError(msg)

    @property
    def key(self) -> str:
        """The entry's file stem: one entry per commit and context, a newer run replacing an older one."""
        stem = f'{self.sha}-{self.context.replace("/", "_").replace(":", "_")}'  # a file name on every OS
        return f'{stem}-{hashlib.sha256(self.repo.encode()).hexdigest()[:8]}' if self.repo else stem


def content_name(name: str, data: bytes) -> str:
    """*name* with 16 hex of the sha-256 of *data* before its suffixes (``run-<sha>-linux-r1-<hash>.json.gz``)."""
    stem, dot, suffixes = name.partition('.')
    return f'{stem}-{hashlib.sha256(data).hexdigest()[:16]}{dot}{suffixes}'


def enqueue(root: Path, post: Post, *, record: Path | None = None) -> Path:
    """Queue *post*, its *record* stored beside it under its content name; returns the entry's path.

    A queued entry for the same commit and context is REPLACED -- the newer run speaks for the commit.
    """
    directory = outbox_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    if record is not None:
        data = record.read_bytes()
        kept = durable_write(directory / content_name(record.name, data), data)
        post = dataclasses.replace(post, record=kept.name)
    return durable_write(
        directory / f'{post.key}.json', json.dumps({**asdict(post), 'queued_at': time.time()}).encode()
    )


def queued(root: Path) -> tuple[Post, ...]:
    """Every queued post, in file order; a torn entry is skipped, never served."""
    directory = outbox_dir(root)
    found = []
    for path in sorted(directory.glob('*.json')) if directory.is_dir() else ():
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            found.append(
                Post(raw['sha'], raw['context'], raw['state'], raw['description'], raw.get('record', ''),
                     raw.get('repo', ''), int(raw.get('attempt', 1)))
            )  # fmt: skip
        except ValueError, KeyError, TypeError:
            continue
    return tuple(found)


#: A publish runs unattended (end of a verify, inside a tick), so the credential lookup must never PROMPT.
_NO_PROMPT: Final = {'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never'}


def unprompted_client(root: Path, *, url: str = '') -> Client:
    """The forge client for *root*, or another repository's *url*, whose credential lookup never prompts."""
    # Set in THIS process rather than passed as ``env=``: an explicit env is the test seam, which
    # also blanks PATH for ``git credential`` -- and that hides the real helper from a real run.
    for name, value in _NO_PROMPT.items():
        os.environ.setdefault(name, value)
    return client_for(root, url=url)


def replay(journal: Journal, client: Client, *, now: float | None = None) -> list[str]:
    """Send every journaled write again until the forge acknowledges it; one line per write.

    A write past its ``until`` is dropped by name (a lease is worth only its first answer); a write whose
    probe finds it already landed is acknowledged without sending; one the forge still refuses or cannot
    take stays journaled for the next tick -- unless its refusal is FINAL (:attr:`ForgeCallFailed.final`): that
    write is dropped by name once, since replaying a definitive 4xx on every tick of every host never lands it.
    """
    lines: list[str] = []
    moment = time.time() if now is None else now
    for write in journal.pending():
        what = f'{write.method} {write.path.split("?")[0]}'
        if write.until <= moment:
            journal.ack(write.key)
            lines.append(f'outbox: dropped {what} -- past its until, never replayed')
            continue
        try:
            if client.landed(write) is not None:
                journal.ack(write.key)
                lines.append(f'outbox: {what} had landed -- acknowledged, not sent again')
                continue
            client.resend(write)
        except ForgeCallFailed as exc:
            if exc.final is None:
                lines.append(f'outbox: kept {what} -- {exc.report.diagnosis.value}')
                continue
            journal.ack(write.key)
            lines.append(f'outbox: dropped {what} -- the forge refused it ({exc.final}), final')
            continue
        journal.ack(write.key)
        lines.append(f'outbox: replayed {what}')
    return lines


def _replayed(root: Path, client: Callable[[Path], Client]) -> list[str]:
    """Replay *root*'s write journal; a box with no credential keeps it and says so."""
    journal = journal_for(root)
    if not journal.pending():
        return []
    try:
        built = client(root)
    except (NoCredential, UnreadableRemote) as exc:
        return [f'outbox: kept {len(journal.pending())} journaled write(s) -- no forge credential or remote ({exc})']
    return replay(journal, built)


def _deliver(root: Path, built: Client, post: Post, alarm: Callable[[Alarm], object]) -> str:
    """Post *post* with its record -- unless a RESULT for its commit and context is already on the forge.

    THE FIRST RESULT WINS (design D18). A run is deterministic, so a second result for the same unit is a
    duplicate run (a lost lease, a partition): an identical one is dropped, unless a later status that is no result
    hides the first (2026-12-25: a pass under an ``absent`` row could never be read again); a DIFFERING one is never
    posted and sounds :data:`~dev_lab.dev.forgealarm.NONDETERMINISM` -- the unit is not deterministic.

    A RE-RUN IS NOT A DUPLICATE (2026-11-23). A person re-running a failed part job (``gh run rerun --failed``)
    asks for a new verdict; under the first-wins rule its pass was alarmed and never posted, so the first attempt's
    failure stood and merge-ready read the part FAIL for good. A post whose :attr:`Post.attempt` is above 1
    supersedes a differing first result: it is posted, and the latest per context is what every reader reads.

    ONE OWNER PER WRITE. A held entry is already durable and is retried every flush until delivered, so its
    upload and status go through the door WITHOUT the write journal; journaling them too gave a failed post
    two owners, and after an outage both delivered it (a duplicate ``error`` status).
    """
    directory = outbox_dir(root)
    built = dataclasses.replace(built, journal=None)  # the held entry owns this write, not the journal
    first, buried = _decided(built, post)
    supersedes = first is not None and first.state != post.state and post.attempt > 1
    if first is None or supersedes or (buried and first.state == post.state):
        url = attach(built, directory / post.record, root=root).url if post.record else ''
        status_post(
            built, post.sha, context=post.context, state=post.state, description=post.description, target_url=url
        )
        delivered(post.context)
        line = f'status: {post.context}={post.state} on {post.sha[:12]}' + (f' -> {url}' if url else '')
        if supersedes:
            line += f' (re-run attempt {post.attempt} supersedes the first {first.state})'
    elif first.state == post.state:
        delivered(post.context)  # the forge already holds this very result
        line = f'status: {post.context} on {post.sha[:12]} already holds {first.state} -- the identical result dropped'
    else:
        forge = built.forge
        alarm(
            Alarm(
                NONDETERMINISM, f'https://{forge.host}/{forge.owner}/{forge.repo}.git',
                f'{post.context} on {post.sha[:12]} gave {first.state} and then {post.state}',
                f'the first result ({first.description}) stands; the later one ({post.description}) was not posted. '
                'The same unit gave two results: find what made it non-deterministic.',
                context=Context(sha=post.sha),
            )
        )  # fmt: skip
        line = f'status: {post.context} on {post.sha[:12]} held {first.state}; a later {post.state} ALARMED, not posted'
    _retire(root, post)
    return line


def _retire(root: Path, post: Post) -> None:
    """Remove *post*'s entry, and its record once no queued entry still names it."""
    directory = outbox_dir(root)
    (directory / f'{post.key}.json').unlink(missing_ok=True)
    if post.record and all(other.record != post.record for other in queued(root)):
        (directory / post.record).unlink(missing_ok=True)


def _decided(built: Client, post: Post) -> tuple[CommitStatus | None, bool]:
    """The first RESULT (:data:`RESULTS`) in *post*'s context on its commit, and whether a later status hides it."""
    if post.state not in RESULTS:
        return None, False
    history = [one for one in status_history(built, post.sha) if one.context == post.context]
    first = next((one for one in history if one.state in RESULTS), None)
    return first, first is not None and history[-1].state not in RESULTS


def _elsewhere(root: Path, post: Post, alarm: Callable[[Alarm], object], failures: list[str]) -> str:
    """Deliver *post* to its own repository (:attr:`Post.repo`); a failure joins *failures* and stays queued."""
    try:
        return _deliver(root, unprompted_client(root, url=post.repo), post, alarm)
    except (NoCredential, UnreadableRemote) as exc:
        return f'status: kept {post.context} on {post.sha[:12]} for {post.repo} -- no forge credential ({exc})'
    except (ForgeCallFailed, OSError, ValueError, KeyError) as exc:
        failures.append(f'{post.context} on {post.sha[:12]} for {post.repo}: {exc}')
        return f'status: kept {post.context} on {post.sha[:12]} for {post.repo}'


def deliver_unit(
    root: Path, built: Client, sha: str, context: str, *, alarm: Callable[[Alarm], object] = sound
) -> list[str]:
    """Deliver the held entries of ONE unit (*sha*, *context*) now, whether or not an ``origin`` ref names *sha*.

    For a job the forge started FOR *sha* (:func:`dev_lab.dev.jobparts.produce`): its checkout often names the commit
    in no remote-tracking ref, so the producer's result stayed held, the job read no settled part and posted
    ``error`` -- and the held pass, flushed later, met "the first result wins" and was dropped. The forge holds a
    commit it started a job for, so that check is moot here; every other unit keeps waiting for :func:`flush`.
    """
    return [
        _landed(functools.partial(_deliver, root, built, post, alarm))
        for post in queued(root)
        if not post.repo and post.sha == sha and post.context == context
    ]


def _landed(deliver: Callable[[], str]) -> str:
    """*deliver*'s line; a 404 is asked again within netverb's bound, for the commit it says is missing is on origin.

    Measured 2026-12-29: GitHub answered one POST of a passed part so, the pass was dropped as refused for good, and a
    trunk whose every test had passed was not promoted.
    """
    for _ in range(DEFAULT_ATTEMPTS - 1):
        try:
            return deliver()
        except ForgeCallFailed as exc:
            if exc.final != _NOT_FOUND:
                raise
        time.sleep(DEFAULT_BACKOFF_S)
    return deliver()


def flush(
    root: Path, *, client: Callable[[Path], Client] = unprompted_client, alarm: Callable[[Alarm], object] = sound
) -> list[str]:
    """Replay the write journal, then post every held entry whose commit is on ``origin``; one line per entry.

    Raises:
        PostFailed: at least one attempted post failed; every other entry was still tried, and the
            failed ones stay queued.

    """
    lines: list[str] = _replayed(root, client)
    failures: list[str] = []
    built: Client | None = None
    for post in queued(root):
        if post.repo:  # another repository's commit: its own forge holds it, never this origin
            lines.append(_elsewhere(root, post, alarm, failures))
            continue
        if not on_origin(root, post.sha):
            lines.append(f'status: held {post.context} on {post.sha[:12]} -- the commit is not on origin yet')
            continue
        try:
            built = built or client(root)
        except (NoCredential, UnreadableRemote) as exc:
            lines.append(f'status: kept {post.context} on {post.sha[:12]} -- no forge credential or remote ({exc})')
            continue
        try:
            lines.append(_landed(functools.partial(_deliver, root, built, post, alarm)))
        except ForgeCallFailed as exc:
            if exc.final is not None:
                _retire(root, post)
                lines.append(
                    f'status: dropped {post.context} on {post.sha[:12]} -- the forge refused it ({exc.final}), final'
                )
                continue
            failures.append(f'{post.context} on {post.sha[:12]} ({exc.report.diagnosis.value}): {exc}')
            continue
        except (OSError, ValueError, KeyError) as exc:
            failures.append(f'{post.context} on {post.sha[:12]}: {exc!r}')
            continue
    if failures:
        msg = '\n'.join([*lines, *(f'status: post FAILED {line}' for line in failures), f'remedy: {_REMEDY}'])
        raise PostFailed(msg)
    return lines


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
) -> int:
    """``python -m dev_lab.dev.forge publish``: post every queued status whose commit is on origin."""
    argparse.ArgumentParser(prog='dev_lab.dev.forge publish', description=main.__doc__).parse_args(
        list(sys.argv[2:] if argv is None else argv)
    )
    root = Path.cwd() if cwd is None else cwd

    def build(here: Path) -> Client:
        return client_for(here, env=env, transport=transport) if env is not None else unprompted_client(here)

    try:
        lines = flush(root, client=build)
    except PostFailed as failed:
        emit(str(failed), err=True)
        return 1
    for line in lines or ['status: the outbox is empty']:
        emit(line)
    return 0


if __name__ == '__main__':
    sys.exit(main())


__provenance__ = ('original',)
