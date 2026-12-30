"""NETWORK-RETRY-THEN-REPORT: a bounded retry around a network verb, and a REPORT the caller reads.

THE FAMILY VACUUM THIS CLOSES, MEASURED 2026-09-17. The rule has been in the shared registry since
it was written, and its only mechanism anywhere is ``consumer-a/scripts/hooks/with-retry.sh``
-- which stamps a ``CONSUMER_A_PUSH_ID`` and hands it to that repo's ``push_lock.py``, so it is that
repo's gate machinery rather than a family capability and was never portable. ``consumer-b`` has the
SUBJECT and no mechanism at all: ``scripts/pull_all.py`` calls ``git clone``/``git pull`` with a
timeout and ZERO retries, and ``scripts/consumer-b-update.sh`` exits on the first failed ``fetch`` --
so a five-minute timer turns one DNS blip into ``FETCH FAILED`` and a skipped deploy. That repo had
to leave the rule ABSENT with the reason "a guard would demand a file that cannot exist". This is
the file. consumer-a removed that push id and lock advisor on 2026-10-10: a push never
reads the box lock.

WHAT IS UNIVERSAL AND WHAT WAS LOCAL, read off the shell wrapper rather than guessed:

* UNIVERSAL -- a bounded attempt count with a backoff between attempts; the whole combined output
  being what the classification reads; the PERMANENT/TRANSIENT split and the refusal to spend the
  remaining attempts on a permanent; capturing the exit code immediately; and reporting with a
  diagnosis instead of the word "blocked".
* LOCAL -- ``CONSUMER_A_PUSH_ID``, ``push_lock.py``, the original wrapper's interpreter search that
  borrowed main's ``.venv``, and "is this push blocked by MY OWN previous attempt's gate". That last one is
  genuinely universal in SHAPE and has no portable answer: it needs a repo's own lock. It is reached
  here through *before_retry*, so an adopter supplies the answer without forking the loop.

A REPORT, NOT A PRINTED STRING. "Reports with its diagnosis" is the half that makes this rule worth
having, and a sentence on stderr is not something a caller can branch on. :class:`Report` is DATA:
every attempt with its own diagnosis, a :class:`Disposition` that says whether the loop recovered,
refused or ran out, and a remedy sentence DERIVED from those rather than stored beside them. The two
known consumers are one Python caller and one shell caller, so the report also renders as JSON
through ``python -m dev_lab.dev.netverb``.

REACHED BY NAME, NEVER COPIED -- the :mod:`dev_lab.dev.githooks` shape rather than the
:mod:`dev_lab.dev.agenthooks` one. ``agenthooks`` installs a stamped copy because a
``PreToolUse`` command line lives in a committed ``settings.json`` read on other boxes and runs on
every tool call. Neither pressure exists here: a shell caller already has an interpreter (both known
consumers run inside a ``.venv``) and a fetch costs a network round trip, so one interpreter start
is noise. A copied payload would be the fork this family refuses, and a stamp is only worth paying
for when nothing else can be done.

IT COMPOSES WITH :mod:`dev_lab.dev.bounded` RATHER THAN RESTATING IT. Every attempt runs through
:func:`~dev_lab.dev.bounded.run_bounded`, so the wall terminates the process TREE -- which is
the defect that module exists for and is not re-decided here. This module owns exactly the
remainder: how many attempts, which failures deserve one, and what the caller is told.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from lab_commons.log import emit

from dev_lab.dev import _netverb_push, devdeclared
from dev_lab.dev._hook_admit import refusal, write_targets
from dev_lab.dev._netverb_argv import NotANetworkVerb, no_followed_tags, program_of, spelled
from dev_lab.dev._netverb_diverged import diverged_door, repo_of
from dev_lab.dev._netverb_rows import REMEDIES, ROWS
from dev_lab.dev.bounded import run_bounded
from dev_lab.dev.pushwatch import heard_line, pushed_head
from dev_lab.dev.venvpath import running_interpreter

__all__ = [
    'DEFAULT_ATTEMPTS',
    'DEFAULT_BACKOFF_S',
    'Attempt',
    'Diagnosis',
    'Disposition',
    'Report',
    'classify',
    'is_retryable',
    'main',
    'run_network_verb',
    'sanitized_tail',
]

#: Three, and it is the number every repo in this family already states in prose. A ceiling on the
#: WAIT rather than a target: the loop stops early on a permanent and reports.
DEFAULT_ATTEMPTS: Final = 3

#: Seconds between attempts. Small, because the thing being waited out is a credential refresh or a
#: DNS answer, not a server's maintenance window -- and a long backoff inside a five-minute deploy
#: timer is a second way to miss the deploy.
DEFAULT_BACKOFF_S: Final = 3.0

#: How many trailing output lines a give-up report keeps: enough for git's cause, bounded for a sentence.
TAIL_LINES: Final = 20

#: What a git transcript can carry that must never reach a report: userinfo in a URL, a token in a
#: query string, and an ``Authorization`` header's value (scheme and credential alike).
_SECRETS: Final = (
    (re.compile(r'(\b[a-z][a-z0-9+.-]*://)[^/\s@]+@', re.IGNORECASE), r'\1***@'),
    (re.compile(r'([?&][\w-]*(?:token|key|secret|password)[\w-]*=)[^&\s]+', re.IGNORECASE), r'\1***'),
    (re.compile(r'(authorization\s*[:=]\s*).*', re.IGNORECASE), r'\1***'),
)


def sanitized_tail(output: str, lines: int = TAIL_LINES) -> str:
    """The last *lines* non-blank lines of *output*, credentials masked -- the cause, safe to repeat."""
    text = '\n'.join([line.rstrip() for line in output.splitlines() if line.strip()][-lines:])
    for pattern, mask in _SECRETS:
        text = pattern.sub(mask, text)
    return text


class Diagnosis(StrEnum):
    """WHY an attempt ended the way it did -- the thing a caller branches on.

    ``UNCLASSIFIED`` is the deliberate default and is RETRYABLE, which is the asymmetry this whole
    module rests on: a shape nobody has measured may be transient, and the cost of retrying a
    permanent is bounded by the attempt count, while the cost of NOT retrying a transient is a false
    "blocked" report -- the exact incident (2026-08-21) the rule was written for.
    """

    SUCCEEDED = 'succeeded'
    TRANSIENT = 'transient'
    RATE_LIMITED = 'rate-limited'
    TIMED_OUT = 'timed-out'
    UNCLASSIFIED = 'unclassified'
    HOOK_REFUSED = 'hook-refused'
    REF_REJECTED = 'ref-rejected'
    FORGE_REFUSED = 'forge-refused'
    #: The credential authenticates and the forge answered "this account lacks the right": no retry changes it.
    PERMISSION_REFUSED = 'permission-refused'
    REMOTE_ABSENT = 'remote-absent'
    #: The forge shows this credential no repository there: absent, or the credential is stale.
    REMOTE_UNSEEN = 'remote-unseen'
    TRANSPORT_REFUSED = 'transport-refused'
    #: An installer could not replace a file a running process holds (``remove: Access is denied``).
    FILE_HELD = 'file-held'
    #: ``uv self update`` refused a uv no standalone installer put there (pip, a package manager).
    SELF_UPDATE_REFUSED = 'self-update-refused'
    #: No interpreter fits the project's ``requires-python``: the remedy names the requirement and how to find one.
    PYTHON_UNFIT = 'python-unfit'
    #: The project has no ``uv.lock``: a frozen sync has nothing to build.
    LOCK_ABSENT = 'lock-absent'
    #: A volume is full -- the file's own, or SQLite's temp volume (TEMP, TMP): a retry writes into the same full disk.
    DISK_FULL = 'disk-full'
    #: A git hook could not start (a module its interpreter lacks): only reinstalling the hooks changes it.
    HOOK_UNRUNNABLE = 'hook-unrunnable'
    #: The argv was refused by the program's own parser: the same argv is refused again.
    USAGE_REFUSED = 'usage-refused'
    #: The resolver proved no solution (or no wheel fits): the index answered, and answers the same.
    RESOLUTION_FAILED = 'resolution-failed'
    #: rustup could not choose a toolchain (none declared, no default): the same process is answered the same.
    TOOLCHAIN_UNCHOSEN = 'toolchain-unchosen'
    #: rustc/cargo refused the source (``error[E....]``, ``could not compile``): the same source fails the same way.
    COMPILE_FAILED = 'compile-failed'
    #: A compile or build-backend step failed: the same sources fail the same way.
    BUILD_FAILED = 'build-failed'
    #: The named ref does not exist where it was asked for.
    REF_ABSENT = 'ref-absent'
    #: The branch and its upstream diverged: a fast-forward cannot move it, whatever the network does.
    DIVERGED = 'diverged'
    #: Another local process moved the ref between this command's read and its write: a later attempt can land.
    REF_LOCK_CONTENTION = 'ref-lock-contention'
    #: git found an index.lock or packed-refs.lock: a live git finishes; ``indexlock`` clears a stale one.
    INDEX_LOCK = 'index-lock'
    STOPPED_BY_CALLER = 'stopped-by-caller'
    #: Every allowed attempt failed retryably with the SAME output: whatever each was classified, a retry has been
    #: shown not to change it (forge-a1 2026-12-07: three identical `uv lock` failures reported as "transient").
    PERSISTENT = 'persistent'


class Disposition(StrEnum):
    """What the LOOP did, which is a different question from why one attempt failed.

    ``RECOVERED`` exists so the caller can tell a clean first-try success from a flaky network the
    wrapper absorbed: reporting both as ``SUCCEEDED`` would hide precisely the evidence that says
    whether this rule is still earning its keep.
    """

    SUCCEEDED = 'succeeded'
    RECOVERED = 'recovered'
    REFUSED = 'refused'
    EXHAUSTED = 'exhausted'


#: The diagnoses an attempt may be repeated on. Derived from the table's own ``retryable`` column so
#: the data half stays the one place a row's disposition is decided, plus the two diagnoses the
#: machinery itself produces: a wall (the box was busy; the next attempt may fit) and the unmeasured
#: default.
_RETRYABLE: Final[frozenset[str]] = frozenset(name for name, retryable, _ in ROWS if retryable) | {
    Diagnosis.TIMED_OUT.value,
    Diagnosis.UNCLASSIFIED.value,
}


#: Digit runs, masked when comparing attempts: a duration or a counter is not a different answer.
_DIGITS: Final = re.compile(r'\d+')
#: How many identical failures make a run persistent: the default bound.
_PERSISTS_AFTER: Final = DEFAULT_ATTEMPTS
#: The diagnoses whose remedy is only "it may clear": a specific retryable (a ref race, an index lock) keeps its own.
_GENERIC: Final = frozenset({Diagnosis.TRANSIENT, Diagnosis.UNCLASSIFIED})


def _same_answer(attempts: Sequence[Attempt]) -> bool:
    """Whether every attempt failed with a :data:`_GENERIC` diagnosis and one output, digits masked."""
    said = {_DIGITS.sub('#', attempt.output.strip()) for attempt in attempts}
    return len(said) == 1 and all(not attempt.ok and attempt.diagnosis in _GENERIC for attempt in attempts)


#: The requirement uv names when no interpreter fits: ``... Python requirement: `>=3.13``` or ``for Python >=3.13``.
_REQUIRES: Final = re.compile(r'(?i)python(?: requirement:)? `?(?P<spec>[<>=!~][^`\s]*)')
#: The lines a refusing hook speaks in: the githooks runner's ``REFUSED:``/``Remedy:``, a family row's
#: ``<RULE-ID>: <cause>`` with ``Door:``, and the runner's ``[githooks] ... failed: <ids>`` naming who refused.
#: A hook may prefix each line with its own id (``memory-adds:   PUBLISHED-PROBE-OVER-BUDGET: ...``).
_HOOK_LINE: Final = re.compile(
    r'^(?:[a-z][a-z0-9-]*:\s+)?(?:REFUSED:|Remedy:|Door:|[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+: |\[githooks\].*failed)'
)
#: A family rule's refusal line and its door line, as :func:`_speaks_as_hook` reads them.
_HOOK_RULE: Final = re.compile(r'^(?:REFUSED:\s*)?[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+: ')
_HOOK_DOOR: Final = re.compile(r'^(?:Door|Remedy):')
#: How many trailing lines of an unrecognized hook refusal are quoted, so the cause is never dropped.
_HOOK_TAIL: Final = 6
#: A compiler's error line (rustc ``error[E0063]: ...``, cargo ``error: could not compile ...``) and the
#: ``--> path:line:col`` that may follow it.
_COMPILE_ERROR: Final = re.compile(r'^\s*(?P<error>error(?:\[E\d+\])?: .+?)\s*$(?:\n\s*--> (?P<at>\S+))?', re.MULTILINE)


def _first_compile_error(output: str) -> str:
    """The FIRST compiler error in *output* with its place (``error[E0063]: ... at src/lib.rs:1751:13``); ``''``."""
    if (found := _COMPILE_ERROR.search(output)) is None:
        return ''
    return found['error'] + (f' at {found["at"]}' if found['at'] else '')


def is_retryable(diagnosis: Diagnosis) -> bool:
    """Whether another attempt could plausibly answer differently -- the table's decision, read."""
    return diagnosis.value in _RETRYABLE


def classify(output: str) -> Diagnosis:
    """The FIRST row in the table whose pattern is present, else ``UNCLASSIFIED``.

    Pure over its argument, so the tests drive this function itself rather than a second
    implementation that would agree with it by construction. Case-insensitive substring matching
    over the WHOLE combined output: a hook writes its refusal to stdout while git writes its own
    failure to stderr, and a reader of one is blind to the other.
    """
    raw = output.lower()
    haystacks = (raw, ' '.join(raw.split()))  # a wrapped line ("api rate\nlimit exceeded") reads whole too
    for name, _retryable, patterns in ROWS:
        if any(pattern in haystack for haystack in haystacks for pattern in patterns):
            return Diagnosis(name)
        if name == Diagnosis.HOOK_REFUSED.value and _speaks_as_hook(output):
            return Diagnosis.HOOK_REFUSED
    return Diagnosis.UNCLASSIFIED


def _speaks_as_hook(output: str) -> bool:
    """Whether *output* carries a hook's ``<RULE-ID>: cause`` line AND its ``Door:``/``Remedy:`` line.

    Read at the hook row, so git's own tail after a refusing hook ("Could not read from remote repository ...
    the repository exists") is never read as remote-absent (2026-12-07, NO-PUSH-ONTO-A-CLOSED-PR).
    """
    lines = [line.strip() for line in output.splitlines()]
    return any(_HOOK_RULE.match(line) for line in lines) and any(_HOOK_DOOR.match(line) for line in lines)


@dataclass(frozen=True, slots=True)
class Attempt:
    """One invocation: what it returned, what it said, and what that says about trying again."""

    index: int
    returncode: int
    output: str
    diagnosis: Diagnosis

    @property
    def ok(self) -> bool:
        """Whether this single attempt exited clean."""
        return self.returncode == 0

    @property
    def retryable(self) -> bool:
        """Whether this attempt's diagnosis is one a retry could clear."""
        return is_retryable(self.diagnosis)

    def as_dict(self) -> dict[str, object]:
        """The attempt as JSON-ready data, diagnosis included -- the shell caller reads this too."""
        return {
            'index': self.index,
            'returncode': self.returncode,
            'diagnosis': self.diagnosis.value,
            'retryable': self.retryable,
            'output': self.output,
        }


@dataclass(frozen=True, slots=True)
class Report:
    """THE REPORT -- what the caller branches on, with the remedy DERIVED rather than stored.

    ``attempts`` is the evidence and everything else is read off it. A caller that only wants the
    exit code has :attr:`returncode`; one that wants to tell "the network was flaky" from "the forge
    refused you" from "your hook refused you" has :attr:`diagnosis`; one reporting to a human has
    :attr:`remedy`.
    """

    argv: tuple[str, ...]
    attempts: tuple[Attempt, ...]
    allowed_attempts: int
    bound: float | None = None
    #: Whether identical generic failures read as :attr:`Diagnosis.PERSISTENT`. A forge HTTP call says False: its
    #: 5xx/401 body is canonical, so three identical answers are no evidence a retry cannot clear it.
    repeats_persist: bool = True

    @property
    def ok(self) -> bool:
        """Whether the LAST attempt exited clean -- a recovered run is still ok."""
        return bool(self.attempts) and self.attempts[-1].ok

    @property
    def attempt_count(self) -> int:
        """How many attempts were actually made, which is the evidence for RECOVERED."""
        return len(self.attempts)

    @property
    def returncode(self) -> int:
        """The exit code a shell caller sees: the last attempt's, or 0 when none ran."""
        return self.attempts[-1].returncode if self.attempts else 0

    @property
    def diagnosis(self) -> Diagnosis:
        """The last attempt's diagnosis -- what the run FINALLY hit, not what it survived.

        :attr:`Diagnosis.PERSISTENT` instead (where :attr:`repeats_persist`) when all of at least
        :data:`_PERSISTS_AFTER` allowed attempts were made, each a generic retryable (:data:`_GENERIC`), and all
        answered the same (:func:`_same_answer`): the repetition itself is the evidence a retry cannot clear it.
        """
        if not self.attempts:
            return Diagnosis.SUCCEEDED
        if (
            self.repeats_persist
            and _PERSISTS_AFTER <= self.allowed_attempts == self.attempt_count
            and _same_answer(self.attempts)
        ):
            return Diagnosis.PERSISTENT
        return self.attempts[-1].diagnosis

    @property
    def disposition(self) -> Disposition:
        """SUCCEEDED / RECOVERED / REFUSED / EXHAUSTED, in the only order that keeps them distinct."""
        if self.ok:
            return Disposition.SUCCEEDED if self.attempt_count == 1 else Disposition.RECOVERED
        return Disposition.EXHAUSTED if is_retryable(self.diagnosis) else Disposition.REFUSED

    def _hook_says(self) -> str:
        """The hook's own cause and door lines from the last attempt (:data:`_HOOK_LINE`) -- its remedy, not ours.

        A refusal in no known shape is quoted by its last :data:`_HOOK_TAIL` lines: a consumer measured a lease
        delete refused with only "read the output", and no output (2026-12-01).
        """
        lines = [line.strip() for line in self.attempts[-1].output.splitlines() if line.strip()]
        said = [line for line in lines if _HOOK_LINE.match(line)]
        return ' | '.join(said or lines[-_HOOK_TAIL:])

    @property
    def remedy(self) -> str:
        """One sentence naming what happened AND what to do -- never the bare word "blocked"."""
        verb = ' '.join(self.argv)
        if self.disposition is Disposition.SUCCEEDED:
            return f'{verb}: succeeded on the first attempt'
        if self.disposition is Disposition.RECOVERED:
            return (
                f'{verb}: RECOVERED on attempt {self.attempt_count} of {self.allowed_attempts} -- '
                f'the earlier failures were transient and no action is needed'
            )
        if self.disposition is Disposition.REFUSED:
            said = self._hook_says() if self.diagnosis is Diagnosis.HOOK_REFUSED else ''
            known = REMEDIES.get(self.diagnosis.value, 'read the output and fix what was refused')
            if self.diagnosis is Diagnosis.PYTHON_UNFIT and (wanted := _REQUIRES.search(self.attempts[-1].output)):
                known = known.replace('<requires-python>', wanted['spec'])
            if self.diagnosis is Diagnosis.COMPILE_FAILED and (first := _first_compile_error(self.attempts[-1].output)):
                known = f'the first compile error: {first}; {known}'
            if self.diagnosis is Diagnosis.PERSISTENT:
                known = (
                    f'every attempt answered the same (each classified {self.attempts[-1].diagnosis.value}), so the '
                    f'cause is in this output, not the network; final exit {self.returncode}, output tail:\n'
                    + sanitized_tail(self.attempts[-1].output)
                )
            return (
                f'{verb}: REFUSED on attempt {self.attempt_count} with diagnosis '
                f'{self.diagnosis.value} -- retrying cannot change this answer; '
                + (f'the hook says: {said}' if said else known)
            )
        walled = (
            f'each attempt ran past its {self.bound:g} s bound and was killed (pass --timeout above it); '
            if self.diagnosis is Diagnosis.TIMED_OUT and self.bound is not None
            else ''
        )
        return (
            f'{verb}: gave up after {self.attempt_count} of {self.allowed_attempts} attempts, last '
            f'diagnosis {self.diagnosis.value} -- {walled}'
            + REMEDIES.get(
                self.diagnosis.value,
                'the failure looks transient and did not clear, so report it with this output rather than repeating it',
            )
            + f'; final exit {self.returncode}, output tail:\n'
            + (sanitized_tail(self.attempts[-1].output) if self.attempts else '(no attempt ran)')
        )

    def as_dict(self) -> dict[str, object]:
        """The JSON shape a shell caller reads: every derived property, so neither half computes."""
        return {
            'argv': list(self.argv),
            'ok': self.ok,
            'returncode': self.returncode,
            'disposition': self.disposition.value,
            'diagnosis': self.diagnosis.value,
            'attempt_count': self.attempt_count,
            'allowed_attempts': self.allowed_attempts,
            'bound': self.bound,
            'remedy': self.remedy,
            'attempts': [attempt.as_dict() for attempt in self.attempts],
        }


def _child_env(env: Mapping[str, str] | None, *, no_prompt: bool) -> dict[str, str]:
    """The environment the verb runs in, with the interactive prompt closed off by default.

    A CREDENTIAL PROMPT IS A HANG, not a failure, and a hang defeats the whole module: the wall
    fires, the attempt is diagnosed ``TIMED_OUT``, and the next attempt prompts again. ``consumer-b``'s
    ``pull_all.py`` already sets this by hand with the comment "a hung prompt blocks the
    auto-puller"; hoisting it here is why that caller can delete the line rather than keep it.
    """
    base = dict(os.environ if env is None else env)
    if no_prompt:
        base.setdefault('GIT_TERMINAL_PROMPT', '0')
    return base


def run_network_verb(
    argv: Sequence[str],
    *,
    attempts: int = DEFAULT_ATTEMPTS,
    backoff_s: float = DEFAULT_BACKOFF_S,
    timeout: float | None = None,
    deadline: float | None = None,
    cwd: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    no_prompt: bool = True,
    sleep: Callable[[float], None] = time.sleep,
    before_retry: Callable[[Attempt], bool] | None = None,
    run: Callable[..., Any] = run_bounded,
) -> Report:
    """Run *argv* until it succeeds, is refused, or runs out of attempts -- and REPORT either way.

    Never raises on a failing command: a failure IS the report. The only exceptions that escape say
    the command could not be run at all (``OSError``), which is not a network answer and must not be
    dressed as one.

    Args:
        argv: the command to run, already split -- the verb and its arguments.
        attempts: the CEILING on tries, not a target; one success ends the loop.
        backoff_s: the first backoff, doubled per retry.
        timeout: seconds allowed per ATTEMPT, or ``None`` for no bound.
        deadline: a :func:`time.monotonic` instant bounding the WHOLE run -- every attempt and backoff
            together: each attempt gets at most what is left, and no attempt starts once it has passed
            (the loop then reports :attr:`Diagnosis.TIMED_OUT`). ``None`` bounds only each attempt.
        cwd: the directory the command runs in.
        env: the environment it runs in, before the no-prompt keys are applied.
        no_prompt: close off the interactive credential prompt, so a missing credential is a
            REPORTED refusal rather than a hang nobody can see.
        before_retry: an adopter's own veto, consulted after a retryable failure and BEFORE the
            backoff. Returning ``False`` stops the loop with :attr:`Diagnosis.STOPPED_BY_CALLER`.
            The veto must read the attempt's own evidence, never the box's cpu lock: a push
            takes and waits on no lock (user ruling 2026-10-10), so a held lock names somebody
            measuring and cannot explain a push failure. consumer-a's lock advisor, the seam's
            first occupant, was removed for exactly that misdiagnosis.
        sleep: the backoff, injected so a test can drive the REAL loop at full speed. The command
            under test is always a real subprocess; only the clock is substituted.
        run: how ONE attempt runs, called as :func:`~dev_lab.dev.bounded.run_bounded` is. A door that
            takes an injected runner (:mod:`dev_lab.dev.dep`) hands it on, so its command is retried
            HERE rather than by a second loop of its own.

    """
    if attempts < 1:
        msg = f'attempts must be at least 1, got {attempts}'
        raise ValueError(msg)
    argv = tuple(no_followed_tags(list(argv)))  # a push carries only the tags it names, whoever spelled it
    child_env = _child_env(env, no_prompt=no_prompt)
    if argv and program_of(argv[0]) == 'uv':
        child_env = devdeclared.uv_env(child_env, door='netverb')  # the machine's declared uv cache, else uv's own
    made: list[Attempt] = []
    for index in range(1, attempts + 1):
        left = None if deadline is None else deadline - time.monotonic()
        if left is not None and left <= 0:
            made.append(Attempt(index, 124, 'the deadline passed before this attempt', Diagnosis.TIMED_OUT))
            break
        bound = left if timeout is None else timeout if left is None else min(timeout, left)
        attempt = _attempt(index, argv, cwd=cwd, env=child_env, timeout=bound, run=run)
        made.append(attempt)
        if attempt.ok or not attempt.retryable:
            break
        if before_retry is not None and not before_retry(attempt):
            made[-1] = Attempt(attempt.index, attempt.returncode, attempt.output, Diagnosis.STOPPED_BY_CALLER)
            break
        if index < attempts:
            sleep(backoff_s if deadline is None else max(0.0, min(backoff_s, deadline - time.monotonic())))
    return Report(argv=argv, attempts=tuple(made), allowed_attempts=attempts, bound=timeout)


def _attempt(
    index: int,
    argv: tuple[str, ...],
    *,
    cwd: Path | str | None,
    env: Mapping[str, str],
    timeout: float | None,
    run: Callable[..., Any],
) -> Attempt:
    """One invocation, through the tree-killing wall. Both streams, because both carry evidence."""
    try:
        done = run(list(argv), cwd=cwd, env=dict(env), text=True, encoding='utf-8', errors='replace', timeout=timeout)
    except subprocess.TimeoutExpired as expired:
        printed = ''.join(str(part or '') for part in (expired.output, expired.stderr)).rstrip()
        killed = f'killed at its {timeout or 0:g} s bound'  # named even after partial output (a slow box)
        said = f'{printed}\n({killed})' if printed else f'({killed} before it printed anything)'
        return Attempt(index, 124, said, Diagnosis.TIMED_OUT)
    output = (done.stdout or '') + (done.stderr or '')
    return Attempt(index, done.returncode, output, classify(output) if done.returncode else Diagnosis.SUCCEEDED)


def _unwired_push(command: Sequence[str], cwd: Path) -> str | None:
    """HOOKS-ARE-WIRED: the refusal of a push from a checkout whose declared stages are not live, before the forge.

    This door is how an agent pushes; a push it ran from an unwired tree shipped with no pre-push stage (v1 FAM-14).
    """
    from dev_lab.dev.hook_install import unwired  # noqa: PLC0415

    for tree in write_targets(shlex.join(command), cwd):
        if tree.is_dir() and unwired(tree):
            return refusal(tree.resolve(), running_interpreter())
    return None


def _chunked(report: Report, push: _netverb_push.Push, args: argparse.Namespace) -> Report:
    """A timed-out push named by what it carried, then landed in first-parent chunks when its range is large.

    Each chunk is ``git push <remote> <sha>:<dst>`` at an intermediate first-parent commit, retried as any push; the
    original push runs last. The report returned is the original's (or the first chunk's that failed).
    """
    emit(f'[netverb] the push timed out carrying {_netverb_push.scope(push)}', err=True)
    steps = _netverb_push.chunks(push)
    git = report.argv[0]
    if not steps:
        bound = f'{report.bound:g} s' if report.bound is not None else 'no'
        emit(f'[netverb] door: a larger bound (it ran with {bound} bound; pass --timeout N), or push in chunks: '
             f'{git} -C {push.repo.as_posix()} push {push.remote} <sha>:{push.dst} at intermediate first-parent '
             'commits', err=True)  # fmt: skip
        return report
    emit(f'[netverb] retrying in {len(steps)} first-parent chunk(s) of {_netverb_push.CHUNK_COMMITS} commits, '
         'then the push itself', err=True)  # fmt: skip
    for sha in steps:
        chunk = [git, '-C', str(push.repo), 'push', push.remote, f'{sha}:{push.dst}']
        done = run_network_verb(chunk, attempts=args.attempts, backoff_s=args.backoff, timeout=args.timeout)
        emit(f'[netverb] chunk {sha[:12]}: {done.disposition.value}', err=True)
        if not done.ok:
            return done
    return run_network_verb(report.argv, attempts=args.attempts, backoff_s=args.backoff, timeout=args.timeout,
                            cwd=args.cwd)  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.netverb [options] -- <command>`` -- the shell caller's door.

    Exits with the command's own last exit code, so a shell caller that only cares whether it worked
    keeps its ``if ! ...; then`` shape unchanged. ``--json`` prints the whole report on stdout for a
    caller that wants to branch on the diagnosis, and the command's own output always goes to stderr
    so the two never mix.
    """
    parser = argparse.ArgumentParser(prog='dev_lab.dev.netverb', description='bounded retry, then report')
    parser.add_argument('--attempts', type=int, default=DEFAULT_ATTEMPTS)
    parser.add_argument('--backoff', type=float, default=DEFAULT_BACKOFF_S)
    parser.add_argument('--timeout', type=float, default=None)
    parser.add_argument('--cwd', default=None)
    parser.add_argument('--json', action='store_true', help='print the report as JSON on stdout')
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    try:
        command = spelled(args.command)
    # A REFUSAL is stdout's FIRST line and a non-zero exit, so a caller piping stdout through grep or head still sees
    # it (v1 #3239 gap B); stderr alone vanished behind `2>/dev/null` and a pipe's exit status.
    except NotANetworkVerb as refused:
        emit(str(refused))
        return 2
    if unwired_refusal := _unwired_push(command, Path(args.cwd or Path.cwd())):
        emit(unwired_refusal)
        return 2
    report = run_network_verb(
        command, attempts=args.attempts, backoff_s=args.backoff, timeout=args.timeout, cwd=args.cwd
    )
    if report.diagnosis is Diagnosis.TIMED_OUT and (push := _netverb_push.parse(command, Path(args.cwd or '.'))):
        report = _chunked(report, push, args)
    # The narrative goes to stderr and the machine-readable report to stdout, which is the split a
    # shell caller branches on; a logger here would send a CLI's own output through a sink nobody
    # asked for. Both halves go through ``emit`` rather than ``print``, which is what retired the
    # four T201 waivers that used to stand here: the attempt OUTPUT below is a SUBPROCESS's, so its
    # characters are the remote tool's choice and not ours, and a console that cannot encode one
    # must not take the report down with it.
    for attempt in report.attempts:
        head = f'[netverb] attempt {attempt.index}/{report.allowed_attempts}: {attempt.diagnosis.value}'
        emit(head, err=True)
        if attempt.output:
            emit(attempt.output.removesuffix('\n'), err=True)
    emit(f'[netverb] {report.remedy}', err=True)
    if report.diagnosis is Diagnosis.DIVERGED:
        emit(f'[netverb] {diverged_door(repo_of(command, Path(args.cwd or Path.cwd())))}', err=True)
    if report.returncode == 0 and (head := pushed_head(Path(args.cwd or Path.cwd()), shlex.join(command))):
        emit(f'[netverb] {heard_line(head)}', err=True)  # PUSHED-HEAD-IS-WATCHED: who hears the pushed head
    if args.json:
        emit(json.dumps(report.as_dict(), indent=2))
    return report.returncode


if __name__ == '__main__':
    raise SystemExit(main())
